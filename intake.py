#!/usr/bin/env python3
"""Take in a donated run, from an issue (people, in a browser) or a pull request (agents, or anyone with gh).

    python3 intake.py issue N               dry run: fetch, judge, print what would be filed and the reply
    python3 intake.py pr N                  the same for a pull request
    ... --file                              also file the bundle under runs/, rebuild board.json, commit (no push)
    ... --file --push                       also push the commit (with safe pull --rebase retry on conflict)
    ... --file --reply                      also reply, label, and close the issue or pull request
    ... --if-run-pr                         for PRs: skip silently if the PR does not touch runs/ or look like a run

Needs the gh CLI, logged in (or GITHUB_TOKEN / GH_TOKEN in GitHub Actions). Nothing in a bundle is executed and a pull
request is never checked out or merged: its two files are fetched by commit SHA, judged, and filed by this script under
a name made from the bundle's sha256. The identity is the GitHub login that opened the issue or pull request, so one
account never confirms itself, and the lab's own account counts as the lab.

A pull request must add exactly two files and change nothing else:
    runs/<job>/<anything>.tgz     the result file the notebook or donate.py made
    runs/<job>/<same>.json        {"donor": "name for the board, or empty", "ran_in_own_account": true, "license": "CC-BY-4.0"}
"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path
import judge

HERE = Path(__file__).resolve().parent
REPO = os.environ.get('GITHUB_REPOSITORY') or 'craigm26/rtlab-runs'
CAP = judge.MAX_ALL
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


class SkipIntake(Exception):
    """Non-error skip (already closed, or non-run pull request with --if-run-pr)."""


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


def _limit_phrase(agree_within=None, unstable=False):
    if unstable:
        return f'within {judge.FREQ_WITHIN:g} cm-1 on the softest mode'
    if agree_within is not None:
        return f'within {agree_within:g} in every coupling row'
    return "within the job's limit"


def board_says(state, others, mine_before, agree_within=None, unstable=False):
    """What this run changed, in one sentence. others: runs already on the job from other accounts;
    mine_before: runs already on the job from this same account."""
    limit = _limit_phrase(agree_within, unstable)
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


def reply_text(v, filed=None, state=None, says=None, agree_within=None):
    if v['verdict'] == 'rejected' and filed and state:
        return (f"Thank you. The file was filed as `runs/{v.get('job', '')}/{filed}`, but the board does not count it:\n\n> {v['why']}\n\n"
                f"Job state: **{state}**. If you think this is wrong, reply here.")
    if v['verdict'] == 'rejected':
        return (f"Thank you for running this. The judge could not accept this file:\n\n> {v['why']}\n\n"
                'Nothing was added to the board. If the run stopped early, running it again from the top usually fixes it; '
                'if it finished and this still looks wrong, reply here and I will look at the file myself.')
    is_unstable = v['verdict'] in ('unstable', 'confirmed unstable') or (v.get('lambda') is None and 'lowest_cm1' in v)
    if agree_within is None:
        agree_within = job_agree_within(v.get('job'))
    if is_unstable:
        found = (f"- Softest vibration: {v['lowest_cm1']} cm-1. Negative means the crystal, as built, wants to distort, "
                 "so it would not hold together at this pressure and the coupling is not defined.\n"
                 f"- Confirmation rule: two different accounts agree when both find a soft mode below "
                 f"{judge.UNSTABLE_CM1:g} cm-1 within {judge.FREQ_WITHIN:g} cm-1.\n")
    else:
        found = f"- Coupling at the first four averaging widths: {', '.join(f'{x:.4f}' for x in v['lambda'][:4])}\n"
        if agree_within is not None:
            found += (f"- Confirmation rule: two different accounts agree when every coupling row is within "
                      f"{agree_within:g} (this job's declared `agree_within`).\n")
    return (f"Thank you. The judge recomputed your result and accepted it.\n\n"
            f"- Job: `{v['job']}`\n{found}"
            f"- Machine: {v['cpu']}, {round((v.get('total_seconds') or 0) / 60)} minutes\n\n"
            f"Filed as `runs/{v['job']}/{filed}`. Your run {says or board_says(state, 0, 0, agree_within=agree_within, unstable=is_unstable)} "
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


def _apply_file_and_board(v, raw_bytes, filed, meta_json, me):
    """Write the two run files, rebuild board.json, and return (updated_v, state, says)."""
    job = v['job']
    dest = HERE / 'runs' / job
    dest.mkdir(parents=True, exist_ok=True)
    (dest / filed).write_bytes(raw_bytes)
    (dest / filed).with_suffix('.json').write_text(meta_json)
    ids = [json.loads(f.read_text())['identity'] for f in dest.glob('*.json') if f.name != Path(filed).with_suffix('.json').name]
    b = judge.board()
    state = b['jobs'][job]['state']
    mine = next(r for r in b['jobs'][job]['runs'] if r['file'] == filed)
    updated_v = {**v, 'verdict': mine['verdict'], **({'why': mine['why']} if 'why' in mine else {})}
    is_unstable = updated_v['verdict'] in ('unstable', 'confirmed unstable') or (updated_v.get('lambda') is None and 'lowest_cm1' in updated_v)
    says = board_says(state, sum(i != me for i in ids), sum(i == me for i in ids),
                      agree_within=job_agree_within(job), unstable=is_unstable)
    return updated_v, state, says


class DuplicateRun(Exception):
    """Another submission already filed this exact bundle sha256."""
    def __init__(self, job, filed):
        self.job, self.filed = job, filed
        super().__init__(f'runs/{job}/{filed} already filed by another submission')


def commit_and_maybe_push(kind, number, v, raw_bytes, filed, meta_json, me, do_push=False, max_retries=3):
    """File run + rebuild board.json + commit, and optionally push with safe pull --rebase / board rebuild retry."""
    job = v['job']
    updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me)
    msg = f'Run from {kind} #{number}: {job}, {updated_v["verdict"]}'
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
            updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me)
            if git('status', '--porcelain', 'board.json', check=False).stdout.strip():
                git('add', 'board.json')
                git(*git_identity_args(), 'commit', '--amend', '-q', '-m',
                    f'Run from {kind} #{number}: {job}, {updated_v["verdict"]}')
        else:
            git('rebase', '--abort', check=False)
            git('fetch', 'origin', branch)
            git('reset', '--hard', f'origin/{branch}')
            target = HERE / 'runs' / job / filed
            if target.exists():
                sidecar = target.with_suffix('.json')
                existing = json.loads(sidecar.read_text()) if sidecar.exists() else {}
                if existing.get(kind) == number:
                    return updated_v, state, says, True
                raise DuplicateRun(job, filed)
            updated_v, state, says = _apply_file_and_board(v, raw_bytes, filed, meta_json, me)
            git('add', f'runs/{job}', 'board.json')
            git(*git_identity_args(), 'commit', '-q', '-m', f'Run from {kind} #{number}: {job}, {updated_v["verdict"]}')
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
    if (len(args) < 2 or args[0] not in ('issue', 'pr') or not args[1].isdigit() or flags - allowed
            or ('--reply' in flags and '--file' not in flags)
            or ('--push' in flags and '--file' not in flags)):
        sys.exit(__doc__)
    kind, number = args[0], int(args[1])
    do_file, do_push, do_reply, if_run_pr = '--file' in flags, '--push' in flags, '--reply' in flags, '--if-run-pr' in flags
    tmp = Path(tempfile.mkdtemp(prefix='rtlab-intake-'))      # new and empty; nothing here is ever run
    try:
        try:
            login, name = from_issue(number, tmp) if kind == 'issue' else from_pr(number, tmp, if_run_pr=if_run_pr)
        except SkipIntake as e:
            print(f'skipped {kind} #{number}: {e}')
            return
        except (ValueError, json.JSONDecodeError) as e:
            why = f'{type(e).__name__}: {e}'[:300]
            print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': why}, indent=1))
            if do_reply:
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
        v = judge.check(raw)
        sha = hashlib.sha256(raw_bytes).hexdigest()
        print(json.dumps({kind: number, 'author': login, 'board_name': name, 'sha256': sha, **v}, indent=1))
        filed = state = says = None
        if v['verdict'] != 'rejected':
            dest = HERE / 'runs' / v['job']
            filed = f"{v['job']}-{sha[:10]}.tgz"
            if (dest / filed).exists():
                sidecar = (dest / filed).with_suffix('.json')
                existing = json.loads(sidecar.read_text()) if sidecar.exists() else {}
                if existing.get(kind) == number:
                    print(f'already filed from {kind} #{number} as runs/{v["job"]}/{filed}; nothing to do')
                    return
                print(f'duplicate of already-filed runs/{v["job"]}/{filed}; refusing to overwrite')
                dup_text = duplicate_reply_text(v['job'], filed)
                print('\n--- reply ---\n' + dup_text)
                if do_reply:
                    post_comment_once(kind, number, dup_text)
                    if kind == 'issue':
                        _apply_issue_labels(number, 'rejected')
                return
            if do_file:
                me = LAB.get(login, f'github:{login}')
                meta_json = json.dumps({'donor': LAB_NAME if login in LAB else name, 'identity': me, kind: number}) + '\n'
                try:
                    v, state, says, pushed = commit_and_maybe_push(kind, number, v, raw_bytes, filed, meta_json, me, do_push=do_push)
                except DuplicateRun as dup:
                    print(f'duplicate of already-filed runs/{dup.job}/{dup.filed}; refusing to overwrite')
                    dup_text = duplicate_reply_text(dup.job, dup.filed)
                    print('\n--- reply ---\n' + dup_text)
                    if do_reply:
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
