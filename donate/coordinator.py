#!/usr/bin/env python3
"""RT Lab Colab coordinator: runs declared jobs on Google Colab without ever
spending past the subscription's compute units.

    coordinator.py status [--json]     balance, reservations, queue, what may run
    coordinator.py submit JOBDIR       check a job and queue it (no compute)
    coordinator.py approve NAME        a person releases a job that needs it
    coordinator.py withdraw NAME --why TEXT   take back a job that has not started (the record stays)
    coordinator.py run [NAME]          run the next runnable job, then exit
    coordinator.py watchdog            stop anything overdue or orphaned (cron/systemd)
    coordinator.py halt | resume       refuse all new runs / allow them again

A job is a directory: job.json, main.py and any input files. main.py runs on the
VM in /content/job and writes results to /content/job/out. See README.md.

Every guard fails closed: if the balance, the server's session list or the
ledger cannot be read, nothing starts.
"""
import argparse, contextlib, hashlib, json, os, re, shutil, subprocess, sys, tarfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

HERE = Path(__file__).resolve().parent
NAME = re.compile(r'^[a-z]\d{4}-\d{2}$')          # opaque by rule: no formulas in job names
KINDS = {'control', 'published', 'candidate'}      # candidate = not in the literature


class Refused(Exception):
    """A guard said no. Nothing was started."""


def now():
    return datetime.now(timezone.utc)


def iso(t):
    return t.isoformat(timespec='seconds')


class Colab:
    """The official CLI, with its own session file so other projects' sessions stay separate."""

    def __init__(self, home, exe='colab'):
        self.base = [exe, '--config', str(home / 'sessions.json')]

    def call(self, *args, timeout=180, stdin=None):
        # The CLI's own allocation retries could outlive our timeout and leave a VM nobody recorded,
        # so retries belong to the coordinator and each request has a short limit.
        env = {**os.environ, 'COLAB_CLI_ASSIGN_RETRIES': '0', 'COLAB_CLI_REQUEST_TIMEOUT': '60'}
        p = subprocess.run(self.base + list(args), capture_output=True, text=True, timeout=timeout,
                           input=stdin if stdin is not None else '', env=env)
        return p.returncode, p.stdout, p.stderr

    def usage(self):
        rc, out, err = self.call('usage')
        bal = re.search(r'Current balance:\s*([\d.,]+)', out)
        rate = re.search(r'Usage rate:\s*([\d.,]+)', out)
        n = re.search(r'Active assignments:\s*(\d+)', out)
        if rc or not (bal and rate and n):
            raise Refused(f'cannot read the Colab balance (exit {rc}): {(err or out).strip()[-200:]}')
        num = lambda m: float(m.group(1).replace(',', ''))
        return {'balance': num(bal), 'rate': num(rate), 'vms': int(n.group(1))}

    def endpoints(self):
        rc, out, err = self.call('sessions')
        if rc:
            raise Refused(f'cannot list Colab sessions: {(err or out).strip()[-200:]}')
        found = {e: name for name, e in re.findall(r'^\[([^\]]+)\]\s+(\S+)\s+\|', out, re.M)}
        if not found and 'No active sessions' not in out:
            raise Refused('the Colab session list has a shape this tool does not know')
        return found                               # endpoint -> local name, '?' if not ours

    def stop(self, endpoint):
        rc, out, err = self.call('stop', '-s', endpoint)
        return rc == 0


