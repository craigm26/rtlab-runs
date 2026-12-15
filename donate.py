#!/usr/bin/env python3
"""Donate a run from a terminal, Docker, or an AI agent — on Colab compute units or your own CPU.

  One-off runs:
    donate.py JOB                     run on Colab, judge locally, keep the result file
    donate.py JOB --submit            also open a pull request with the result (needs gh, logged in)
    donate.py JOB --local [--submit]  run directly on your own Linux CPU (zero Colab account needed)
    donate.py JOB --name "Ada" --floor 50 --machine cpu-highmem --submit

  Keep donating spare monthly Colab units automatically (zero `git pull` needed):
    donate.py wizard                  guided interactive setup (monthly cap, floor, machine, timer)
    donate.py setup --monthly-units 40 --machine cpu-highmem --name "Ada"
    donate.py auto                    donate one needed run if this month's budget allows (submits it)
    donate.py auto --local [--submit] pick a needed job and run it on your own CPU (no Colab needed)
    donate.py timer                   install daily `auto` + 30-min watchdog (systemd / launchd / cron)
    donate.py status [--json]         preferences, spending, estimated runs left, open board jobs
    donate.py watchdog                immediately check for and release any overdue/orphaned Colab VM

Machines (Colab): cpu (standard, 2 vCPU, ~0.08 units/h) or cpu-highmem (High-RAM, 8 vCPU, ~0.26 units/h,
about twice as fast for ~1.3-1.5x the units per run; measured 2026-12-10). GPUs are refused: these jobs
run a CPU-only build of Quantum ESPRESSO, so a GPU would cost more and do nothing.

Before the first Colab run, sign in to the official Colab CLI yourself (`pip install google-colab-cli`,
then `colab usage`). This script never sees your password or token.

Hard spending guards (fail-closed): never starts below --floor (at least 10 units), never spends more
than 1 unit on a job or 2 in a day, enforces your --monthly-units cap, verifies SHA-256 pins on every
remotely fetched job/notebook, and arms a shutdown timer on the VM plus a 30-min local watchdog so
even a dead laptop or dropped network stops billing. There is no code path that buys compute units.
State and cached pins live in ~/.rtlab-donor (or $RTLAB_HOME).
"""
import argparse, hashlib, json, math, os, plistlib, random, re, shutil, subprocess, sys, tempfile, time
import urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE / 'donate') not in sys.path:
    sys.path.insert(0, str(HERE / 'donate'))
import coordinator as C   # noqa: E402  (the lab's own quota-guarded runner, with the donor policy below)
import judge             # noqa: E402

REPO = 'craigm26/rtlab-runs'
RAW_MAIN = f'https://raw.githubusercontent.com/{REPO}/main/'
MACHINES = {'cpu', 'cpu-highmem'}
TYPICAL_UNITS_PER_HOUR = {'cpu': 0.08, 'cpu-highmem': 0.26}
MIN_MINUTES = 30
MAX_MINUTES = 240
DEFAULT_MINUTES = 90
TIMEOUT_FACTOR = 2.0
JOB_RE = re.compile(r'^[a-z0-9-]{3,40}$')

HOME = Path(os.environ.get('RTLAB_HOME') or (Path.home() / '.rtlab-donor'))
CONFIG = HOME / 'config.json'
DEFAULTS = {'machine': 'cpu-highmem', 'monthly_units': 0, 'name': '', 'floor': 10}


def _config_path():
    return HOME / 'config.json'


def _donated_path():
    return HOME / 'donated.json'


def _cache_dir():
    return HOME / 'cache'


def _policy():
    return json.loads((HERE / 'donate' / 'policy.json').read_text())


def _env_truthy(name):
    return os.environ.get(name, '').strip().lower() in ('1', 'true', 'yes', 'on')


def _write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': 'rtlab-donate'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _fetch_json(rel_path, required_key='jobs', timeout=30):
    """Fetch JSON from GitHub raw main, caching in ~/.rtlab-donor/cache/, with offline fallback."""
    cache_file = _cache_dir() / rel_path
    try:
        raw = _http_get(RAW_MAIN + rel_path, timeout=timeout)
        obj = json.loads(raw)
        if not isinstance(obj, dict) or required_key not in obj:
            raise ValueError(f'{rel_path} missing {required_key!r}')
        _write_atomic(cache_file, raw)
        return obj
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        for candidate in (cache_file, HERE / rel_path):
            if candidate.is_file():
                try:
                    obj = json.loads(candidate.read_text())
                    if isinstance(obj, dict) and required_key in obj:
                        return obj
                except (OSError, ValueError):
                    continue
        raise RuntimeError(f'could not fetch {rel_path} and no cached or local copy is available')


def fetch_board(timeout=30):
    return _fetch_json('board.json', required_key='jobs', timeout=timeout)


