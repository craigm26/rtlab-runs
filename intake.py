#!/usr/bin/env python3
"""Take in a donated run, from an issue (people, in a browser), a pull request (agents, or anyone with gh),
or the Cloudflare Worker + R2 web dropbox.

    python3 intake.py issue N               dry run: fetch, judge, print what would be filed and the reply
    python3 intake.py pr N                  the same for a pull request
    python3 intake.py dropbox JOB/SHA256    the same for a dropbox upload (requires DROPBOX_BASE_URL + DROPBOX_SHARED_SECRET)
    ... --file                              also file the bundle under runs/, rebuild board.json, commit (no push)
    ... --file --push                       also push the commit (with safe pull --rebase retry on conflict)
    ... --file --reply                      also reply, label, and close the issue/PR (or POST signed verdict to dropbox)
    ... --if-run-pr                         for PRs: skip silently if the PR does not touch runs/ or look like a run

Needs the gh CLI, logged in (or GITHUB_TOKEN / GH_TOKEN in GitHub Actions) for issue/pr modes, or DROPBOX_BASE_URL and
DROPBOX_SHARED_SECRET for dropbox mode. Nothing in a bundle is executed and a pull request is never checked out or merged:
its two files are fetched by commit SHA, judged, and filed by this script under a name made from the bundle's sha256. The
identity is the GitHub login that opened the issue, pull request, or dropbox upload, so one account never confirms itself,
and the lab's own account counts as the lab.

A pull request must add exactly two files and change nothing else:
    runs/<job>/<anything>.tgz     the result file the notebook or donate.py made
    runs/<job>/<same>.json        {"donor": "name for the board, or empty", "ran_in_own_account": true, "license": "CC-BY-4.0"}
"""
import hashlib, hmac, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import judge

HERE = Path(__file__).resolve().parent
REPO = os.environ.get('GITHUB_REPOSITORY') or 'craigm26/rtlab-runs'
CAP = judge.MAX_ALL
DROPBOX_META_CAP = 8192
EMPTY_SHA256 = hashlib.sha256(b'').hexdigest()
LAB = {'craigm26': 'rtlab-lab'}     # the lab's own account files as the lab, so it can never confirm a lab run
LAB_NAME = 'RT Lab (Craig Merry, Colab)'
LABELS = {'unconfirmed': ('Judge accepted; waits for a second account', 'fbca04'),
          'confirmed': ('Two accounts agree within the limit', '0e8a16'),
          'unstable': ('Judge accepted; the crystal has a soft mode; waits for a second account', 'd4c5f9'),
          'confirmed unstable': ('Two accounts agree the crystal is unstable', '5319e7'),
          'rejected': ('Judge refused the file', 'b60205')}
ATTACH = re.compile(r'https://github\.com/(?:user-attachments/files|[\w.-]+/[\w.-]+/files)/\d+/[\w.-]+\.(?:tgz|tar\.gz)')
PR_FILE = re.compile(r'^runs/([a-z0-9-]{3,40})/([\w.-]{1,80})\.(tgz|json)$')
SLUG = re.compile(r'^[\w.-]{1,100}$')
SHA40 = re.compile(r'^[0-9a-f]{40}$')
DROPBOX_ID = re.compile(r'\A([a-z0-9-]{3,40})/([0-9a-f]{64})\Z')
GITHUB_LOGIN = re.compile(r'\A[A-Za-z0-9-]{1,39}\Z')


class SkipIntake(Exception):
    """Non-error skip (already closed, or non-run pull request with --if-run-pr)."""


class ConfigError(ValueError):
    """Missing or invalid runtime configuration (e.g. DROPBOX_BASE_URL / DROPBOX_SHARED_SECRET)."""


def job_agree_within(job_id):
    if not job_id:
        return None
    jf = HERE / 'jobs' / f'{job_id}.json'
    if not jf.exists():
        return None
    try:
        return json.loads(jf.read_text()).get('agree_within')
    except Exception:
        return None


def _limit_phrase(agree_within=None, unstable=False, is_property=False):
    if unstable:
        return f'within {judge.FREQ_WITHIN:g} cm-1 on the softest mode'
    if is_property:
        if isinstance(agree_within, dict):
            parts = ', '.join(f'{k} <= {v:g}' for k, v in sorted(agree_within.items()))
            return f'within declared property tolerances ({parts})'
        if agree_within is not None:
            return f'within {agree_within:g} Ry on total energy and declared property tolerances'
        return 'within the declared property tolerances'
    if agree_within is not None:
        return f'within {agree_within:g} in every coupling row'
    return "within the job's limit"


