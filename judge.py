#!/usr/bin/env python3
"""Judge donated runs.   python3 judge.py check FILE.tgz     one bundle, on its own
                         python3 judge.py board             rebuild board.json from runs/

A bundle is data from a stranger. Nothing in it is executed, only known file names are read,
and sizes are capped. One bundle can only be REJECTED or UNCONFIRMED. A result is CONFIRMED
when two bundles from different donors agree within the job's declared limit.
"""
from collections import Counter
import hashlib, json, re, sys, tarfile
from pathlib import Path
import run

HERE = Path(__file__).resolve().parent
MAX_FILE, MAX_ALL = 8_000_000, 40_000_000


UNSTABLE_CM1 = -20.0   # a mode below this at any computed q makes a crystal run 'unstable' (declared 2026-12-11)
FREQ_WITHIN = 5.0      # two unstable runs agree if their softest modes are within this many cm-1
OUT_STEPS = ('fit.out', 'scf.out', 'elph.out', 'q2r.out', 'matdyn.out')
TIMING_OVERLAP_COPY = 0.80    # >=80% shared non-trivial QE timing entries => copy
NUMERIC_TIMING_OVERLAP = 0.30 # identical numeric trace + >=30% shared timings => copy
MIN_TIMING_ENTRIES = 20

_TS_RE = re.compile(r'(?:starts on\s+\S+\s+at\s+[\d:\s]+|terminated on:\s+[\d:\s]+\S+)')
_SCF_ITER_RE = re.compile(r'total cpu time spent up to now is\s+([\d.]+)\s*secs')
_PH_ITER_RE = re.compile(r'iter #\s*(\d+)\s+total cpu time\s*:\s*([\d.]+)\s*secs')
_CW_RE = re.compile(r'^\s*([A-Za-z0-9_:]+)\s*:\s*([\dmhs.\s]+?)\s*CPU\s+([\dmhs.\s]+?)\s*WALL', re.M)
_SCF_NUM_RE = re.compile(r'total energy\s*=\s*([-\d.]+)\s*Ry|estimated scf accuracy\s*<\s*([-\d.E+]+)\s*Ry')
_FERMI_RE = re.compile(r'Fermi energy shift \(Ry\)\s*=\s*([-\d.E+]+)\s+([-\d.E+]+)')
_FREQ_RE = re.compile(r'freq\s*\(\s*\d+\)\s*=\s*([-\d.]+)\s*\[THz\]\s*=\s*([-\d.]+)\s*\[cm-1\]')
_THRESH_RE = re.compile(r'thresh\s*=\s*([-\d.E+]+)')
_MPI_PROCS_RE = re.compile(r'Number of MPI processes:\s*(\d+)')


def _norm(text):
    """Collapse all whitespace so trailing spaces, CRLF, or blank lines cannot disguise a copy."""
    return ' '.join(text.split())


def _hash_parts(parts):
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def _overlap(c1, c2):
    denom = max(sum(c1.values()), sum(c2.values()))
    return sum((c1 & c2).values()) / denom if denom else 0.0


def fingerprint(files):
    """Anti-copy fingerprint combining whitespace-normalized outputs, QE timing traces, and SCF/phonon numbers."""
    norm_hash = _hash_parts(_norm(files[k]) for k in OUT_STEPS)
    core_norm_hash = _hash_parts((_norm(files['elph.out']), _norm(files['fit.out'])))
    timestamps = tuple(_norm(m) for k in OUT_STEPS for m in _TS_RE.findall(files[k]))
    scf_timings = [f'{k}:{i}:{t}' for k in ('fit.out', 'scf.out') for i, t in enumerate(_SCF_ITER_RE.findall(files[k]))]
    ph_timings = [f'{i}:{it}:{t}' for i, (it, t) in enumerate(_PH_ITER_RE.findall(files['elph.out']))]
    cw_all = [(k, n, _norm(c), _norm(w)) for k in OUT_STEPS for n, c, w in _CW_RE.findall(files[k])]
    cw_entries = [f'{k}:{n}:{c}/{w}' for k, n, c, w in cw_all]
    cw_nontrivial = [f'{k}:{n}:{c}/{w}' for k, n, c, w in cw_all if not (c in ('0.00s', '0.01s') and w in ('0.00s', '0.01s'))]
    all_timings = scf_timings + ph_timings + cw_entries
    timing_hash = _hash_parts(all_timings) if all_timings else ''
    scf_nums = [a or b for k in ('fit.out', 'scf.out') for a, b in _SCF_NUM_RE.findall(files[k])]
    elph_nums = (
        [f'{a},{b}' for a, b in _FERMI_RE.findall(files['elph.out'])]
        + _THRESH_RE.findall(files['elph.out'])
        + [f'{a},{b}' for a, b in _FREQ_RE.findall(files['elph.out'])]
        + [_norm(files[f'a2F.dos{i}']) for i in range(1, 11)]
        + [_norm(files['phonon.dos'])]
    )
    elph_numeric_hash = _hash_parts(elph_nums)
    numeric_hash = _hash_parts(scf_nums + elph_nums)
    try:
        meta_ranks = int(json.loads(files['run.json']).get('ranks') or 0)
    except Exception:
        meta_ranks = 0
    mpi_procs = max([meta_ranks] + [int(m) for k in OUT_STEPS for m in _MPI_PROCS_RE.findall(files[k])])
    return {
        'norm_hash': norm_hash,
        'core_norm_hash': core_norm_hash,
        'timestamps': timestamps,
        'timing_hash': timing_hash,
        'nontrivial_timings': Counter(scf_timings + ph_timings + cw_nontrivial),
        'ph_timings': Counter(ph_timings),
        'numeric_hash': numeric_hash,
        'elph_numeric_hash': elph_numeric_hash,
        'mpi_procs': mpi_procs,
    }