def fetch_times(timeout=30):
    try:
        return _fetch_json('times.json', required_key='jobs', timeout=timeout)
    except RuntimeError:
        return {'jobs': {}}


def parse_notebook_pins(nb, job):
    """Extract and validate commit-pinned BASE URL and SHA-256 hashes from a job notebook."""
    if not JOB_RE.match(job):
        raise ValueError(f'invalid job id: {job!r}')
    if not isinstance(nb, dict) or not isinstance(nb.get('cells'), list):
        raise ValueError(f'malformed notebook for {job}')
    code_cells = [c for c in nb['cells'] if isinstance(c, dict) and c.get('cell_type') == 'code']
    if not code_cells:
        raise ValueError(f'notebook for {job} has no code cells')
    src = code_cells[0].get('source', '')
    code = ''.join(src) if isinstance(src, list) else str(src)
    base_m = re.search(
        rf"BASE\s*=\s*'(https://raw\.githubusercontent\.com/{re.escape(REPO)}/([0-9a-f]{{40}})/)'",
        code,
    )
    if not base_m:
        raise ValueError(f'notebook for {job} is missing a commit-pinned BASE URL for {REPO}')
    pins = dict(re.findall(r"'([^']+)':\s*'([0-9a-f]{64})'", code))
    job_rel = f'jobs/{job}.json'
    if 'run.py' not in pins or job_rel not in pins:
        raise ValueError(f'notebook for {job} is missing SHA-256 pins for run.py or {job_rel}')
    if 'hashlib.sha256' not in code or f'/content/{job}.json' not in code:
        raise ValueError(f'notebook for {job} does not match expected verified runner format')
    return {
        'base': base_m.group(1),
        'rev': base_m.group(2),
        'run_sha': pins['run.py'],
        'job_sha': pins[job_rel],
        'code': code,
    }


def fetch_notebook(job, timeout=30):
    """Fetch a job notebook from GitHub (caching locally), verify its SHA-256 pins, or fall back offline."""
    if not JOB_RE.match(job):
        raise ValueError(f'invalid job id: {job!r}')
    rel = f'notebooks/{job}.ipynb'
    cache_file = _cache_dir() / rel
    try:
        raw = _http_get(RAW_MAIN + rel, timeout=timeout)
        nb = json.loads(raw)
        pins = parse_notebook_pins(nb, job)
        _write_atomic(cache_file, raw)
        return nb, pins
    except (urllib.error.URLError, TimeoutError, OSError):
        for candidate in (cache_file, HERE / rel):
            if candidate.is_file():
                nb = json.loads(candidate.read_text())
                pins = parse_notebook_pins(nb, job)
                return nb, pins
        raise RuntimeError(f'could not fetch {rel} and no cached or local copy is available')


def notebook_cells(job):
    """The notebook's verified first code cell: fetches run.py and the job file by commit and checks both."""
    _, pins = fetch_notebook(job)
    return pins['code']


def _fetch_pinned_file(rel_path, expected_sha, base_url, cache_rel=None, timeout=60):
    """Fetch a file and verify its exact SHA-256 against the notebook pin before caching or using it."""
    cache_file = _cache_dir() / (cache_rel or rel_path)
    if cache_file.is_file():
        data = cache_file.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected_sha:
            return cache_file, data
    local_file = HERE / rel_path
    if local_file.is_file():
        data = local_file.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected_sha:
            _write_atomic(cache_file, data)
            return cache_file, data
    try:
        data = _http_get(base_url + rel_path, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f'could not download pinned {rel_path} ({e})') from e
    got = hashlib.sha256(data).hexdigest()
    if got != expected_sha:
        raise C.Refused(f'{rel_path} SHA-256 mismatch: expected {expected_sha}, got {got}')
    _write_atomic(cache_file, data)
    return cache_file, data


def fetch_job(job, pins=None):
    """Fetch jobs/<job>.json, verifying its SHA-256 against the notebook's commit pin."""
    if pins is None:
        _, pins = fetch_notebook(job)
    path, raw = _fetch_pinned_file(f'jobs/{job}.json', pins['job_sha'], pins['base'])
    return path, json.loads(raw), pins


def fetch_run_py(pins):
    """Fetch run.py, verifying its SHA-256 against the notebook's commit pin."""
    path, _ = _fetch_pinned_file(
        'run.py', pins['run_sha'], pins['base'], cache_rel=f"run/run-{pins['run_sha'][:16]}.py"
    )
    return path