def board_says(state, others, mine_before, agree_within=None, unstable=False, is_property=False):
    """What this run changed, in one sentence. others: runs already on the job from other accounts;
    mine_before: runs already on the job from this same account."""
    limit = _limit_phrase(agree_within, unstable, is_property=is_property)
    if state == 'confirmed':
        return (f'agrees {limit} with a run from a different account, so the job is now confirmed. That means two runs '
                'of the same recipe agree, not that the recipe is right.')
    if state == 'confirmed unstable':
        return (f'agrees ({limit}) with a run from a different account that the crystal is unstable as built, so the job '
                'is now confirmed unstable. That answers the question for this recipe; it is a useful result, not a failed run.')
    if state == 'disputed':
        return (f'differs from another run by more than the confirmation limit ({limit}), so the job is now disputed and '
                'neither run counts until the difference is found. I will compare the two files and reply here.')
    if mine_before:
        return ('is on the board, but this account already had a run on this job, and one account cannot confirm '
                'itself. A run from a different account can.')
    if others:
        return "is on the board. It did not confirm the earlier run; see the job's state below."
    return f'is the first run on this job. It counts once a second person, on a different account, agrees {limit}.'


def gh(*args):
    env = dict(os.environ)
    if env.get('GITHUB_TOKEN') and not env.get('GH_TOKEN'):
        env['GH_TOKEN'] = env['GITHUB_TOKEN']
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True, env=env).stdout


def git(*args, check=True):
    return subprocess.run(['git', *args], cwd=HERE, check=check, capture_output=True, text=True)


def git_identity_args():
    """Return -c user.name/user.email flags only when git has no configured identity (e.g. GitHub Actions)."""
    name = git('config', 'user.name', check=False).stdout.strip()
    email = git('config', 'user.email', check=False).stdout.strip()
    args = []
    if not name:
        args += ['-c', 'user.name=github-actions[bot]' if os.environ.get('GITHUB_ACTIONS') == 'true' else 'user.name=rtlab-intake']
    if not email:
        default_email = ('41898282+github-actions[bot]@users.noreply.github.com'
                         if os.environ.get('GITHUB_ACTIONS') == 'true' else 'rtlab-intake@users.noreply.github.com')
        args += ['-c', f'user.email={default_email}']
    return args


def section(body, title):
    m = re.search(rf'^###\s*{re.escape(title)}\s*\n(.*?)(?=^###\s|\Z)', body, re.M | re.S)
    return m.group(1).strip() if m else ''


def board_name(raw):
    """What the donor asked to be called, kept plain: no links, no mentions, no markup."""
    s = re.sub(r'\s+', ' ', raw or '').strip()
    if not s or s == '_No response_':
        return 'anonymous'
    if re.search(r'https?:|www\.|@|[<>\[\]()`*_#|\\]', s) or len(s) > 40:
        raise ValueError('the board name must be plain text, 40 characters or fewer, with no links or @ mentions')
    return s


def fetch(url, dest, cap=CAP):
    req = urllib.request.Request(url, headers={'User-Agent': 'rtlab-runs-intake'})
    n = 0
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, 'wb') as f:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > cap:
                raise ValueError('the file is larger than any real result file')
            f.write(chunk)


def is_run_pr(pr):
    """True if a pull request looks like a run submission (touches runs/, has 'run' label, or 'Run:' title)."""
    files = pr.get('files') or []
    labels = {l.get('name', '').lower() for l in (pr.get('labels') or [])}
    title = (pr.get('title') or '').strip()
    return (any(f.get('path', '').startswith('runs/') for f in files)
            or 'run' in labels
            or title.lower().startswith('run:'))


def from_issue(number, tmp):
    issue = json.loads(gh('issue', 'view', str(number), '-R', REPO, '--json', 'number,author,body,labels,state'))
    if issue.get('state') and issue['state'] != 'OPEN':
        raise SkipIntake(f'issue #{number} is already {issue["state"].lower()}')
    if 'run' not in {l['name'] for l in issue['labels']}:
        raise ValueError('this issue was not opened from the run submission form')
    body = issue['body'] or ''
    if not re.search(r'-\s*\[[xX]\]\s*I ran this in my own account', body):
        raise ValueError('the permission box is not ticked')
    urls = sorted(set(ATTACH.findall(section(body, 'Result file'))))
    if len(urls) != 1:
        raise ValueError(f'expected one attached .tgz result file, found {len(urls)}')
    fetch(urls[0], tmp / 'bundle.tgz')
    return issue['author']['login'], board_name(section(body, 'Name for the board'))


