"""Unit tests for institutional HPC/K8s/cloud infrastructure in infra/ and PARTNER_LABS.md."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / 'infra'

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(INFRA) not in sys.path:
    sys.path.insert(0, str(INFRA))

import batch_runner as br  # noqa: E402
import batch_submit_plan as bsp  # noqa: E402
import intake  # noqa: E402


def _make_repo_copy(dst: Path) -> Path:
    """Copy minimal repo files needed by batch_runner / judge into an isolated temp directory."""
    for fname in ('run.py', 'judge.py', 'board.json', 'times.json'):
        shutil.copy2(ROOT / fname, dst / fname)
    shutil.copytree(ROOT / 'jobs', dst / 'jobs')
    shutil.copytree(ROOT / 'notebooks', dst / 'notebooks')
    return dst


class BatchRunnerTests(unittest.TestCase):
    def test_deterministic_sharding_no_duplicates_and_full_coverage(self):
        board = json.loads((ROOT / 'board.json').read_text(encoding='utf-8'))
        expected_open = {
            jid for jid, entry in board['jobs'].items()
            if entry['state'] in ('open', 'needs a second run')
        }
        self.assertGreaterEqual(len(expected_open), 6)

        with tempfile.TemporaryDirectory(prefix='rtlab-shard-test-') as td:
            out_dir = Path(td)
            seen_per_shard = []
            for idx in range(3):
                rc = br.main([
                    '--repo-root', str(ROOT),
                    '--dry-run',
                    '--shard-index', str(idx),
                    '--shard-total', '3',
                    '--donor', 'State Univ HPC',
                    '--donor-org', 'state-univ-hpc',
                    '--out', str(out_dir),
                ])
                self.assertEqual(rc, 0)
                manifest = json.loads((out_dir / 'manifests' / f'shard-{idx}-of-3.json').read_text(encoding='utf-8'))
                self.assertEqual(manifest['schema'], 'rtlab.batch-manifest.v1')
                self.assertEqual(manifest['status'], 'dry_run')
                self.assertTrue(manifest['dry_run'])
                self.assertEqual(manifest['donor'], 'State Univ HPC')
                self.assertEqual(manifest['donor_org'], 'state-univ-hpc')
                self.assertEqual(manifest['license'], 'CC-BY-4.0')
                self.assertTrue(manifest['run_py']['verified'])
                self.assertIn('never self-confirm', manifest['two_institution_notice'])
                jobs = [j['job'] for j in manifest['jobs']]
                for j in manifest['jobs']:
                    self.assertTrue(j['pins_verified'])
                    self.assertTrue(j['published'])
                    self.assertEqual(j['status'], 'dry_run_ready')
                seen_per_shard.append(set(jobs))

            # Pairwise disjoint (zero duplicate assignments) and union equals all eligible jobs.
            all_seen: set[str] = set()
            for s in seen_per_shard:
                self.assertEqual(all_seen & s, set(), f'duplicate job assigned across shards: {all_seen & s}')
                all_seen |= s
            self.assertEqual(all_seen, expected_open)
            self.assertTrue((out_dir / 'batch_manifest.json').is_file())

    def test_empty_shard_handled_gracefully(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-empty-shard-') as td:
            out_dir = Path(td)
            rc = br.main([
                '--repo-root', str(ROOT),
                '--dry-run',
                '--shard-index', '9',
                '--shard-total', '10',
                '--out', str(out_dir),
            ])
            self.assertEqual(rc, 0)
            manifest = json.loads((out_dir / 'batch_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'], 'idle')
            self.assertEqual(manifest['shard']['assigned_count'], 0)
            self.assertEqual(manifest['jobs'], [])

    def test_resolve_shard_env_vars_and_bounds(self):
        self.assertEqual(
            br.resolve_shard(None, None, {'SLURM_ARRAY_TASK_ID': '2', 'SLURM_ARRAY_TASK_COUNT': '5'}),
            (2, 5, 'env:SLURM_ARRAY_TASK_ID'),
        )
        self.assertEqual(
            br.resolve_shard(None, None, {'JOB_COMPLETION_INDEX': '1', 'JOB_COMPLETION_TOTAL': '4'}),
            (1, 4, 'env:JOB_COMPLETION_INDEX'),
        )
        self.assertEqual(
            br.resolve_shard(None, None, {'AWS_BATCH_JOB_ARRAY_INDEX': '0', 'AWS_BATCH_JOB_ARRAY_SIZE': '3'}),
            (0, 3, 'env:AWS_BATCH_JOB_ARRAY_INDEX'),
        )
        for bad_idx, bad_tot in ((-1, 3), (3, 3), (0, 0), (5, 2)):
            with self.assertRaises(br.ConfigError):
                br.resolve_shard(bad_idx, bad_tot, {})

    def test_state_filtering_and_skip_donor_self_confirmation_guard(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-filter-') as td:
            tmp = _make_repo_copy(Path(td))
            custom_board = {
                'schema': 'rtlab.board.v1',
                'jobs': {
                    'mgb2-grid-16': {
                        'material': 'MgB2',
                        'state': 'confirmed',
                        'runs': [{'donor': 'Someone', 'verdict': 'confirmed'}],
                    },
                    'mgb2-grid-24': {
                        'material': 'MgB2',
                        'state': 'needs a second run',
                        'runs': [{'donor': 'State Univ HPC', 'verdict': 'unconfirmed'}],
                    },
                    'mgb2-grid-32': {
                        'material': 'MgB2',
                        'state': 'open',
                        'runs': [],
                    },
                    'mgb2-grid-40': {
                        'material': 'MgB2',
                        'state': 'disputed',
                        'runs': [],
                    },
                    'li2bh6-0gpa-q2': {
                        'material': 'Li2BH6',
                        'state': 'confirmed unstable',
                        'runs': [],
                    },
                },
            }
            board_path = tmp / 'board.json'
            board_path.write_text(json.dumps(custom_board), encoding='utf-8')
            eligible = br.select_eligible_jobs(
                custom_board,
                tmp,
                allowed_states={'open', 'needs a second run'},
                skip_donors=['State Univ HPC'],
            )
            # confirmed, confirmed unstable, disputed, and State Univ HPC's own run are all excluded.
            self.assertEqual([e['id'] for e in eligible], ['mgb2-grid-32'])

    def test_frozen_plan_prevents_mid_array_shard_drift(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-plan-') as td:
            tmp = _make_repo_copy(Path(td))
            plan_path = tmp / 'shard_plan.json'
            rc = br.main([
                '--repo-root', str(tmp),
                '--shard-total', '3',
                '--write-plan', str(plan_path),
            ])
            self.assertEqual(rc, 0)
            plan = json.loads(plan_path.read_text(encoding='utf-8'))
            self.assertEqual(plan['schema'], 'rtlab.shard-plan.v1')
            self.assertEqual(plan['shard_total'], 3)
            self.assertEqual(len(plan['jobs']), 6)

            # Mutate board.json to simulate another institution confirming a job mid-array.
            board = json.loads((tmp / 'board.json').read_text(encoding='utf-8'))
            board['jobs']['mgb2-grid-16']['state'] = 'confirmed'
            (tmp / 'board.json').write_text(json.dumps(board), encoding='utf-8')

            out_dir = tmp / 'out'
            assigned_all = []
            for idx in range(3):
                rc = br.main([
                    '--repo-root', str(tmp),
                    '--manifest', str(plan_path),
                    '--dry-run',
                    '--shard-index', str(idx),
                    '--out', str(out_dir),
                ])
                self.assertEqual(rc, 0)
                m = json.loads((out_dir / 'manifests' / f'shard-{idx}-of-3.json').read_text(encoding='utf-8'))
                assigned_all.append({j['job'] for j in m['jobs']})

            self.assertEqual(len(set().union(*assigned_all)), 6)
            self.assertEqual(sum(len(s) for s in assigned_all), 6)

            # Conflicting --shard-total against frozen plan must fail closed.
            rc_bad = br.main([
                '--repo-root', str(tmp),
                '--manifest', str(plan_path),
                '--dry-run',
                '--shard-index', '0',
                '--shard-total', '4',
            ])
            self.assertEqual(rc_bad, 2)

    def test_sha256_verification_fails_closed_on_tampered_run_or_job(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-tamper-run-') as td:
            tmp = _make_repo_copy(Path(td))
            (tmp / 'run.py').write_text((tmp / 'run.py').read_text(encoding='utf-8') + '\n# tampered\n', encoding='utf-8')
            rc = br.main([
                '--repo-root', str(tmp),
                '--dry-run',
                '--jobs', 'mgb2-grid-16',
            ])
            self.assertEqual(rc, 2)

        with tempfile.TemporaryDirectory(prefix='rtlab-tamper-job-') as td:
            tmp = _make_repo_copy(Path(td))
            jf = tmp / 'jobs' / 'mgb2-grid-16.json'
            jf.write_text(jf.read_text(encoding='utf-8') + ' ', encoding='utf-8')
            rc = br.main([
                '--repo-root', str(tmp),
                '--dry-run',
                '--jobs', 'mgb2-grid-16',
            ])
            self.assertEqual(rc, 2)

        # Wrong --run-sha256 must fail even on an empty shard.
        rc_empty_bad = br.main([
            '--repo-root', str(ROOT),
            '--dry-run',
            '--shard-index', '9',
            '--shard-total', '10',
            '--run-sha256', '0' * 64,
        ])
        self.assertEqual(rc_empty_bad, 2)

    def test_unpinned_and_unpublished_jobs_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-unpinned-') as td:
            tmp = _make_repo_copy(Path(td))
            (tmp / 'notebooks' / 'mgb2-grid-16.ipynb').unlink()
            # Without notebook or --pins, fail closed by default.
            rc = br.main(['--repo-root', str(tmp), '--dry-run', '--jobs', 'mgb2-grid-16'])
            self.assertEqual(rc, 2)
            # Explicit --allow-unpinned permits local dev dry-run.
            rc_allow = br.main([
                '--repo-root', str(tmp), '--dry-run', '--jobs', 'mgb2-grid-16', '--allow-unpinned',
            ])
            self.assertEqual(rc_allow, 0)

            # Unpublished job must be refused even with --allow-unpinned.
            jf = tmp / 'jobs' / 'mgb2-grid-16.json'
            data = json.loads(jf.read_text(encoding='utf-8'))
            data['published'] = False
            jf.write_text(json.dumps(data), encoding='utf-8')
            rc_unpub = br.main([
                '--repo-root', str(tmp), '--dry-run', '--jobs', 'mgb2-grid-16', '--allow-unpinned',
            ])
            self.assertEqual(rc_unpub, 2)

    def test_mocked_execution_writes_verified_bundle_and_intake_compatible_sidecar(self):
        real_tgz = ROOT / 'tests' / 'real.tgz'
        self.assertTrue(real_tgz.is_file())
        real_sha = br.sha256_file(real_tgz)

        with tempfile.TemporaryDirectory(prefix='rtlab-exec-') as td:
            tmp = _make_repo_copy(Path(td))
            # Keep real run.py helpers (KEEP/STEPS/inputs used by judge.py) and override only CLI main().
            orig_run = (tmp / 'run.py').read_text(encoding='utf-8')
            stub_tail = (
                '\n# Test override for CLI execution only (keeps KEEP/STEPS/inputs intact for judge.py)\n'
                'def _test_main(jobfile, out):\n'
                '    import shutil\n'
                '    out_p = Path(out)\n'
                '    out_p.mkdir(parents=True, exist_ok=True)\n'
                f'    shutil.copy2(Path({str(real_tgz)!r}), out_p / "mgb2-grid-16-{real_sha[:10]}.tgz")\n'
                "if __name__ == '__main__':\n"
                '    _test_main(*sys.argv[1:3])\n'
            )
            marker = "if __name__ == '__main__':"
            patched_run = orig_run.split(marker)[0] + stub_tail
            (tmp / 'run.py').write_text(patched_run, encoding='utf-8')
            pins_file = tmp / 'pins.json'
            pins_file.write_text(json.dumps({
                'run.py': br.sha256_file(tmp / 'run.py'),
                'jobs/mgb2-grid-16.json': br.sha256_file(tmp / 'jobs' / 'mgb2-grid-16.json'),
            }), encoding='utf-8')
            out_dir = tmp / 'out'
            scratch_dir = tmp / 'scratch'

            rc = br.main([
                '--repo-root', str(tmp),
                '--pins', str(pins_file),
                '--jobs', 'mgb2-grid-16',
                '--donor', 'Partner HPC Lab',
                '--donor-org', 'partner-hpc-lab',
                '--np', '4',
                '--scratch', str(scratch_dir),
                '--out', str(out_dir),
            ])
            self.assertEqual(rc, 0)

            manifest = json.loads((out_dir / 'batch_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'], 'ok')
            self.assertEqual(len(manifest['jobs']), 1)
            rec = manifest['jobs'][0]
            self.assertEqual(rec['status'], 'verified')
            self.assertEqual(rec['bundle_sha256'], real_sha)
            self.assertEqual(rec['judge_verdict']['verdict'], 'unconfirmed')

            bundle_path = out_dir / rec['bundle']
            sidecar_path = out_dir / rec['sidecar']
            self.assertTrue(bundle_path.is_file())
            self.assertTrue(sidecar_path.is_file())
            # Sidecar MUST pass RT Lab's real intake.pr_meta() validator unchanged.
            sidecar_text = sidecar_path.read_text(encoding='utf-8')
            self.assertEqual(intake.pr_meta(sidecar_text), 'Partner HPC Lab')
            self.assertEqual(json.loads(sidecar_text)['donor_org'], 'partner-hpc-lab')

    def test_mocked_execution_flags_judge_rejected_bundle(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-exec-bad-') as td:
            tmp = _make_repo_copy(Path(td))
            orig_run = (tmp / 'run.py').read_text(encoding='utf-8')
            stub_tail = (
                '\ndef _test_main(jobfile, out):\n'
                '    out_p = Path(out)\n'
                '    out_p.mkdir(parents=True, exist_ok=True)\n'
                '    (out_p / "mgb2-grid-16-deadbeef00.tgz").write_bytes(b"not a real gzip tarball")\n'
                "if __name__ == '__main__':\n"
                '    _test_main(*sys.argv[1:3])\n'
            )
            patched_run = orig_run.split("if __name__ == '__main__':")[0] + stub_tail
            (tmp / 'run.py').write_text(patched_run, encoding='utf-8')
            pins_file = tmp / 'pins.json'
            pins_file.write_text(json.dumps({
                'run.py': br.sha256_file(tmp / 'run.py'),
                'jobs/mgb2-grid-16.json': br.sha256_file(tmp / 'jobs' / 'mgb2-grid-16.json'),
            }), encoding='utf-8')
            out_dir = tmp / 'out'

            rc = br.main([
                '--repo-root', str(tmp),
                '--pins', str(pins_file),
                '--jobs', 'mgb2-grid-16',
                '--out', str(out_dir),
            ])
            self.assertEqual(rc, 1)
            manifest = json.loads((out_dir / 'batch_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['status'], 'partial_or_failed')
            self.assertEqual(manifest['jobs'][0]['status'], 'rejected')
            self.assertEqual(manifest['jobs'][0]['judge_verdict']['verdict'], 'rejected')
            self.assertTrue(manifest['jobs'][0]['bundle'].startswith('rejected/'))
            self.assertIsNone(manifest['jobs'][0]['sidecar'])
            self.assertFalse((out_dir / 'runs').exists())

    def test_donor_and_org_validation(self):
        self.assertEqual(br.validate_board_name('  State Univ HPC  '), 'State Univ HPC')
        self.assertEqual(br.validate_board_name(''), '')
        for bad in ('https://evil.example', '@mention', 'x' * 41, 'bad<tag>'):
            with self.assertRaises(br.ConfigError):
                br.validate_board_name(bad)
        self.assertEqual(br.validate_donor_org('Univ-A_HPC.01'), 'univ-a_hpc.01')
        for bad_org in ('a', '../etc', 'has space', '-leading-dash'):
            with self.assertRaises(br.ConfigError):
                br.validate_donor_org(bad_org)


class BatchSubmitPlanTests(unittest.TestCase):
    def test_handoff_plan_validates_real_and_unstable_and_dedupes_intra_org_jobs(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-handoff-') as td:
            out_dir = Path(td)
            # Two verified distinct jobs (stable mgb2 + unstable crystal).
            d1 = out_dir / 'runs' / 'mgb2-grid-16'
            d2 = out_dir / 'runs' / 'li2bh6-0gpa-q2'
            d1.mkdir(parents=True)
            d2.mkdir(parents=True)
            sidecar = json.dumps({
                'donor': 'Partner HPC',
                'donor_org': 'partner-hpc',
                'ran_in_own_account': True,
                'license': 'CC-BY-4.0',
            })
            shutil.copy2(ROOT / 'tests' / 'real.tgz', d1 / 'mgb2-grid-16-47fcca715e.tgz')
            (d1 / 'mgb2-grid-16-47fcca715e.json').write_text(sidecar, encoding='utf-8')
            shutil.copy2(ROOT / 'tests' / 'unstable.tgz', d2 / 'li2bh6-0gpa-q2-unstable.tgz')
            (d2 / 'li2bh6-0gpa-q2-unstable.json').write_text(sidecar, encoding='utf-8')

            rc = bsp.main([str(out_dir), '--repo-root', str(ROOT)])
            self.assertEqual(rc, 0)
            plan = json.loads((out_dir / 'bulk_handoff_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(plan['schema'], 'rtlab.bulk-handoff.v1')
            self.assertEqual(plan['summary']['verified_ready'], 2)
            self.assertEqual(plan['summary']['rejected_or_skipped'], 0)
            self.assertEqual(plan['donor_org'], 'partner-hpc')
            self.assertEqual(plan['recommended_route'], 'pr-or-dropbox')

            # Add a second independent bundle for the SAME job inside the same institutional batch:
            # batch_submit_plan must flag/skip it to prevent intra-institution duplication.
            second_real = ROOT / 'runs' / 'mgb2-grid-16' / 'mgb2-grid-16-83c6978986.tgz'
            self.assertTrue(second_real.is_file())
            shutil.copy2(second_real, d1 / 'mgb2-grid-16-83c6978986.tgz')
            (d1 / 'mgb2-grid-16-83c6978986.json').write_text(sidecar, encoding='utf-8')

            rc_dup = bsp.main([str(out_dir), '--repo-root', str(ROOT)])
            self.assertEqual(rc_dup, 1)
            plan_dup = json.loads((out_dir / 'bulk_handoff_manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(plan_dup['summary']['verified_ready'], 2)
            self.assertEqual(plan_dup['summary']['duplicate_jobs_removed'], 1)

    def test_collect_shard_manifests_does_not_double_count_root_manifest(self):
        with tempfile.TemporaryDirectory(prefix='rtlab-manifest-count-') as td:
            out_dir = Path(td)
            for idx in range(3):
                rc = br.main([
                    '--repo-root', str(ROOT),
                    '--dry-run',
                    '--shard-index', str(idx),
                    '--shard-total', '3',
                    '--out', str(out_dir),
                ])
                self.assertEqual(rc, 0)
            # Both manifests/shard-{0,1,2}-of-3.json AND root batch_manifest.json exist;
            # collect_shard_manifests must report 3 (not 4).
            self.assertTrue((out_dir / 'batch_manifest.json').is_file())
            plan = bsp.build_handoff_plan(out_dir, ROOT, run_judge=False)
            self.assertEqual(plan['summary']['shard_manifests_found'], 3)

            # Removing manifests/ falls back cleanly to root batch_manifest.json -> 1.
            shutil.rmtree(out_dir / 'manifests')
            plan_root_only = bsp.build_handoff_plan(out_dir, ROOT, run_judge=False)
            self.assertEqual(plan_root_only['summary']['shard_manifests_found'], 1)


class InfraTemplatesTests(unittest.TestCase):
    def _load_yaml_if_available(self, path: Path):
        try:
            import yaml
        except ImportError:
            return None
        return yaml.safe_load(path.read_text(encoding='utf-8'))

    def test_k8s_indexed_job_manifest(self):
        p = INFRA / 'k8s' / 'rtlab-job.yaml'
        self.assertTrue(p.is_file())
        text = p.read_text(encoding='utf-8')
        for token in (
            'apiVersion: batch/v1',
            'kind: Job',
            'completionMode: Indexed',
            'JOB_COMPLETION_INDEX',
            'OMP_NUM_THREADS',
            'batch_runner.py',
            '/out',
            '/scratch',
        ):
            self.assertIn(token, text)
        self.assertNotIn('nvidia.com/gpu', text)

        doc = self._load_yaml_if_available(p)
        if doc is not None:
            self.assertEqual(doc['apiVersion'], 'batch/v1')
            self.assertEqual(doc['kind'], 'Job')
            spec = doc['spec']
            self.assertEqual(spec['completionMode'], 'Indexed')
            self.assertGreaterEqual(int(spec['completions']), 1)
            pod_spec = spec['template']['spec']
            self.assertEqual(pod_spec['restartPolicy'], 'Never')
            self.assertTrue(pod_spec['securityContext']['runAsNonRoot'])
            containers = pod_spec['containers']
            self.assertEqual(len(containers), 1)
            c = containers[0]
            env_map = {e['name']: e for e in c['env']}
            self.assertIn('JOB_COMPLETION_INDEX', env_map)
            self.assertEqual(env_map['OMP_NUM_THREADS']['value'], '1')
            self.assertIn('cpu', c['resources']['requests'])
            self.assertIn('memory', c['resources']['requests'])
            self.assertIn('cpu', c['resources']['limits'])
            self.assertIn('memory', c['resources']['limits'])
            mounts = {m['mountPath'] for m in c['volumeMounts']}
            self.assertTrue({'/out', '/scratch'}.issubset(mounts))

    def test_slurm_sbatch_syntax_invariants_and_dry_run_execution(self):
        p = INFRA / 'slurm' / 'rtlab_array.sbatch'
        self.assertTrue(p.is_file())
        text = p.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('#!/usr/bin/env bash\n'))
        for expected in (
            '#SBATCH --array=',
            'set -euo pipefail',
            'OMP_NUM_THREADS=1',
            'SLURM_ARRAY_TASK_ID',
            'SLURM_ARRAY_TASK_COUNT',
            'TMPDIR',
            'apptainer',
            'RTLAB_MM',
            'batch_runner.py',
            'trap ',
        ):
            self.assertIn(expected, text)

        # Bash syntax check.
        chk = subprocess.run(['bash', '-n', str(p)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        # Live dry-run execution of the sbatch script in an isolated output directory.
        with tempfile.TemporaryDirectory(prefix='rtlab-sbatch-dry-') as td:
            env = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'HOME': td,
                'TMPDIR': td,
                'RTLAB_REPO': str(ROOT),
                'RTLAB_OUT': td,
                'RTLAB_DRY_RUN': '1',
                'RTLAB_DONOR': 'Slurm Dry Test',
                'RTLAB_DONOR_ORG': 'slurm-dry-test',
                'SLURM_ARRAY_JOB_ID': '12345',
                'SLURM_ARRAY_TASK_ID': '1',
                'SLURM_ARRAY_TASK_COUNT': '3',
                'SLURM_CPUS_PER_TASK': '4',
            }
            res = subprocess.run(['bash', str(p)], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn('DRY-RUN', res.stdout)
            manifest = json.loads((Path(td) / 'manifests' / 'shard-1-of-3.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['shard']['index'], 1)
            self.assertEqual(manifest['shard']['total'], 3)
            self.assertEqual(manifest['donor_org'], 'slurm-dry-test')

            # Regression test: single-task Slurm retry (SLURM_ARRAY_TASK_ID=2, SLURM_ARRAY_TASK_COUNT=1)
            # against a 6-shard frozen RTLAB_PLAN with HOME unset must succeed and inherit shard_total=6.
            plan_path = Path(td) / 'shard_plan_6.json'
            rc_plan = br.main([
                '--repo-root', str(ROOT),
                '--shard-total', '6',
                '--write-plan', str(plan_path),
            ])
            self.assertEqual(rc_plan, 0)
            retry_out = Path(td) / 'retry_out'
            retry_env = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                # HOME intentionally omitted to verify set -u safety.
                'TMPDIR': td,
                'RTLAB_REPO': str(ROOT),
                'RTLAB_OUT': str(retry_out),
                'RTLAB_PLAN': str(plan_path),
                'RTLAB_DRY_RUN': '1',
                'SLURM_ARRAY_JOB_ID': '99999',
                'SLURM_ARRAY_TASK_ID': '2',
                'SLURM_ARRAY_TASK_COUNT': '1',
                'SLURM_CPUS_PER_TASK': '4',
            }
            res_retry = subprocess.run(['bash', str(p)], env=retry_env, capture_output=True, text=True)
            self.assertEqual(res_retry.returncode, 0, res_retry.stderr)
            retry_manifest = json.loads((retry_out / 'manifests' / 'shard-2-of-6.json').read_text(encoding='utf-8'))
            self.assertEqual(retry_manifest['shard']['index'], 2)
            self.assertEqual(retry_manifest['shard']['total'], 6)
            self.assertEqual(retry_manifest['shard']['assigned_count'], 1)

    def test_apptainer_def_mirrors_dockerfile_and_syntax(self):
        p = INFRA / 'apptainer' / 'rtlab.def'
        self.assertTrue(p.is_file())
        text = p.read_text(encoding='utf-8')
        self.assertRegex(text, r'^Bootstrap:\s*docker\b')
        self.assertRegex(text, r'(?m)^From:\s*python:3\.12-slim\s*$')
        for section in ('%labels', '%help', '%files', '%environment', '%post', '%runscript', '%test'):
            self.assertIn(section, text)
        for expected in (
            'RTLAB_MM=/opt/rtlab-mm',
            'OMP_NUM_THREADS=1',
            'run.install()',
            'run.py /app/run.py',
            'infra /app/infra',
            'batch_runner.py',
            '/out',
            '/scratch',
        ):
            self.assertIn(expected, text)


class PartnerLabsDocsTests(unittest.TestCase):
    def test_partner_labs_and_infra_readme_mission_honesty_and_rules(self):
        partner_doc = ROOT / 'PARTNER_LABS.md'
        infra_readme = INFRA / 'README.md'
        self.assertTrue(partner_doc.is_file())
        self.assertTrue(infra_readme.is_file())

        for path in (partner_doc, infra_readme):
            raw = path.read_text(encoding='utf-8')
            norm = re.sub(r'\s+', ' ', raw.replace('**', ''))
            # Exact RT Lab mission & scientific honesty checks (matching test_workflows.py).
            self.assertNotRegex(norm, re.compile(r'earns money|humanitarian relief', re.I), f'stale mission wording in {path}')
            self.assertRegex(norm, re.compile(r'No room-temperature superconductor is claimed as found', re.I))
            self.assertRegex(norm, re.compile(r'development and licensing', re.I))
            self.assertRegex(norm, re.compile(r'humanitarian', re.I))
            self.assertRegex(norm, re.compile(r'physical-world \(environmental\) funds', re.I))
            self.assertRegex(norm, re.compile(r'Donors are not paid and the lab takes no payments', re.I))
            self.assertNotIn('rtlab-private', raw.lower())

        partner_text = partner_doc.read_text(encoding='utf-8')
        for required_pattern in (
            r'Tier 1',
            r'Tier 2',
            r'Tier 3',
            r'8[–-]75\s*min',
            r'2[–-]12\s*hr',
            r'12[–-]72\s*hr',
            r'8[×x]8[×x]8',
            r'EPW',
            r'SSCHA',
            r'r²SCAN|r2SCAN',
            r'Two-Independent-Institutions',
            r'donor_org',
            r'never\s+(?:self-confirm|confirm each other)',
            r'100[–-]10,000',
            r'Cloudflare R2',
            r'RTLAB_STORE_TGZ=0',
            r'NOMAD',
            r'Published materials only',
            r'SHA-256',
            r'MIT',
            r'CC BY 4\.0',
            r'GPL',
            r'co-authorship',
        ):
            self.assertRegex(partner_text, re.compile(required_pattern, re.I), f'PARTNER_LABS.md missing {required_pattern}')

    def test_no_private_repo_references_in_infra(self):
        for p in sorted(INFRA.rglob('*')):
            if p.is_file() and p.suffix in ('.py', '.md', '.yaml', '.yml', '.sbatch', '.def'):
                self.assertNotIn('rtlab-private', p.read_text(encoding='utf-8').lower(), f'found private ref in {p}')


if __name__ == '__main__':
    unittest.main()