def job_estimate_minutes(job, machine='cpu', times=None):
    """Estimated runtime in minutes for a job on machine, from times.json (or None if unknown)."""
    if times is None:
        times = fetch_times()
    entry = (times.get('jobs') or {}).get(job)
    if not isinstance(entry, dict):
        return None
    val = entry.get(machine)
    if isinstance(val, (list, tuple)) and val:
        return float(val[0])
    if isinstance(val, (int, float)):
        return float(val)
    if machine == 'cpu' and 'cpu-highmem' in entry:
        other = entry['cpu-highmem']
        other_val = float(other[0]) if isinstance(other, (list, tuple)) and other else float(other)
        return other_val * 2.2
    if machine == 'cpu-highmem' and 'cpu' in entry:
        other = entry['cpu']
        return float(other[0]) if isinstance(other, (list, tuple)) and other else float(other)
    return None


def job_minutes(job, machine='cpu', times=None):
    """Dynamic timeout in minutes from times.json: ceil(2.0 * est_minutes), clamped to [30, 240]."""
    est = job_estimate_minutes(job, machine=machine, times=times)
    if est is None or est <= 0:
        return DEFAULT_MINUTES
    return max(MIN_MINUTES, min(MAX_MINUTES, math.ceil(round(TIMEOUT_FACTOR * est, 9))))


def free_name(lab):
    day = time.strftime('d%m%d')
    taken = set(p.name for p in (lab.home / 'jobs').glob(day + '-*'))
    for i in range(1, 100):
        if f'{day}-{i:02d}' not in taken:
            return f'{day}-{i:02d}'
    raise C.Refused('99 runs in one day is enough')


def check_bundle(bundle, job):
    """Run judge.check(bundle), pointing judge.HERE to our verified cache if the job was synced remotely."""
    cached_job = _cache_dir() / 'jobs' / f'{job}.json'
    if cached_job.is_file():
        old_here = judge.HERE
        judge.HERE = _cache_dir()
        try:
            return judge.check(bundle)
        finally:
            judge.HERE = old_here
    return judge.check(bundle)


def run_on_colab(job, floor, machine='cpu', budget=None, times=None):
    home = HOME
    (home / 'jobs').mkdir(parents=True, exist_ok=True)
    policy = _policy()
    policy['floor_units'] = max(policy['floor_units'], floor)
    lab = C.Lab(home, policy=policy)
    max_min = job_minutes(job, machine=machine, times=times)
    if budget is not None:
        spent = lab.spent_since(month_start())
        worst = lab.reservation({'machine': machine, 'max_minutes': max_min})
        if spent + worst > budget:
            raise C.Refused(
                f'this month {spent:.2f} units are spent; one more run could take {worst:.2f}, over the {budget} you set'
            )
    _, pins = fetch_notebook(job)
    _, job_data, pins = fetch_job(job, pins=pins)
    name = free_name(lab)
    src = Path(tempfile.mkdtemp(prefix='rtlab-donate-'))
    (src / 'main.py').write_text(pins['code'] + "\nimport shutil; shutil.copy(result, 'out/')\n")
    question = job_data['question']
    (src / 'declaration.md').write_text(
        f'Donor run of the public job {job} from github.com/{REPO}.\n\n'
        f'Question: {question}\nThe judge (judge.py) decides whether the result counts.\n'
    )
    (src / 'job.json').write_text(json.dumps({
        'name': name, 'kind': 'published', 'machine': machine, 'max_minutes': max_min,
        'question': f'{job}: {question}', 'declaration': str(src / 'declaration.md'),
    }))
    lab.submit(src)
    print(
        f'{name}: running {job} on a Colab {machine} machine (limit {max_min} min, balance floor {policy["floor_units"]} units) ...',
        flush=True,
    )
    out = lab.run(name)
    if out['outcome'] != 'done':
        sys.exit(
            f"the run did not finish: {out['outcome']}: {out['detail'][-300:]}"
            + ('' if out['released'] else '\nTHE VM MAY STILL BE RUNNING: run `python3 donate/coordinator.py --home ~/.rtlab-donor watchdog`')
        )
    got = sorted((home / 'jobs' / name / 'result' / 'out').glob(f'{job}-*.tgz'))
    if len(got) != 1:
        sys.exit('the run finished but returned no result file')
    return got[0]