def pr_files(files):
    """The two paths a run pull request may add, or ValueError."""
    if len(files) != 2:
        raise ValueError(f'a run pull request adds exactly two files; this one touches {len(files)}')
    parsed = {}
    for f in files:
        path = f.get('path', '')
        m = PR_FILE.match(path)
        bad_status = (f.get('status') not in (None, 'added')) or (f.get('changeType') not in (None, 'ADDED'))
        if not m or f.get('deletions', 0) or bad_status or '..' in m.group(2) or m.group(2).startswith('.'):
            raise ValueError(f'{path[:80]!r} is not a new runs/<job>/<name>.tgz or .json')
        if (HERE / path).exists():
            raise ValueError(f'{path[:80]!r} already exists')
        parsed[m.group(3)] = (m.group(1), m.group(2), path)
    if set(parsed) != {'tgz', 'json'} or parsed['tgz'][:2] != parsed['json'][:2]:
        raise ValueError('the .tgz and .json must sit in the same runs/<job>/ folder with the same name')
    if not (HERE / 'jobs' / f'{parsed["tgz"][0]}.json').exists():
        raise ValueError('no such job')
    return parsed['tgz'][2], parsed['json'][2]


def pr_meta(text):
    meta = json.loads(text)
    if not isinstance(meta, dict) or meta.get('ran_in_own_account') is not True or meta.get('license') != 'CC-BY-4.0':
        raise ValueError('the .json must say "ran_in_own_account": true and "license": "CC-BY-4.0"')
    return board_name(meta.get('donor', ''))


def from_pr(number, tmp, if_run_pr=False):
    fields = 'author,files,changedFiles,headRefOid,headRepository,headRepositoryOwner,state,title,labels'
    pr = json.loads(gh('pr', 'view', str(number), '-R', REPO, '--json', fields))
    if pr.get('state') != 'OPEN':
        raise SkipIntake(f'pull request #{number} is already {str(pr.get("state", "closed")).lower()}')
    if if_run_pr and not is_run_pr(pr):
        raise SkipIntake(f'pull request #{number} does not touch runs/ or look like a run submission')
    if pr.get('changedFiles') is not None and pr['changedFiles'] != 2:
        raise ValueError(f'a run pull request adds exactly two files; this one touches {pr["changedFiles"]}')
    tgz, meta = pr_files(pr['files'])
    owner = (pr.get('headRepositoryOwner') or {}).get('login', '')
    repo = (pr.get('headRepository') or {}).get('name', '')
    oid = pr.get('headRefOid') or ''
    if not (SLUG.match(owner) and SLUG.match(repo) and SHA40.match(oid)):
        raise ValueError('pull request head repository or commit SHA is unavailable')
    base = f'https://raw.githubusercontent.com/{owner}/{repo}/{oid}/'
    fetch(base + meta, tmp / 'meta.json', cap=2000)
    name = pr_meta((tmp / 'meta.json').read_text())
    fetch(base + tgz, tmp / 'bundle.tgz')
    return pr['author']['login'], name


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f'unexpected redirect to {newurl}', headers, fp)


# Cloudflare's Browser Integrity Check answers 403 to Python's default "Python-urllib/x.y" user agent.
DROPBOX_USER_AGENT = 'rtlab-intake/1.0 (+https://github.com/craigm26/rtlab-runs)'


def _dropbox_opener(base=''):
    host = (urllib.parse.urlsplit(base).hostname or '').lower()
    if host in ('127.0.0.1', 'localhost'):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    else:
        opener = urllib.request.build_opener(_NoRedirect)
    opener.addheaders = [('User-Agent', DROPBOX_USER_AGENT)]
    return opener