def same_run(a, b):
    """Return a short reason if fingerprints a and b come from the same run (a copy), else None."""
    if a['norm_hash'] == b['norm_hash'] or a['core_norm_hash'] == b['core_norm_hash']:
        return 'identical output'
    if len(a['timestamps']) >= 6 and a['timestamps'] == b['timestamps']:
        return 'identical timestamps'
    if a['timing_hash'] and a['timing_hash'] == b['timing_hash']:
        return 'identical timings'
    t_a, t_b = sum(a['nontrivial_timings'].values()), sum(b['nontrivial_timings'].values())
    t_overlap = _overlap(a['nontrivial_timings'], b['nontrivial_timings'])
    if t_a >= MIN_TIMING_ENTRIES and t_b >= MIN_TIMING_ENTRIES and t_overlap >= TIMING_OVERLAP_COPY:
        return 'matching timings'
    p_a, p_b = sum(a['ph_timings'].values()), sum(b['ph_timings'].values())
    if p_a >= MIN_TIMING_ENTRIES and p_b >= MIN_TIMING_ENTRIES and _overlap(a['ph_timings'], b['ph_timings']) >= TIMING_OVERLAP_COPY:
        return 'matching phonon timings'
    if a['numeric_hash'] == b['numeric_hash'] or a['elph_numeric_hash'] == b['elph_numeric_hash']:
        ts_overlap = len(set(a['timestamps']) & set(b['timestamps']))
        multi_rank = a['mpi_procs'] > 1 and b['mpi_procs'] > 1
        stripped = t_a < MIN_TIMING_ENTRIES or t_b < MIN_TIMING_ENTRIES
        if t_overlap >= NUMERIC_TIMING_OVERLAP or ts_overlap >= 2 or stripped or multi_rank:
            return 'matching numeric trace'
    return None


def read(path):
    files, total = {}, 0
    with tarfile.open(path, 'r|gz') as t:              # streamed: a bomb is cut off, not unpacked
        for m in t:
            if not m.isfile() or m.name not in run.KEEP or m.name in files:
                raise ValueError(f'unexpected entry {m.name[:60]!r}')
            total += m.size
            if m.size > MAX_FILE or total > MAX_ALL:
                raise ValueError('bundle is too large')
            files[m.name] = t.extractfile(m).read().decode('utf-8', 'replace')
    missing = set(run.KEEP) - set(files)
    if missing:
        raise ValueError(f'missing {sorted(missing)}')
    return files


def table(text):
    return [float(x) for x in re.findall(r'lambda\s+(\d+\.\d+)\s+dos', text)]


def integrate(text):
    """2 * sum(a2F / w) * dw over the raw spectrum, and the total QE printed under it."""
    rows = [l.split() for l in text.splitlines() if re.match(r'\s*-?\d', l)]
    pts = [(float(r[0]), float(r[1])) for r in rows]
    dw = pts[1][0] - pts[0][0]
    return 2 * dw * sum(a / w for w, a in pts if w > 0), float(re.search(r'lambda\s*=\s*([\d.E+-]+)', text).group(1))


