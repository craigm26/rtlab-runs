"""Issue, pull request, idempotency, and CI push-retry tests for intake.py (fully offline)."""
import json, shutil, subprocess, sys, tempfile, unittest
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


if __name__ == '__main__':
    unittest.main()