def _validate_base_url(raw, env_name='DROPBOX_BASE_URL'):
    """Validate an origin URL: https://, or http://127.0.0.1 / http://localhost for local tests."""
    url = ('' if raw is None else str(raw)).strip().rstrip('/')
    if not url:
        raise ConfigError(f'{env_name} is not set')
    if any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url):
        raise ConfigError(f'{env_name} contains invalid whitespace or control characters')
    p = urllib.parse.urlsplit(url)
    try:
        _ = p.port
    except ValueError as e:
        raise ConfigError(f'{env_name} has an invalid port: {e}') from e
    if p.username or p.password or p.path or p.query or p.fragment:
        raise ConfigError(f'{env_name} must be an origin URL without credentials, path, query, or fragment')
    host = (p.hostname or '').lower()
    if p.scheme == 'https':
        if not host:
            raise ConfigError(f'{env_name} must include a host')
    elif p.scheme == 'http':
        if host not in ('127.0.0.1', 'localhost'):
            raise ConfigError(f'{env_name} must use https:// (http:// is allowed only for 127.0.0.1 or localhost)')
    else:
        raise ConfigError(f'{env_name} must use https:// (or http://127.0.0.1 / http://localhost for local tests)')
    return url


def dropbox_base_url(raw=None):
    return _validate_base_url(os.environ.get('DROPBOX_BASE_URL', '') if raw is None else raw, 'DROPBOX_BASE_URL')


def dropbox_secret(raw=None):
    secret = os.environ.get('DROPBOX_SHARED_SECRET', '') if raw is None else raw
    if not isinstance(secret, str) or not secret:
        raise ConfigError('DROPBOX_SHARED_SECRET is not set')
    return secret


def parse_dropbox_id(raw):
    """Strictly validate '<job>/<sha256>' against ^[a-z0-9-]{3,40}/[0-9a-f]{64}$ (zero SSRF or path traversal)."""
    if not isinstance(raw, str):
        raise ValueError('dropbox id must match <job>/<64-hex-sha256>')
    m = DROPBOX_ID.fullmatch(raw)
    if not m:
        raise ValueError('dropbox id must match <job>/<64-hex-sha256>')
    return m.group(1), m.group(2)


def sign_dropbox_request(method, pathname, body=b'', secret=None, timestamp=None):
    """Build HMAC-SHA256 headers for Cloudflare Worker /internal/* endpoints."""
    sec = dropbox_secret(secret)
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    raw = body.encode('utf-8') if isinstance(body, str) else bytes(body)
    body_sha256 = hashlib.sha256(raw).hexdigest()
    canonical = f'{method.upper()}\n{pathname}\n{ts}\n{body_sha256}'
    sig = hmac.new(sec.encode('utf-8'), canonical.encode('utf-8'), hashlib.sha256).hexdigest()
    return {'X-RTLab-Timestamp': ts, 'X-RTLab-Signature': sig}


def dropbox_meta(text, expected_job, expected_sha):
    """Validate dropbox upload metadata JSON and return (github_login, board_name)."""
    meta = json.loads(text)
    if not isinstance(meta, dict):
        raise ValueError('dropbox metadata must be a JSON object')
    if meta.get('ran_in_own_account') is not True or meta.get('license') != 'CC-BY-4.0':
        raise ValueError('dropbox metadata must say "ran_in_own_account": true and "license": "CC-BY-4.0"')
    if meta.get('job') != expected_job:
        raise ValueError('dropbox metadata job does not match requested id')
    if meta.get('sha256') != expected_sha:
        raise ValueError('dropbox metadata sha256 does not match requested id')
    login = meta.get('github_login')
    if not isinstance(login, str) or not GITHUB_LOGIN.fullmatch(login):
        raise ValueError('dropbox metadata github_login is missing or invalid')
    if 'donor' not in meta or not isinstance(meta['donor'], str):
        raise ValueError('dropbox metadata donor must be a string')
    return login, board_name(meta['donor'])


def _dropbox_get_bytes(base, pathname, secret, cap=DROPBOX_META_CAP):
    headers = {'User-Agent': 'rtlab-runs-intake', **sign_dropbox_request('GET', pathname, b'', secret=secret)}
    req = urllib.request.Request(base + pathname, headers=headers, method='GET')
    chunks = []
    n = 0
    with _dropbox_opener(base).open(req, timeout=60) as r:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > cap:
                raise ValueError(f'dropbox response exceeded {cap} byte cap')
            chunks.append(chunk)
    return b''.join(chunks)


def _dropbox_get_file(base, pathname, secret, dest, cap=CAP):
    headers = {'User-Agent': 'rtlab-runs-intake', **sign_dropbox_request('GET', pathname, b'', secret=secret)}
    req = urllib.request.Request(base + pathname, headers=headers, method='GET')
    h = hashlib.sha256()
    n = 0
    with _dropbox_opener(base).open(req, timeout=60) as r, open(dest, 'wb') as f:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > cap:
                raise ValueError('the file is larger than any real result file')
            h.update(chunk)
            f.write(chunk)
    return h.hexdigest()


