"""A crystal with a soft mode: the judge says 'unstable', never 'rejected' and never a lambda.
Needs tests/unstable.tgz (Li2BH6 at 0 GPa, q 2x2x2: -82.3 cm-1 at L, lambda table in the thousands)."""
import io, json, shutil, sys, tarfile, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge, intake


class Unstable(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.f = judge.read(ROOT / 'tests/unstable.tgz')

    def pack(self, files):
        p = self.d / 'b.tgz'
        with tarfile.open(p, 'w:gz') as t:
            for k, v in files.items():
                i = tarfile.TarInfo(k); b = v.encode(); i.size = len(b); t.addfile(i, io.BytesIO(b))
        return p

    def test_soft_mode_reads_unstable(self):
        v = judge.check(ROOT / 'tests/unstable.tgz')
        self.assertEqual(v['verdict'], 'unstable'); self.assertEqual(v['lowest_cm1'], -82.3); self.assertIsNone(v['lambda'])

    def test_stable_run_still_unconfirmed(self):
        self.assertEqual(judge.check(ROOT / 'tests/real.tgz')['verdict'], 'unconfirmed')

    def test_overflowed_lambda_still_reads_unstable(self):
        # a VM can print lambda as ******** when it passes the format width (x1211-03); the verdict must not change
        v = judge.check(self.pack({**self.f, 'lambda': self.f['lambda'].replace('5363.0077', '********')}))
        self.assertEqual(v['verdict'], 'unstable')

    def test_unstable_still_needs_declared_inputs(self):
        v = judge.check(self.pack({**self.f, 'scf.in': self.f['scf.in'].replace('ecutwfc', 'ecutwfc ')}))
        self.assertEqual(v['verdict'], 'rejected')

    def test_unstable_still_needs_finished_steps(self):
        v = judge.check(self.pack({**self.f, 'elph.out': self.f['elph.out'].replace('JOB DONE', '')}))
        self.assertEqual(v['verdict'], 'rejected')

    def test_softening_hidden_mode_cannot_make_it_stable(self):
        # remove the negative frequency: the lambda checks run again and refuse the table
        out = self.f['elph.out'].replace('-82.255952', '82.255952').replace('=        -82.3', '=         82.3')
        v = judge.check(self.pack({**self.f, 'elph.out': out}))
        self.assertEqual(v['verdict'], 'rejected')

    def board(self, *entries):
        h = self.d / 'h'; shutil.copytree(ROOT / 'jobs', h / 'jobs'); r = h / 'runs/li2bh6-0gpa-q2'; r.mkdir(parents=True)
        for n, (files, who) in enumerate(entries):
            shutil.move(self.pack(files), r / f'{n}.tgz'); (r / f'{n}.json').write_text(json.dumps({'donor': 'anonymous', 'identity': who}))
        old = judge.HERE; judge.HERE = h
        try:
            return judge.board()['jobs']['li2bh6-0gpa-q2']
        finally:
            judge.HERE = old

    def test_two_accounts_confirm_unstable(self):
        b = self.board((self.f, 'a'), ({**self.f, 'elph.out': self.f['elph.out'] + ' '}, 'b'))
        self.assertEqual(b['state'], 'confirmed unstable')

    def test_one_account_cannot_confirm_unstable(self):
        b = self.board((self.f, 'a'), ({**self.f, 'elph.out': self.f['elph.out'] + ' '}, 'a'))
        self.assertEqual(b['state'], 'needs a second run')

    def test_reply_says_soft_mode(self):
        t = intake.reply_text(judge.check(ROOT / 'tests/unstable.tgz'), 'x.tgz', 'needs a second run')
        self.assertIn('-82.3 cm-1', t); self.assertNotIn('Coupling at', t)


if __name__ == '__main__':
    unittest.main()
