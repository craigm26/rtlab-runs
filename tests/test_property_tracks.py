"""Tests for multi-track humanitarian materials selection and the general QE 'property' recipe."""
import contextlib
import hashlib
import io
import json
import random
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / 'infra') not in sys.path:
    sys.path.insert(0, str(ROOT / 'infra'))

import donate
import intake
import judge
import make_notebooks
import run_property
import batch_runner as br


def _sample_magnet_job():
    return {
        'id': 'fe16n2-mag-demo',
        'track': 'clean-magnets',
        'recipe': 'property',
        'published': True,
        'material': 'Alpha-double-prime iron nitride (test fixture)',
        'prefix': 'fe16n2',
        'question': 'What is the collinear magnetic moment of published iron nitride?',
        'ecutwfc': 50.0,
        'ecutrho': 400.0,
        'occupations': 'smearing',
        'smearing': 'mv',
        'degauss': 0.015,
        'nspin': 2,
        'starting_magnetization': {'Fe': 0.6, 'N': 0.0},
        'kscf': [6, 6, 4],
        'knscf': [10, 10, 8],
        'species': [
            ['Fe', 55.845, 'Fe.pbe-spn-kjpaw_psl.0.2.1.UPF'],
            ['N', 14.007, 'N.pbe-n-kjpaw_psl.1.0.0.UPF'],
        ],
        'cell_angstrom': [
            [5.72, 0.0, 0.0],
            [0.0, 5.72, 0.0],
            [0.0, 0.0, 6.29],
        ],
        'positions': [
            ['Fe', 0.0, 0.0, 0.0],
            ['N', 0.5, 0.5, 0.5],
        ],
        'upf': {
            'Fe.pbe-spn-kjpaw_psl.0.2.1.UPF': '1' * 64,
            'N.pbe-n-kjpaw_psl.1.0.0.UPF': '2' * 64,
        },
        'metrics': ['total_energy_ry', 'pressure_kbar', 'tot_mag_bohr', 'abs_mag_bohr', 'dos_at_ef'],
        'agree_within': {
            'total_energy_ry': 0.002,
            'pressure_kbar': 2.0,
            'tot_mag_bohr': 0.05,
            'abs_mag_bohr': 0.05,
            'dos_at_ef': 0.15,
        },
        'known': None,
    }


def _sample_solar_job():
    return {
        'id': 'cs2agbibr6-gap-demo',
        'track': 'clean-solar',
        'recipe': 'property',
        'published': True,
        'material': 'Lead-free double perovskite (test fixture)',
        'prefix': 'dpv',
        'question': 'What is the PBE Kohn-Sham band gap of the published double perovskite?',
        'ecutwfc': 45.0,
        'ecutrho': 360.0,
        'occupations': 'fixed',
        'nbnd': 48,
        'nspin': 1,
        'kscf': [4, 4, 4],
        'knscf': [6, 6, 6],
        'species': [
            ['Cs', 132.905, 'Cs.pbe-spn-kjpaw_psl.1.0.0.UPF'],
            ['Br', 79.904, 'Br.pbe-n-kjpaw_psl.1.0.0.UPF'],
        ],
        'cell_angstrom': [
            [11.27, 0.0, 0.0],
            [0.0, 11.27, 0.0],
            [0.0, 0.0, 11.27],
        ],
        'positions': [
            ['Cs', 0.25, 0.25, 0.25],
            ['Br', 0.0, 0.0, 0.25],
        ],
        'upf': {
            'Cs.pbe-spn-kjpaw_psl.1.0.0.UPF': '3' * 64,
            'Br.pbe-n-kjpaw_psl.1.0.0.UPF': '4' * 64,
        },
        'metrics': ['total_energy_ry', 'pressure_kbar', 'band_gap_ev'],
        'agree_within': {
            'total_energy_ry': 0.002,
            'pressure_kbar': 2.0,
            'band_gap_ev': 0.05,
        },
        'known': {
            'total_energy_ry': -210.5000,
            'pressure_kbar': -1.2,
            'band_gap_ev': 1.42,
        },
    }