def from_dropbox(dropbox_id, tmp, base_url=None, secret=None):
    """Fetch and verify metadata + bundle from the HMAC-authenticated Cloudflare Worker dropbox."""
    job, expected_sha = parse_dropbox_id(dropbox_id)
    base = dropbox_base_url(base_url)
    sec = dropbox_secret(secret)
    if not (HERE / 'jobs' / f'{job}.json').exists():
        raise ValueError('no such job')
    meta_bytes = _dropbox_get_bytes(base, f'/internal/meta/{job}/{expected_sha}', sec, cap=DROPBOX_META_CAP)
    login, name = dropbox_meta(meta_bytes.decode('utf-8'), expected_job=job, expected_sha=expected_sha)
    dest = tmp / 'bundle.tgz'
    actual_sha = _dropbox_get_file(base, f'/internal/bundle/{job}/{expected_sha}', sec, dest, cap=CAP)
    if not hmac.compare_digest(actual_sha, expected_sha):
        dest.unlink(missing_ok=True)
        raise ValueError(f'downloaded bundle sha256 mismatch: expected {expected_sha}, got {actual_sha}')
    return login, name


def post_verdict(job, sha256, verdict, job_state, filed, summary, r2_public, base_url=None, secret=None):
    """POST HMAC-signed verdict JSON to ${DROPBOX_BASE_URL}/internal/verdict."""
    job, sha256 = parse_dropbox_id(f'{job}/{sha256}')
    base = dropbox_base_url(base_url)
    sec = dropbox_secret(secret)
    pathname = '/internal/verdict'
    payload = {
        'job': job,
        'sha256': sha256,
        'verdict': verdict,
        'job_state': job_state,
        'filed': filed,
        'summary': summary,
        'r2_public': bool(r2_public),
    }
    body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    headers = {
        'User-Agent': 'rtlab-runs-intake',
        'Content-Type': 'application/json',
        **sign_dropbox_request('POST', pathname, body, secret=sec),
    }
    req = urllib.request.Request(base + pathname, data=body, headers=headers, method='POST')
    with _dropbox_opener(base).open(req, timeout=60) as r:
        return r.read(DROPBOX_META_CAP)


def reply_text(v, filed=None, state=None, says=None, agree_within=None):
    if v['verdict'] == 'rejected' and filed and state:
        return (f"Thank you. The file was filed as `runs/{v.get('job', '')}/{filed}`, but the board does not count it:\n\n> {v['why']}\n\n"
                f"Job state: **{state}**. If you think this is wrong, reply here.")
    if v['verdict'] == 'rejected':
        return (f"Thank you for running this. The judge could not accept this file:\n\n> {v['why']}\n\n"
                'Nothing was added to the board. If the run stopped early, running it again from the top usually fixes it; '
                'if it finished and this still looks wrong, reply here and I will look at the file myself.')
    is_unstable = v['verdict'] in ('unstable', 'confirmed unstable') or (v.get('lambda') is None and 'lowest_cm1' in v)
    is_property = v.get('recipe') == 'property' or (v.get('lambda') is None and isinstance(v.get('metrics'), dict))
    if agree_within is None:
        agree_within = job_agree_within(v.get('job'))
    if is_unstable:
        found = (f"- Softest vibration: {v['lowest_cm1']} cm-1. Negative means the crystal, as built, wants to distort, "
                 "so it would not hold together at this pressure and the coupling is not defined.\n"
                 f"- Confirmation rule: two different accounts agree when both find a soft mode below "
                 f"{judge.UNSTABLE_CM1:g} cm-1 within {judge.FREQ_WITHIN:g} cm-1.\n")
    elif is_property:
        m = v.get('metrics') or {}
        summary = ', '.join(f'{k}={val}' for k, val in m.items())
        found = f"- Computed properties: {summary}\n"
        found += f"- Confirmation rule: two different accounts agree {_limit_phrase(agree_within, is_property=True)}.\n"
    else:
        found = f"- Coupling at the first four averaging widths: {', '.join(f'{x:.4f}' for x in v['lambda'][:4])}\n"
        if agree_within is not None:
            found += (f"- Confirmation rule: two different accounts agree when every coupling row is within "
                      f"{agree_within:g} (this job's declared `agree_within`).\n")
    return (f"Thank you. The judge recomputed your result and accepted it.\n\n"
            f"- Job: `{v['job']}`\n{found}"
            f"- Machine: {v['cpu']}, {round((v.get('total_seconds') or 0) / 60)} minutes\n\n"
            f"Filed as `runs/{v['job']}/{filed}`. Your run {says or board_says(state, 0, 0, agree_within=agree_within, unstable=is_unstable, is_property=is_property)} "
            + (f"Job state now: **{state}**. " if state else "(Dry run: nothing filed yet.) ")
            + "Computed model output, not a measurement.")


