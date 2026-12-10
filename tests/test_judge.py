"""Forge a bundle every way we can think of. Needs one real bundle: tests/real.tgz"""
import io, json, shutil, sys, tarfile, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge


class Forgeries(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.f = judge.read(ROOT / 'tests/real.tgz')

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

    def board(self, *entries):
        old = judge.HERE; self.addCleanup(setattr, judge, 'HERE', old)
        shutil.copytree(ROOT / 'jobs', self.d / 'h/jobs'); r = self.d / 'h/runs/mgb2-grid-16'; r.mkdir(parents=True)
        for n, (files, who) in enumerate(entries):
            shutil.move(self.pack(files), r / f'{n}.tgz'); (r / f'{n}.json').write_text(json.dumps({'donor': 'anonymous', 'identity': who}))
        judge.HERE = self.d / 'h'
        return judge.board()['jobs']['mgb2-grid-16']

    def test_same_donor_twice_does_not_confirm(self):
        self.assertEqual(self.board((self.f, 'a'), ({**self.f, 'elph.out': self.f['elph.out'] + ' '}, 'a'))['state'], 'needs a second run')

    def test_copy_under_another_name_does_not_confirm(self):
        self.assertEqual(self.board((self.f, 'a'), (self.f, 'b'))['state'], 'needs a second run')

    def test_two_donors_confirm_and_identity_is_not_published(self):
        b = self.board((self.f, 'a'), ({**self.f, 'elph.out': self.f['elph.out'] + ' '}, 'b'))
        self.assertEqual(b['state'], 'confirmed'); self.assertNotIn('identity', json.dumps(b))


if __name__ == '__main__':
    unittest.main()