def check(path):
    try:
        f = read(path)
        meta = json.loads(f['run.json'])
        if not re.fullmatch(r'[a-z0-9-]{3,40}', str(meta.get('job'))):
            raise ValueError('bad job id')
        jf = HERE / 'jobs' / f"{meta['job']}.json"
        if not jf.exists():
            raise ValueError('no such job')
        j = json.loads(jf.read_text())
        if meta.get('job_sha256') != hashlib.sha256(jf.read_bytes()).hexdigest():
            raise ValueError('the job file differs from the declared one')
        for name, text in run.inputs(j).items():
            if f[name] != text:
                raise ValueError(f'{name} is not the declared input')
        for _, step in run.STEPS:
            if 'JOB DONE' not in f[f'{step}.out']:
                raise ValueError(f'{step} did not finish')
        for step in ('fit', 'scf', 'elph'):
            if not _CW_RE.search(f[f'{step}.out']):
                raise ValueError(f'{step}.out has no QE timing summary')
        extra = {}
        if j.get('recipe') == 'crystal':     # stability questions: the softest mode at any computed q, in cm-1
            fr = []
            for blk in f['elph.out'].split('Diagonalizing the dynamical matrix')[1:]:
                q = re.search(r'q = \(\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)', blk)
                w = sorted(float(x) for x in re.findall(r'freq \(\s*\d+\) =\s*[-\d.]+ \[THz\] =\s*([-\d.]+) \[cm-1\]', blk))
                gamma = q and all(abs(float(x)) < 1e-6 for x in q.groups())
                fr += w[3:] if gamma else w      # the three acoustic modes at Gamma are zero by symmetry, not soft modes
            if not fr:
                raise ValueError('no phonon frequencies in elph.out')
            extra['lowest_cm1'] = round(min(fr), 1)
            if min(fr) < UNSTABLE_CM1:      # a soft mode: lambda is not defined, so it is not checked (rule of 2026-12-11)
                return {'verdict': 'unstable', 'job': j['id'], 'lambda': None, **extra, 'cpu': str(meta.get('cpu'))[:80],
                        'total_seconds': meta.get('total_seconds'), 'finished': str(meta.get('finished'))[:20]}
        lam = table(f['lambda'])
        if len(lam) != 10:
            raise ValueError('lambda table does not have 10 rows')
        for i, x in enumerate(lam, 1):
            mine, printed = integrate(f[f'a2F.dos{i}'])
            if abs(mine - printed) > 0.005 * abs(printed) or not abs(mine - x) <= j['spectrum_within'] * x:
                raise ValueError(f'row {i}: the spectrum integrates to {mine:.4f}, the table says {x:.4f}')
        if j['known'] and max(abs(a - b) for a, b in zip(lam, j['known'])) > j['agree_within']:
            raise ValueError('does not reproduce the known answer')
        return {'verdict': 'unconfirmed', 'job': j['id'], 'lambda': lam, **extra, 'cpu': str(meta.get('cpu'))[:80],
                'total_seconds': meta.get('total_seconds'), 'finished': str(meta.get('finished'))[:20]}
    except Exception as e:
        return {'verdict': 'rejected', 'why': f'{type(e).__name__}: {e}'[:300]}


def board():
    """runs/<job>/<bundle>.tgz sits next to <bundle>.json = {"donor": "name or anonymous", "issue": n}."""
    jobs = {}
    for jf in sorted((HERE / 'jobs').glob('*.json')):
        j = json.loads(jf.read_text())
        runs, seen = [], []
        for b in sorted((HERE / 'runs' / j['id']).glob('*.tgz')):
            who = json.loads(b.with_suffix('.json').read_text())
            v = check(b)
            if v.get('job', j['id']) != j['id']:
                v = {'verdict': 'rejected', 'why': 'filed under the wrong job'}
            if v['verdict'] != 'rejected':
                fp = fingerprint(read(b))
                dup = next(((name, why) for name, sfp in seen if (why := same_run(fp, sfp))), None)
                if dup:
                    v = {'verdict': 'rejected', 'why': f'a copy of {dup[0]} ({dup[1]})'}
                else:
                    seen.append((b.name, fp))
            runs.append({'file': b.name, 'donor': who['donor'], 'identity': who['identity'], **v})
        ok = [r for r in runs if r['verdict'] == 'unconfirmed']
        for r in ok:
            if any(o['identity'] != r['identity'] and max(abs(a - b) for a, b in zip(o['lambda'], r['lambda'])) <= j['agree_within'] for o in ok):
                r['verdict'] = 'confirmed'
        soft = [r for r in runs if r['verdict'] == 'unstable']
        for r in soft:
            if any(o['identity'] != r['identity'] and abs(o['lowest_cm1'] - r['lowest_cm1']) <= FREQ_WITHIN for o in soft):
                r['verdict'] = 'confirmed unstable'
        for r in runs:
            r.pop('identity')
        good = [r for r in runs if r['verdict'] == 'confirmed']
        bad = [r for r in runs if r['verdict'] == 'confirmed unstable']
        clash = (len(ok) > 1 and any(max(abs(a - b) for a, b in zip(o['lambda'], r['lambda'])) > j['agree_within'] for o in ok for r in ok)) \
            or (len(soft) > 1 and any(abs(o['lowest_cm1'] - r['lowest_cm1']) > FREQ_WITHIN for o in soft for r in soft)) \
            or (ok and soft)
        state = ('disputed' if clash else 'confirmed' if good else 'confirmed unstable' if bad
                 else 'needs a second run' if ok or soft else 'open')
        jobs[j['id']] = {'question': j['question'], 'material': j['material'], 'state': state, 'known_answer': bool(j['known']), 'runs': runs}
    out = {'schema': 'rtlab.board.v1', 'note': 'Computed model output, not measurements. Confirmed means two independent runs of the same recipe agree; it does not mean the recipe is right.', 'jobs': jobs}
    (HERE / 'board.json').write_text(json.dumps(out, indent=1) + '\n')
    return out


if __name__ == '__main__':
    if sys.argv[1:2] == ['check'] and len(sys.argv) == 3:
        v = check(sys.argv[2])
        print(json.dumps(v, indent=1))
        sys.exit(v['verdict'] == 'rejected')
    elif sys.argv[1:] == ['board']:
        for k, v in board()['jobs'].items():
            print(f"{k}: {v['state']} ({len(v['runs'])} runs)")
    else:
        sys.exit(__doc__)