def duplicate_reply_text(job, filed):
    return (f"Thank you. This exact result file is already on the board as `runs/{job}/{filed}`.\n\n"
            "One bundle cannot count twice; each donor needs an independent run of their own. "
            "Nothing was added to the board. If you attached the wrong file by mistake, edit this submission with your "
            "new `.tgz` file and I will re-check it.")


def _last_comment_body(kind, number):
    try:
        data = json.loads(gh(kind, 'view', str(number), '-R', REPO, '--json', 'comments'))
        comments = data.get('comments') or []
        return (comments[-1].get('body') or '').strip() if comments else ''
    except Exception:
        return ''


def post_comment_once(kind, number, body):
    if _last_comment_body(kind, number) == body.strip():
        return False
    gh(kind, 'comment', str(number), '-R', REPO, '--body', body)
    return True


def _apply_file_and_board(v, raw_bytes, filed, meta_json, me, store_tgz=True):
    """Write the run file(s), rebuild board.json, and return (updated_v, state, says)."""
    job = v['job']
    dest = HERE / 'runs' / job
    dest.mkdir(parents=True, exist_ok=True)
    if store_tgz:
        (dest / filed).write_bytes(raw_bytes)
    (dest / filed).with_suffix('.json').write_text(meta_json)
    ids = [json.loads(f.read_text())['identity'] for f in dest.glob('*.json') if f.name != Path(filed).with_suffix('.json').name]
    b = judge.board()
    state = b['jobs'][job]['state']
    if store_tgz:
        mine = next(r for r in b['jobs'][job]['runs'] if r['file'] == filed)
        updated_v = {**v, 'verdict': mine['verdict'], **({'why': mine['why']} if 'why' in mine else {})}
    else:
        updated_v = dict(v)
    is_unstable = updated_v['verdict'] in ('unstable', 'confirmed unstable') or (updated_v.get('lambda') is None and 'lowest_cm1' in updated_v)
    is_property = updated_v.get('recipe') == 'property' or (updated_v.get('lambda') is None and isinstance(updated_v.get('metrics'), dict))
    says = board_says(state, sum(i != me for i in ids), sum(i == me for i in ids),
                      agree_within=job_agree_within(job), unstable=is_unstable, is_property=is_property)
    return updated_v, state, says


class DuplicateRun(Exception):
    """Another submission already filed this exact bundle sha256."""
    def __init__(self, job, filed):
        self.job, self.filed = job, filed
        super().__init__(f'runs/{job}/{filed} already filed by another submission')


def _source_label(kind, number):
    if kind == 'dropbox' and isinstance(number, str) and '/' in number:
        job, sha = number.split('/', 1)
        return f'dropbox {job}/{sha[:10]}'
    return f'{kind} #{number}'