def run_local(job, out_dir=None, runner=None):
    """Run a verified job directly on the local CPU (Linux / Docker container) without Colab."""
    if sys.platform != 'linux':
        sys.exit(
            f'--local runs Linux Quantum ESPRESSO binaries (detected {sys.platform}).\n'
            f'On macOS or Windows, use the Docker runner instead:\n'
            f'  docker build -t rtlab-runner https://github.com/{REPO}.git\n'
            f'  docker run --rm -v "$PWD/out:/out" rtlab-runner {job}'
        )
    _, pins = fetch_notebook(job)
    job_path, _, pins = fetch_job(job, pins=pins)
    run_py = fetch_run_py(pins)
    work_out = Path(tempfile.mkdtemp(prefix=f'rtlab-local-{job}-'))
    env = dict(os.environ)
    if 'RTLAB_MM' not in env and not Path('/opt/rtlab-mm/root/envs/qe/bin/ph.x').exists():
        env['RTLAB_MM'] = str(HOME / 'micromamba')
    print(f'local: running {job} on your own CPU (no Colab account or units used) ...', flush=True)
    try:
        if runner is not None:
            rc = runner([sys.executable, str(run_py), str(job_path), str(work_out)], env)
        else:
            rc = subprocess.run([sys.executable, str(run_py), str(job_path), str(work_out)], env=env).returncode
        if rc != 0:
            sys.exit(f'local run of {job} exited with code {rc}')
        got = sorted(work_out.glob(f'{job}-*.tgz'))
        if len(got) != 1:
            sys.exit('the local run finished but produced no result file')
        dest_dir = Path(out_dir) if out_dir else (HOME / 'local' / job)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / got[0].name
        shutil.copy2(got[0], dest)
        return dest
    finally:
        shutil.rmtree(work_out, ignore_errors=True)


def open_pr(bundle, job, donor, local=False):
    if shutil.which('gh') is None:
        sys.exit('install and sign in to the GitHub CLI (`gh auth login`) to use --submit')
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
    how = 'donate.py --local' if local else 'donate.py'
    url = subprocess.run([
        'gh', 'pr', 'create', '-R', REPO, '--head', head, '--title', f'Run: {job}', '--body',
        f'A donated run of `{job}`, made with {how}. I ran it on my own machine/account; the result file may be '
        'published under CC BY 4.0.'
    ], check=True, capture_output=True, text=True).stdout.strip()
    return url


def month_start():
    n = datetime.now(timezone.utc)
    return n.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def config():
    p = _config_path()
    return {**DEFAULTS, **(json.loads(p.read_text()) if p.exists() else {})}


def save_config(cfg):
    HOME.mkdir(parents=True, exist_ok=True)
    data = {
        'machine': cfg['machine'],
        'monthly_units': float(cfg['monthly_units']),
        'name': cfg['name'],
        'floor': max(10, float(cfg['floor'])),
    }
    _config_path().write_text(json.dumps(data, indent=1) + '\n')
    return data


def donated():
    f = _donated_path()
    return json.loads(f.read_text()) if f.exists() else []


def check_machine(m):
    if m not in MACHINES:
        sys.exit(f'{m}: choose cpu or cpu-highmem. These jobs use a CPU-only build of Quantum ESPRESSO, so a GPU would cost more and do nothing.')


def _already_ran(board):
    mine = {d['job'] for d in donated()}
    me = {config()['name']} - {''}
    try:
        import intake
        login = subprocess.run(['gh', 'api', 'user', '--jq', '.login'], capture_output=True, text=True, timeout=15).stdout.strip()
        if login in intake.LAB:
            me.add(intake.LAB_NAME)
    except Exception:
        pass
    mine |= {j for j, v in board.get('jobs', {}).items() if any(r.get('donor') in me for r in v.get('runs', []))}
    return mine


def needed_jobs(board=None):
    """Return (open_jobs, second_run_jobs) sorted lists of valid jobs this donor has not already run."""
    if board is None:
        board = fetch_board()
    mine = _already_ran(board)
    open_jobs = sorted(
        j for j, v in board.get('jobs', {}).items()
        if v.get('state') == 'open' and j not in mine and JOB_RE.match(j)
    )
    second_jobs = sorted(
        j for j, v in board.get('jobs', {}).items()
        if v.get('state') == 'needs a second run' and j not in mine and JOB_RE.match(j)
    )
    return open_jobs, second_jobs


def next_job(board=None, rng=None):
    """Pick a needed job (open first, then needs a second run), randomized across top-priority jobs to avoid stampedes."""
    open_jobs, second_jobs = needed_jobs(board=board)
    pool = open_jobs or second_jobs
    if not pool:
        return None
    return (rng or random).choice(pool)


def donate(job, machine, floor, name, submit, budget=None, local=False, out_dir=None):
    try:
        if local:
            bundle = run_local(job, out_dir=out_dir)
        else:
            bundle = run_on_colab(job, floor, machine, budget)
    except (C.Refused, RuntimeError, ValueError) as e:
        sys.exit(f'refused: {e}')
    v = check_bundle(bundle, job)
    print(json.dumps({'file': str(bundle), **v}, indent=1))
    if v['verdict'] == 'rejected':
        sys.exit('the judge rejected this result, so it was not submitted')
    rec = {
        'job': job,
        'file': bundle.name,
        'machine': 'local' if local else machine,
        'at': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()),
    }
    if submit:
        rec['pull_request'] = open_pr(bundle, job, name, local=local)
        print('pull request:', rec['pull_request'])
    else:
        print(
            f'kept {bundle}; add --submit next time, or attach it to '
            f'https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{job}'
        )
    HOME.mkdir(parents=True, exist_ok=True)
    _donated_path().write_text(json.dumps(donated() + [rec], indent=1) + '\n')
    return rec


