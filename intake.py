#!/usr/bin/env python3
"""Take in a donated run, from an issue (people, in a browser) or a pull request (agents, or anyone with gh).

    python3 intake.py issue N               dry run: fetch, judge, print what would be filed and the reply
    python3 intake.py pr N                  the same for a pull request
    ... --file                              also file the bundle under runs/, rebuild board.json, commit (no push)
    ... --file --reply                      also reply, label, and close the issue or pull request

Needs the gh CLI, logged in. Nothing in a bundle is executed and a pull request is never checked out or merged:
its two files are fetched by commit, judged, and filed by this script under a name made from the bundle's sha256.
The identity is the GitHub login that opened the issue or pull request, so one account never confirms itself,
and the lab's own account counts as the lab.

A pull request must add exactly two files and change nothing else:
    runs/<job>/<anything>.tgz     the result file the notebook or donate.py made
    runs/<job>/<same>.json        {"donor": "name for the board, or empty", "ran_in_own_account": true, "license": "CC-BY-4.0"}
"""
import hashlib, json, re, subprocess, sys, tempfile, urllib.request
from pathlib import Path
import judge

HERE = Path(__file__).resolve().parent
REPO = 'craigm26/rtlab-runs'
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
def board_says(state, others, mine_before):
    """What this run changed, in one sentence. others: runs already on the job from other accounts;
    mine_before: runs already on the job from this same account."""
    if state == 'confirmed':
        return ('agrees with a run from a different account, so the job is now confirmed. That means two runs of the '
                'same recipe agree, not that the recipe is right.')
    if state == 'confirmed unstable':
        return ('agrees with a run from a different account that the crystal is unstable as built, so the job is now '
                'confirmed unstable. That answers the question for this recipe; it is a useful result, not a failed run.')
    if state == 'disputed':
        return ("differs from another run by more than the job's limit, so the job is now disputed and neither run "
                'counts until the difference is found. I will compare the two files and reply here.')
    if mine_before:
        return ("is on the board, but this account already had a run on this job, and one account cannot confirm "
                'itself. A run from a different account can.')
    if others:
        return "is on the board. It did not confirm the earlier run; see the job's state below."
    return ("is the first run on this job. It counts once a second person, on a different account, agrees within the "
            "job's limit.")


def gh(*args):
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True).stdout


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


def from_issue(number, tmp):
    issue = json.loads(gh('issue', 'view', str(number), '-R', REPO, '--json', 'number,author,body,labels'))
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
        m = PR_FILE.match(f['path'])
        if not m or f.get('deletions', 0):
            raise ValueError(f'{f["path"][:80]!r} is not a new runs/<job>/<name>.tgz or .json')
        parsed[m.group(3)] = (m.group(1), m.group(2), f['path'])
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


def from_pr(number, tmp):
    pr = json.loads(gh('pr', 'view', str(number), '-R', REPO, '--json', 'author,files,headRefOid,headRepository,headRepositoryOwner,state'))
    if pr['state'] != 'OPEN':
        raise ValueError('the pull request is not open')
    tgz, meta = pr_files(pr['files'])
    base = f"https://raw.githubusercontent.com/{pr['headRepositoryOwner']['login']}/{pr['headRepository']['name']}/{pr['headRefOid']}/"
    fetch(base + meta, tmp / 'meta.json', cap=2000)
    name = pr_meta((tmp / 'meta.json').read_text())
    fetch(base + tgz, tmp / 'bundle.tgz')
    return pr['author']['login'], name


def reply_text(v, filed=None, state=None, says=None):
    if v['verdict'] == 'rejected' and filed and state:
        return (f"Thank you. The file was filed as `runs/{v.get('job', '')}/{filed}`, but the board does not count it:\n\n> {v['why']}\n\n"
                f"Job state: **{state}**. If you think this is wrong, reply here.")
    if v['verdict'] == 'rejected':
        return (f"Thank you for running this. The judge could not accept this file:\n\n> {v['why']}\n\n"
                'Nothing was added to the board. If the run stopped early, running it again from the top usually fixes it; '
                'if it finished and this still looks wrong, reply here and I will look at the file myself.')
    if v['verdict'] == 'unstable':
        found = (f"- Softest vibration: {v['lowest_cm1']} cm-1. Negative means the crystal, as built, wants to distort, "
                 "so it would not hold together at this pressure and the coupling is not defined.\n")
    else:
        found = f"- Coupling at the first four averaging widths: {', '.join(f'{x:.4f}' for x in v['lambda'][:4])}\n"
    return (f"Thank you. The judge recomputed your result and accepted it.\n\n"
            f"- Job: `{v['job']}`\n{found}"
            f"- Machine: {v['cpu']}, {round((v.get('total_seconds') or 0) / 60)} minutes\n\n"
            f"Filed as `runs/{v['job']}/{filed}`. Your run {says or board_says(state, 0, 0)} "
            + (f"Job state now: **{state}**. " if state else "(Dry run: nothing filed yet.) ")
            + "Computed model output, not a measurement.")