def commit_and_maybe_push(kind, number, v, raw_bytes, filed, meta_json, me, do_push=False, max_retries=3, store_tgz=True):
    """File run + rebuild board.json + commit, and optionally push with safe pull --rebase / board rebuild retry."""
    job = v['job']
    src = _source_label(kind, number)
    updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me, store_tgz=store_tgz)
    msg = f'Run from {src}: {job}, {updated_v["verdict"]}'
    git('add', f'runs/{job}', 'board.json')
    git(*git_identity_args(), 'commit', '-q', '-m', msg)
    if not do_push:
        return updated_v, state, says, False

    branch = git('rev-parse', '--abbrev-ref', 'HEAD', check=False).stdout.strip() or 'main'
    if branch == 'HEAD':
        branch = 'main'
    for attempt in range(1, max_retries + 1):
        res = git('push', 'origin', f'HEAD:{branch}', check=False)
        if res.returncode == 0:
            return updated_v, state, says, True
        if attempt == max_retries:
            raise RuntimeError(f'git push failed after {max_retries} attempts: {res.stderr.strip()[:200]}')
        rb = git('pull', '--rebase', 'origin', branch, check=False)
        if rb.returncode == 0:
            updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me, store_tgz=store_tgz)
            if git('status', '--porcelain', 'board.json', check=False).stdout.strip():
                git('add', 'board.json')
                git(*git_identity_args(), 'commit', '--amend', '-q', '-m',
                    f'Run from {src}: {job}, {updated_v["verdict"]}')
        else:
            git('rebase', '--abort', check=False)
            git('fetch', 'origin', branch)
            git('reset', '--hard', f'origin/{branch}')
            target = HERE / 'runs' / job / filed
            sidecar = target.with_suffix('.json')
            if target.exists() or (not store_tgz and sidecar.exists()):
                existing = json.loads(sidecar.read_text()) if sidecar.exists() else {}
                if existing.get(kind) == number:
                    return updated_v, state, says, True
                raise DuplicateRun(job, filed)
            updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me, store_tgz=store_tgz)
            git('add', f'runs/{job}', 'board.json')
            git(*git_identity_args(), 'commit', '-q', '-m', f'Run from {src}: {job}, {updated_v["verdict"]}')
    return updated_v, state, says, True


