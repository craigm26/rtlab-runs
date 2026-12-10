#!/usr/bin/env python3
"""Take in a donated run from a GitHub issue.

    python3 intake.py ISSUE                 dry run: fetch, judge, print what would be filed and the reply
    python3 intake.py ISSUE --file          also file the bundle under runs/, rebuild board.json, commit (no push)
    python3 intake.py ISSUE --file --reply  also post the reply on the issue and label it

Needs the gh CLI, logged in. Nothing in a bundle is executed: the judge only reads known file names.
The bundle is downloaded with a size cap into a new empty directory, renamed from its own sha256,
and filed with the donor's chosen board name and their GitHub login as the identity, so one person
can never confirm their own run.
"""
import hashlib, json, re, subprocess, sys, tempfile, urllib.request
from pathlib import Path
import judge

HERE = Path(__file__).resolve().parent
REPO = 'craigm26/rtlab-runs'
CAP = judge.MAX_ALL
LAB = {'craigm26': 'rtlab-lab'}     # the lab's own account files as the lab, so it can never confirm a lab run
ATTACH = re.compile(r'https://github\.com/(?:user-attachments/files|[\w.-]+/[\w.-]+/files)/\d+/[\w.-]+\.(?:tgz|tar\.gz)')
BOARD_SAYS = {'unconfirmed': 'is on the board as one run. It counts once a second person, on a different account, agrees within the job\'s limit.',
              'confirmed': 'agrees with an independent run, so the job is now confirmed. That means two runs of the same recipe agree, not that the recipe is right.'}


def gh(*args):
    return subprocess.run(['gh', *args], check=True, capture_output=True, text=True).stdout


def section(body, title):
    m = re.search(rf'^###\s*{re.escape(title)}\s*\n(.*?)(?=^###\s|\Z)', body, re.M | re.S)
    return m.group(1).strip() if m else ''


def board_name(raw):
    """What the donor asked to be called, kept plain: no links, no mentions, no markup."""
    s = re.sub(r'\s+', ' ', raw).strip()
    if not s or s == '_No response_':
        return 'anonymous'
    if re.search(r'https?:|www\.|@|[<>\[\]()`*_#|\\]', s) or len(s) > 40:
        raise ValueError('the board name must be plain text, 40 characters or fewer, with no links or @ mentions')
    return s


def fetch(url, dest):
    req = urllib.request.Request(url, headers={'User-Agent': 'rtlab-runs-intake'})
    n = 0
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, 'wb') as f:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > CAP:
                raise ValueError('the attachment is larger than any real result file')
            f.write(chunk)


def intake(number):
    issue = json.loads(gh('issue', 'view', str(number), '-R', REPO, '--json', 'number,author,body,state,labels,title'))
    labels = {l['name'] for l in issue['labels']}
    if 'run' not in labels:
        raise ValueError('this issue was not opened from the run submission form')
    body = issue['body'] or ''
    if not re.search(r'-\s*\[[xX]\]\s*I ran this in my own account', body):
        raise ValueError('the permission box is not ticked')
    urls = sorted(set(ATTACH.findall(section(body, 'Result file'))))
    if len(urls) != 1:
        raise ValueError(f'expected one attached .tgz result file, found {len(urls)}')
    login = issue['author']['login']
    name = board_name(section(body, 'Name for the board'))
    tmp = Path(tempfile.mkdtemp(prefix='rtlab-intake-'))      # new and empty; nothing here is ever run
    raw = tmp / 'bundle.tgz'
    fetch(urls[0], raw)
    v = judge.check(raw)
    sha = hashlib.sha256(raw.read_bytes()).hexdigest()
    return issue, login, name, raw, sha, v


def reply_text(v, filed=None, state=None):
    if v['verdict'] == 'rejected' and filed and state:
        return (f"Thank you. The file was filed as `runs/{v.get('job', '')}/{filed}`, but the board does not count it:\n\n> {v['why']}\n\n"
                f"Job state: **{state}**. If you think this is wrong, reply here.")
    if v['verdict'] == 'rejected':
        return (f"Thank you for running this. The judge could not accept this file:\n\n> {v['why']}\n\n"
                'Nothing was added to the board. If the notebook stopped early, running it again from the top usually fixes it; '
                'if it finished and this still looks wrong, reply here and I will look at the file myself.')
    rows = ', '.join(f'{x:.4f}' for x in v['lambda'][:4])
    return (f"Thank you. The judge recomputed your result and accepted it.\n\n"
            f"- Job: `{v['job']}`\n- Coupling at the first four averaging widths: {rows}\n"
            f"- Machine: {v['cpu']}, {round((v.get('total_seconds') or 0) / 60)} minutes\n\n"
            f"Filed as `runs/{v['job']}/{filed}`. Your run {BOARD_SAYS.get(state, BOARD_SAYS['unconfirmed'])} "
            f"Job state now: **{state}**. Computed model output, not a measurement.")


def main():
    args = sys.argv[1:]
    if not args or not args[0].isdigit() or set(args[1:]) - {'--file', '--reply'} or ('--reply' in args and '--file' not in args):
        sys.exit(__doc__)
    number, do_file, do_reply = int(args[0]), '--file' in args, '--reply' in args
    try:
        issue, login, name, raw, sha, v = intake(number)
    except Exception as e:
        print(json.dumps({'issue': number, 'verdict': 'not taken in', 'why': f'{type(e).__name__}: {e}'[:300]}, indent=1))
        sys.exit(1)
    print(json.dumps({'issue': number, 'author': login, 'board_name': name, 'sha256': sha, **v}, indent=1))
    filed = state = None
    if v['verdict'] != 'rejected':
        dest = HERE / 'runs' / v['job']
        filed = f"{v['job']}-{sha[:10]}.tgz"
        if (dest / filed).exists():
            print(f'already filed as runs/{v["job"]}/{filed}; nothing to do')
            sys.exit(0)
        if do_file:
            dest.mkdir(parents=True, exist_ok=True)
            (dest / filed).write_bytes(raw.read_bytes())
            (dest / filed).with_suffix('.json').write_text(json.dumps({'donor': name, 'identity': LAB.get(login, f'github:{login}'), 'issue': number}) + '\n')
            b = judge.board()
            state = b['jobs'][v['job']]['state']
            mine = next(r for r in b['jobs'][v['job']]['runs'] if r['file'] == filed)
            v = {**v, 'verdict': mine['verdict'], **({'why': mine['why']} if 'why' in mine else {})}
            subprocess.run(['git', 'add', f'runs/{v["job"]}', 'board.json'], cwd=HERE, check=True)
            subprocess.run(['git', 'commit', '-q', '-m', f'Run from issue #{number}: {v["job"]}, {mine["verdict"]}'], cwd=HERE, check=True)
            print(f'filed runs/{v["job"]}/{filed}; board says {v["job"]}: {state}; committed, not pushed')
    text = reply_text(v, filed, state)
    print('\n--- reply ---\n' + text)
    if do_reply:
        gh('issue', 'comment', str(number), '-R', REPO, '--body', text)
        if v['verdict'] == 'rejected':
            gh('issue', 'edit', str(number), '-R', REPO, '--add-label', 'rejected')
        else:
            gh('issue', 'edit', str(number), '-R', REPO, '--add-label', v['verdict'])
            gh('issue', 'close', str(number), '-R', REPO)
        print('replied on the issue')


if __name__ == '__main__':
    main()