def main():
    args = sys.argv[1:]
    flags = set(args[2:])
    if len(args) < 2 or args[0] not in ('issue', 'pr') or not args[1].isdigit() or flags - {'--file', '--reply'} \
            or ('--reply' in flags and '--file' not in flags):
        sys.exit(__doc__)
    kind, number, do_file, do_reply = args[0], int(args[1]), '--file' in flags, '--reply' in flags
    tmp = Path(tempfile.mkdtemp(prefix='rtlab-intake-'))      # new and empty; nothing here is ever run
    try:
        login, name = (from_issue if kind == 'issue' else from_pr)(number, tmp)
    except Exception as e:
        why = f'{type(e).__name__}: {e}'[:300]
        print(json.dumps({kind: number, 'verdict': 'not taken in', 'why': why}, indent=1))
        if do_reply:
            gh(kind, 'comment', str(number), '-R', REPO, '--body', f'Thank you. This could not be taken in:\n\n> {why}\n\nNothing was added to the board.')
        sys.exit(1)
    raw = tmp / 'bundle.tgz'
    v = judge.check(raw)
    sha = hashlib.sha256(raw.read_bytes()).hexdigest()
    print(json.dumps({kind: number, 'author': login, 'board_name': name, 'sha256': sha, **v}, indent=1))
    filed = state = says = None
    if v['verdict'] != 'rejected':
        dest = HERE / 'runs' / v['job']
        filed = f"{v['job']}-{sha[:10]}.tgz"
        if (dest / filed).exists():
            print(f'already filed as runs/{v["job"]}/{filed}; nothing to do')
            sys.exit(0)
        if do_file:
            dest.mkdir(parents=True, exist_ok=True)
            (dest / filed).write_bytes(raw.read_bytes())
            (dest / filed).with_suffix('.json').write_text(json.dumps(
                {'donor': LAB_NAME if login in LAB else name, 'identity': LAB.get(login, f'github:{login}'), kind: number}) + '\n')
            ids = [json.loads(f.read_text())['identity'] for f in dest.glob('*.json') if f.name != Path(filed).with_suffix('.json').name]
            me = LAB.get(login, f'github:{login}')
            b = judge.board()
            state = b['jobs'][v['job']]['state']
            mine = next(r for r in b['jobs'][v['job']]['runs'] if r['file'] == filed)
            v = {**v, 'verdict': mine['verdict'], **({'why': mine['why']} if 'why' in mine else {})}
            says = board_says(state, sum(i != me for i in ids), sum(i == me for i in ids))
            subprocess.run(['git', 'add', f'runs/{v["job"]}', 'board.json'], cwd=HERE, check=True)
            subprocess.run(['git', 'commit', '-q', '-m', f'Run from {kind} #{number}: {v["job"]}, {mine["verdict"]}'], cwd=HERE, check=True)
            print(f'filed runs/{v["job"]}/{filed}; board says {v["job"]}: {state}; committed, not pushed')
    text = reply_text(v, filed, state, says)
    if kind == 'pr' and filed and state:
        text += '\n\nThis pull request is closed rather than merged: the file was filed by the intake script under its own name.'
    print('\n--- reply ---\n' + text)
    if do_reply:
        gh(kind, 'comment', str(number), '-R', REPO, '--body', text)
        if kind == 'issue':
            label = v['verdict']
            gh('label', 'create', label, '-R', REPO, '--force', '-d', LABELS[label][0], '-c', LABELS[label][1])
            gh('issue', 'edit', str(number), '-R', REPO, '--add-label', label)
        if v['verdict'] != 'rejected' or (filed and state):
            gh(kind, 'close', str(number), '-R', REPO)
        print('replied')


if __name__ == '__main__':
    main()