def _apply_issue_labels(number, label):
    if label in LABELS:
        gh('label', 'create', label, '-R', REPO, '--force', '-d', LABELS[label][0], '-c', LABELS[label][1])
        gh('issue', 'edit', str(number), '-R', REPO, '--add-label', label)
    if label != 'rejected':
        try:
            gh('issue', 'edit', str(number), '-R', REPO, '--remove-label', 'rejected')
        except Exception:
            pass


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    flags = set(args[2:])
    allowed = {'--file', '--push', '--reply', '--if-run-pr'}
    if (len(args) < 2 or args[0] not in ('issue', 'pr', 'dropbox') or flags - allowed
            or ('--reply' in flags and '--file' not in flags)
            or ('--push' in flags and '--file' not in flags)
            or ('--if-run-pr' in flags and args[0] != 'pr')):
        sys.exit(__doc__)
    kind = args[0]
    if kind in ('issue', 'pr'):
        if not args[1].isdigit():
            sys.exit(__doc__)
        number = int(args[1])
        dropbox_job = dropbox_sha = None
    else:
        try:
            dropbox_job, dropbox_sha = parse_dropbox_id(args[1])
        except ValueError as e:
            sys.exit(f'invalid dropbox id: {e}')
        number = f'{dropbox_job}/{dropbox_sha}'
    do_file, do_push, do_reply, if_run_pr = '--file' in flags, '--push' in flags, '--reply' in flags, '--if-run-pr' in flags
    store_tgz = True
    r2_public_base = None
    if kind == 'dropbox':
        store_tgz = os.environ.get('RTLAB_STORE_TGZ', '1').strip().lower() not in ('0', 'false', 'no')
        raw_r2_pub = os.environ.get('RTLAB_R2_PUBLIC_URL', '').strip()
        if raw_r2_pub:
            try:
                r2_public_base = _validate_base_url(raw_r2_pub, 'RTLAB_R2_PUBLIC_URL')
            except ConfigError as e:
                print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': f'{type(e).__name__}: {e}'[:300]}, indent=1))
                sys.exit(1)
    tmp = Path(tempfile.mkdtemp(prefix='rtlab-intake-'))      # new and empty; nothing here is ever run
    try:
        try:
            if kind == 'issue':
                login, name = from_issue(number, tmp)
            elif kind == 'pr':
                login, name = from_pr(number, tmp, if_run_pr=if_run_pr)
            else:
                login, name = from_dropbox(number, tmp)
        except SkipIntake as e:
            print(f'skipped {_source_label(kind, number)}: {e}')
            return
        except ConfigError as e:
            why = f'{type(e).__name__}: {e}'[:300]
            print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': why}, indent=1))
            sys.exit(1)
        except (ValueError, json.JSONDecodeError) as e:
            why = f'{type(e).__name__}: {e}'[:300]
            print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': why}, indent=1))
            if do_reply:
                if kind == 'dropbox':
                    body = f'Thank you. This could not be taken in:\n\n> {why}\n\nNothing was added to the board.'
                    post_verdict(dropbox_job, dropbox_sha, 'rejected', None, None, body, r2_public=False)
                    return
                hint = ('Edit this issue to fix it and I will automatically re-check it.' if kind == 'issue'
                        else 'Push a fix to this pull request and I will automatically re-check it.')
                body = f'Thank you. This could not be taken in:\n\n> {why}\n\nNothing was added to the board. {hint}'
                post_comment_once(kind, number, body)
                return
            sys.exit(1)
        except Exception as e:
            why = f'{type(e).__name__}: {e}'[:300]
            print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': why}, indent=1))
            sys.exit(1)

        raw = tmp / 'bundle.tgz'
        raw_bytes = raw.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        v = judge.check(raw)
        if kind == 'dropbox' and sha != dropbox_sha:
            v = {'verdict': 'rejected', 'why': f'downloaded bundle sha256 mismatch: expected {dropbox_sha}, got {sha}'}
        elif kind == 'dropbox' and v['verdict'] != 'rejected' and v.get('job') != dropbox_job:
            v = {'verdict': 'rejected', 'why': f"bundle job {v.get('job')!r} does not match dropbox job {dropbox_job!r}"}
        print(json.dumps({kind: number, 'author': login, 'board_name': name, 'sha256': sha, **v}, indent=1))
        filed = state = says = None
        if v['verdict'] != 'rejected':
            dest = HERE / 'runs' / v['job']
            filed = f"{v['job']}-{sha[:10]}.tgz"
            sidecar = (dest / filed).with_suffix('.json')
            if (dest / filed).exists() or (not store_tgz and sidecar.exists()):
                existing = json.loads(sidecar.read_text()) if sidecar.exists() else {}
                if existing.get(kind) == number:
                    print(f'already filed from {_source_label(kind, number)} as runs/{v["job"]}/{filed}; nothing to do')
                    return
                print(f'duplicate of already-filed runs/{v["job"]}/{filed}; refusing to overwrite')
                dup_text = duplicate_reply_text(v['job'], filed)
                print('\n--- reply ---\n' + dup_text)
                if do_reply:
                    if kind == 'dropbox':
                        post_verdict(dropbox_job, dropbox_sha, 'rejected', None, None, dup_text, r2_public=False)
                    else:
                        post_comment_once(kind, number, dup_text)
                        if kind == 'issue':
                            _apply_issue_labels(number, 'rejected')
                return
            if do_file:
                me = LAB.get(login, f'github:{login}')
                meta_dict = {'donor': LAB_NAME if login in LAB else name, 'identity': me, kind: number}
                if kind == 'dropbox':
                    meta_dict['source'] = 'dropbox'
                    meta_dict['dropbox_sha256'] = sha
                    if r2_public_base:
                        meta_dict['bundle_url'] = f'{r2_public_base}/bundles/{dropbox_job}/{sha}.tgz'
                meta_json = json.dumps(meta_dict) + '\n'
                try:
                    v, state, says, pushed = commit_and_maybe_push(
                        kind, number, v, raw_bytes, filed, meta_json, me, do_push=do_push, store_tgz=store_tgz
                    )
                except DuplicateRun as dup:
                    print(f'duplicate of already-filed runs/{dup.job}/{dup.filed}; refusing to overwrite')
                    dup_text = duplicate_reply_text(dup.job, dup.filed)
                    print('\n--- reply ---\n' + dup_text)
                    if do_reply:
                        if kind == 'dropbox':
                            post_verdict(dropbox_job, dropbox_sha, 'rejected', None, None, dup_text, r2_public=False)
                        else:
                            post_comment_once(kind, number, dup_text)
                            if kind == 'issue':
                                _apply_issue_labels(number, 'rejected')
                    return
                where = 'committed and pushed' if pushed else 'committed, not pushed'
                print(f'filed runs/{v["job"]}/{filed}; board says {v["job"]}: {state}; {where}')
        text = reply_text(v, filed, state, says)
        if kind == 'pr' and filed and state:
            text += '\n\nThis pull request is closed rather than merged: the file was filed by the intake script under its own name.'
        print('\n--- reply ---\n' + text)
        if do_reply:
            if kind == 'dropbox':
                post_verdict(
                    dropbox_job,
                    dropbox_sha,
                    v['verdict'],
                    state,
                    filed,
                    text,
                    r2_public=bool(filed and v['verdict'] != 'rejected'),
                )
            else:
                post_comment_once(kind, number, text)
                if kind == 'issue':
                    _apply_issue_labels(number, v['verdict'])
                if v['verdict'] != 'rejected' or (filed and state):
                    gh(kind, 'close', str(number), '-R', REPO)
            print('replied')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