def _script_paths():
    donate_script = Path(__file__).resolve()
    coord_script = Path(C.__file__).resolve()
    return sys.executable, donate_script, coord_script


def render_systemd_units(python_exe=None, donate_script=None, coord_script=None, home=None):
    py, d_script, c_script = _script_paths()
    py = str(python_exe or py)
    d_script = str(donate_script or d_script)
    c_script = str(coord_script or c_script)
    h = str(home or HOME)
    return {
        'rtlab-donate.service': (
            "[Unit]\nDescription=RT Lab: donate one run if this month's budget allows\n\n"
            f"[Service]\nType=oneshot\nWorkingDirectory={h}\nExecStart={py} {d_script} auto\n"
        ),
        'rtlab-donate.timer': (
            "[Unit]\nDescription=RT Lab daily donation\n\n"
            "[Timer]\nOnCalendar=*-*-* 04:17\nRandomizedDelaySec=1h\nPersistent=true\n\n"
            "[Install]\nWantedBy=timers.target\n"
        ),
        'rtlab-donate-watchdog.service': (
            "[Unit]\nDescription=RT Lab: release any overdue or orphaned Colab VM\n\n"
            f"[Service]\nType=oneshot\nWorkingDirectory={h}\nExecStart={py} {c_script} --home {h} watchdog\n"
        ),
        'rtlab-donate-watchdog.timer': (
            "[Unit]\nDescription=RT Lab Colab watchdog (every 30 minutes)\n\n"
            "[Timer]\nOnBootSec=5min\nOnUnitActiveSec=30min\nPersistent=true\n\n"
            "[Install]\nWantedBy=timers.target\n"
        ),
    }


def render_launchd_plists(python_exe=None, donate_script=None, coord_script=None, home=None):
    py, d_script, c_script = _script_paths()
    py = str(python_exe or py)
    d_script = str(donate_script or d_script)
    c_script = str(coord_script or c_script)
    h = str(home or HOME)
    auto_plist = {
        'Label': 'com.rtlab.donate',
        'ProgramArguments': [py, d_script, 'auto'],
        'WorkingDirectory': h,
        'StartCalendarInterval': {'Hour': 4, 'Minute': 17},
        'StandardOutPath': str(Path(h) / 'auto.log'),
        'StandardErrorPath': str(Path(h) / 'auto.log'),
    }
    watchdog_plist = {
        'Label': 'com.rtlab.donate.watchdog',
        'ProgramArguments': [py, c_script, '--home', h, 'watchdog'],
        'WorkingDirectory': h,
        'StartInterval': 1800,
        'RunAtLoad': True,
        'StandardOutPath': str(Path(h) / 'watchdog.log'),
        'StandardErrorPath': str(Path(h) / 'watchdog.log'),
    }
    return {
        'com.rtlab.donate.plist': plistlib.dumps(auto_plist),
        'com.rtlab.donate.watchdog.plist': plistlib.dumps(watchdog_plist),
    }


def render_cron_lines(python_exe=None, donate_script=None, coord_script=None, home=None):
    py, d_script, c_script = _script_paths()
    py = str(python_exe or py)
    d_script = str(donate_script or d_script)
    c_script = str(coord_script or c_script)
    h = str(home or HOME)
    return [
        f'17 4 * * * {py} {d_script} auto >> {h}/auto.log 2>&1',
        f'*/30 * * * * {py} {c_script} --home {h} watchdog >> {h}/watchdog.log 2>&1',
    ]


