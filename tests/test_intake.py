"""Issue, pull request, dropbox, idempotency, and CI push-retry tests for intake.py (fully offline)."""
import hashlib, hmac, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import intake, judge

FORM = """### Result file

[mgb2-grid-40-0123456789.tgz](https://github.com/user-attachments/files/123456/mgb2-grid-40-0123456789.tgz)

### Name for the board

{name}

### Permission

- [X] I ran this in my own account, and the result file may be published under CC BY 4.0."""


class Parsing(unittest.TestCase):
    def test_form_sections(self):
        body = FORM.format(name='Ada')
        self.assertEqual(intake.board_name(intake.section(body, 'Name for the board')), 'Ada')
        self.assertEqual(len(intake.ATTACH.findall(intake.section(body, 'Result file'))), 1)

    def test_empty_name_is_anonymous(self):
        self.assertEqual(intake.board_name(intake.section(FORM.format(name='_No response_'), 'Name for the board')), 'anonymous')

    def test_names_that_are_not_plain(self):
        for n in ('see https://spam.example', '@someone', 'x' * 41, '[click](here)', '<b>hi</b>', 'www.example.com'):
            with self.assertRaises(ValueError, msg=n):
                intake.board_name(n)

    def test_links_elsewhere_are_not_attachments(self):
        for u in ('https://example.com/files/1/a.tgz', 'https://github.com.evil.io/user-attachments/files/1/a.tgz',
                  'https://raw.githubusercontent.com/x/y/main/a.tgz', 'https://github.com/user-attachments/files/1/a.zip'):
            self.assertEqual(intake.ATTACH.findall(u), [], u)
        self.assertEqual(intake.ATTACH.findall('https://github.com/craigm26/rtlab-runs/files/99/b.tar.gz'),
                         ['https://github.com/craigm26/rtlab-runs/files/99/b.tar.gz'])

    def test_lab_account_is_the_lab(self):
        self.assertEqual(intake.LAB['craigm26'], 'rtlab-lab')

    def test_reply_says_what_changed(self):
        self.assertIn('first run', intake.board_says('needs a second run', 0, 0))
        self.assertIn('cannot confirm itself', intake.board_says('needs a second run', 0, 1))
        self.assertIn('now confirmed', intake.board_says('confirmed', 1, 0))
        self.assertIn('disputed', intake.board_says('disputed', 1, 0))
        self.assertIn('did not confirm', intake.board_says('needs a second run', 1, 0))

    def test_reply_explains_per_job_agree_within_and_unstable_5cm1(self):
        v = judge.check(ROOT / 'tests/real.tgz')
        t = intake.reply_text(v, 'mgb2-grid-16-abc.tgz', 'needs a second run')
        self.assertIn('0.002', t)
        self.assertIn('agree_within', t)
        s = intake.board_says('confirmed', 1, 0, agree_within=0.01)
        self.assertIn('0.01', s)
        su = intake.board_says('confirmed unstable', 1, 0, unstable=True)
        self.assertIn('5 cm-1', su)
        vu = judge.check(ROOT / 'tests/unstable.tgz')
        tu = intake.reply_text(vu, 'li2bh6-0gpa-q2-abc.tgz', 'needs a second run')
        self.assertIn('5 cm-1', tu)
        self.assertIn('-20 cm-1', tu)