def _make_property_bundle(
    dest_path,
    job_dict,
    job_file_path,
    *,
    energy=-412.123456,
    pressure=1.50,
    tot_mag=38.40,
    abs_mag=39.10,
    ef=12.50,
    homo=None,
    lumo=None,
    dos_val=6.20,
    timing_offset=0.0,
    ts_tag='16Dec2026 at 10:00:01',
    ranks=2,
    tamper_input=None,
):
    inps = run_property.inputs(job_dict)
    if tamper_input:
        inps[tamper_input] += '\n! tampered\n'

    scf_lines = [
        f'     Program PWSCF v.7.4 starts on {ts_tag}',
        f'     Number of MPI processes: {ranks}',
    ]
    for i in range(1, 12):
        scf_lines.append(f'     total energy              =  {energy + 0.01 / i:14.8f} Ry')
        scf_lines.append(f'     total cpu time spent up to now is   {1.2 * i + timing_offset:7.2f} secs')
    scf_lines.append(f'!    total energy              =  {energy:14.8f} Ry')
    if int(job_dict.get('nspin', 1)) == 2:
        scf_lines.append(f'     total magnetization       =    {tot_mag:6.2f} Bohr mag/cell')
        scf_lines.append(f'     absolute magnetization    =    {abs_mag:6.2f} Bohr mag/cell')
    scf_lines.append(f'     total   stress  (Ry/bohr**3)                   (kbar)     P= {pressure:8.2f}')
    if homo is not None and lumo is not None:
        scf_lines.append(f'     highest occupied, lowest unoccupied level (ev):  {homo:8.4f}  {lumo:8.4f}')
    else:
        scf_lines.append(f'     the Fermi energy is   {ef:8.4f} ev')
    for idx in range(1, 8):
        scf_lines.append(f'     routine_{idx:<8d} :  {1.1 * idx + timing_offset:5.2f}s CPU  {1.3 * idx + timing_offset:5.2f}s WALL (  10 calls)')
    scf_lines.append(f'     PWSCF        :  {14.2 + timing_offset:5.2f}s CPU  {16.5 + timing_offset:5.2f}s WALL')
    scf_lines.append('   JOB DONE.')
    scf_out = '\n'.join(scf_lines) + '\n'

    nscf_lines = [
        f'     Program PWSCF v.7.4 starts on {ts_tag}',
        f'     Number of MPI processes: {ranks}',
    ]
    if homo is not None and lumo is not None:
        nscf_lines.append(f'     highest occupied, lowest unoccupied level (ev):  {homo:8.4f}  {lumo:8.4f}')
    else:
        nscf_lines.append(f'     the Fermi energy is   {ef:8.4f} ev')
    for idx in range(1, 8):
        nscf_lines.append(f'     nscf_{idx:<8d} :  {0.9 * idx + timing_offset:5.2f}s CPU  {1.0 * idx + timing_offset:5.2f}s WALL (   8 calls)')
    nscf_lines.append(f'     PWSCF        :  {9.5 + timing_offset:5.2f}s CPU  {11.1 + timing_offset:5.2f}s WALL')
    nscf_lines.append('   JOB DONE.')
    nscf_out = '\n'.join(nscf_lines) + '\n'

    dos_out = (
        f'     Program DOS v.7.4 starts on {ts_tag}\n'
        f'     DOS          :  {1.2 + timing_offset:5.2f}s CPU  {1.4 + timing_offset:5.2f}s WALL\n'
        '   JOB DONE.\n'
    )
    if int(job_dict.get('nspin', 1)) == 2:
        half = dos_val / 2.0
        dos_dat = (
            '#  E (eV)   dosup(E)     dosdw(E)   Int dos(E)\n'
            f'  {ef - 1.0:7.3f}   {half - 0.5:8.4f}   {half - 0.5:8.4f}   10.0000\n'
            f'  {ef - 0.2:7.3f}   {half:8.4f}   {half:8.4f}   14.0000\n'
            f'  {ef + 0.2:7.3f}   {half:8.4f}   {half:8.4f}   16.0000\n'
            f'  {ef + 1.0:7.3f}   {half + 0.4:8.4f}   {half + 0.4:8.4f}   22.0000\n'
        )
    else:
        dos_dat = (
            '#  E (eV)   dos(E)     Int dos(E)\n'
            '   0.000   4.0000   10.0000\n'
            '   1.000   0.0000   12.0000\n'
            '   2.500   0.0000   12.0000\n'
            '   3.500   5.0000   18.0000\n'
        )

    meta = {
        'schema': 'rtlab.donor-run.v1',
        'job': job_dict['id'],
        'job_sha256': hashlib.sha256(job_file_path.read_bytes()).hexdigest(),
        'finished': '2026-12-16T18:00Z',
        'cpu': 'Test Xeon CPU',
        'ranks': ranks,
        'step_seconds': {'scf': 16.5, 'nscf': 11.1, 'dos': 1.4},
        'total_seconds': 29.0,
        'track': job_dict['track'],
        'recipe': 'property',
    }
    payload = {
        **inps,
        'scf.out': scf_out,
        'nscf.out': nscf_out,
        'dos.out': dos_out,
        'dos.dat': dos_dat,
        'run.json': json.dumps(meta, indent=1),
    }
    with tarfile.open(dest_path, 'w:gz') as tf:
        for name, text in payload.items():
            raw = text.encode('utf-8')
            info = tarfile.TarInfo(name=name)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    return dest_path


class PropertyAndTracksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='rtlab-tracks-test-'))
        self.orig_here = judge.HERE
        self.orig_home = donate.HOME
        donate.HOME = self.tmp / 'donor-home'

    def tearDown(self):
        judge.HERE = self.orig_here
        donate.HOME = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tracks_json_schema_honesty_and_mission(self):
        data = json.loads((ROOT / 'tracks.json').read_text())
        self.assertEqual(data['schema'], 'rtlab.tracks.v1')
        self.assertEqual(data['default_track'], 'superconductors')
        self.assertIn('humanitarian and physical-world (environmental) funds', data['note'])
        self.assertIn('Donors are not paid and the lab takes no payments', data['note'])
        self.assertIn('zero experimental measurements', data['note'])
        ids = [t['id'] for t in data['tracks']]
        self.assertEqual(ids, ['superconductors', 'batteries', 'climate-catalysts', 'clean-magnets', 'clean-solar'])
        for t in data['tracks']:
            for k in ('id', 'name', 'short_name', 'status', 'tagline', 'why_humanity', 'what_qe_computes', 'honest_caveat', 'recipes', 'key_observables'):
                self.assertTrue(t.get(k), f'track {t["id"]} missing {k}')
        board = json.loads((ROOT / 'board.json').read_text())
        self.assertEqual([t['id'] for t in board.get('tracks', [])], ids)
        for jid, jinfo in board['jobs'].items():
            self.assertEqual(jinfo['track'], 'superconductors', f'existing job {jid} should default to superconductors')

    def test_property_inputs_spin_polarized_and_fixed_gap(self):
        mag = run_property.inputs(_sample_magnet_job())
        self.assertEqual(set(mag), {'scf.in', 'nscf.in', 'dos.in'})
        self.assertIn('nspin=2', mag['scf.in'])
        self.assertIn('starting_magnetization(1)=0.6', mag['scf.in'])
        self.assertIn('tstress=.true., tprnfor=.true.', mag['scf.in'])
        self.assertIn('6 6 4 0 0 0', mag['scf.in'])
        self.assertIn('10 10 8 0 0 0', mag['nscf.in'])
        self.assertIn("fildos='dos.dat'", mag['dos.in'])

        sol = run_property.inputs(_sample_solar_job())
        self.assertIn("occupations='fixed', nbnd=48", sol['scf.in'])
        self.assertNotIn('nspin=2', sol['scf.in'])
        self.assertIn('6 6 6 0 0 0', sol['nscf.in'])

    def test_judge_property_check_confirm_dispute_and_anticopy(self):
        root = self.tmp / 'repo'
        (root / 'jobs').mkdir(parents=True)
        (root / 'runs' / 'fe16n2-mag-demo').mkdir(parents=True)
        (root / 'runs' / 'cs2agbibr6-gap-demo').mkdir(parents=True)
        shutil.copy2(ROOT / 'tracks.json', root / 'tracks.json')

        mag_job = _sample_magnet_job()
        mag_jf = root / 'jobs' / 'fe16n2-mag-demo.json'
        mag_jf.write_text(json.dumps(mag_job, indent=1))

        sol_job = _sample_solar_job()
        sol_jf = root / 'jobs' / 'cs2agbibr6-gap-demo.json'
        sol_jf.write_text(json.dumps(sol_job, indent=1))

        judge.HERE = root

        # 1. Single valid spin-polarized property bundle -> unconfirmed with parsed metrics
        b1 = root / 'runs' / 'fe16n2-mag-demo' / 'fe16n2-mag-demo-run1.tgz'
        _make_property_bundle(b1, mag_job, mag_jf, energy=-412.123456, pressure=1.50, tot_mag=38.40, abs_mag=39.10, dos_val=6.20, timing_offset=0.1, ts_tag='16Dec2026 at 10:00:01')
        b1.with_suffix('.json').write_text(json.dumps({'donor': 'Alice', 'identity': 'github:alice'}))
        v1 = judge.check(b1)
        self.assertEqual(v1['verdict'], 'unconfirmed', v1)
        self.assertEqual(v1['recipe'], 'property')
        self.assertEqual(v1['track'], 'clean-magnets')
        self.assertAlmostEqual(v1['metrics']['total_energy_ry'], -412.123456)
        self.assertAlmostEqual(v1['metrics']['pressure_kbar'], 1.50)
        self.assertAlmostEqual(v1['metrics']['tot_mag_bohr'], 38.40)
        self.assertAlmostEqual(v1['metrics']['abs_mag_bohr'], 39.10)
        self.assertAlmostEqual(v1['metrics']['dos_at_ef'], 6.20)

        # 2. Tampered input -> rejected
        bad = self.tmp / 'tampered.tgz'
        _make_property_bundle(bad, mag_job, mag_jf, tamper_input='scf.in')
        self.assertEqual(judge.check(bad)['verdict'], 'rejected')

        # 3. Copy detection on property bundle
        b_copy = self.tmp / 'copy.tgz'
        shutil.copy2(b1, b_copy)
        self.assertIsNotNone(judge.same_run(judge.fingerprint(judge.read(b1)), judge.fingerprint(judge.read(b_copy))))

        # 4. Second independent agreeing bundle -> confirmed
        b2 = root / 'runs' / 'fe16n2-mag-demo' / 'fe16n2-mag-demo-run2.tgz'
        _make_property_bundle(b2, mag_job, mag_jf, energy=-412.123900, pressure=1.80, tot_mag=38.42, abs_mag=39.12, dos_val=6.24, timing_offset=4.7, ts_tag='16Dec2026 at 11:15:44')
        b2.with_suffix('.json').write_text(json.dumps({'donor': 'Bob', 'identity': 'github:bob'}))

        # 5. Known-answer semiconductor gap bundle: matching vs mismatching
        s_ok = root / 'runs' / 'cs2agbibr6-gap-demo' / 'cs2agbibr6-gap-demo-run1.tgz'
        _make_property_bundle(s_ok, sol_job, sol_jf, energy=-210.5005, pressure=-1.1, homo=3.10, lumo=4.53, timing_offset=0.5, ts_tag='16Dec2026 at 12:00:01')
        s_ok.with_suffix('.json').write_text(json.dumps({'donor': 'Carol', 'identity': 'github:carol'}))
        vs = judge.check(s_ok)
        self.assertEqual(vs['verdict'], 'unconfirmed', vs)
        self.assertAlmostEqual(vs['metrics']['band_gap_ev'], 1.43)

        s_bad = self.tmp / 'solar-bad-known.tgz'
        _make_property_bundle(s_bad, sol_job, sol_jf, energy=-210.5005, pressure=-1.1, homo=3.10, lumo=5.10)
        self.assertEqual(judge.check(s_bad)['verdict'], 'rejected')

        # Rebuild board: fe16n2 confirmed, cs2agbibr6 needs a second run
        bd = judge.board()
        self.assertEqual(bd['jobs']['fe16n2-mag-demo']['state'], 'confirmed')
        self.assertEqual(bd['jobs']['fe16n2-mag-demo']['track'], 'clean-magnets')
        self.assertEqual(bd['jobs']['cs2agbibr6-gap-demo']['state'], 'needs a second run')
        self.assertEqual(bd['jobs']['cs2agbibr6-gap-demo']['track'], 'clean-solar')

        # Intake reply formats property metrics cleanly
        reply = intake.reply_text(v1, 'fe16n2-mag-demo-run2.tgz', 'confirmed')
        self.assertIn('Computed properties:', reply)
        self.assertIn('total_energy_ry=-412.123456', reply)
        self.assertIn('tot_mag_bohr=38.4', reply)
        self.assertIn('confirmed', reply)

        # Third disagreeing run -> disputed
        b3 = root / 'runs' / 'fe16n2-mag-demo' / 'fe16n2-mag-demo-run3.tgz'
        _make_property_bundle(b3, mag_job, mag_jf, energy=-412.123456, pressure=1.50, tot_mag=35.00, abs_mag=39.10, dos_val=6.20, timing_offset=9.9, ts_tag='16Dec2026 at 14:22:09')
        b3.with_suffix('.json').write_text(json.dumps({'donor': 'Dan', 'identity': 'github:dan'}))
        bd2 = judge.board()
        self.assertEqual(bd2['jobs']['fe16n2-mag-demo']['state'], 'disputed')

    def test_donate_and_batch_runner_track_filtering(self):
        mixed_board = {
            'schema': 'rtlab.board.v1',
            'jobs': {
                'mgb2-grid-16': {'state': 'needs a second run', 'track': 'superconductors', 'runs': []},
                'nafe-cathode-scf': {'state': 'open', 'track': 'batteries', 'runs': []},
                'fe16n2-mag-demo': {'state': 'open', 'track': 'clean-magnets', 'runs': []},
            },
        }
        o_all, s_all = donate.needed_jobs(board=mixed_board, track='all')
        self.assertEqual(o_all, ['fe16n2-mag-demo', 'nafe-cathode-scf'])
        self.assertEqual(s_all, ['mgb2-grid-16'])

        o_bat, s_bat = donate.needed_jobs(board=mixed_board, track='batteries')
        self.assertEqual((o_bat, s_bat), (['nafe-cathode-scf'], []))
        self.assertEqual(donate.next_job(board=mixed_board, rng=random.Random(0), track='batteries'), 'nafe-cathode-scf')
        self.assertIsNone(donate.next_job(board=mixed_board, rng=random.Random(0), track='clean-solar'))

        # setup persists non-default track and clears when set back to all
        donate.save_config({'machine': 'cpu', 'monthly_units': 10, 'name': 'Ada', 'floor': 10, 'track': 'batteries'})
        self.assertEqual(donate.config()['track'], 'batteries')
        donate.save_config({'machine': 'cpu', 'monthly_units': 10, 'name': 'Ada', 'floor': 10, 'track': 'all'})
        self.assertNotIn('track', donate.config())

        # batch_runner --track filtering
        rc_sup = br.main(['--repo-root', str(ROOT), '--track', 'superconductors', '--dry-run', '--json'])
        self.assertEqual(rc_sup, 0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_bat = br.main(['--repo-root', str(ROOT), '--track', 'batteries', '--dry-run', '--json'])
        self.assertEqual(rc_bat, 0)
        manifest = json.loads(buf.getvalue())
        self.assertEqual(manifest['track'], 'batteries')
        self.assertEqual(manifest['status'], 'idle')
        self.assertEqual(manifest['jobs'], [])

    def test_auto_donor_notebook_track_selector_and_property_plot(self):
        nb = make_notebooks.build_auto_donor_notebook()
        code_cells = [c for c in nb['cells'] if c['cell_type'] == 'code']
        all_code = '\n'.join(''.join(c['source']) for c in code_cells)
        for i, c in enumerate(code_cells):
            compile(''.join(c['source']), f'auto-donor:cell{i}', 'exec')
        self.assertIn('research_track = "all active tracks" #@param', all_code)
        self.assertIn('climate-catalysts', all_code)
        self.assertIn('run_property.py', all_code)
        self.assertIn("Path(w + 'dos.dat').is_file()", all_code)

        # Smoke test: selecting a track with 0 active jobs stops cleanly with propose-job link
        cell1_src = ''.join(code_cells[0]['source']).replace(
            'research_track = "all active tracks"',
            'research_track = "batteries"',
        )
        def fake_urlopen(url, timeout=30):
            u = url.full_url if hasattr(url, 'full_url') else str(url)
            rel = u.split(f'/{donate.REPO}/', 1)[1].split('/', 1)[1]
            return io.BytesIO((ROOT / rel).read_bytes())

        with contextlib.redirect_stdout(io.StringIO()), mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            with self.assertRaises(SystemExit) as ctx:
                exec(compile(cell1_src, 'auto-donor:cell1-batteries', 'exec'), {})
        self.assertIn('batteries', str(ctx.exception))
        self.assertIn('propose-job.yml', str(ctx.exception))

    def test_dryrun_specs_and_track_definitions(self):
        tracks_doc = json.loads((ROOT / 'tracks.json').read_text(encoding='utf-8'))
        by_id = {t['id']: t for t in tracks_doc['tracks']}
        self.assertEqual(len(by_id), 5)

        for tid, t in by_id.items():
            for field in ('maturity', 'maturity_label', 'seeking_help', 'target_goals', 'gates_status', 'draft_kill_gates', 'physics_gaps', 'dry_run'):
                self.assertIn(field, t, f'{tid} missing {field}')
            self.assertTrue(t['target_goals'], f'{tid} missing target_goals')
            self.assertTrue(t['draft_kill_gates'], f'{tid} missing draft_kill_gates')
            self.assertTrue(t['physics_gaps'], f'{tid} missing physics_gaps')
            dr = t['dry_run']
            spec_path = ROOT / dr['spec_path']
            self.assertTrue(spec_path.is_file(), f'missing spec {spec_path} for {tid}')
            if tid != 'superconductors':
                spec = json.loads(spec_path.read_text(encoding='utf-8'))
                self.assertTrue(spec.get('published'), f'{spec_path} must declare published=true')
                self.assertTrue(spec.get('dry_run'), f'{spec_path} must declare dry_run=true')
                self.assertEqual(spec.get('track'), tid)
                self.assertEqual(spec.get('recipe'), 'property')
                for upf_name, sha in spec['upf'].items():
                    self.assertRegex(sha, r'^[0-9a-f]{64}$', f'invalid sha256 for {upf_name}')
                built = run_property.inputs(spec)
                self.assertEqual(set(built.keys()), {'scf.in', 'nscf.in', 'dos.in'})
                self.assertIn("calculation='scf'", built['scf.in'])
                self.assertIn("calculation='nscf'", built['nscf.in'])
                self.assertIn("fildos='dos.dat'", built['dos.in'])

        # High-pressure H3S 200 GPa positive-control crystal dry-run compiles cleanly through run.py
        import run as run_elph
        h3s_spec = json.loads((ROOT / 'dryruns' / 'h3s-200gpa-dryrun.json').read_text(encoding='utf-8'))
        self.assertTrue(h3s_spec.get('published') and h3s_spec.get('dry_run'))
        self.assertEqual(h3s_spec.get('track'), 'superconductors')
        self.assertEqual(h3s_spec.get('recipe'), 'crystal')
        self.assertEqual(h3s_spec.get('pressure_gpa'), 200)
        for upf_name, sha in h3s_spec['upf'].items():
            self.assertRegex(sha, r'^[0-9a-f]{64}$', f'invalid sha256 for {upf_name}')
        h3s_inputs = run_elph.inputs(h3s_spec)
        self.assertEqual(set(h3s_inputs.keys()), {'fit.in', 'scf.in', 'elph.in', 'q2r.in', 'matdyn.in'})
        self.assertIn("electron_phonon='interpolated'", h3s_inputs['elph.in'])
        self.assertIn('S.pbe-nl-kjpaw_psl.1.0.0.UPF', h3s_inputs['scf.in'])

        # Experimental-support audit note for Du et al. Nature 2026 exists & keeps evidence classes separate
        note = (ROOT / 'notes' / '2026-12-16-lasch-nature-2026.md').read_text(encoding='utf-8')
        self.assertIn('10.1038/s41586-026-11367-w', note)
        self.assertIn('measured_unconfirmed', note)
        self.assertIn('h3s-200gpa-dryrun.json', note)

        # Structured collaboration template exists
        tpl = (ROOT / '.github' / 'ISSUE_TEMPLATE' / 'define-track.yml').read_text(encoding='utf-8')
        self.assertIn('Track Lead', tpl)
        self.assertIn('dryruns/*.json', tpl)
        self.assertIn('humanitarian', tpl)


if __name__ == '__main__':
    unittest.main()
