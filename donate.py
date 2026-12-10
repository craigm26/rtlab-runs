#!/usr/bin/env python3
"""Donate a run from a terminal or an AI agent, on your own Colab compute units. No browser needed.

    python3 donate.py JOB                     run the job on Colab, judge the result here, keep the file
    python3 donate.py JOB --submit            also open a pull request with the file (needs gh, logged in)
    python3 donate.py JOB --name "Ada" --floor 50 --submit

Before the first run, log in to the official Colab CLI yourself (pip install google-colab-cli, then any
`colab` command opens the Google sign-in). This script never sees your password or token.

What it spends: a standard CPU VM for about 10 to 30 minutes, under half a compute unit. It refuses to start
if your balance is under --floor (default 10 units), never spends more than 1 unit on a job or 2 in a day,
and arms a timer on the VM that releases it even if this script, your machine or the network dies.
It has no code path that buys units. State lives in ~/.rtlab-donor (a ledger of every run).

What it sends: the job file and the lab's run.py to your VM, and, with --submit, the result file to a
public pull request under your GitHub account. The result file holds the program's input and output
files, the CPU model and timings; no hostname, user name or account.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'donate'))
import coordinator as C   # noqa: E402  (the lab's own quota-guarded runner, with the donor policy below)
import judge             # noqa: E402

REPO = 'craigm26/rtlab-runs'
MINUTES = {'mgb2-grid-48': 100}


def notebook_cells(job):
    """The notebook's first cell, unchanged: it fetches run.py and the job file by commit and checks both."""
    nb = json.loads((HERE / 'notebooks' / f'{job}.ipynb').read_text())
    return ''.join(next(c for c in nb['cells'] if c['cell_type'] == 'code')['source'])


def free_name(lab):
    day = time.strftime('d%m%d')
    taken = set(p.name for p in (lab.home / 'jobs').glob(day + '-*'))
    for i in range(1, 100):
        if f'{day}-{i:02d}' not in taken:
            return f'{day}-{i:02d}'
    raise C.Refused('99 runs in one day is enough')


def run_on_colab(job, floor):
    home = Path.home() / '.rtlab-donor'
    (home / 'jobs').mkdir(parents=True, exist_ok=True)
    policy = json.loads((HERE / 'donate' / 'policy.json').read_text())
    policy['floor_units'] = max(policy['floor_units'], floor)
    lab = C.Lab(home, policy=policy)
    name = free_name(lab)
    src = Path(tempfile.mkdtemp(prefix='rtlab-donate-'))
    (src / 'main.py').write_text(notebook_cells(job) + "\nimport shutil; shutil.copy(result, 'out/')\n")
    question = json.loads((HERE / 'jobs' / f'{job}.json').read_text())['question']
    (src / 'declaration.md').write_text(f'Donor run of the public job {job} from github.com/{REPO}.\n\n'
                                        f'Question: {question}\nThe judge (judge.py) decides whether the result counts.\n')
    (src / 'job.json').write_text(json.dumps({'name': name, 'kind': 'published', 'machine': 'cpu', 'max_minutes': MINUTES.get(job, 75),
                                              'question': f'{job}: {question}', 'declaration': str(src / 'declaration.md')}))
    lab.submit(src)
    print(f'{name}: running {job} on Colab (balance floor {policy["floor_units"]} units) ...', flush=True)
    out = lab.run(name)
    if out['outcome'] != 'done':
        sys.exit(f"the run did not finish: {out['outcome']}: {out['detail'][-300:]}"
                 + ('' if out['released'] else '\nTHE VM MAY STILL BE RUNNING: run `python3 donate/coordinator.py --home ~/.rtlab-donor watchdog`'))
    got = sorted((home / 'jobs' / name / 'result' / 'out').glob(f'{job}-*.tgz'))
    if len(got) != 1:
        sys.exit('the run finished but returned no result file')
    return got[0]


def open_pr(bundle, job, donor):
    login = subprocess.run(['gh', 'api', 'user', '--jq', '.login'], check=True, capture_output=True, text=True).stdout.strip()
    tmp = Path(tempfile.mkdtemp(prefix='rtlab-pr-'))
    if login != REPO.split('/')[0]:
        subprocess.run(['gh', 'repo', 'fork', REPO, '--clone=false'], check=True, capture_output=True)
        remote = f'https://github.com/{login}/rtlab-runs.git'
    else:
        remote = f'https://github.com/{REPO}.git'
    git = lambda *a: subprocess.run(['git', '-C', str(tmp / 'r'), *a], check=True, capture_output=True, text=True)
    subprocess.run(['gh', 'repo', 'clone', REPO, str(tmp / 'r'), '--', '--depth=1', '-q'], check=True, capture_output=True)
    branch = f'run-{bundle.stem}'
    git('checkout', '-q', '-b', branch)
    dest = tmp / 'r' / 'runs' / job
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(bundle, dest / bundle.name)
    (dest / bundle.name).with_suffix('.json').write_text(json.dumps({'donor': donor, 'ran_in_own_account': True, 'license': 'CC-BY-4.0'}) + '\n')
    git('add', 'runs')
    git('-c', 'user.name=rtlab donor', '-c', f'user.email={login}@users.noreply.github.com', 'commit', '-q', '-m', f'Run: {job}')
    git('push', '-q', remote, branch)
    head = branch if login == REPO.split('/')[0] else f'{login}:{branch}'
    url = subprocess.run(['gh', 'pr', 'create', '-R', REPO, '--head', head, '--title', f'Run: {job}', '--body',
                          f'A donated run of `{job}`, made with donate.py. I ran it in my own account; the result file may be '
                          'published under CC BY 4.0.'], check=True, capture_output=True, text=True).stdout.strip()
    return url


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('job')
    p.add_argument('--submit', action='store_true', help='open a pull request with the result file')
    p.add_argument('--name', default='', help='name for the board (empty: anonymous); your GitHub login stays visible on the pull request')
    p.add_argument('--floor', type=float, default=10, help='never let the balance go below this many units (at least 10)')
    a = p.parse_args()
    if not re.fullmatch(r'[a-z0-9-]{3,40}', a.job) or not (HERE / 'jobs' / f'{a.job}.json').exists():
        sys.exit(f'no such job; open jobs: {", ".join(sorted(f.stem for f in (HERE / "jobs").glob("*.json")))}')
    if a.name:
        import intake
        try:
            intake.board_name(a.name)
        except ValueError as e:
            sys.exit(str(e))
    if shutil.which('colab') is None:
        sys.exit('install the Colab CLI first: pip install google-colab-cli, then run `colab usage` once to sign in')
    try:
        bundle = run_on_colab(a.job, a.floor)
    except C.Refused as e:
        sys.exit(f'refused: {e}')
    v = judge.check(bundle)
    print(json.dumps({'file': str(bundle), **v}, indent=1))
    if v['verdict'] == 'rejected':
        sys.exit('the judge rejected this result, so it was not submitted')
    if a.submit:
        print('pull request:', open_pr(bundle, a.job, a.name))
    else:
        print(f'kept {bundle}; add --submit next time, or attach it to https://github.com/{REPO}/issues/new?template=submit-run.yml')


if __name__ == '__main__':
    main()