def install_timer(platform=None, unit_dir=None, run_cmd=None):
    plat = platform or sys.platform
    HOME.mkdir(parents=True, exist_ok=True)
    if plat == 'darwin':
        out_dir = Path(unit_dir) if unit_dir else (HOME / 'launchd')
        out_dir.mkdir(parents=True, exist_ok=True)
        plists = render_launchd_plists()
        written = []
        for fname, payload in plists.items():
            p = out_dir / fname
            p.write_bytes(payload)
            written.append(p)
        print(f'wrote macOS launchd plists to {out_dir}:')
        for p in written:
            print(f'  {p}')
        print(
            '\nInstall and start both (daily donation + 30-min watchdog):\n'
            f'  mkdir -p ~/Library/LaunchAgents\n'
            f'  cp {out_dir}/com.rtlab.donate*.plist ~/Library/LaunchAgents/\n'
            f'  launchctl load -w ~/Library/LaunchAgents/com.rtlab.donate.plist\n'
            f'  launchctl load -w ~/Library/LaunchAgents/com.rtlab.donate.watchdog.plist\n\n'
            'Stop them any time:\n'
            '  launchctl unload -w ~/Library/LaunchAgents/com.rtlab.donate.plist\n'
            '  launchctl unload -w ~/Library/LaunchAgents/com.rtlab.donate.watchdog.plist'
        )
        return written
    if plat.startswith('linux') and shutil.which('systemctl') is not None:
        unit = Path(unit_dir) if unit_dir else (Path.home() / '.config/systemd/user')
        unit.mkdir(parents=True, exist_ok=True)
        units = render_systemd_units()
        written = []
        for fname, text in units.items():
            p = unit / fname
            p.write_text(text)
            written.append(p)
        runner = run_cmd or subprocess.run
        runner(['systemctl', '--user', 'daemon-reload'], check=True)
        runner(['systemctl', '--user', 'enable', '--now', 'rtlab-donate.timer', 'rtlab-donate-watchdog.timer'], check=True)
        print(
            'installed:\n'
            '  - rtlab-donate.timer (one `donate.py auto` per day)\n'
            '  - rtlab-donate-watchdog.timer (checks for orphaned/overdue VMs every 30 min)\n'
            'Stop both any time: systemctl --user disable --now rtlab-donate.timer rtlab-donate-watchdog.timer\n'
            'For them to run while logged out: loginctl enable-linger'
        )
        return written
    if plat == 'win32':
        py, d_script, c_script = _script_paths()
        print(
            'Windows Task Scheduler commands (daily donation + 30-min watchdog):\n'
            f'  schtasks /Create /SC DAILY /ST 04:17 /TN "RTLabDonate" /TR "\\"{py}\\" \\"{d_script}\\" auto" /F\n'
            f'  schtasks /Create /SC MINUTE /MO 30 /TN "RTLabWatchdog" /TR "\\"{py}\\" \\"{c_script}\\" --home \\"{HOME}\\" watchdog" /F'
        )
        return []
    lines = render_cron_lines()
    print('no systemd here; add both lines with `crontab -e` (daily donation + 30-min watchdog):')
    for line in lines:
        print(line)
    return lines


