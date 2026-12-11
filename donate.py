#!/usr/bin/env python3
"""Donate a run from a terminal or an AI agent, on your own Colab compute units. No browser needed.

    python3 donate.py JOB                     run the job on Colab, judge the result here, keep the file
    python3 donate.py JOB --submit            also open a pull request with the file (needs gh, logged in)
    python3 donate.py JOB --name "Ada" --floor 50 --machine cpu-highmem --submit

  Keep donating without thinking about it:
    python3 donate.py setup --monthly-units 40 --machine cpu-highmem --name "Ada"   save your preferences
    python3 donate.py auto                    donate one run now if this month's budget allows (submits it)
    python3 donate.py timer                   run `auto` once a day (a systemd user timer; prints a cron line elsewhere)
    python3 donate.py status                  your preferences, this month's spending and your runs

Machines: cpu (standard, 2 vCPU, about 0.08 units an hour) or cpu-highmem (High-RAM, 8 vCPU, about 0.26 units an
hour, about twice as fast for about 1.3 to 1.5 times the units per run; measured 2026-12-10). GPUs are refused: these jobs
run a CPU-only build of Quantum ESPRESSO, so a GPU would cost more and do nothing.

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
MACHINES = {'cpu', 'cpu-highmem'}
HOME = Path.home() / '.rtlab-donor'
CONFIG = HOME / 'config.json'
DEFAULTS = {'machine': 'cpu-highmem', 'monthly_units': 0, 'name': '', 'floor': 10}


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


def run_on_colab(job, floor, machine='cpu', budget=None):
    home = HOME
    (home / 'jobs').mkdir(parents=True, exist_ok=True)
    policy = json.loads((HERE / 'donate' / 'policy.json').read_text())
    policy['floor_units'] = max(policy['floor_units'], floor)
    lab = C.Lab(home, policy=policy)
    if budget is not None:
        spent = lab.spent_since(month_start())
        worst = policy['ceiling_units_per_hour'][machine] * MINUTES.get(job, 75) / 60
        if spent + worst > budget:
            raise C.Refused(f'this month {spent:.2f} units are spent; one more run could take {worst:.2f}, over the {budget} you set')
    name = free_name(lab)
    src = Path(tempfile.mkdtemp(prefix='rtlab-donate-'))
    (src / 'main.py').write_text(notebook_cells(job) + "\nimport shutil; shutil.copy(result, 'out/')\n")
    question = json.loads((HERE / 'jobs' / f'{job}.json').read_text())['question']
    (src / 'declaration.md').write_text(f'Donor run of the public job {job} from github.com/{REPO}.\n\n'
                                        f'Question: {question}\nThe judge (judge.py) decides whether the result counts.\n')
    (src / 'job.json').write_text(json.dumps({'name': name, 'kind': 'published', 'machine': machine, 'max_minutes': MINUTES.get(job, 75),
                                              'question': f'{job}: {question}', 'declaration': str(src / 'declaration.md')}))
    lab.submit(src)
    print(f'{name}: running {job} on a Colab {machine} machine (balance floor {policy["floor_units"]} units) ...', flush=True)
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


def month_start():
    from datetime import datetime, timezone
    n = datetime.now(timezone.utc)
    return n.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def config():
    return {**DEFAULTS, **(json.loads(CONFIG.read_text()) if CONFIG.exists() else {})}


def donated():
    f = HOME / 'donated.json'
    return json.loads(f.read_text()) if f.exists() else []


def check_machine(m):
    if m not in MACHINES:
        sys.exit(f'{m}: choose cpu or cpu-highmem. These jobs use a CPU-only build of Quantum ESPRESSO, so a GPU would cost more and do nothing.')


def next_job():
    """The job most worth a run now: one nobody has run, then one waiting for a second run, never one you already ran."""
    import urllib.request
    b = json.loads(urllib.request.urlopen(f'https://raw.githubusercontent.com/{REPO}/main/board.json', timeout=60).read())
    mine = {d['job'] for d in donated()}
    me = {config()['name']} - {''}
    try:
        import intake
        login = subprocess.run(['gh', 'api', 'user', '--jq', '.login'], capture_output=True, text=True, timeout=30).stdout.strip()
        if login in intake.LAB:
            me.add(intake.LAB_NAME)
    except Exception:
        pass
    mine |= {j for j, v in b['jobs'].items() if any(r.get('donor') in me for r in v.get('runs', []))}
    order = {'open': 0, 'needs a second run': 1}
    todo = sorted((order[v['state']], j) for j, v in b['jobs'].items()
                  if v['state'] in order and j not in mine and (HERE / 'jobs' / f'{j}.json').exists())
    return todo[0][1] if todo else None


def donate(job, machine, floor, name, submit, budget=None):
    try:
        bundle = run_on_colab(job, floor, machine, budget)
    except C.Refused as e:
        sys.exit(f'refused: {e}')
    v = judge.check(bundle)
    print(json.dumps({'file': str(bundle), **v}, indent=1))
    if v['verdict'] == 'rejected':
        sys.exit('the judge rejected this result, so it was not submitted')
    rec = {'job': job, 'file': bundle.name, 'machine': machine, 'at': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime())}
    if submit:
        rec['pull_request'] = open_pr(bundle, job, name)
        print('pull request:', rec['pull_request'])
    else:
        print(f'kept {bundle}; add --submit next time, or attach it to https://github.com/{REPO}/issues/new?template=submit-run.yml')
    (HOME / 'donated.json').write_text(json.dumps(donated() + [rec], indent=1) + '\n')


def install_timer():
    unit = Path.home() / '.config/systemd/user'
    if shutil.which('systemctl') is None:
        print(f'no systemd here; add this line with `crontab -e`:\n17 4 * * * cd {HERE} && python3 donate.py auto >> {HOME}/auto.log 2>&1')
        return
    unit.mkdir(parents=True, exist_ok=True)
    (unit / 'rtlab-donate.service').write_text(f'[Unit]\nDescription=RT Lab: donate one run if this month\'s budget allows\n\n'
        f'[Service]\nType=oneshot\nWorkingDirectory={HERE}\nExecStart={sys.executable} {HERE / "donate.py"} auto\n')
    (unit / 'rtlab-donate.timer').write_text('[Unit]\nDescription=RT Lab daily donation\n\n[Timer]\nOnCalendar=*-*-* 04:17\n'
        'RandomizedDelaySec=1h\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n')
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', '--user', 'enable', '--now', 'rtlab-donate.timer'], check=True)
    print('installed: one `donate.py auto` a day. Stop it any time: systemctl --user disable --now rtlab-donate.timer\n'
          'For it to run while you are logged out: loginctl enable-linger')


def command(cmd, rest):
    p = argparse.ArgumentParser(prog=f'donate.py {cmd}')
    if cmd == 'setup':
        c = config()
        p.add_argument('--machine', default=c['machine']); p.add_argument('--monthly-units', type=float, default=c['monthly_units'])
        p.add_argument('--name', default=c['name']); p.add_argument('--floor', type=float, default=c['floor'])
        a = p.parse_args(rest)
        check_machine(a.machine)
        if a.name:
            import intake
            intake.board_name(a.name)
        HOME.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({'machine': a.machine, 'monthly_units': a.monthly_units, 'name': a.name, 'floor': max(10, a.floor)}, indent=1) + '\n')
        print(CONFIG.read_text())
    elif cmd == 'auto':
        c = config()
        if not c['monthly_units']:
            sys.exit('set a monthly budget first: python3 donate.py setup --monthly-units N')
        job = next_job()
        if not job:
            print('nothing to do: every open job already has your run')
            return
        donate(job, c['machine'], c['floor'], c['name'], submit=True, budget=c['monthly_units'])
    elif cmd == 'timer':
        install_timer()
    elif cmd == 'status':
        c = config()
        print(json.dumps(c, indent=1))
        if (HOME / 'ledger.jsonl').exists():
            lab = C.Lab(HOME, policy=json.loads((HERE / 'donate' / 'policy.json').read_text()))
            print(f"spent this month: {lab.spent_since(month_start()):.3f} units of {c['monthly_units']}")
        for d in donated():
            print(f"  {d['at']} {d['job']} on {d['machine']} {d.get('pull_request', '(kept, not submitted)')}")


def main():
    if sys.argv[1:2] and sys.argv[1] in ('setup', 'auto', 'timer', 'status'):
        return command(sys.argv[1], sys.argv[2:])
    c = config()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('job')
    p.add_argument('--submit', action='store_true', help='open a pull request with the result file')
    p.add_argument('--name', default=c['name'], help='name for the board (empty: anonymous); your GitHub login stays visible on the pull request')
    p.add_argument('--floor', type=float, default=c['floor'], help='never let the balance go below this many units (at least 10)')
    p.add_argument('--machine', default=c['machine'], help='cpu or cpu-highmem (default from setup, else cpu-highmem)')
    a = p.parse_args()
    if not re.fullmatch(r'[a-z0-9-]{3,40}', a.job) or not (HERE / 'jobs' / f'{a.job}.json').exists():
        sys.exit(f'no such job; open jobs: {", ".join(sorted(f.stem for f in (HERE / "jobs").glob("*.json")))}')
    if a.name:
        import intake
        try:
            intake.board_name(a.name)
        except ValueError as e:
            sys.exit(str(e))
    check_machine(a.machine)
    if shutil.which('colab') is None:
        sys.exit('install the Colab CLI first: pip install google-colab-cli, then run `colab usage` once to sign in')
    donate(a.job, a.machine, a.floor, a.name, a.submit)


if __name__ == '__main__':
    main()