class PullRequests(unittest.TestCase):
    def files(self, *paths, deletions=0, status=None, change_type=None):
        out = []
        for p in paths:
            d = {'path': p, 'additions': 1, 'deletions': deletions}
            if status is not None:
                d['status'] = status
            if change_type is not None:
                d['changeType'] = change_type
            out.append(d)
        return out

    def test_two_matching_new_files(self):
        t, m = intake.pr_files(self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json'))
        self.assertEqual((t, m), ('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json'))

    def test_anything_else_is_refused(self):
        for fs in (self.files('runs/mgb2-grid-40/a.tgz'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json', 'judge.py'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'judge.py'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/b.json'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-48/a.json'),
                   self.files('runs/no-such-job/a.tgz', 'runs/no-such-job/a.json'),
                   self.files('runs/../jobs/a.tgz', 'runs/../jobs/a.json'),
                   self.files('runs/mgb2-grid-40/..a.tgz', 'runs/mgb2-grid-40/..a.json'),
                   self.files('runs/mgb2-grid-40/.hidden.tgz', 'runs/mgb2-grid-40/.hidden.json'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json', deletions=3),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json', status='modified'),
                   self.files('runs/mgb2-grid-40/a.tgz', 'runs/mgb2-grid-40/a.json', change_type='MODIFIED'),
                   self.files('runs/mgb2-grid-40/mgb2-grid-40-b2598a21eb.tgz', 'runs/mgb2-grid-40/mgb2-grid-40-b2598a21eb.json')):
            with self.assertRaises(ValueError, msg=[f['path'] for f in fs]):
                intake.pr_files(fs)

    def test_meta_needs_both_promises(self):
        self.assertEqual(intake.pr_meta('{"donor": "", "ran_in_own_account": true, "license": "CC-BY-4.0"}'), 'anonymous')
        self.assertEqual(intake.pr_meta('{"donor": "Ada", "ran_in_own_account": true, "license": "CC-BY-4.0"}'), 'Ada')
        for bad in ('{"donor": "Ada"}', '{"ran_in_own_account": "yes", "license": "CC-BY-4.0"}', '[]',
                    '{"donor": "@x", "ran_in_own_account": true, "license": "CC-BY-4.0"}'):
            with self.assertRaises(ValueError, msg=bad):
                intake.pr_meta(bad)

    def test_is_run_pr_distinguishes_code_prs(self):
        self.assertFalse(intake.is_run_pr({'title': 'Fix README typo', 'labels': [], 'files': [{'path': 'README.md'}]}))
        self.assertTrue(intake.is_run_pr({'title': 'Add run', 'labels': [], 'files': [{'path': 'runs/mgb2-grid-16/a.tgz'}]}))
        self.assertTrue(intake.is_run_pr({'title': 'Run: mgb2-grid-16', 'labels': [], 'files': [{'path': 'README.md'}]}))
        self.assertTrue(intake.is_run_pr({'title': 'Other', 'labels': [{'name': 'run'}], 'files': []}))

    def test_from_pr_skips_closed_and_non_run_prs_and_checks_changed_files(self):
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(intake, 'gh', return_value=json.dumps({'state': 'CLOSED'})):
            with self.assertRaises(intake.SkipIntake):
                intake.from_pr(5, tmp)
        non_run = {'state': 'OPEN', 'title': 'Docs fix', 'labels': [], 'files': [{'path': 'README.md'}], 'changedFiles': 1}
        with mock.patch.object(intake, 'gh', return_value=json.dumps(non_run)):
            with self.assertRaises(intake.SkipIntake):
                intake.from_pr(6, tmp, if_run_pr=True)
        too_many = {'state': 'OPEN', 'title': 'Run: mgb2-grid-40', 'labels': [], 'changedFiles': 3,
                    'files': [{'path': 'runs/mgb2-grid-40/a.tgz'}, {'path': 'runs/mgb2-grid-40/a.json'}]}
        with mock.patch.object(intake, 'gh', return_value=json.dumps(too_many)):
            with self.assertRaisesRegex(ValueError, 'exactly two files'):
                intake.from_pr(7, tmp, if_run_pr=True)
        bad_sha = {'state': 'OPEN', 'title': 'Run: mgb2-grid-40', 'labels': [], 'changedFiles': 2,
                   'files': [{'path': 'runs/mgb2-grid-40/a.tgz'}, {'path': 'runs/mgb2-grid-40/a.json'}],
                   'headRefOid': 'not-a-sha', 'headRepository': {'name': 'rtlab-runs'}, 'headRepositoryOwner': {'login': 'alice'}}
        with mock.patch.object(intake, 'gh', return_value=json.dumps(bad_sha)):
            with self.assertRaisesRegex(ValueError, 'commit SHA'):
                intake.from_pr(8, tmp)


class AutomationFlow(unittest.TestCase):
    """End-to-end offline tests for filing, idempotency, edited issues, and git pull --rebase push retry."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.bare = self.d / 'origin.git'
        subprocess.run(['git', 'init', '--bare', '-q', '-b', 'main', str(self.bare)], check=True)
        self.repo = self.d / 'work'
        self.repo.mkdir()
        shutil.copytree(ROOT / 'jobs', self.repo / 'jobs')
        (self.repo / 'runs').mkdir()
        (self.repo / 'README.md').write_text('seed\n')
        self.old_intake_here, self.old_judge_here = intake.HERE, judge.HERE
        intake.HERE = judge.HERE = self.repo
        self.addCleanup(setattr, intake, 'HERE', self.old_intake_here)
        self.addCleanup(setattr, judge, 'HERE', self.old_judge_here)
        judge.board()
        self._git(self.repo, 'init', '-q', '-b', 'main')
        self._git(self.repo, 'remote', 'add', 'origin', str(self.bare))
        self._git(self.repo, 'add', '.')
        self._git(self.repo, '-c', 'user.name=seed', '-c', 'user.email=seed@example.com', 'commit', '-q', '-m', 'seed')
        self._git(self.repo, 'push', '-q', '-u', 'origin', 'main')
        self.bundle1 = ROOT / 'tests/real.tgz'
        self.bundle2 = ROOT / 'runs/mgb2-grid-16/mgb2-grid-16-83c6978986.tgz'

    def _git(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout

    def test_issue_file_push_reply_and_idempotency_and_duplicate(self):
        calls = []
        comments = []
        issue_payload = {
            'number': 10, 'state': 'OPEN', 'author': {'login': 'alice'},
            'labels': [{'name': 'run'}], 'body': FORM.format(name='Alice'),
        }

        def fake_gh(*args):
            calls.append(args)
            if args[:2] == ('issue', 'view') and 'comments' in args[-1]:
                return json.dumps({'comments': [{'body': c} for c in comments]})
            if args[:2] == ('issue', 'view'):
                return json.dumps(issue_payload)
            if args[:2] == ('issue', 'comment'):
                comments.append(args[args.index('--body') + 1])
                return ''
            return ''

        def fake_fetch(url, dest, cap=intake.CAP):
            shutil.copy(self.bundle1, dest)

        with mock.patch.object(intake, 'gh', side_effect=fake_gh), mock.patch.object(intake, 'fetch', side_effect=fake_fetch):
            intake.main(['issue', '10', '--file', '--push', '--reply'])

        # Verify filed, pushed to remote, replied with agree_within, labeled, removed stale rejected, closed
        remote_log = self._git(self.bare, 'log', '--oneline', 'main')
        self.assertIn('Run from issue #10: mgb2-grid-16, unconfirmed', remote_log)
        self.assertEqual(len(comments), 1)
        self.assertIn('0.002', comments[0])
        self.assertTrue(any(c[:2] == ('issue', 'close') for c in calls))
        self.assertTrue(any('--remove-label' in c and 'rejected' in c for c in calls))

        # Re-running the SAME issue #10 is an idempotent no-op (zero new commits, zero new comments)
        prev_log = remote_log
        with mock.patch.object(intake, 'gh', side_effect=fake_gh), mock.patch.object(intake, 'fetch', side_effect=fake_fetch):
            intake.main(['issue', '10', '--file', '--push', '--reply'])
        self.assertEqual(self._git(self.bare, 'log', '--oneline', 'main'), prev_log)
        self.assertEqual(len(comments), 1)

        # Submitting the EXACT SAME bundle from a DIFFERENT issue #11 replies politely without overwriting
        issue_payload['number'] = 11
        issue_payload['author'] = {'login': 'bob'}
        comments.clear()
        with mock.patch.object(intake, 'gh', side_effect=fake_gh), mock.patch.object(intake, 'fetch', side_effect=fake_fetch):
            intake.main(['issue', '11', '--file', '--push', '--reply'])
        self.assertEqual(self._git(self.bare, 'log', '--oneline', 'main'), prev_log)
        self.assertEqual(len(comments), 1)
        self.assertIn('already on the board', comments[0])

    def test_edited_issue_validation_error_dedupes_then_succeeds(self):
        comments = []
        bad_issue = {
            'number': 20, 'state': 'OPEN', 'author': {'login': 'alice'},
            'labels': [{'name': 'run'}], 'body': '### Result file\n\n### Permission\n- [ ] I ran this in my own account',
        }

        def fake_gh(*args):
            if args[:2] == ('issue', 'view') and 'comments' in args[-1]:
                return json.dumps({'comments': [{'body': c} for c in comments]})
            if args[:2] == ('issue', 'view'):
                return json.dumps(bad_issue)
            if args[:2] == ('issue', 'comment'):
                comments.append(args[args.index('--body') + 1])
                return ''
            return ''

        # First open: permission unchecked -> posts helpful hint and returns cleanly (exit 0)
        with mock.patch.object(intake, 'gh', side_effect=fake_gh):
            intake.main(['issue', '20', '--file', '--push', '--reply'])
            # Second edit without fixing error -> does not spam duplicate comment
            intake.main(['issue', '20', '--file', '--push', '--reply'])
        self.assertEqual(len(comments), 1)
        self.assertIn('Edit this issue', comments[0])

    def test_push_rebase_conflict_rebuilds_board_and_confirms(self):
        # Another clone pushes bundle1 (from alice) to origin/main concurrently before our local repo pushes bundle2 (from bob)
        other = self.d / 'other'
        subprocess.run(['git', 'clone', '-q', str(self.bare), str(other)], check=True)
        old_i, old_j = intake.HERE, judge.HERE
        intake.HERE = judge.HERE = other
        try:
            b1_bytes = self.bundle1.read_bytes()
            v1 = judge.check(self.bundle1)
            meta1 = json.dumps({'donor': 'Alice', 'identity': 'github:alice', 'issue': 1}) + '\n'
            intake.commit_and_maybe_push('issue', 1, v1, b1_bytes, 'mgb2-grid-16-47fcca715e.tgz', meta1, 'github:alice', do_push=True)
        finally:
            intake.HERE, judge.HERE = old_i, old_j

        # Now self.repo is behind origin/main and has a conflicting board.json; filing bundle2 must rebase/rebuild and push!
        b2_bytes = self.bundle2.read_bytes()
        v2 = judge.check(self.bundle2)
        meta2 = json.dumps({'donor': 'Bob', 'identity': 'github:bob', 'pr': 2}) + '\n'
        updated_v, state, says, pushed = intake.commit_and_maybe_push(
            'pr', 2, v2, b2_bytes, 'mgb2-grid-16-83c6978986.tgz', meta2, 'github:bob', do_push=True
        )
        self.assertTrue(pushed)
        self.assertEqual(state, 'confirmed')
        self.assertEqual(updated_v['verdict'], 'confirmed')
        self.assertIn('now confirmed', says)
        board = json.loads((self.repo / 'board.json').read_text())
        self.assertEqual(board['jobs']['mgb2-grid-16']['state'], 'confirmed')
        self.assertEqual(len(board['jobs']['mgb2-grid-16']['runs']), 2)


class DropboxValidation(unittest.TestCase):
    SHA = 'a' * 64

    def test_hmac_signature_format_get_and_post(self):
        secret = 'test-shared-secret-value'
        ts = 1765800000
        # Empty GET body must hash to SHA-256('') = e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
        empty_sha = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
        self.assertEqual(intake.EMPTY_SHA256, empty_sha)
        path = f'/internal/meta/mgb2-grid-16/{self.SHA}'
        hdrs = intake.sign_dropbox_request('get', path, b'', secret=secret, timestamp=ts)
        self.assertEqual(hdrs['X-RTLab-Timestamp'], str(ts))
        expected_get = hmac.new(
            secret.encode(), f'GET\n{path}\n{ts}\n{empty_sha}'.encode(), hashlib.sha256
        ).hexdigest()
        self.assertEqual(hdrs['X-RTLab-Signature'], expected_get)
        self.assertRegex(hdrs['X-RTLab-Signature'], r'^[0-9a-f]{64}$')

        # POST JSON body signs exact SHA-256 of raw UTF-8 body bytes
        body = b'{"job":"mgb2-grid-16","verdict":"unconfirmed"}'
        body_sha = hashlib.sha256(body).hexdigest()
        phdrs = intake.sign_dropbox_request('POST', '/internal/verdict', body, secret=secret, timestamp=ts)
        expected_post = hmac.new(
            secret.encode(), f'POST\n/internal/verdict\n{ts}\n{body_sha}'.encode(), hashlib.sha256
        ).hexdigest()
        self.assertEqual(phdrs['X-RTLab-Signature'], expected_post)

    def test_dropbox_base_url_validation(self):
        self.assertEqual(intake.dropbox_base_url('https://submit.craigmerry.com/'), 'https://submit.craigmerry.com')
        self.assertEqual(intake.dropbox_base_url('https://submit.craigmerry.com'), 'https://submit.craigmerry.com')
        self.assertEqual(intake.dropbox_base_url('http://127.0.0.1:8787/'), 'http://127.0.0.1:8787')
        self.assertEqual(intake.dropbox_base_url('http://localhost:8787'), 'http://localhost:8787')
        for bad in (
            '',
            'http://submit.craigmerry.com',
            'http://localhost.evil.com',
            'http://127.0.0.1.evil.com',
            'file:///etc/passwd',
            'ftp://submit.craigmerry.com',
            'https://user:pass@submit.craigmerry.com',
            'https://submit.craigmerry.com/prefix',
            'https://submit.craigmerry.com?x=1',
            'https://submit.craigmerry.com#frag',
            'https://',
        ):
            with self.assertRaises(ValueError, msg=bad):
                intake.dropbox_base_url(bad)

    def test_dropbox_id_strict_validation(self):
        self.assertEqual(intake.parse_dropbox_id(f'mgb2-grid-16/{self.SHA}'), ('mgb2-grid-16', self.SHA))
        self.assertEqual(intake.parse_dropbox_id(f'li2bh6-0gpa-q2/{self.SHA}'), ('li2bh6-0gpa-q2', self.SHA))
        for bad in (
            '',
            '123',
            f'ab/{self.SHA}',                         # job too short (<3)
            f'{"a" * 41}/{self.SHA}',                 # job too long (>40)
            f'Mgb2-grid-16/{self.SHA}',               # uppercase in job
            f'mgb2_grid/{self.SHA}',                  # underscore in job
            f'../jobs/{self.SHA}',                    # path traversal
            f'mgb2-grid-16/{self.SHA.upper()}',       # uppercase hex
            f'mgb2-grid-16/{"a" * 63}',               # short sha
            f'mgb2-grid-16/{"a" * 65}',               # long sha
            f'mgb2-grid-16/{self.SHA}\n',             # trailing newline
            f'mgb2-grid-16/{self.SHA}/extra',         # extra path segment
            'https://evil.example/mgb2-grid-16/' + self.SHA,
            'mgb2-grid-16/../../etc/passwd',
        ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                intake.parse_dropbox_id(bad)

    def test_cli_rejects_bad_dropbox_id_before_network(self):
        with mock.patch.object(intake, 'from_dropbox') as m:
            with self.assertRaises(SystemExit) as ctx:
                intake.main(['dropbox', '../etc/passwd'])
            self.assertNotEqual(ctx.exception.code, 0)
            m.assert_not_called()

    def test_dropbox_meta_validation(self):
        good = {
            'schema': 'rtlab.dropbox.v1',
            'job': 'mgb2-grid-16',
            'sha256': self.SHA,
            'donor': 'Ada Lovelace',
            'github_login': 'ada-lovelace',
            'ran_in_own_account': True,
            'license': 'CC-BY-4.0',
        }
        self.assertEqual(intake.dropbox_meta(json.dumps(good), 'mgb2-grid-16', self.SHA), ('ada-lovelace', 'Ada Lovelace'))
        anon = {**good, 'donor': ''}
        self.assertEqual(intake.dropbox_meta(json.dumps(anon), 'mgb2-grid-16', self.SHA), ('ada-lovelace', 'anonymous'))
        bad_cases = [
            {**good, 'ran_in_own_account': False},
            {**good, 'ran_in_own_account': 'true'},
            {**good, 'ran_in_own_account': 1},
            {**good, 'license': 'MIT'},
            {**good, 'job': 'mgb2-grid-24'},
            {**good, 'sha256': 'b' * 64},
            {**good, 'github_login': ''},
            {**good, 'github_login': 'bad_login'},
            {**good, 'github_login': '@ada'},
            {**good, 'github_login': 'x' * 40},
            {**good, 'github_login': 'ada\n'},
            {**good, 'donor': 'https://spam.example'},
            {**good, 'donor': '@someone'},
            {**good, 'donor': 123},
            {k: v for k, v in good.items() if k != 'donor'},
        ]
        for case in bad_cases:
            with self.assertRaises(ValueError, msg=case):
                intake.dropbox_meta(json.dumps(case), 'mgb2-grid-16', self.SHA)
        with self.assertRaises(ValueError):
            intake.dropbox_meta('[]', 'mgb2-grid-16', self.SHA)


class DropboxFlow(unittest.TestCase):
    """End-to-end offline tests against a local HMAC-verifying HTTP dropbox mock server."""

    SECRET = 'dropbox-local-test-secret-0123456789'

    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.bare = self.d / 'origin.git'
        subprocess.run(['git', 'init', '--bare', '-q', '-b', 'main', str(self.bare)], check=True)
        self.repo = self.d / 'work'
        self.repo.mkdir()
        shutil.copytree(ROOT / 'jobs', self.repo / 'jobs')
        (self.repo / 'runs').mkdir()
        (self.repo / 'README.md').write_text('seed\n')
        self.old_intake_here, self.old_judge_here = intake.HERE, judge.HERE
        intake.HERE = judge.HERE = self.repo
        self.addCleanup(setattr, intake, 'HERE', self.old_intake_here)
        self.addCleanup(setattr, judge, 'HERE', self.old_judge_here)
        judge.board()
        self._git(self.repo, 'init', '-q', '-b', 'main')
        self._git(self.repo, 'remote', 'add', 'origin', str(self.bare))
        self._git(self.repo, 'add', '.')
        self._git(self.repo, '-c', 'user.name=seed', '-c', 'user.email=seed@example.com', 'commit', '-q', '-m', 'seed')
        self._git(self.repo, 'push', '-q', '-u', 'origin', 'main')

        self.bundle1 = (ROOT / 'tests/real.tgz').read_bytes()
        self.sha1 = hashlib.sha256(self.bundle1).hexdigest()
        self.bundle2 = (ROOT / 'runs/mgb2-grid-16/mgb2-grid-16-83c6978986.tgz').read_bytes()
        self.sha2 = hashlib.sha256(self.bundle2).hexdigest()

        self.meta_store = {}
        self.bundle_store = {}
        self.verdicts = []
        self.redirect_paths = set()
        self.auth_errors = []
        self._start_server()

    def _git(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout

    def _start_server(self):
        test_case = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _verify_hmac(self, method, body):
                ts = self.headers.get('X-RTLab-Timestamp', '')
                sig = self.headers.get('X-RTLab-Signature', '')
                if not ts.isdigit() or abs(int(time.time()) - int(ts)) > 300:
                    test_case.auth_errors.append(('bad_ts', ts))
                    return False
                body_sha = hashlib.sha256(body).hexdigest()
                canonical = f'{method}\n{self.path}\n{ts}\n{body_sha}'
                expected = hmac.new(test_case.SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(sig, expected):
                    test_case.auth_errors.append(('bad_sig', self.path))
                    return False
                return True

            def do_GET(self):
                if not self._verify_hmac('GET', b''):
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path in test_case.redirect_paths:
                    self.send_response(302)
                    self.send_header('Location', 'http://127.0.0.1:1/leak')
                    self.end_headers()
                    return
                if self.path.startswith('/internal/meta/'):
                    key = self.path[len('/internal/meta/'):]
                    if key not in test_case.meta_store:
                        self.send_response(404)
                        self.end_headers()
                        return
                    data = test_case.meta_store[key]
                    if not isinstance(data, bytes):
                        data = json.dumps(data).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path.startswith('/internal/bundle/'):
                    key = self.path[len('/internal/bundle/'):]
                    if key not in test_case.bundle_store:
                        self.send_response(404)
                        self.end_headers()
                        return
                    data = test_case.bundle_store[key]
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/gzip')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length)
                if not self._verify_hmac('POST', body):
                    self.send_response(401)
                    self.end_headers()
                    return
                if self.path == '/internal/verdict':
                    payload = json.loads(body.decode('utf-8'))
                    test_case.verdicts.append(payload)
                    resp = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return
                self.send_response(404)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base_url = f'http://127.0.0.1:{self.server.server_address[1]}'
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _put_upload(self, job, sha, raw_bytes, login='alice', donor='Alice', **overrides):
        key = f'{job}/{sha}'
        meta = {
            'schema': 'rtlab.dropbox.v1',
            'job': job,
            'sha256': sha,
            'bytes': len(raw_bytes),
            'filename': f'{job}-{sha[:10]}.tgz',
            'donor': donor,
            'identity': f'github:{login}',
            'github_login': login,
            'ran_in_own_account': True,
            'license': 'CC-BY-4.0',
            'status': 'queued',
            'verdict': None,
            **overrides,
        }
        self.meta_store[key] = meta
        self.bundle_store[key] = raw_bytes
        return key

    def _env(self, **extra):
        return {
            'DROPBOX_BASE_URL': self.base_url + '/',
            'DROPBOX_SHARED_SECRET': self.SECRET,
            **extra,
        }

    def test_from_dropbox_and_post_verdict_roundtrip_and_sha_mismatch(self):
        key = self._put_upload('mgb2-grid-16', self.sha1, self.bundle1, login='alice', donor='Alice')
        tmp = self.d / 'tmp1'
        tmp.mkdir()
        login, name = intake.from_dropbox(key, tmp, base_url=self.base_url, secret=self.SECRET)
        self.assertEqual((login, name), ('alice', 'Alice'))
        self.assertEqual((tmp / 'bundle.tgz').read_bytes(), self.bundle1)
        self.assertEqual(self.auth_errors, [])

        # post_verdict signs and delivers exact JSON schema
        intake.post_verdict(
            'mgb2-grid-16', self.sha1, 'unconfirmed', 'needs a second run',
            f'mgb2-grid-16-{self.sha1[:10]}.tgz', 'Accepted!', True,
            base_url=self.base_url, secret=self.SECRET,
        )
        self.assertEqual(len(self.verdicts), 1)
        self.assertEqual(self.verdicts[0], {
            'job': 'mgb2-grid-16',
            'sha256': self.sha1,
            'verdict': 'unconfirmed',
            'job_state': 'needs a second run',
            'filed': f'mgb2-grid-16-{self.sha1[:10]}.tgz',
            'summary': 'Accepted!',
            'r2_public': True,
        })

        # Tampered bundle bytes failing SHA-256 verification are refused immediately
        bad_key = self._put_upload('mgb2-grid-16', self.sha1, self.bundle2, login='alice', donor='Alice')
        tmp2 = self.d / 'tmp2'
        tmp2.mkdir()
        with self.assertRaisesRegex(ValueError, 'sha256 mismatch'):
            intake.from_dropbox(bad_key, tmp2, base_url=self.base_url, secret=self.SECRET)
        self.assertFalse((tmp2 / 'bundle.tgz').exists())

    def test_from_dropbox_refuses_oversized_meta_and_redirects(self):
        key = f'mgb2-grid-16/{self.sha1}'
        self.meta_store[key] = b'{' + b' ' * 9000 + b'}'
        self.bundle_store[key] = self.bundle1
        tmp = self.d / 'tmp_big'
        tmp.mkdir()
        with self.assertRaisesRegex(ValueError, '8192'):
            intake.from_dropbox(key, tmp, base_url=self.base_url, secret=self.SECRET)

        self.redirect_paths.add(f'/internal/meta/{key}')
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            intake.from_dropbox(key, tmp, base_url=self.base_url, secret=self.SECRET)
        self.assertEqual(ctx.exception.code, 302)

    def test_end_to_end_dropbox_file_push_reply_confirm_lab_idempotency_and_duplicate(self):
        key1 = self._put_upload('mgb2-grid-16', self.sha1, self.bundle1, login='craigm26', donor='Craig')
        key2 = self._put_upload('mgb2-grid-16', self.sha2, self.bundle2, login='bob', donor='Bob')

        with mock.patch.dict(os.environ, self._env(RTLAB_R2_PUBLIC_URL='https://submit.craigmerry.com/'), clear=False):
            # 1. Dry run: judges without filing, pushing, or posting verdict
            intake.main(['dropbox', key1])
            self.assertEqual(len(self.verdicts), 0)
            self.assertFalse((self.repo / 'runs/mgb2-grid-16' / f'mgb2-grid-16-{self.sha1[:10]}.tgz').exists())

            # 2. First run from lab account (craigm26 -> rtlab-lab / LAB_NAME), filed + pushed + verdict posted
            intake.main(['dropbox', key1, '--file', '--push', '--reply'])
            filed1 = f'mgb2-grid-16-{self.sha1[:10]}.tgz'
            self.assertTrue((self.repo / 'runs/mgb2-grid-16' / filed1).exists())
            meta1 = json.loads((self.repo / 'runs/mgb2-grid-16' / filed1).with_suffix('.json').read_text())
            self.assertEqual(meta1['donor'], intake.LAB_NAME)
            self.assertEqual(meta1['identity'], 'rtlab-lab')
            self.assertEqual(meta1['dropbox'], key1)
            self.assertEqual(meta1['source'], 'dropbox')
            self.assertEqual(meta1['dropbox_sha256'], self.sha1)
            self.assertEqual(meta1['bundle_url'], f'https://submit.craigmerry.com/bundles/mgb2-grid-16/{self.sha1}.tgz')
            self.assertEqual(len(self.verdicts), 1)
            self.assertEqual(self.verdicts[0]['verdict'], 'unconfirmed')
            self.assertEqual(self.verdicts[0]['job_state'], 'needs a second run')
            self.assertEqual(self.verdicts[0]['filed'], filed1)
            self.assertTrue(self.verdicts[0]['r2_public'])
            self.assertIn('0.002', self.verdicts[0]['summary'])
            remote_log = self._git(self.bare, 'log', '--oneline', 'main')
            self.assertIn(f'Run from dropbox mgb2-grid-16/{self.sha1[:10]}: mgb2-grid-16, unconfirmed', remote_log)

            # 3. Idempotent re-run of exact same dropbox id -> no new commit, no extra verdict
            intake.main(['dropbox', key1, '--file', '--push', '--reply'])
            self.assertEqual(self._git(self.bare, 'log', '--oneline', 'main'), remote_log)
            self.assertEqual(len(self.verdicts), 1)

            # 4. Second independent donor confirms the job!
            intake.main(['dropbox', key2, '--file', '--push', '--reply'])
            filed2 = f'mgb2-grid-16-{self.sha2[:10]}.tgz'
            meta2 = json.loads((self.repo / 'runs/mgb2-grid-16' / filed2).with_suffix('.json').read_text())
            self.assertEqual(meta2['donor'], 'Bob')
            self.assertEqual(meta2['identity'], 'github:bob')
            self.assertEqual(meta2['source'], 'dropbox')
            self.assertEqual(len(self.verdicts), 2)
            self.assertEqual(self.verdicts[1]['verdict'], 'confirmed')
            self.assertEqual(self.verdicts[1]['job_state'], 'confirmed')
            self.assertEqual(self.verdicts[1]['filed'], filed2)
            self.assertTrue(self.verdicts[1]['r2_public'])
            board = json.loads((self.repo / 'board.json').read_text())
            self.assertEqual(board['jobs']['mgb2-grid-16']['state'], 'confirmed')

            # 5. Bundle job mismatch (dropbox says mgb2-grid-24, bundle contains mgb2-grid-16) -> rejected, not filed!
            wrong_job_key = self._put_upload('mgb2-grid-24', self.sha1, self.bundle1, login='carol', donor='Carol')
            intake.main(['dropbox', wrong_job_key, '--file', '--push', '--reply'])
            self.assertEqual(len(self.verdicts), 3)
            self.assertEqual(self.verdicts[2]['job'], 'mgb2-grid-24')
            self.assertEqual(self.verdicts[2]['verdict'], 'rejected')
            self.assertIsNone(self.verdicts[2]['filed'])
            self.assertFalse(self.verdicts[2]['r2_public'])
            self.assertIn('does not match dropbox job', self.verdicts[2]['summary'])
            self.assertFalse((self.repo / 'runs/mgb2-grid-24').exists())

        self.assertEqual(self.auth_errors, [])

    def test_dropbox_duplicate_of_existing_issue_run_posts_rejected_verdict(self):
        # Pre-file bundle1 as if from issue #10
        v1 = judge.check(ROOT / 'tests/real.tgz')
        filed1 = f'mgb2-grid-16-{self.sha1[:10]}.tgz'
        meta_json = json.dumps({'donor': 'Alice', 'identity': 'github:alice', 'issue': 10}) + '\n'
        intake.commit_and_maybe_push('issue', 10, v1, self.bundle1, filed1, meta_json, 'github:alice', do_push=True)
        prev_log = self._git(self.bare, 'log', '--oneline', 'main')

        key = self._put_upload('mgb2-grid-16', self.sha1, self.bundle1, login='bob', donor='Bob')
        with mock.patch.dict(os.environ, self._env(), clear=False):
            intake.main(['dropbox', key, '--file', '--push', '--reply'])
        self.assertEqual(self._git(self.bare, 'log', '--oneline', 'main'), prev_log)
        self.assertEqual(len(self.verdicts), 1)
        self.assertEqual(self.verdicts[0]['verdict'], 'rejected')
        self.assertIsNone(self.verdicts[0]['filed'])
        self.assertFalse(self.verdicts[0]['r2_public'])
        self.assertIn('already on the board', self.verdicts[0]['summary'])

    def test_dropbox_sha_mismatch_with_reply_posts_rejected_verdict(self):
        bad_key = self._put_upload('mgb2-grid-16', self.sha1, self.bundle2, login='eve', donor='Eve')
        with mock.patch.dict(os.environ, self._env(), clear=False):
            intake.main(['dropbox', bad_key, '--file', '--reply'])
        self.assertEqual(len(self.verdicts), 1)
        self.assertEqual(self.verdicts[0]['verdict'], 'rejected')
        self.assertIsNone(self.verdicts[0]['filed'])
        self.assertFalse(self.verdicts[0]['r2_public'])
        self.assertIn('sha256 mismatch', self.verdicts[0]['summary'])


if __name__ == '__main__':
    unittest.main()


class DropboxUserAgent(unittest.TestCase):
    """Cloudflare's Browser Integrity Check refuses Python's default user agent with 403."""

    def test_dropbox_requests_never_send_python_urllib(self):
        import intake
        for base in ('https://submit.craigmerry.com', 'http://127.0.0.1:8787'):
            headers = dict(intake._dropbox_opener(base).addheaders)
            self.assertEqual(headers.get('User-Agent'), intake.DROPBOX_USER_AGENT)
            self.assertFalse(any('python-urllib' in v.lower() for v in headers.values()))