def estimate_runs_remaining(remaining_units, machine, times=None, policy=None):
    """Estimate conservative (worst-case reservation) and typical runs remaining in budget."""
    if remaining_units <= 0:
        return {'worst_case': 0, 'typical': 0, 'avg_worst_units': 0.0, 'avg_typical_units': 0.0}
    pol = policy or _policy()
    t = times if times is not None else fetch_times()
    jobs = sorted((t.get('jobs') or {}).keys()) or ['mgb2-grid-40']
    ceil_rate = pol['ceiling_units_per_hour'][machine]
    typ_rate = TYPICAL_UNITS_PER_HOUR.get(machine, ceil_rate)
    grace = pol['teardown_grace_min']
    worst_costs = [ceil_rate * (job_minutes(j, machine=machine, times=t) + grace) / 60 for j in jobs]
    typ_costs = [typ_rate * (job_estimate_minutes(j, machine=machine, times=t) or 30.0) / 60 for j in jobs]
    avg_worst = sum(worst_costs) / len(worst_costs)
    avg_typ = sum(typ_costs) / len(typ_costs)
    return {
        'worst_case': int(remaining_units // avg_worst) if avg_worst > 0 else 0,
        'typical': int(remaining_units // avg_typ) if avg_typ > 0 else 0,
        'avg_worst_units': round(avg_worst, 3),
        'avg_typical_units': round(avg_typ, 3),
    }


def show_status(as_json=False, board=None, times=None):
    c = config()
    pol = _policy()
    spent = 0.0
    if (HOME / 'ledger.jsonl').exists():
        lab = C.Lab(HOME, policy=pol)
        spent = lab.spent_since(month_start())
    t = times if times is not None else fetch_times()
    b = board
    board_err = None
    if b is None:
        try:
            b = fetch_board()
        except RuntimeError as e:
            board_err = str(e)
    remaining = max(0.0, c['monthly_units'] - spent) if c['monthly_units'] > 0 else 0.0
    est = estimate_runs_remaining(remaining, c['machine'], times=t, policy=pol) if c['monthly_units'] > 0 else None
    needed = []
    if b is not None:
        mine = _already_ran(b)
        for j, v in sorted(b.get('jobs', {}).items()):
            if v.get('state') in ('open', 'needs a second run'):
                needed.append({
                    'job': j,
                    'state': v['state'],
                    'already_ran': j in mine,
                    'est_minutes': job_estimate_minutes(j, machine=c['machine'], times=t),
                    'timeout_minutes': job_minutes(j, machine=c['machine'], times=t),
                })
    runs = donated()
    payload = {
        'config': c,
        'spent_this_month': round(spent, 3),
        'remaining_this_month': round(remaining, 3),
        'estimated_runs_remaining': est,
        'needed_jobs': needed,
        'donated_runs': runs,
    }
    if as_json:
        print(json.dumps(payload, indent=1))
        return payload
    print(json.dumps(c, indent=1))
    if c['monthly_units'] > 0:
        print(
            f"spent this month: {spent:.3f} of {c['monthly_units']:.2f} units "
            f"({remaining:.3f} remaining; ~{est['worst_case']} worst-case / ~{est['typical']} typical runs left on {c['machine']})"
        )
    else:
        print("monthly budget: not set (run `donate.py wizard` or `donate.py setup --monthly-units N`)")
    if b is not None:
        todo = [x for x in needed if not x['already_ran']]
        print(f"open board jobs needing your run: {len(todo)} of {len(needed)} needed")
        for x in needed:
            est_s = f"~{int(round(x['est_minutes']))} min" if x['est_minutes'] else 'time unknown'
            done_s = ' [you already ran]' if x['already_ran'] else ''
            print(f"  {x['job']:18} {x['state']:18} {est_s} on {c['machine']} (limit {x['timeout_minutes']} min){done_s}")
    elif board_err:
        print(f'board status unavailable offline ({board_err})')
    if runs:
        print(f'your donated runs ({len(runs)}):')
        for d in runs:
            print(f"  {d['at']} {d['job']} on {d['machine']} {d.get('pull_request', '(kept, not submitted)')}")
    return payload


def wizard(input_fn=input, print_fn=print, install_timer_fn=None):
    """Friendly interactive setup for monthly Colab credit donation."""
    c = config()
    print_fn(
        'RT Lab donor setup wizard\n'
        '-------------------------\n'
        'Donate spare/expiring Google Colab compute units with hard fail-closed guards:\n'
        '  - Never drops below your balance floor (minimum 10 units)\n'
        '  - Never spends more than 1 unit/job, 2 units/day, or your monthly cap\n'
        '  - Arms a VM self-shutdown timer + 30-min watchdog; never buys units\n'
    )
    default_monthly = c['monthly_units'] if c['monthly_units'] > 0 else 10
    while True:
        raw = input_fn(f'Monthly compute-unit cap (0 disables auto) [{default_monthly}]: ').strip()
        try:
            monthly = float(raw) if raw else float(default_monthly)
            if monthly < 0:
                raise ValueError('must be >= 0')
            break
        except ValueError:
            print_fn('Please enter a non-negative number (e.g. 10 or 40).')

    while True:
        raw = input_fn(f'Balance floor — stop before balance drops below this (min 10) [{c["floor"]}]: ').strip()
        try:
            floor = float(raw) if raw else float(c['floor'])
            if floor < 10:
                print_fn('Floor raised to the 10-unit safety minimum.')
                floor = 10.0
            break
        except ValueError:
            print_fn('Please enter a number >= 10.')

    while True:
        raw = input_fn(
            f'Colab machine (cpu = lowest cost ~0.08 u/h, cpu-highmem = ~2x faster ~0.26 u/h) [{c["machine"]}]: '
        ).strip()
        machine = raw or c['machine']
        if machine in MACHINES:
            break
        print_fn('Choose either cpu or cpu-highmem (GPUs are not used by Quantum ESPRESSO here).')

    while True:
        raw = input_fn(f'Name for the public board (blank = anonymous) [{c["name"]}]: ').strip()
        name = raw if raw else c['name']
        if not name:
            break
        try:
            import intake
            intake.board_name(name)
            break
        except ValueError as e:
            print_fn(str(e))

    saved = save_config({'machine': machine, 'monthly_units': monthly, 'name': name, 'floor': floor})
    print_fn('\nSaved configuration to ' + str(_config_path()) + ':')
    print_fn(json.dumps(saved, indent=1))
    if monthly > 0:
        est = estimate_runs_remaining(monthly, machine)
        print_fn(f"That allows ~{est['worst_case']} worst-case / ~{est['typical']} typical runs per month on {machine}.")

    ans = input_fn('Install automatic daily donation timer + 30-min watchdog now? [y/N]: ').strip().lower()
    if ans in ('y', 'yes'):
        (install_timer_fn or install_timer)()
    print_fn(
        '\nNext steps:\n'
        '  1. Sign in once to Colab CLI: pip install google-colab-cli && colab usage\n'
        '  2. Sign in once to GitHub CLI (for auto PR submission): gh auth login\n'
        '  3. Check status any time: donate.py status   (or donate.py auto to run one now)'
    )
    return saved


def _known_jobs():
    names = set()
    try:
        names |= set(fetch_board().get('jobs', {}).keys())
    except RuntimeError:
        pass
    if (HERE / 'jobs').is_dir():
        names |= {f.stem for f in (HERE / 'jobs').glob('*.json')}
    return sorted(names)


def command(cmd, rest):
    p = argparse.ArgumentParser(prog=f'donate.py {cmd}')
    if cmd == 'setup':
        c = config()
        p.add_argument('--machine', default=c['machine'])
        p.add_argument('--monthly-units', type=float, default=c['monthly_units'])
        p.add_argument('--name', default=c['name'])
        p.add_argument('--floor', type=float, default=c['floor'])
        a = p.parse_args(rest)
        check_machine(a.machine)
        if a.monthly_units < 0:
            sys.exit('--monthly-units must be 0 or greater')
        if a.name:
            import intake
            try:
                intake.board_name(a.name)
            except ValueError as e:
                sys.exit(str(e))
        saved = save_config({'machine': a.machine, 'monthly_units': a.monthly_units, 'name': a.name, 'floor': a.floor})
        print(json.dumps(saved, indent=1))
    elif cmd == 'wizard':
        p.parse_args(rest)
        wizard()
    elif cmd == 'auto':
        c = config()
        p.add_argument('--local', action='store_true', default=_env_truthy('RTLAB_LOCAL'),
                       help='run on your own CPU instead of Colab (no Colab account or monthly budget required)')
        p.add_argument('--out', default=os.environ.get('RTLAB_OUT') or None,
                       help='output directory for the .tgz result when using --local')
        p.add_argument('--submit', action='store_true', help='open a pull request with the result file')
        p.add_argument('--no-submit', action='store_true', help='keep the result file locally without opening a PR')
        p.add_argument('--name', default=c['name'], help='name for the board (empty: anonymous)')
        a = p.parse_args(rest)
        if not a.local:
            if not c['monthly_units']:
                sys.exit('set a monthly budget first: donate.py wizard  (or donate.py setup --monthly-units N)')
            if shutil.which('colab') is None:
                sys.exit('install the Colab CLI first: pip install google-colab-cli, then run `colab usage` once to sign in')
        job = next_job()
        if not job:
            print('nothing to do: every open job already has your run')
            return
        do_submit = a.submit if a.local else (not a.no_submit)
        donate(job, c['machine'], c['floor'], a.name, submit=do_submit,
               budget=None if a.local else c['monthly_units'], local=a.local, out_dir=a.out)
    elif cmd == 'timer':
        p.parse_args(rest)
        install_timer()
    elif cmd == 'status':
        p.add_argument('--json', action='store_true', help='print machine-readable JSON')
        a = p.parse_args(rest)
        show_status(as_json=a.json)
    elif cmd == 'watchdog':
        p.parse_args(rest)
        lab = C.Lab(HOME, policy=_policy())
        acted = lab.watchdog()
        if not acted:
            print('watchdog: no overdue or orphaned runs')
        for run_id, ok in acted:
            print(f'{run_id}: {"released" if ok else "STILL RUNNING"}')


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] and args[0] in ('setup', 'wizard', 'auto', 'timer', 'status', 'watchdog'):
        return command(args[0], args[1:])
    c = config()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('job', help='job id (e.g. mgb2-grid-16, li2bh6-0gpa-q2), or a command: wizard, setup, auto, timer, status, watchdog')
    p.add_argument('--local', action='store_true', default=_env_truthy('RTLAB_LOCAL'),
                   help='run directly on your own CPU instead of Google Colab (zero Colab units needed)')
    p.add_argument('--out', default=os.environ.get('RTLAB_OUT') or None,
                   help='output directory for the .tgz result when using --local')
    p.add_argument('--submit', action='store_true', help='open a pull request with the result file')
    p.add_argument('--name', default=c['name'], help='name for the board (empty: anonymous); your GitHub login stays visible on the pull request')
    p.add_argument('--floor', type=float, default=c['floor'], help='never let the balance go below this many units (at least 10)')
    p.add_argument('--machine', default=c['machine'], help='cpu or cpu-highmem (default from setup, else cpu-highmem)')
    a = p.parse_args(args)
    if not JOB_RE.match(a.job):
        sys.exit(f'no such job; known jobs: {", ".join(_known_jobs())}')
    known = _known_jobs()
    if known and a.job not in known:
        sys.exit(f'no such job; known jobs: {", ".join(known)}')
    if a.name:
        import intake
        try:
            intake.board_name(a.name)
        except ValueError as e:
            sys.exit(str(e))
    if not a.local:
        check_machine(a.machine)
        if shutil.which('colab') is None:
            sys.exit('install the Colab CLI first: pip install google-colab-cli, then run `colab usage` once to sign in')
    donate(a.job, a.machine, a.floor, a.name, a.submit, local=a.local, out_dir=a.out)


if __name__ == '__main__':
    main()
