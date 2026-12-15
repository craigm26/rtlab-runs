"""Validate GitHub Actions workflows and issue templates (stdlib-only, plus PyYAML when installed)."""
import os, re, subprocess, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
GH = ROOT / '.github'


class WorkflowsAndTemplates(unittest.TestCase):
    def _load_yaml_if_available(self, path):
        try:
            import yaml
        except ImportError:
            return None
        data = yaml.safe_load(path.read_text())
        self.assertIsInstance(data, dict, f'{path} did not parse to a YAML mapping')
        return data

    def test_ci_workflow(self):
        p = GH / 'workflows/ci.yml'
        self.assertTrue(p.exists())
        text = p.read_text()
        self.assertIn('python3 -m unittest discover -s tests', text)
        self.assertIn('contents: read', text)
        d = self._load_yaml_if_available(p)
        if d is not None:
            triggers = d.get('on', d.get(True))
            self.assertIn('push', triggers)
            self.assertIn('pull_request', triggers)

    def test_intake_workflow_security_invariants(self):
        p = GH / 'workflows/intake.yml'
        self.assertTrue(p.exists())
        text = p.read_text()
        # Triggers
        self.assertIn('pull_request_target:', text)
        self.assertIn('workflow_dispatch:', text)
        self.assertIn('issues:', text)
        # Concurrency locking without cancelling in-flight pushes
        self.assertIn('concurrency:', text)
        self.assertIn('cancel-in-progress: false', text)
        # CRITICAL SECURITY INVARIANT: NEVER check out untrusted PR head code
        self.assertIn('ref: main', text)
        for forbidden in ('pull_request.head', 'github.head_ref', 'head.sha', 'head.ref'):
            self.assertNotIn(forbidden, text, f'intake.yml must never reference {forbidden}')
        # CRITICAL SECURITY INVARIANT: NEVER interpolate untrusted PR/issue text in shell run:
        for forbidden in ('pull_request.title', 'pull_request.body', 'issue.title', 'issue.body', 'user.login', 'actor'):
            self.assertNotIn(forbidden, text, f'intake.yml must never interpolate untrusted {forbidden}')
        # Calls trusted intake.py with --file --push --reply
        self.assertIn('python3 intake.py', text)
        self.assertIn('--file --push --reply', text)
        d = self._load_yaml_if_available(p)
        if d is not None:
            triggers = d.get('on', d.get(True))
            self.assertEqual(set(triggers['pull_request_target']['types']), {'opened', 'reopened', 'synchronize'})
            self.assertEqual(triggers['pull_request_target']['paths'], ['runs/**'])
            self.assertTrue({'opened', 'edited'}.issubset(set(triggers['issues']['types'])))
            self.assertIn('workflow_dispatch', triggers)
            self.assertFalse(d['concurrency']['cancel-in-progress'])

    def test_intake_workflow_dropbox_dispatch_and_shell_validation(self):
        p = GH / 'workflows/intake.yml'
        text = p.read_text()
        self.assertIn('- dropbox', text)
        self.assertIn('Issue/PR number, or dropbox <job>/<sha256> id', text)
        self.assertIn('DROPBOX_BASE_URL: ${{ vars.DROPBOX_BASE_URL }}', text)
        self.assertIn('DROPBOX_SHARED_SECRET: ${{ secrets.DROPBOX_SHARED_SECRET }}', text)
        self.assertIn('^[a-z0-9-]{3,40}/[0-9a-f]{64}$', text)
        self.assertIn('^[0-9]+$', text)

        d = self._load_yaml_if_available(p)
        if d is not None:
            triggers = d.get('on', d.get(True))
            inputs = triggers['workflow_dispatch']['inputs']
            self.assertEqual(inputs['kind']['options'], ['issue', 'pr', 'dropbox'])
            self.assertIn('dropbox <job>/<sha256>', inputs['number']['description'])
            steps = d['jobs']['intake']['steps']
            intake_step = next(s for s in steps if s.get('name') == 'Run safe intake')
            self.assertEqual(intake_step['env']['DROPBOX_BASE_URL'], '${{ vars.DROPBOX_BASE_URL }}')
            self.assertEqual(intake_step['env']['DROPBOX_SHARED_SECRET'], '${{ secrets.DROPBOX_SHARED_SECRET }}')
            script = intake_step['run']
        else:
            m = re.search(r'run:\s*\|\n((?:          .*\n?)+)', text)
            self.assertIsNotNone(m)
            script = '\n'.join(line[10:] for line in m.group(1).splitlines())

        # Execute the real shell validation block in bash with python3 invocation replaced by an echo probe.
        self.assertIn('python3 intake.py "$kind" "$number" "${flags[@]}"', script)
        probe_script = script.replace(
            'python3 intake.py "$kind" "$number" "${flags[@]}"',
            'printf "%s|%s|%s\\n" "$kind" "$number" "${flags[*]}"',
        )

        def run_dispatch(kind, number, dry_run='false'):
            env = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'EVENT_NAME': 'workflow_dispatch',
                'ISSUE_NUMBER': '',
                'PR_NUMBER': '',
                'DISPATCH_KIND': kind,
                'DISPATCH_NUMBER': number,
                'DISPATCH_DRY_RUN': dry_run,
            }
            return subprocess.run(['bash', '-c', probe_script], env=env, capture_output=True, text=True)

        valid_id = 'mgb2-grid-16/' + 'a' * 64
        r = run_dispatch('dropbox', valid_id)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f'dropbox|{valid_id}|--file --push --reply')

        r_dry = run_dispatch('dropbox', valid_id, dry_run='true')
        self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
        self.assertEqual(r_dry.stdout.strip(), f'dropbox|{valid_id}|')

        r_issue = run_dispatch('issue', '42')
        self.assertEqual(r_issue.returncode, 0, r_issue.stderr)
        self.assertEqual(r_issue.stdout.strip(), 'issue|42|--file --push --reply')

        r_pr = run_dispatch('pr', '7')
        self.assertEqual(r_pr.returncode, 0, r_pr.stderr)
        self.assertEqual(r_pr.stdout.strip(), 'pr|7|--file --push --reply')

        for bad_kind, bad_num in (
            ('dropbox', '42'),
            ('dropbox', '../etc/passwd'),
            ('dropbox', 'mgb2-grid-16/' + 'A' * 64),
            ('dropbox', 'MGB2-grid-16/' + 'a' * 64),
            ('dropbox', 'mgb2-grid-16/' + 'a' * 63),
            ('dropbox', 'mgb2-grid-16/' + 'a' * 64 + ';id'),
            ('dropbox', 'mgb2-grid-16/$(id)'),
            ('dropbox', 'https://evil.example/' + 'a' * 64),
            ('issue', valid_id),
            ('issue', '42;id'),
            ('pr', '../1'),
            ('other', '42'),
        ):
            res = run_dispatch(bad_kind, bad_num)
            self.assertNotEqual(res.returncode, 0, f'should reject ({bad_kind!r}, {bad_num!r}), got: {res.stdout!r}')

    def test_critique_template_has_documented_fields(self):
        p = GH / 'ISSUE_TEMPLATE/critique.yml'
        text = p.read_text()
        self.assertIn('Checked by a person before filing', text)
        self.assertIn('Credit by name', text)
        d = self._load_yaml_if_available(p)
        if d is not None:
            by_label = {item['attributes']['label']: item for item in d['body'] if 'label' in item.get('attributes', {})}
            self.assertIn('Checked by a person before filing', by_label)
            self.assertEqual(by_label['Checked by a person before filing']['type'], 'dropdown')
            self.assertEqual(by_label['Checked by a person before filing']['attributes']['options'], ['Yes', 'No'])
            self.assertIn('Credit by name', by_label)
            self.assertIn(by_label['Credit by name']['type'], ('input', 'dropdown'))

    def test_propose_job_template(self):
        p = GH / 'ISSUE_TEMPLATE/propose-job.yml'
        self.assertTrue(p.exists())
        text = p.read_text()
        for expected in ('DOI', 'Alexandria', 'CIF', 'question', 'pass/fail', 'tolerance', 'published'):
            self.assertRegex(text, re.compile(expected, re.I))
        d = self._load_yaml_if_available(p)
        if d is not None:
            self.assertIn('body', d)
            types = {item['type'] for item in d['body']}
            self.assertIn('checkboxes', types)
            checks = [item for item in d['body'] if item['type'] == 'checkboxes']
            self.assertTrue(any(opt.get('required') for c in checks for opt in c['attributes']['options']))

    def test_submit_run_template(self):
        p = GH / 'ISSUE_TEMPLATE/submit-run.yml'
        self.assertTrue(p.exists())
        text = p.read_text()
        for expected in ('Result file', 'Name for the board', 'I ran this in my own account', 'CC BY 4.0'):
            self.assertIn(expected, text)
        d = self._load_yaml_if_available(p)
        if d is not None:
            self.assertIn('body', d)
            ids = [item.get('id') for item in d['body'] if 'id' in item]
            self.assertEqual(ids, ['file', 'name', 'ok'])

    def test_public_benefit_mission_wording(self):
        docs = [
            ROOT / 'README.md',
            ROOT / 'CONTRIBUTING.md',
            ROOT / 'AGENTS.md',
            ROOT / 'make_notebooks.py',
            GH / 'ISSUE_TEMPLATE/submit-run.yml',
            GH / 'ISSUE_TEMPLATE/propose-job.yml',
            *sorted((ROOT / 'notebooks').glob('*.ipynb')),
        ]
        for path in docs:
            text = re.sub(r'\s+', ' ', path.read_text().replace('**', ''))
            self.assertNotRegex(text, re.compile(r'earns money|humanitarian relief', re.I), f'stale mission wording in {path}')
            self.assertRegex(text, re.compile(r'development and licensing', re.I), f'missing development/licensing mission in {path}')
            self.assertRegex(text, re.compile(r'humanitarian', re.I), f'missing humanitarian funds in {path}')
            self.assertRegex(text, re.compile(r'physical-world \(environmental\) funds', re.I), f'missing environmental funds in {path}')
            self.assertRegex(text, re.compile(r'Donors are not paid and the lab takes no payments', re.I), f'missing no-payments line in {path}')
            self.assertRegex(text, re.compile(r'No room-temperature superconductor is claimed as found', re.I), f'missing scientific honesty line in {path}')


if __name__ == '__main__':
    unittest.main()