class Lab:
    def __init__(self, home, colab=None, policy=None, sleep=time.sleep, clock=now):
        self.home = Path(home)
        (self.home / 'jobs').mkdir(parents=True, exist_ok=True)
        self.policy = policy or json.loads((HERE / 'policy.json').read_text())
        self.colab = colab or Colab(self.home)
        self.sleep, self.clock = sleep, clock
        self.ledger = self.home / 'ledger.jsonl'

    # ---- ledger: append only -------------------------------------------------
    def log(self, event, **kw):
        row = {'at': iso(self.clock()), 'event': event, **kw}
        with open(self.ledger, 'a') as f:
            f.write(json.dumps(row) + '\n')
            f.flush()
            os.fsync(f.fileno())
        return row

    def rows(self):
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text().splitlines() if line.strip()]

    @contextlib.contextmanager
    def lock(self):
        lock_path = self.home / 'lock'
        if fcntl is not None:
            with open(lock_path, 'w') as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Refused('another coordinator is running')
                yield
            return
        if msvcrt is not None:
            with open(lock_path, 'a+b') as f:
                f.seek(0)
                if f.tell() == 0 and lock_path.stat().st_size == 0:
                    f.write(b' ')
                    f.flush()
                    f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise Refused('another coordinator is running')
                try:
                    yield
                finally:
                    f.seek(0)
                    try:
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            return
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise Refused('another coordinator is running')
        try:
            try:
                os.write(fd, f'{os.getpid()}\n'.encode())
            finally:
                os.close(fd)
            yield
        finally:
            lock_path.unlink(missing_ok=True)

    # ---- arithmetic ------------------------------------------------------------
    def reservation(self, job):
        """Worst case for a job: ceiling rate for its whole time limit plus teardown."""
        ceiling = self.policy['ceiling_units_per_hour'][job['machine']]
        return ceiling * (job['max_minutes'] + self.policy['teardown_grace_min']) / 60

    def open_runs(self):
        runs = {}
        for r in self.rows():
            if r['event'] == 'intent':
                runs[r['run']] = r
            elif r['event'] == 'endpoint' and r['run'] in runs:
                runs[r['run']]['endpoint'] = r['endpoint']
            elif r['event'] == 'closed':
                runs.pop(r['run'], None)
        return runs

    def spent_since(self, t):
        """Units charged to closed runs. An open run counts at its full reservation."""
        total = sum(r['units'] for r in self.rows()
                    if r['event'] == 'closed' and datetime.fromisoformat(r['at']) >= t)
        return total + sum(r['reserved'] for r in self.open_runs().values())

    def budget(self, usage):
        held = sum(r['reserved'] for r in self.open_runs().values())
        day = self.policy['max_units_per_day'] - self.spent_since(self.clock() - timedelta(hours=24))
        return {'above_floor': usage['balance'] - self.policy['floor_units'] - held, 'today': day,
                'per_job': self.policy['max_units_per_job']}

    # ---- queue -------------------------------------------------------------------
    def job(self, name):
        if not NAME.match(name):
            raise Refused(f'job name {name!r} must look like x1210-01: a letter, month and day, a number')
        return json.loads((self.home / 'jobs' / name / 'job.json').read_text())

    def check(self, d):
        j = json.loads((d / 'job.json').read_text())
        bad = []
        if not NAME.match(j.get('name', '')):
            bad.append('name must be opaque, like x1210-01')
        if j.get('kind') not in KINDS:
            bad.append(f'kind must be one of {sorted(KINDS)}')
        if j.get('machine') not in self.policy['ceiling_units_per_hour']:
            bad.append('unknown machine')
        if not (isinstance(j.get('max_minutes'), (int, float)) and 0 < j['max_minutes'] <= 360):
            bad.append('max_minutes must be above 0 and at most 360')
        if not (d / 'main.py').is_file():
            bad.append('main.py is missing')
        decl = Path(os.path.expanduser(j.get('declaration', '')))
        if not j.get('declaration') or not decl.is_file():
            bad.append('declaration must name a file that states the pass and kill bars before the run')
        if not j.get('question'):
            bad.append('question is missing: one sentence this job answers')
        if not bad and self.reservation(j) > self.policy['max_units_per_job']:
            bad.append(f"worst case {self.reservation(j):.1f} units is over the {self.policy['max_units_per_job']} per-job cap")
        if bad:
            raise Refused('; '.join(bad))
        return j, decl

    def submit(self, jobdir):
        src = Path(jobdir).resolve()
        j, decl = self.check(src)
        dst = self.home / 'jobs' / j['name']
        if dst.exists():
            raise Refused(f"{j['name']} already exists; names are never reused")
        shutil.copytree(src, dst)
        j['declaration_sha256'] = hashlib.sha256(decl.read_bytes()).hexdigest()
        (dst / 'job.json').write_text(json.dumps(j, indent=2) + '\n')
        (dst / 'declaration.md').write_bytes(decl.read_bytes())
        self.log('submitted', job=j['name'], kind=j['kind'], machine=j['machine'],
                 reserved=round(self.reservation(j), 2), declaration_sha256=j['declaration_sha256'])
        return j

    def queue(self):
        state = {}
        for r in self.rows():
            if r['event'] == 'submitted':
                state[r['job']] = 'queued'
            elif r['event'] == 'approved':
                state[r['job']] = 'approved'
            elif r['event'] == 'withdrawn':
                state[r['job']] = 'withdrawn'
            elif r['event'] == 'intent':
                state[r['job']] = 'running'
            elif r['event'] == 'closed':
                state[r['job']] = r['outcome']
                if r['outcome'] == 'no-capacity' and self.attempts(r['job']) < self.policy['max_attempts']:
                    state[r['job']] = 'approved' if any(x['event'] == 'approved' and x['job'] == r['job'] for x in self.rows()) else 'queued'
        return state

    def attempts(self, name):
        return sum(r['event'] == 'intent' and r['job'] == name for r in self.rows())

    def needs_person(self, j):
        if j['kind'] == 'candidate':
            return 'an unpublished cell: choosing families is a person\'s decision'
        if self.reservation(j) > self.policy['auto_run_units']:
            return f"worst case {self.reservation(j):.1f} units is over the {self.policy['auto_run_units']} that runs without asking"
        return None

    def why_not(self, j, state, usage, endpoints):
        """None if the job may start now, otherwise the first reason it may not."""
        if (self.home / 'HALT').exists():
            return 'halted by hand'
        if state not in ('queued', 'approved'):
            return f'already {state}'
        if state != 'approved' and self.needs_person(j):
            return 'waiting for approval: ' + self.needs_person(j)
        if self.open_runs():
            return 'a run is still open in the ledger'
        if usage['vms'] or endpoints or usage['rate']:
            return 'another Colab session is using this account'
        need = self.reservation(j)
        orphan = self.policy['ceiling_units_per_hour'][j['machine']] * self.policy['orphan_hours']
        if usage['balance'] - orphan < self.policy['floor_units']:
            return f'the floor would not survive one {j["machine"]} VM lost for {self.policy["orphan_hours"]} h'
        for label, left in self.budget(usage).items():
            if need > left:
                return f'needs {need:.1f} units in the worst case; {left:.1f} left ({label})'
        return None

    # ---- running -------------------------------------------------------------------
    def remote(self, endpoint_name, code, timeout=120):
        rc, out, err = self.colab.call('exec', '-s', endpoint_name, '--timeout', str(timeout),
                                       timeout=timeout + 60, stdin=code)
        m = re.search(r'RTLAB>(\{.*\})', out)
        return json.loads(m.group(1)) if m else None

    def boot(self, run, code):
        """vm_boot is safe to repeat (it arms one timer and starts the job once), so a hung exec on a fresh VM
        gets one more try. A Colab exec hung for four minutes on x1210-13, 2026-12-10."""
        for i in range(2):
            try:
                if self.remote(run, code, 180):
                    return True
            except subprocess.TimeoutExpired:
                pass
            self.sleep(10)
        return False

    def claim(self, run, before):
        """Find this run's VM on the server, whatever the CLI reported.

        Normally the CLI's own session file names it. If allocation timed out, the server
        may hold a VM nobody recorded: then an unnamed VM that was not there before is ours.
        Another project's VM is never touched once ours has been identified."""
        known = {r['endpoint'] for r in self.rows() if r['event'] == 'endpoint' and r['run'] == run}
        live = self.colab.endpoints()
        mine = {e for e, n in live.items() if n == run or e in known}
        if not mine and not known:
            mine = {e for e, n in live.items() if n == '?' and e not in before}
        for e in mine - known:
            self.log('endpoint', run=run, endpoint=e)
        return mine

    def release(self, run, r, outcome, start_balance, rate_seen=0.0, detail=''):
        """Stop the run's VMs and close it only when the server confirms they are gone."""
        before = set(r['before'])
        for attempt in range(6):
            try:
                mine = self.claim(run, before)
                if not mine:
                    # an empty list can also mean failed auth, so the balance endpoint must agree
                    if self.colab.usage()['vms'] <= len(self.colab.endpoints()):
                        break
                for e in mine:
                    self.colab.stop(e)
            except (Refused, subprocess.TimeoutExpired):
                pass
            self.sleep(5 * (attempt + 1))
        else:
            self.log('stop_failed', run=run, detail='the watchdog will retry')
            return False
        seen = any(x['event'] == 'endpoint' and x['run'] == run for x in self.rows())
        age = self.clock() - datetime.fromisoformat(r['at'])
        if not seen and age < timedelta(minutes=self.policy['settle_min']):
            self.log('settling', run=run, detail='allocation failed; a VM can still appear, so the run stays open')
            return False
        if not seen:
            outcome = 'no-capacity'
        hours = (self.clock() - datetime.fromisoformat(r['at'])).total_seconds() / 3600
        try:
            delta = max(0.0, start_balance - self.colab.usage()['balance'])
        except (Refused, subprocess.TimeoutExpired):
            delta = r['reserved']
        units = max(delta, rate_seen * hours) if seen else delta      # the balance can lag, so charge the larger
        self.log('closed', run=run, job=r['job'], outcome=outcome, units=round(units, 3),
                 balance_delta=round(delta, 3), rate_seen=rate_seen, minutes=round(hours * 60, 1), detail=detail[-400:])
        return True

    def run(self, name=None):
        with self.lock():
            usage, before = self.colab.usage(), self.colab.endpoints()
            states = self.queue()
            names = [name] if name else [n for n, s in states.items() if s in ('queued', 'approved')]
            if not names:
                raise Refused('the queue is empty')
            reasons = {}
            for n in names:
                j = self.job(n)
                why = self.why_not(j, states.get(n), usage, before)
                if why is None:
                    return self._run(j, usage, before)
                reasons[n] = why
            raise Refused('; '.join(f'{n}: {w}' for n, w in reasons.items()))

    def _run(self, j, usage, before):
        name, d = j['name'], self.home / 'jobs' / j['name']
        run = f"{name}-{self.clock():%H%M%S}"
        start = self.clock()
        deadline = start + timedelta(minutes=j['max_minutes'])
        r = self.log('intent', run=run, job=name, machine=j['machine'], reserved=round(self.reservation(j), 2),
                     deadline=iso(deadline), before=sorted(before), start_balance=usage['balance'])
        outcome, detail, rate = 'failed', '', 0.0
        ceiling = self.policy['ceiling_units_per_hour'][j['machine']]
        try:
            flags = {'cpu': [], 'cpu-highmem': ['--high-mem']}.get(j['machine'], ['--gpu', j['machine']])
            try:
                rc, out, err = self.colab.call('new', '-s', run, *flags, timeout=420)
            finally:
                fresh = self.claim(run, before)
            if rc or len(fresh) != 1:
                detail = f'allocation failed (exit {rc}, {len(fresh)} VMs): {(err or out)[-200:]}'
                return self._finish(run, r, outcome, usage, rate, detail)
            left = int((deadline - self.clock()).total_seconds())
            boot = (HERE / 'vm_boot.py').read_text().replace('__SECONDS__', str(max(60, left)))
            if not self.boot(run, boot):
                detail = 'the VM did not confirm its own shutdown timer, so the job was not trusted to run'
                return self._finish(run, r, outcome, usage, rate, detail)
            bundle = d / 'bundle.tgz'
            with tarfile.open(bundle, 'w:gz') as t:
                for p in sorted(d.iterdir()):
                    if p.name not in ('bundle.tgz', 'declaration.md', 'result'):
                        t.add(p, arcname=p.name)
            rc, out, err = self.colab.call('upload', '-s', run, str(bundle), '/content/bundle.tgz', timeout=600)
            if rc:
                detail = 'upload failed: ' + (err or out)[-200:]
                return self._finish(run, r, outcome, usage, rate, detail)
            if not self.boot(run, boot):
                detail = 'the VM did not start the job after upload'
                return self._finish(run, r, outcome, usage, rate, detail)
            misses = 0
            while True:
                self.sleep(self.policy['poll_seconds'])
                if self.clock() >= deadline:
                    outcome, detail = 'timeout', 'reached max_minutes'
                    break
                try:
                    u = self.colab.usage()
                    rate = max(rate, u['rate'])
                    if u['rate'] > ceiling:
                        outcome, detail = 'stopped', f"live rate {u['rate']} is over the {ceiling} ceiling"
                        break
                    if u['vms'] > 1:
                        outcome, detail = 'stopped', 'another session started on this account; its burn cannot be told apart'
                        break
                    if u['balance'] <= self.policy['floor_units'] or usage['balance'] - u['balance'] > r['reserved']:
                        outcome, detail = 'stopped', f"balance {u['balance']} crossed a limit"
                        break
                    s = self.remote(run, (HERE / 'vm_poll.py').read_text())
                    misses = 0 if s else misses + 1
                except (Refused, subprocess.TimeoutExpired) as e:
                    s, misses, detail = None, misses + 1, str(e)
                if misses >= 4:
                    outcome, detail = 'failed', 'lost contact with the balance or the VM; ' + detail
                    break
                if s:
                    (d / 'live.json').write_text(json.dumps({**s, 'at': iso(self.clock()), 'rate': rate}))
                    if s['done']:
                        got = self._collect(run, d, s)
                        outcome = 'done' if s['exit'] == 0 and got else 'failed'
                        detail = '' if outcome == 'done' else f"exit {s['exit']}, results verified: {got}; {s['tail'][-200:]}"
                        break
            return self._finish(run, r, outcome, usage, rate, detail)
        except BaseException as e:
            self._finish(run, r, 'failed', usage, rate, f'{type(e).__name__}: {e}')
            raise

    def _collect(self, run, d, s):
        """Download the results and compare the hash the VM computed."""
        if not s.get('sha256'):
            return False
        (d / 'result').mkdir(exist_ok=True)
        f = d / 'result' / 'out.tgz'
        rc, *_ = self.colab.call('download', '-s', run, '/content/out.tgz', str(f), timeout=900)
        if rc or not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest() != s['sha256']:
            return False
        with tarfile.open(f) as t:
            t.extractall(d / 'result', filter='data')
        return True

    def _finish(self, run, r, outcome, usage, rate, detail):
        closed = self.release(run, r, outcome, usage['balance'], rate, detail)
        return {'run': run, 'outcome': outcome, 'detail': detail, 'released': closed}

    # ---- the second pair of eyes ----------------------------------------------------
    def watchdog(self):
        """Independent of `run`: stop this lab's VMs when their run is overdue or its process is gone."""
        acted = []
        try:
            with self.lock():
                alone = True        # nobody is running, so every open run is an orphan
                for run, r in self.open_runs().items():
                    acted.append((run, self.release(run, r, 'orphaned', r['start_balance'], 0.0, 'closed by the watchdog')))
        except Refused:
            alone = False
        if not alone:               # a live coordinator holds the lock: only act past its deadline
            for run, r in self.open_runs().items():
                late = self.clock() - datetime.fromisoformat(r['deadline'])
                if late > timedelta(minutes=self.policy['teardown_grace_min'] / 2):
                    for e in self.claim(run, set(r['before'])):
                        acted.append((run, self.colab.stop(e)))
                    self.log('watchdog_stop', run=run, late_minutes=round(late.total_seconds() / 60, 1))
        return acted

    def status(self):
        usage, eps = self.colab.usage(), self.colab.endpoints()
        states = self.queue()
        jobs = []
        for n, s in states.items():
            j = self.job(n)
            jobs.append({'name': n, 'state': s, 'machine': j['machine'], 'kind': j['kind'],
                         'worst_case_units': round(self.reservation(j), 2), 'question': j['question'],
                         'blocked_by': self.why_not(j, s, usage, eps) if s in ('queued', 'approved') else None})
        return {'at': iso(self.clock()), **usage, 'budget': {k: round(v, 2) for k, v in self.budget(usage).items()},
                'spent_by_lab': round(sum(r['units'] for r in self.rows() if r['event'] == 'closed'), 2),
                'halted': (self.home / 'HALT').exists(), 'jobs': jobs}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--home', default=os.environ.get('RTLAB_COLAB_HOME', str(Path.home() / 'rtlab-qe' / 'colab')))
    s = p.add_subparsers(dest='cmd', required=True)
    s.add_parser('status').add_argument('--json', action='store_true')
    s.add_parser('submit').add_argument('jobdir')
    s.add_parser('approve').add_argument('name')
    w = s.add_parser('withdraw')
    w.add_argument('name'); w.add_argument('--why', required=True)
    s.add_parser('run').add_argument('name', nargs='?')
    for c in ('watchdog', 'halt', 'resume'):
        s.add_parser(c)
    a = p.parse_args(argv)
    lab = Lab(a.home)
    try:
        if a.cmd == 'status':
            st = lab.status()
            if a.json:
                print(json.dumps(st, indent=2))
            else:
                print(f"balance {st['balance']:.2f} units, burning {st['rate']:.2f}/h, {st['vms']} VMs, lab has spent {st['spent_by_lab']:.2f}")
                print('room: ' + ', '.join(f'{k} {v}' for k, v in st['budget'].items()) + (' [HALTED]' if st['halted'] else ''))
                for j in st['jobs']:
                    print(f"  {j['name']} {j['state']:9} {j['machine']:11} ≤{j['worst_case_units']} units  {j['question']}" + (f"\n      blocked: {j['blocked_by']}" if j['blocked_by'] else ''))
        elif a.cmd == 'submit':
            j = lab.submit(a.jobdir)
            print(f"queued {j['name']}: worst case {lab.reservation(j):.2f} units" + (f"; needs approval: {lab.needs_person(j)}" if lab.needs_person(j) else ''))
        elif a.cmd == 'approve':
            if lab.queue().get(a.name) != 'queued':
                raise Refused(f'{a.name} is not waiting')
            lab.log('approved', job=a.name)
        elif a.cmd == 'withdraw':
            if lab.queue().get(a.name) not in ('queued', 'approved'):
                raise Refused(f'{a.name} is not waiting; only a job that has not started can be withdrawn')
            lab.log('withdrawn', job=a.name, why=a.why[:300])
            print(f'withdrawn {a.name}; its record stays in the ledger and the name is not reused')
        elif a.cmd == 'run':
            out = lab.run(a.name)
            print(json.dumps(out))
            return 0 if out['outcome'] == 'done' and out['released'] else 1
        elif a.cmd == 'watchdog':
            for run, ok in lab.watchdog():
                print(f'{run}: {"released" if ok else "STILL RUNNING"}')
        elif a.cmd == 'halt':
            (lab.home / 'HALT').touch()
        elif a.cmd == 'resume':
            (lab.home / 'HALT').unlink(missing_ok=True)
    except Refused as e:
        print(f'refused: {e}', file=sys.stderr)
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
