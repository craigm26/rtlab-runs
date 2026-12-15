"""Offline unit tests for donate.py, donate/coordinator.py, pyproject.toml, Dockerfile, and notebooks."""
import contextlib, hashlib, io, json, plistlib, random, shutil, sys, tempfile, tomllib, unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import donate
import coordinator as C


def _make_notebook_bytes(job, rev, run_bytes, job_bytes):
    run_sha = hashlib.sha256(run_bytes).hexdigest()
    job_sha = hashlib.sha256(job_bytes).hexdigest()
    cell1 = (
        "#@title 1. Run the calculation\n"
        "import hashlib, importlib, sys, urllib.request\n"
        f"BASE = 'https://raw.githubusercontent.com/{donate.REPO}/{rev}/'\n"
        f"for path, sha in {{'run.py': '{run_sha}', 'jobs/{job}.json': '{job_sha}'}}.items():\n"
        "    data = urllib.request.urlopen(BASE + path).read()\n"
        "    assert hashlib.sha256(data).hexdigest() == sha\n"
        "    open('/content/' + path.split('/')[-1], 'wb').write(data)\n"
        "sys.path.insert(0, '/content')\n"
        "import run; importlib.reload(run)\n"
        f"result = run.main('/content/{job}.json', '/content/donor')\n"
    )
    nb = {
        "cells": [
            {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": cell1.splitlines(True)},
        ],
        "metadata": {"colab": {"name": f"RT Lab: {job}"}},
        "nbformat": 4,
        "nbformat_minor": 0,
    }
    return json.dumps(nb).encode()


class DonateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='rtlab-test-donate-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old_home = donate.HOME
        donate.HOME = self.tmp / 'donor-home'
        self.addCleanup(setattr, donate, 'HOME', self.old_home)

    # ---- Remote fetch, caching, offline fallback, SHA-256 pins ---------------
    def test_remote_board_and_times_fetch_and_cache(self):
        remote_board = {
            'schema': 'rtlab.board.v1',
            'jobs': {
                'future-job-01': {'question': 'Does future crystal hold?', 'state': 'open', 'runs': []},
            },
        }
        remote_times = {
            'schema': 'rtlab.runs-times.v1',
            'jobs': {
                'future-job-01': {'cpu': [45, 'estimate'], 'cpu-highmem': [20, 'estimate']},
            },
        }
        responses = {
            f'{donate.RAW_MAIN}board.json': json.dumps(remote_board).encode(),
            f'{donate.RAW_MAIN}times.json': json.dumps(remote_times).encode(),
        }
        with mock.patch.object(donate, '_http_get', side_effect=lambda url, timeout=30: responses[url]):
            b = donate.fetch_board()
            t = donate.fetch_times()
        self.assertIn('future-job-01', b['jobs'])
        self.assertEqual(t['jobs']['future-job-01']['cpu'], [45, 'estimate'])
        self.assertTrue((donate.HOME / 'cache' / 'board.json').is_file())
        self.assertTrue((donate.HOME / 'cache' / 'times.json').is_file())

        # When offline afterward, cached remote copies are served cleanly.
        with mock.patch.object(donate, '_http_get', side_effect=urllib.error.URLError('offline')):
            self.assertIn('future-job-01', donate.fetch_board()['jobs'])
            self.assertEqual(donate.fetch_times()['jobs']['future-job-01']['cpu'][0], 45)

    def test_offline_fallback_to_local_repo_files(self):
        with mock.patch.object(donate, '_http_get', side_effect=urllib.error.URLError('offline')):
            b = donate.fetch_board()
            t = donate.fetch_times()
        self.assertIn('li2bh6-0gpa-q2', b['jobs'])
        self.assertIn('li2bh6-0gpa-q2', t['jobs'])

    def test_remote_notebook_and_job_fetch_verifies_sha256_pins(self):
        rev = 'a' * 40
        run_bytes = b'# fake pinned run.py\n'
        job_bytes = json.dumps({'id': 'future-job-01', 'question': 'Test remote sync?'}).encode()
        nb_bytes = _make_notebook_bytes('future-job-01', rev, run_bytes, job_bytes)
        pinned_base = f'https://raw.githubusercontent.com/{donate.REPO}/{rev}/'
        responses = {
            f'{donate.RAW_MAIN}notebooks/future-job-01.ipynb': nb_bytes,
            f'{pinned_base}jobs/future-job-01.json': job_bytes,
            f'{pinned_base}run.py': run_bytes,
        }
        with mock.patch.object(donate, '_http_get', side_effect=lambda url, timeout=30: responses[url]):
            code = donate.notebook_cells('future-job-01')
            self.assertIn('future-job-01.json', code)
            job_path, job_data, pins = donate.fetch_job('future-job-01')
            run_path = donate.fetch_run_py(pins)
        self.assertEqual(job_data['question'], 'Test remote sync?')
        self.assertEqual(job_path.read_bytes(), job_bytes)
        self.assertEqual(run_path.read_bytes(), run_bytes)
        self.assertTrue((donate.HOME / 'cache' / 'notebooks' / 'future-job-01.ipynb').is_file())
        self.assertTrue((donate.HOME / 'cache' / 'jobs' / 'future-job-01.json').is_file())

    def test_tampered_job_sha256_is_refused_and_not_cached(self):
        rev = 'b' * 40
        run_bytes = b'# pinned run.py\n'
        good_job_bytes = json.dumps({'id': 'future-job-02', 'question': 'Good?'}).encode()
        bad_job_bytes = json.dumps({'id': 'future-job-02', 'question': 'TAMPERED!'}).encode()
        nb_bytes = _make_notebook_bytes('future-job-02', rev, run_bytes, good_job_bytes)
        pinned_base = f'https://raw.githubusercontent.com/{donate.REPO}/{rev}/'
        responses = {
            f'{donate.RAW_MAIN}notebooks/future-job-02.ipynb': nb_bytes,
            f'{pinned_base}jobs/future-job-02.json': bad_job_bytes,
        }
        with mock.patch.object(donate, '_http_get', side_effect=lambda url, timeout=30: responses[url]):
            with self.assertRaises(C.Refused):
                donate.fetch_job('future-job-02')
        self.assertFalse((donate.HOME / 'cache' / 'jobs' / 'future-job-02.json').exists())

    def test_tampered_run_py_sha256_is_refused(self):
        rev = 'c' * 40
        good_run = b'# good pinned run.py\n'
        bad_run = b'# tampered run.py\n'
        job_bytes = json.dumps({'id': 'future-job-03', 'question': 'Check run.py?'}).encode()
        nb_bytes = _make_notebook_bytes('future-job-03', rev, good_run, job_bytes)
        pinned_base = f'https://raw.githubusercontent.com/{donate.REPO}/{rev}/'
        responses = {
            f'{donate.RAW_MAIN}notebooks/future-job-03.ipynb': nb_bytes,
            f'{pinned_base}run.py': bad_run,
        }
        with mock.patch.object(donate, '_http_get', side_effect=lambda url, timeout=30: responses[url]):
            _, pins = donate.fetch_notebook('future-job-03')
            with self.assertRaises(C.Refused):
                donate.fetch_run_py(pins)

    def test_tampered_notebook_base_url_is_refused(self):
        bad_nb = {
            "cells": [{
                "cell_type": "code",
                "source": [
                    "BASE = 'https://evil.example.com/craigm26/rtlab-runs/" + "a" * 40 + "/'\n",
                    "for path, sha in {'run.py': '" + "0" * 64 + "', 'jobs/mgb2-grid-16.json': '" + "1" * 64 + "'}.items():\n",
                    "    assert hashlib.sha256(data).hexdigest() == sha\n",
                    "result = run.main('/content/mgb2-grid-16.json', '/content/donor')\n",
                ],
            }]
        }
        with mock.patch.object(donate, '_http_get', return_value=json.dumps(bad_nb).encode()):
            with self.assertRaises(ValueError):
                donate.fetch_notebook('mgb2-grid-16')

    # ---- Dynamic timeout math ------------------------------------------------
    def test_li2bh6_cpu_timeout_headroom_and_per_job_cap(self):
        times = json.loads((ROOT / 'times.json').read_text())
        cpu_min = donate.job_minutes('li2bh6-0gpa-q2', machine='cpu', times=times)
        hm_min = donate.job_minutes('li2bh6-0gpa-q2', machine='cpu-highmem', times=times)
        # Must NOT clip at 75 min; 2.0 * 75 = 150 min on CPU (>= 120 min)
        self.assertGreaterEqual(cpu_min, 120)
        self.assertEqual(cpu_min, 150)
        self.assertEqual(hm_min, 68)
        # Both dynamic timeouts must still respect the 1-unit per-job safety cap!
        lab = C.Lab(donate.HOME, policy=donate._policy())
        self.assertLessEqual(lab.reservation({'machine': 'cpu', 'max_minutes': cpu_min}), 1.0)
        self.assertLessEqual(lab.reservation({'machine': 'cpu-highmem', 'max_minutes': hm_min}), 1.0)

    def test_dynamic_timeout_clamping_and_fallbacks(self):
        times = {
            'jobs': {
                'tiny-job': {'cpu': [5, 'measured'], 'cpu-highmem': [2, 'measured']},
                'huge-job': {'cpu': [200, 'estimate']},
                'mgb2-grid-48': {'cpu': [59, 'measured'], 'cpu-highmem': [27, 'estimate']},
                'only-highmem': {'cpu-highmem': [25, 'measured']},
            }
        }
        self.assertEqual(donate.job_minutes('tiny-job', 'cpu', times=times), 30)
        self.assertEqual(donate.job_minutes('tiny-job', 'cpu-highmem', times=times), 30)
        self.assertEqual(donate.job_minutes('huge-job', 'cpu', times=times), 240)
        self.assertEqual(donate.job_minutes('mgb2-grid-48', 'cpu', times=times), 118)
        self.assertEqual(donate.job_minutes('mgb2-grid-48', 'cpu-highmem', times=times), 54)
        self.assertEqual(donate.job_minutes('only-highmem', 'cpu', times=times), 110)
        self.assertEqual(donate.job_minutes('unknown-job', 'cpu', times=times), donate.DEFAULT_MINUTES)

    # ---- Anti-stampede job picking -------------------------------------------
    def test_anti_stampede_spreads_across_needed_jobs(self):
        board = {
            'jobs': {
                f'job-0{i}': {'state': 'needs a second run', 'runs': []}
                for i in range(1, 7)
            }
        }
        with mock.patch.object(donate, '_already_ran', return_value=set()):
            picks = {donate.next_job(board=board, rng=random.Random(seed)) for seed in range(50)}
        self.assertGreater(len(picks), 3, f'expected randomized spread, got only {picks}')

    def test_open_jobs_prioritized_over_needs_second_run(self):
        board = {
            'jobs': {
                'alpha-second': {'state': 'needs a second run', 'runs': []},
                'zeta-open-1': {'state': 'open', 'runs': []},
                'zeta-open-2': {'state': 'open', 'runs': []},
                'done-job': {'state': 'confirmed', 'runs': []},
            }
        }
        with mock.patch.object(donate, '_already_ran', return_value=set()):
            picks = {donate.next_job(board=board, rng=random.Random(seed)) for seed in range(30)}
        self.assertEqual(picks, {'zeta-open-1', 'zeta-open-2'})

    def test_next_job_avoids_user_previous_runs_and_handles_remote_only_jobs(self):
        donate.HOME.mkdir(parents=True, exist_ok=True)
        donate.save_config({'machine': 'cpu-highmem', 'monthly_units': 10, 'name': 'Ada', 'floor': 10})
        (donate.HOME / 'donated.json').write_text(json.dumps([{'job': 'ran-locally'}]))
        board = {
            'jobs': {
                'ran-locally': {'state': 'open', 'runs': []},
                'ran-on-board': {'state': 'open', 'runs': [{'donor': 'Ada'}]},
                'confirmed-job': {'state': 'confirmed', 'runs': []},
                'confirmed-unstable-job': {'state': 'confirmed unstable', 'runs': []},
                'disputed-job': {'state': 'disputed', 'runs': []},
                'brand-new-remote-job': {'state': 'needs a second run', 'runs': [{'donor': 'SomeoneElse'}]},
            }
        }
        with mock.patch('subprocess.run', side_effect=FileNotFoundError('no gh')):
            self.assertEqual(donate.next_job(board=board, rng=random.Random(0)), 'brand-new-remote-job')
            # Once user also ran the last job, next_job returns None.
            (donate.HOME / 'donated.json').write_text(json.dumps([{'job': 'ran-locally'}, {'job': 'brand-new-remote-job'}]))
            self.assertIsNone(donate.next_job(board=board, rng=random.Random(0)))

    # ---- Monthly budget caps & fail-closed guards ----------------------------
    def test_monthly_budget_cap_refuses_before_submitting(self):
        lab = C.Lab(donate.HOME, policy=donate._policy())
        # Spend 9.5 units this month -> li2bh6-0gpa-q2 on CPU reserves 0.25*(150+12)/60 = 0.675 > 0.5 left.
        lab.log('closed', run='d0101-01-000000', job='d0101-01', outcome='done', units=9.5)
        times = json.loads((ROOT / 'times.json').read_text())
        with mock.patch.object(C.Lab, 'submit') as submit_mock:
            with self.assertRaises(C.Refused) as ctx:
                donate.run_on_colab('li2bh6-0gpa-q2', floor=10, machine='cpu', budget=10.0, times=times)
        self.assertIn('over the 10.0', str(ctx.exception))
        submit_mock.assert_not_called()

    def test_monthly_budget_ignores_prior_month_spending(self):
        last_month = donate.month_start() - timedelta(days=2)
        lab = C.Lab(donate.HOME, policy=donate._policy(), clock=lambda: last_month)
        lab.log('closed', run='d0101-01-000000', job='d0101-01', outcome='done', units=50.0)
        lab_now = C.Lab(donate.HOME, policy=donate._policy())
        self.assertEqual(lab_now.spent_since(donate.month_start()), 0.0)

    def test_floor_minimum_and_gpu_refusal(self):
        saved = donate.save_config({'machine': 'cpu', 'monthly_units': 15, 'name': '', 'floor': 3})
        self.assertEqual(saved['floor'], 10.0)
        with self.assertRaises(SystemExit):
            donate.check_machine('A100')

    def test_coordinator_lock_fallback_without_fcntl(self):
        lab = C.Lab(donate.HOME, policy=donate._policy())
        with mock.patch.object(C, 'fcntl', None), mock.patch.object(C, 'msvcrt', None):
            with lab.lock():
                self.assertTrue((donate.HOME / 'lock').exists())
                with self.assertRaises(C.Refused):
                    with lab.lock():
                        pass
            self.assertFalse((donate.HOME / 'lock').exists())

    # ---- Local / non-Colab CPU path (--local) --------------------------------
    def test_local_mode_runs_judges_and_saves_without_colab(self):
        out_dir = self.tmp / 'out'
        real_tgz = ROOT / 'tests' / 'real.tgz'
        captured = {}

        def fake_runner(cmd, env):
            captured['cmd'] = cmd
            captured['env'] = env
            work_out = Path(cmd[3])
            shutil.copy2(real_tgz, work_out / 'mgb2-grid-16-localtest1.tgz')
            return 0

        orig_run_local = donate.run_local
        with contextlib.redirect_stdout(io.StringIO()), \
             mock.patch.object(donate, '_http_get', side_effect=urllib.error.URLError('offline')), \
             mock.patch.object(donate, 'run_local', side_effect=lambda job, out_dir=None: orig_run_local(job, out_dir=out_dir, runner=fake_runner)), \
             mock.patch.object(donate, 'run_on_colab') as colab_mock:
            rec = donate.donate('mgb2-grid-16', 'cpu', 10, 'LocalDonor', submit=False, local=True, out_dir=out_dir)

        colab_mock.assert_not_called()
        self.assertEqual(rec['job'], 'mgb2-grid-16')
        self.assertEqual(rec['machine'], 'local')
        self.assertTrue((out_dir / 'mgb2-grid-16-localtest1.tgz').is_file())
        self.assertEqual(Path(captured['cmd'][2]).name, 'mgb2-grid-16.json')
        self.assertEqual(len(donate.donated()), 1)

    def test_auto_local_with_submit_requires_no_colab_or_budget(self):
        out_dir = self.tmp / 'auto-out'
        real_tgz = ROOT / 'tests' / 'real.tgz'
        orig_run_local = donate.run_local

        def fake_runner(cmd, env):
            shutil.copy2(real_tgz, Path(cmd[3]) / 'mgb2-grid-16-autolocal1.tgz')
            return 0

        with contextlib.redirect_stdout(io.StringIO()), \
             mock.patch.object(donate, '_http_get', side_effect=urllib.error.URLError('offline')), \
             mock.patch.object(donate, 'next_job', return_value='mgb2-grid-16'), \
             mock.patch.object(donate, 'run_local', side_effect=lambda job, out_dir=None: orig_run_local(job, out_dir=out_dir, runner=fake_runner)), \
             mock.patch.object(donate, 'open_pr', return_value='https://github.com/craigm26/rtlab-runs/pull/999') as pr_mock, \
             mock.patch('shutil.which', return_value=None):
            donate.main(['auto', '--local', '--submit', '--out', str(out_dir)])

        pr_mock.assert_called_once()
        self.assertEqual(donate.donated()[0]['pull_request'], 'https://github.com/craigm26/rtlab-runs/pull/999')
        self.assertEqual(donate.donated()[0]['machine'], 'local')

    def test_local_mode_on_non_linux_prints_docker_guidance(self):
        with mock.patch.object(sys, 'platform', 'darwin'):
            with self.assertRaises(SystemExit) as ctx:
                donate.run_local('mgb2-grid-16')
        self.assertIn('docker run', str(ctx.exception))

    # ---- Timers (systemd + watchdog, macOS launchd, cron), wizard, status ----
    def test_systemd_timer_installs_auto_and_watchdog(self):
        unit_dir = self.tmp / 'systemd-user'
        calls = []
        with contextlib.redirect_stdout(io.StringIO()), mock.patch('shutil.which', return_value='/usr/bin/systemctl'):
            written = donate.install_timer(
                platform='linux',
                unit_dir=unit_dir,
                run_cmd=lambda cmd, check=True: calls.append(cmd),
            )
        names = {p.name for p in written}
        self.assertEqual(names, {
            'rtlab-donate.service',
            'rtlab-donate.timer',
            'rtlab-donate-watchdog.service',
            'rtlab-donate-watchdog.timer',
        })
        wd_svc = (unit_dir / 'rtlab-donate-watchdog.service').read_text()
        wd_tmr = (unit_dir / 'rtlab-donate-watchdog.timer').read_text()
        self.assertIn('coordinator.py', wd_svc)
        self.assertIn('watchdog', wd_svc)
        self.assertIn('OnUnitActiveSec=30min', wd_tmr)
        self.assertIn(['systemctl', '--user', 'enable', '--now', 'rtlab-donate.timer', 'rtlab-donate-watchdog.timer'], calls)

    def test_darwin_timer_emits_valid_launchd_plists(self):
        out_dir = self.tmp / 'launchd'
        with contextlib.redirect_stdout(io.StringIO()):
            written = donate.install_timer(platform='darwin', unit_dir=out_dir)
        names = {p.name for p in written}
        self.assertEqual(names, {'com.rtlab.donate.plist', 'com.rtlab.donate.watchdog.plist'})
        auto_pl = plistlib.loads((out_dir / 'com.rtlab.donate.plist').read_bytes())
        wd_pl = plistlib.loads((out_dir / 'com.rtlab.donate.watchdog.plist').read_bytes())
        self.assertEqual(auto_pl['Label'], 'com.rtlab.donate')
        self.assertEqual(auto_pl['ProgramArguments'][-1], 'auto')
        self.assertEqual(wd_pl['Label'], 'com.rtlab.donate.watchdog')
        self.assertEqual(wd_pl['StartInterval'], 1800)
        self.assertEqual(wd_pl['ProgramArguments'][-1], 'watchdog')

    def test_cron_fallback_emits_auto_and_watchdog(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch('shutil.which', return_value=None):
            lines = donate.install_timer(platform='linux')
        self.assertEqual(len(lines), 2)
        out = buf.getvalue()
        self.assertIn(' auto ', out)
        self.assertIn('*/30 * * * *', out)
        self.assertIn('watchdog', out)

    def test_wizard_saves_preferences_and_triggers_timer(self):
        answers = iter(['25', '15', 'cpu', 'Marie', 'y'])
        timer_called = []
        with mock.patch.object(donate, '_http_get', side_effect=urllib.error.URLError('offline')):
            saved = donate.wizard(
                input_fn=lambda prompt: next(answers),
                print_fn=lambda *a, **k: None,
                install_timer_fn=lambda: timer_called.append(True),
            )
        self.assertEqual(saved, {'machine': 'cpu', 'monthly_units': 25.0, 'name': 'Marie', 'floor': 15.0})
        self.assertEqual(donate.config(), saved)
        self.assertEqual(timer_called, [True])

    def test_status_shows_estimated_runs_remaining_and_open_jobs(self):
        donate.save_config({'machine': 'cpu', 'monthly_units': 10, 'name': '', 'floor': 10})
        lab = C.Lab(donate.HOME, policy=donate._policy())
        lab.log('closed', run='d0101-01-000000', job='d0101-01', outcome='done', units=0.5)
        board = json.loads((ROOT / 'board.json').read_text())
        times = json.loads((ROOT / 'times.json').read_text())
        buf = io.StringIO()
        with mock.patch('sys.stdout', buf), mock.patch.object(donate, '_already_ran', return_value=set()):
            st = donate.show_status(as_json=False, board=board, times=times)
        out = buf.getvalue()
        self.assertAlmostEqual(st['spent_this_month'], 0.5)
        self.assertAlmostEqual(st['remaining_this_month'], 9.5)
        self.assertGreater(st['estimated_runs_remaining']['worst_case'], 0)
        self.assertGreater(st['estimated_runs_remaining']['typical'], st['estimated_runs_remaining']['worst_case'])
        self.assertIn('runs left on cpu', out)
        self.assertIn('li2bh6-0gpa-q2', out)
        self.assertIn('limit 150 min', out)

    # ---- pyproject.toml & Dockerfile -----------------------------------------
    def test_pyproject_toml_pep621_and_entrypoint_valid(self):
        data = tomllib.loads((ROOT / 'pyproject.toml').read_text())
        proj = data['project']
        self.assertEqual(proj['name'], 'rtlab-donate')
        self.assertEqual(proj['dependencies'], [])
        self.assertEqual(proj['scripts']['rtlab-donate'], 'donate:main')
        mod_name, fn_name = proj['scripts']['rtlab-donate'].split(':')
        mod = __import__(mod_name)
        self.assertTrue(callable(getattr(mod, fn_name)))
        st = data['tool']['setuptools']
        for m in st['py-modules']:
            self.assertTrue((ROOT / f'{m}.py').is_file(), f'missing py-module {m}.py')
        for pkg, files in st['package-data'].items():
            for fname in files:
                self.assertTrue((ROOT / pkg / fname).is_file(), f'missing package-data {pkg}/{fname}')

    def test_dockerfile_valid_structure(self):
        df = (ROOT / 'Dockerfile').read_text()
        self.assertIn('FROM python:', df)
        self.assertIn('run.install()', df)
        self.assertIn('VOLUME ["/out"]', df)
        self.assertIn('RTLAB_OUT=/out', df)
        self.assertIn('RTLAB_LOCAL=1', df)
        self.assertIn('ENTRYPOINT', df)

    # ---- Notebooks: auto-donor.ipynb & per-job notebooks ---------------------
    def test_auto_donor_notebook_json_params_and_safety(self):
        nb_path = ROOT / 'notebooks' / 'auto-donor.ipynb'
        self.assertTrue(nb_path.is_file())
        nb = json.loads(nb_path.read_text())
        self.assertEqual(nb['nbformat'], 4)
        code_cells = [c for c in nb['cells'] if c['cell_type'] == 'code']
        self.assertGreaterEqual(len(code_cells), 4)
        all_code = '\n'.join(''.join(c['source']) for c in code_cells)
        for i, c in enumerate(code_cells):
            compile(''.join(c['source']), f'auto-donor.ipynb:code[{i}]', 'exec')
        # Required @param controls
        self.assertIn('job_mode = "auto-pick needed" #@param', all_code)
        self.assertIn('specific_job = "" #@param', all_code)
        self.assertIn('max_minutes_budget = 60 #@param', all_code)
        self.assertIn('auto_disconnect = True #@param', all_code)
        # Required behavior: live board/times, random anti-stampede, SHA-256 verification, download, link, unassign
        self.assertIn('board.json', all_code)
        self.assertIn('times.json', all_code)
        self.assertIn('random.choice', all_code)
        self.assertIn('hashlib.sha256', all_code)
        self.assertIn('files.download', all_code)
        self.assertIn('template=submit-run.yml', all_code)
        self.assertIn("https://submit.craigmerry.com/?job=", all_code)
        self.assertIn('_rtlab_save_link_shown = True', all_code)
        self.assertIn("globals().get('_rtlab_save_link_shown')", all_code)
        self.assertIn('wait_seconds = 60 #@param', all_code)
        self.assertIn('runtime.unassign()', all_code)
        self.assertIn('TBE_RUNTIME_ADDR', all_code)

        # Functional smoke test of Cell 1: mock urlopen to serve local repo files and verify pin check runs cleanly.
        cell1_src = ''.join(code_cells[0]['source']).replace("'/content/'", repr(str(self.tmp / 'content') + '/'))
        (self.tmp / 'content').mkdir()

        def fake_urlopen(url, timeout=30):
            u = url.full_url if hasattr(url, 'full_url') else str(url)
            rel = u.split(f'/{donate.REPO}/', 1)[1].split('/', 1)[1]
            return io.BytesIO((ROOT / rel).read_bytes())

        ns = {}
        with contextlib.redirect_stdout(io.StringIO()), mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            exec(compile(cell1_src, 'auto-donor:cell1', 'exec'), ns)
        self.assertIn(ns['JOB'], json.loads((ROOT / 'board.json').read_text())['jobs'])
        self.assertTrue((self.tmp / 'content' / 'run.py').is_file())
        self.assertTrue((self.tmp / 'content' / f"{ns['JOB']}.json").is_file())

    def test_docs_list_all_jobs_three_paths_and_tolerances(self):
        readme = (ROOT / 'README.md').read_text()
        contrib = (ROOT / 'CONTRIBUTING.md').read_text()
        for doc in (readme, contrib):
            self.assertIn('auto-donor.ipynb', doc)
            self.assertIn('rtlab-donate', doc)
            self.assertIn('--local', doc)
            self.assertIn('docker run', doc)
            self.assertIn('0.01', doc)
            self.assertIn('5 cm', doc)
            self.assertNotIn('(0.002 in every row)', doc)
        for jf in sorted((ROOT / 'jobs').glob('*.json')):
            self.assertIn(jf.stem, readme, f'{jf.stem} missing from README.md')

    def test_per_job_notebooks_have_pins_and_disconnect_cell(self):
        for jf in sorted((ROOT / 'jobs').glob('*.json')):
            nb_path = ROOT / 'notebooks' / f'{jf.stem}.ipynb'
            self.assertTrue(nb_path.is_file(), f'missing notebook {nb_path}')
            nb = json.loads(nb_path.read_text())
            pins = donate.parse_notebook_pins(nb, jf.stem)
            self.assertEqual(len(pins['rev']), 40)
            self.assertEqual(len(pins['run_sha']), 64)
            self.assertEqual(len(pins['job_sha']), 64)
            code_cells = [c for c in nb['cells'] if c['cell_type'] == 'code']
            for i, c in enumerate(code_cells):
                compile(''.join(c['source']), f'{nb_path.name}:code[{i}]', 'exec')
            last_code = ''.join(code_cells[-1]['source'])
            self.assertIn('runtime.unassign()', last_code)
            self.assertIn('TBE_RUNTIME_ADDR', last_code)


if __name__ == '__main__':
    unittest.main()
