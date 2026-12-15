"""Unit tests for nomad_share.py: archiving both confirmed and confirmed unstable jobs."""
import json, shutil, sys, tempfile, unittest, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import judge, nomad_share


class NomadShare(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        shutil.copytree(ROOT / 'jobs', self.d / 'jobs')
        (self.d / 'runs' / 'mgb2-grid-16').mkdir(parents=True)
        (self.d / 'runs' / 'li2bh6-0gpa-q2').mkdir(parents=True)
        self.old_nomad_here, self.old_judge_here = nomad_share.HERE, judge.HERE
        nomad_share.HERE = judge.HERE = self.d
        self.addCleanup(setattr, nomad_share, 'HERE', self.old_nomad_here)
        self.addCleanup(setattr, judge, 'HERE', self.old_judge_here)

    def _seed_pair(self, job, tgz1, id1, tgz2=None, id2=None):
        dest = self.d / 'runs' / job
        shutil.copy(tgz1, dest / 'r1.tgz')
        (dest / 'r1.json').write_text(json.dumps({'donor': 'Alice', 'identity': id1}))
        if tgz2 is not None:
            shutil.copy(tgz2, dest / 'r2.tgz')
            (dest / 'r2.json').write_text(json.dumps({'donor': 'Bob', 'identity': id2}))
        return judge.board()

    def test_build_confirmed_stable_job(self):
        self._seed_pair(
            'mgb2-grid-16',
            ROOT / 'tests/real.tgz', 'github:alice',
            ROOT / 'runs/mgb2-grid-16/mgb2-grid-16-83c6978986.tgz', 'github:bob',
        )
        out = nomad_share.build('mgb2-grid-16')
        self.assertTrue(out.exists())
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertIn('README.md', names)
            self.assertIn('r1/elph.out', names)
            self.assertIn('r2/elph.out', names)
            rd = z.read('README.md').decode()
            self.assertIn('State on the board: confirmed.', rd)
            self.assertIn('0.002', rd)
            self.assertIn('Alice', rd)
            self.assertIn('Bob', rd)

    def test_build_confirmed_unstable_job(self):
        self._seed_pair(
            'li2bh6-0gpa-q2',
            ROOT / 'tests/unstable.tgz', 'github:alice',
            ROOT / 'runs/li2bh6-0gpa-q2/li2bh6-0gpa-q2-3558494379.tgz', 'github:bob',
        )
        out = nomad_share.build('li2bh6-0gpa-q2')
        self.assertTrue(out.exists())
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertIn('README.md', names)
            self.assertIn('r1/elph.out', names)
            self.assertIn('r2/elph.out', names)
            rd = z.read('README.md').decode()
            self.assertIn('State on the board: confirmed unstable.', rd)
            self.assertIn('-20 cm-1', rd)
            self.assertIn('5 cm-1', rd)
            self.assertIn('-82.3 cm-1', rd)
            self.assertIn('-82.2 cm-1', rd)
            self.assertIn('real scientific result', rd)

    def test_refuses_unconfirmed_unless_explicitly_allowed(self):
        self._seed_pair('li2bh6-0gpa-q2', ROOT / 'tests/unstable.tgz', 'github:alice')
        with self.assertRaises(SystemExit) as cm:
            nomad_share.build('li2bh6-0gpa-q2')
        self.assertIn('needs a second run', str(cm.exception))
        out = nomad_share.build('li2bh6-0gpa-q2', allow_unconfirmed=True)
        with zipfile.ZipFile(out) as z:
            self.assertIn('r1/elph.out', z.namelist())
            self.assertIn('unstable', z.read('README.md').decode())

    def test_refuses_unknown_job_and_excludes_rejected_runs(self):
        # Put a duplicate copy alongside a single real run so one run is rejected
        self._seed_pair('mgb2-grid-16', ROOT / 'tests/real.tgz', 'github:alice', ROOT / 'tests/real.tgz', 'github:bob')
        with self.assertRaises(SystemExit):
            nomad_share.build('no-such-job')
        out = nomad_share.build('mgb2-grid-16', allow_unconfirmed=True)
        with zipfile.ZipFile(out) as z:
            names = set(z.namelist())
            self.assertIn('r1/elph.out', names)
            self.assertNotIn('r2/elph.out', names)


if __name__ == '__main__':
    unittest.main()
