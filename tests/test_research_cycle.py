"""Unit tests for the 4-stage Search -> Hypothesis -> Fast-Fail Testing Cycle tools."""
import json
import tempfile
import unittest
from pathlib import Path

import judge
import preflight
import run_prescreen
import tier3_handoff
from tools import literature_radar

ROOT = Path(__file__).resolve().parents[1]


class TestStage0Preflight(unittest.TestCase):
    def test_all_dryruns_and_li2bh6_pass_preflight(self):
        targets = sorted((ROOT / 'dryruns').glob('*.json')) + [ROOT / 'jobs' / 'li2bh6-0gpa-q2.json']
        self.assertGreaterEqual(len(targets), 6)
        for path in targets:
            spec = json.loads(path.read_text(encoding='utf-8'))
            rep = preflight.preflight_spec(spec, include_xrd=True)
            self.assertTrue(rep['passed'], f'{path.name} failed preflight: {rep["blockers"]}')
            self.assertTrue(rep['paw_check']['ok'], f'{path.name} PAW overlap failed')
            self.assertTrue(rep['primitive_check']['is_primitive'], f'{path.name} expected primitive cell')
            self.assertTrue(rep['cost_estimate']['colab_feasible'], f'{path.name} expected Colab Tier 1')
            self.assertGreaterEqual(len(rep['xrd_cu_ka']), 3)

    def test_xrd_peaks_match_textbook_si_and_h3s(self):
        si = json.loads((ROOT / 'dryruns' / 'si-diamond-dryrun.json').read_text(encoding='utf-8'))
        peaks = preflight.simulate_xrd(si['cell_angstrom'], si['positions'])
        # Si (111) peak is 28.44 deg (Cu K-alpha 1.5406 A)
        self.assertTrue(any(abs(p['two_theta_deg'] - 28.44) < 0.15 and p['rel_intensity'] == 100.0 for p in peaks), peaks)

        h3s = json.loads((ROOT / 'dryruns' / 'h3s-200gpa-dryrun.json').read_text(encoding='utf-8'))
        h3s_peaks = preflight.simulate_xrd(h3s['cell_angstrom'], h3s['positions'])
        # BCC (110) for a=2.984 A -> d=2.1100 A -> 2theta=42.82 deg
        self.assertTrue(any(abs(p['two_theta_deg'] - 42.82) < 0.15 and p['rel_intensity'] == 100.0 for p in h3s_peaks), h3s_peaks)

    def test_paw_overlap_and_conventional_cell_caught(self):
        bad_overlap = {
            'id': 'bad-overlap-test',
            'published': True,
            'recipe': 'crystal',
            'species': [['S', 32.06, 'S.pbe-nl-kjpaw_psl.1.0.0.UPF']],
            'cell_angstrom': [[3.0, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 3.0]],
            'positions': [['S', 0.0, 0.0, 0.0], ['S', 0.5, 0.0, 0.0]],  # 1.5 A = 2.83 Bohr < 3.40 Bohr
            'upf': {'S.pbe-nl-kjpaw_psl.1.0.0.UPF': 'a' * 64},
        }
        rep = preflight.preflight_spec(bad_overlap)
        self.assertFalse(rep['passed'])
        self.assertTrue(any('PAW_CORE_OVERLAP' in b for b in rep['blockers']))

        # Conventional BCC cell (2 atoms with (0.5, 0.5, 0.5) shift) -> caught as non-primitive
        conv_bcc = {
            'id': 'conv-bcc-test',
            'published': True,
            'recipe': 'crystal',
            'species': [['S', 32.06, 'S.pbe-nl-kjpaw_psl.1.0.0.UPF']],
            'cell_angstrom': [[4.0, 0.0, 0.0], [0.0, 4.0, 0.0], [0.0, 0.0, 4.0]],
            'positions': [['S', 0.0, 0.0, 0.0], ['S', 0.5, 0.5, 0.5]],
            'upf': {'S.pbe-nl-kjpaw_psl.1.0.0.UPF': 'a' * 64},
        }
        rep2 = preflight.preflight_spec(conv_bcc)
        self.assertFalse(rep2['primitive_check']['is_primitive'])
        self.assertEqual(rep2['primitive_check']['reduction_factor'], 2.0)

    def test_27_atom_lasch_routed_to_tier3_hpc(self):
        lasch_stub = {
            'id': 'lasch-tier3-check',
            'published': True,
            'recipe': 'crystal',
            'pressure_gpa': 250.0,
            'species': [
                ['La', 138.9, 'La.UPF'],
                ['Sc', 44.96, 'Sc.UPF'],
                ['H', 1.008, 'H.UPF'],
            ],
            'cell_angstrom': [[4.8, 0.0, 0.0], [-2.4, 4.157, 0.0], [0.0, 0.0, 4.9]],
            'positions': [['La', 0.0, 0.0, 0.0], ['Sc', 0.33, 0.67, 0.5], ['Sc', 0.67, 0.33, 0.5]]
            + [['H', (i % 6) / 6.0, ((i // 6) % 4) / 4.0, 0.1 + 0.03 * i] for i in range(24)],
            'ecutwfc': 60, 'ecutrho': 480, 'kscf': [12, 12, 12], 'q': [4, 4, 4],
            'upf': {'La.UPF': 'a' * 64, 'Sc.UPF': 'b' * 64, 'H.UPF': 'c' * 64},
        }
        cost = preflight.estimate_colab_cost(lasch_stub)
        self.assertFalse(cost['colab_feasible'])
        self.assertIn('Tier 3', cost['recommended_tier'])


class TestStage1PrescreenAndTier3Handoff(unittest.TestCase):
    def test_prescreen_inputs_and_verdicts(self):
        h3s = json.loads((ROOT / 'dryruns' / 'h3s-200gpa-dryrun.json').read_text(encoding='utf-8'))
        h3s_q = {**h3s, 'q_check': [0.0, 0.0, 0.0]}
        ins = run_prescreen.inputs(h3s_q)
        self.assertIn('scf.in', ins)
        self.assertIn('projwfc.in', ins)
        self.assertIn('ph_spot.in', ins)
        self.assertIn('dynmat.in', ins)
        self.assertIn('nspin=2', ins['scf.in'])

        base_outputs = {
            'scf.out': '!    total energy = -10.0 Ry\n total   stress  (Ry/bohr**3) (kbar) P= 1.2\n'
                       ' total magnetization = 0.00 Bohr mag/cell\n absolute magnetization = 0.02 Bohr mag/cell\n',
            'nscf.out': ' the Fermi energy is 10.0000 ev\n',
            'pdos.pdos_tot': '# E dosup dosdw\n9.0 1.0 1.0\n11.0 1.0 1.0\n',
            'pdos.pdos_atm#2(H)_wfc#1(s)': '# E ldosup ldosdw\n9.0 0.6 0.6\n11.0 0.6 0.6\n',
            'ph_spot.out': ' freq ( 1) = 0.0 [THz] = 0.0 [cm-1]\n freq ( 2) = 0.0 [THz] = 0.0 [cm-1]\n'
                           ' freq ( 3) = 0.0 [THz] = 0.0 [cm-1]\n freq ( 4) = 30.0 [THz] = 1000.0 [cm-1]\n',
        }
        v_pass = run_prescreen.evaluate_prescreen(base_outputs, h3s_q)
        self.assertEqual(v_pass['verdict'], 'PASS_TO_STAGE2_DFPT')
        self.assertTrue(v_pass['pass_to_stage2'])

        # Magnetic kill
        mag_out = {**base_outputs, 'scf.out': base_outputs['scf.out'].replace('0.02', '2.10')}
        v_mag = run_prescreen.evaluate_prescreen(mag_out, h3s_q)
        self.assertEqual(v_mag['verdict'], 'KILL_MAGNETIC')

        # Shallow soft mode -> SSCHA watchlist
        soft_out = {
            **base_outputs,
            'ph_spot.out': ' freq ( 1) = -2.4 [THz] = -82.2 [cm-1]\n freq ( 2) = 10.0 [THz] = 333.0 [cm-1]\n',
        }
        v_sscha = run_prescreen.evaluate_prescreen(soft_out, {**h3s, 'q_check': [0.5, 0.5, 0.5]})
        self.assertEqual(v_sscha['verdict'], 'WATCHLIST_SHALLOW_SOFT_MODE_SSCHA')
        self.assertTrue(v_sscha['sscha_watchlist_candidate'])

        # Covalent framework profile accepts B/C/N sigma share without H
        cov_out = {
            'scf.out': base_outputs['scf.out'],
            'nscf.out': base_outputs['nscf.out'],
            'pdos.pdos_tot': '# E dosup dosdw\n9.0 1.0 1.0\n11.0 1.0 1.0\n',
            'pdos.pdos_atm#1(B)_wfc#2(p)': '# E ldosup ldosdw\n9.0 0.5 0.5\n11.0 0.5 0.5\n',
        }
        v_cov = run_prescreen.evaluate_prescreen(cov_out, {'id': 'srb3c3-test', 'gate_profile': 'covalent_framework_1bar'})
        self.assertEqual(v_cov['verdict'], 'PASS_TO_STAGE2_DFPT')

    def test_tier3_handoff_pack_generation(self):
        with tempfile.TemporaryDirectory() as td:
            dest, manifest = tier3_handoff.generate_handoff(ROOT / 'jobs' / 'li2bh6-0gpa-q2.json', td)
            self.assertTrue((dest / 'HANDOFF_MANIFEST.json').is_file())
            self.assertTrue((dest / 'epw' / 'epw.in').is_file())
            self.assertTrue((dest / 'sscha' / 'run_sscha_template.py').is_file())
            self.assertTrue((dest / 'aimd' / 'aimd_293k.in').is_file())
            self.assertEqual(manifest['evidence_class'], 'handoff_template')
            self.assertEqual(manifest['source_job_id'], 'li2bh6-0gpa-q2')


class TestJudgeDiagnosticsHypothesesAndRadar(unittest.TestCase):
    def test_judge_diagnostics_on_real_bundles(self):
        # Li2BH6 unstable bundle should automatically tag sscha_watchlist_candidate=True
        li_bundles = sorted((ROOT / 'runs' / 'li2bh6-0gpa-q2').glob('*.tgz'))
        self.assertTrue(li_bundles)
        v_li = judge.check(li_bundles[0])
        self.assertEqual(v_li['verdict'], 'unstable')
        self.assertTrue(v_li.get('sscha_watchlist_candidate'))

        # MgB2 bundle should include zero-cost smearing convergence + band coupling diagnostics
        mg_bundles = sorted((ROOT / 'runs' / 'mgb2-grid-16').glob('*.tgz'))
        self.assertTrue(mg_bundles)
        v_mg = judge.check(mg_bundles[0])
        self.assertEqual(v_mg['verdict'], 'unconfirmed')
        diag = v_mg.get('diagnostics')
        self.assertIsInstance(diag, dict)
        self.assertIn('smearing_convergence', diag)
        self.assertIn('band_coupling', diag)
        self.assertIn('0.10', diag['band_coupling']['allen_dynes_tc_k_by_mu'])

    def test_hypotheses_json_and_dryrun_bench_notebook(self):
        hyp = json.loads((ROOT / 'hypotheses.json').read_text(encoding='utf-8'))
        self.assertEqual(hyp['schema'], 'rtlab.hypotheses.v1')
        self.assertIn('covalent_framework_1bar', hyp['gate_profiles'])
        self.assertIn('strained_film_1bar', hyp['gate_profiles'])
        self.assertGreaterEqual(len(hyp['failure_taxonomy']), 8)
        self.assertGreaterEqual(len(hyp['sscha_watchlist']), 2)
        self.assertGreaterEqual(len(hyp['hypotheses']), 6)

        nb_path = ROOT / 'notebooks' / 'dryrun-bench.ipynb'
        self.assertTrue(nb_path.is_file())
        nb_text = nb_path.read_text(encoding='utf-8')
        for dr in ('h3s-200gpa-dryrun', 'feni-l10-dryrun', 'nafeo2-pbe-dryrun', 'si-diamond-dryrun', 'pt-fcc-dryrun'):
            self.assertIn(dr, nb_text)
        self.assertIn('preflight.py', nb_text)

        req_tpl = ROOT / '.github' / 'ISSUE_TEMPLATE' / 'request-verification.yml'
        self.assertTrue(req_tpl.is_file())
        self.assertIn('Checked by a person before filing', req_tpl.read_text(encoding='utf-8'))

    def test_literature_radar_classification(self):
        sample = [
            {
                'id': 'http://arxiv.org/abs/2612.00001',
                'title': 'Evidence for superconductivity onset close to 267 K in pressurized La-Sc-H at 250 GPa',
                'abstract': 'Diamond anvil cell electrical transport shows zero resistance up to 243 K at 240-260 GPa.',
                'published': '2026-12-16',
            },
            {
                'id': 'http://arxiv.org/abs/2612.00002',
                'title': 'Ambient pressure superconductivity at 110 K in hole-doped LiBC via VCA and PBEsol',
                'abstract': 'First-principles DFPT using Virtual Crystal Approximation predicts Tc = 110 K at 0 GPa.',
                'published': '2026-12-16',
            },
        ]
        res = [literature_radar.classify_paper(x) for x in sample]
        self.assertEqual(res[0]['evidence_class'], 'measured_unconfirmed')
        self.assertIn('megabar_pressure', res[0]['red_flags'])
        self.assertEqual(res[1]['evidence_class'], 'predicted_literature')
        self.assertTrue(res[1]['ambient_mentioned'])
        self.assertIn('vca_doping_artifact', res[1]['red_flags'])
        self.assertIn('pbesol_only_risk', res[1]['red_flags'])
        md = literature_radar.format_markdown(res)
        self.assertIn('Weekly Literature & Preprint Triage Brief', md)


if __name__ == '__main__':
    unittest.main()
