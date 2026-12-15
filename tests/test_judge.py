"""Forge a bundle every way we can think of. Needs real bundles: tests/real.tgz and runs/mgb2-grid-16/."""
import io, json, re, shutil, sys, tarfile, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge


class Forgeries(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.f = judge.read(ROOT / 'tests/real.tgz')
        self.f2 = judge.read(ROOT / 'runs/mgb2-grid-16/mgb2-grid-16-83c6978986.tgz')

    def pack(self, files, name='b.tgz', kind=None):
        p = self.d / name
        with tarfile.open(p, 'w:gz') as t:
            for k, v in files.items():
                i = tarfile.TarInfo(k); b = v.encode(); i.size = len(b)
                if kind: i.type, i.linkname, i.size, b = kind, '/etc/passwd', 0, b''
                t.addfile(i, io.BytesIO(b))
        return p

    def bad(self, files, why, **kw):
        v = judge.check(self.pack(files, **kw)); self.assertEqual(v['verdict'], 'rejected'); self.assertRegex(v['why'], why)

    def test_real_passes_but_only_as_unconfirmed(self):
        self.assertEqual(judge.check(ROOT / 'tests/real.tgz')['verdict'], 'unconfirmed')

    def test_edited_table(self):
        x = judge.table(self.f['lambda'])[3]
        self.bad({**self.f, 'lambda': self.f['lambda'].replace(f'{x:.4f}', f'{x * 1.2:.4f}')}, 'integrates')

    def test_edited_spectrum(self):
        self.bad({**self.f, 'a2F.dos4': self.f['a2F.dos4'].replace('E+00', 'E+01')}, 'integrates')

    def test_edited_input(self):
        self.bad({**self.f, 'scf.in': self.f['scf.in'].replace('40.0', '20.0')}, 'declared input')

    def test_known_answer_shifted_consistently(self):
        j = json.loads((ROOT / 'jobs/mgb2-grid-16.json').read_text())
        f = dict(self.f); lam = judge.table(f['lambda'])
        for i, x in enumerate(lam):
            f['lambda'] = f['lambda'].replace(f'{x:.4f}', f'{x + .004:.4f}')
        self.assertIsNotNone(j['known']); self.bad(f, 'known answer')

    def test_path_escape_link_bomb_and_junk(self):
        self.bad({**self.f, '../../evil.py': 'x'}, 'unexpected')
        self.bad({'lambda': ''}, 'unexpected', kind=tarfile.SYMTYPE)
        self.bad({**self.f, 'fit.out': 'a' * (judge.MAX_FILE + 1)}, 'too large')
        (self.d / 'j').write_bytes(b'junk'); self.assertEqual(judge.check(self.d / 'j')['verdict'], 'rejected')
        self.bad({**self.f, 'run.json': '{"job": "../../etc"}'}, 'bad job id')

    def test_stripped_timing_summary_rejected(self):
        stripped = '\n'.join(l for l in self.f['elph.out'].splitlines() if 'CPU' not in l or 'WALL' not in l)
        self.bad({**self.f, 'elph.out': stripped}, 'timing summary')

    def board(self, *entries):
        old = judge.HERE; self.addCleanup(setattr, judge, 'HERE', old)
        h = Path(tempfile.mkdtemp(dir=self.d))
        shutil.copytree(ROOT / 'jobs', h / 'jobs'); r = h / 'runs/mgb2-grid-16'; r.mkdir(parents=True)
        for n, (files, who) in enumerate(entries):
            shutil.move(self.pack(files, name=f'b{n}.tgz'), r / f'{n}.tgz')
            (r / f'{n}.json').write_text(json.dumps({'donor': 'anonymous', 'identity': who}))
        judge.HERE = h
        return judge.board()['jobs']['mgb2-grid-16']

    def test_same_donor_twice_does_not_confirm(self):
        b = self.board((self.f, 'a'), (self.f2, 'a'))
        self.assertEqual(b['state'], 'needs a second run')
        self.assertEqual([r['verdict'] for r in b['runs']], ['unconfirmed', 'unconfirmed'])

    def test_copy_under_another_name_does_not_confirm(self):
        b = self.board((self.f, 'a'), (self.f, 'b'))
        self.assertEqual(b['state'], 'needs a second run')
        self.assertEqual(b['runs'][1]['verdict'], 'rejected')
        self.assertIn('a copy of 0.tgz', b['runs'][1]['why'])

    def test_two_donors_confirm_and_identity_is_not_published(self):
        b = self.board((self.f, 'a'), (self.f2, 'b'))
        self.assertEqual(b['state'], 'confirmed'); self.assertNotIn('identity', json.dumps(b))

    def test_whitespace_and_formatting_tweaks_caught_as_copy(self):
        variants = [
            {**self.f, 'elph.out': self.f['elph.out'] + ' '},
            {**self.f, 'elph.out': self.f['elph.out'].replace('\n', '\r\n')},
            {**self.f, 'fit.out': '\n\n' + self.f['fit.out'].replace('  ', '   ') + '\n'},
            {**self.f, 'scf.out': self.f['scf.out'] + '\t\n', 'elph.out': self.f['elph.out'] + '\n\n'},
        ]
        for idx, tweaked in enumerate(variants):
            with self.subTest(variant=idx):
                b = self.board((self.f, 'a'), (tweaked, 'b'))
                self.assertEqual(b['state'], 'needs a second run')
                self.assertEqual(b['runs'][1]['verdict'], 'rejected')
                self.assertIn('a copy of 0.tgz', b['runs'][1]['why'])

    def test_metadata_timestamp_and_comment_tweaks_caught_as_copy(self):
        meta = json.loads(self.f['run.json'])
        meta['finished'] = '2026-12-12T01:02Z'
        meta['total_seconds'] = 999.9
        tweaked = {**self.f, 'run.json': json.dumps(meta)}
        for k in judge.OUT_STEPS:
            txt = tweaked[k].replace('10Dec2026', '12Dec2026').replace('615d4d90552c', 'aaaaaaaaaaaa')
            tweaked[k] = f'# forged comment {k}\n' + txt
        b = self.board((self.f, 'a'), (tweaked, 'b'))
        self.assertEqual(b['state'], 'needs a second run')
        self.assertEqual(b['runs'][1]['verdict'], 'rejected')
        self.assertIn('a copy of 0.tgz', b['runs'][1]['why'])

    def test_partial_timing_edits_caught_as_copy(self):
        # Change timestamps and 10% of elph iteration CPU times; should still be caught as a copy
        tweaked = dict(self.f)
        for k in judge.OUT_STEPS:
            tweaked[k] = tweaked[k].replace('10Dec2026', '13Dec2026')
        count = 0
        def bump(m):
            nonlocal count
            count += 1
            return f'{m.group(1)}{float(m.group(2)) + 1.3:.1f}{m.group(3)}' if count % 10 == 0 else m.group(0)
        tweaked['elph.out'] = re.sub(r'(iter #\s*\d+\s+total cpu time\s*:\s*)([\d.]+)(\s*secs)', bump, tweaked['elph.out'])
        b = self.board((self.f, 'a'), (tweaked, 'b'))
        self.assertEqual(b['state'], 'needs a second run')
        self.assertEqual(b['runs'][1]['verdict'], 'rejected')
        self.assertIn('a copy of 0.tgz', b['runs'][1]['why'])

    def test_rewritten_timings_on_multirank_copy_caught_as_copy(self):
        # Rewrite ALL timing numbers and timestamps on a 4-rank bundle without re-running QE physics
        tweaked = dict(self.f)
        for k in judge.OUT_STEPS:
            txt = tweaked[k].replace('10Dec2026', '14Dec2026')
            txt = re.sub(r'(total cpu time spent up to now is\s+)([\d.]+)(\s*secs)',
                         lambda m: f'{m.group(1)}{float(m.group(2)) + 7.7:.1f}{m.group(3)}', txt)
            txt = re.sub(r'(iter #\s*\d+\s+total cpu time\s*:\s*)([\d.]+)(\s*secs)',
                         lambda m: f'{m.group(1)}{float(m.group(2)) + 11.3:.1f}{m.group(3)}', txt)
            txt = re.sub(r'(\s*[\w:]+\s*:\s*)([\d.]+)(s\s+CPU\s+)([\d.]+)(s\s+WALL)',
                         lambda m: f'{m.group(1)}{float(m.group(2)) + 3.21:.2f}{m.group(3)}{float(m.group(4)) + 3.33:.2f}{m.group(5)}', txt)
            tweaked[k] = txt
        b = self.board((self.f, 'a'), (tweaked, 'b'))
        self.assertEqual(b['state'], 'needs a second run')
        self.assertEqual(b['runs'][1]['verdict'], 'rejected')
        self.assertIn('a copy of 0.tgz', b['runs'][1]['why'])

    def test_one_rank_independent_timings_still_confirm(self):
        # Two genuinely independent 1-rank runs with distinct timings & timestamps confirm even if physics matches
        def make_1rank(base, day, offset):
            meta = json.loads(base['run.json']); meta['ranks'] = 1
            out = {**base, 'run.json': json.dumps(meta)}
            for k in judge.OUT_STEPS:
                txt = out[k].replace('10Dec2026', day)
                txt = re.sub(r'Number of MPI processes:\s*\d+', 'Number of MPI processes:                 1', txt)
                txt = re.sub(r'(total cpu time spent up to now is\s+)([\d.]+)(\s*secs)',
                             lambda m: f'{m.group(1)}{float(m.group(2)) + offset:.1f}{m.group(3)}', txt)
                txt = re.sub(r'(iter #\s*\d+\s+total cpu time\s*:\s*)([\d.]+)(\s*secs)',
                             lambda m: f'{m.group(1)}{float(m.group(2)) + offset:.1f}{m.group(3)}', txt)
                txt = re.sub(r'(\s*[\w:]+\s*:\s*)([\d.]+)(s\s+CPU\s+)([\d.]+)(s\s+WALL)',
                             lambda m: f'{m.group(1)}{float(m.group(2)) + offset:.2f}{m.group(3)}{float(m.group(4)) + offset:.2f}{m.group(5)}', txt)
                out[k] = txt
            return out
        r1 = make_1rank(self.f, '15Dec2026', 1.1)
        r2 = make_1rank(self.f, '16Dec2026', 9.7)
        b = self.board((r1, 'a'), (r2, 'b'))
        self.assertEqual(b['state'], 'confirmed')


if __name__ == '__main__':
    unittest.main()
