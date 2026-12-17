#!/usr/bin/env python3
"""Judge donated runs.   python3 judge.py check FILE.tgz     one bundle, on its own
                         python3 judge.py board             rebuild board.json from runs/

A bundle is data from a stranger. Nothing in it is executed, only known file names are read,
and sizes are capped. One bundle can only be REJECTED or UNCONFIRMED. A result is CONFIRMED
when two bundles from different donors agree within the job's declared limit.
"""
from collections import Counter
import hashlib, json, math, re, sys, tarfile
from pathlib import Path
import run
try:
    import run_property
except ImportError:
    run_property = None

HERE = Path(__file__).resolve().parent
MAX_FILE, MAX_ALL = 8_000_000, 40_000_000


UNSTABLE_CM1 = -20.0   # a mode below this at any computed q makes a crystal run 'unstable' (declared 2026-12-11)
SSCHA_WATCHLIST_FLOOR_CM1 = -120.0  # shallow harmonic soft modes (-120..-20 cm-1) flagged for Tier-3 SSCHA check
FREQ_WITHIN = 5.0      # two unstable runs agree if their softest modes are within this many cm-1
RY_TO_MEV = 13605.693122994
KB_MEV_K = 0.08617333262
OUT_STEPS = ('fit.out', 'scf.out', 'elph.out', 'q2r.out', 'matdyn.out')
PROPERTY_OUT_STEPS = ('scf.out', 'nscf.out', 'dos.out')
PROPERTY_KEEP = tuple(run_property.KEEP) if run_property is not None else (
    'scf.in', 'nscf.in', 'dos.in', 'scf.out', 'nscf.out', 'dos.out', 'dos.dat', 'run.json'
)
ALLOWED_KEEP_SETS = (frozenset(run.KEEP), frozenset(PROPERTY_KEEP))
ALL_ALLOWED_FILES = frozenset(run.KEEP) | frozenset(PROPERTY_KEEP)
TIMING_OVERLAP_COPY = 0.80    # >=80% shared non-trivial QE timing entries => copy
NUMERIC_TIMING_OVERLAP = 0.30 # identical numeric trace + >=30% shared timings => copy
MIN_TIMING_ENTRIES = 20

_TS_RE = re.compile(r'(?:starts on\s+\S+\s+at\s+[\d:\s]+|terminated on:\s+[\d:\s]+\S+)')
_SCF_ITER_RE = re.compile(r'total cpu time spent up to now is\s+([\d.]+)\s*secs')
_PH_ITER_RE = re.compile(r'iter #\s*(\d+)\s+total cpu time\s*:\s*([\d.]+)\s*secs')
_CW_RE = re.compile(r'^\s*([A-Za-z0-9_:]+)\s*:\s*([\dmhs.\s]+?)\s*CPU\s+([\dmhs.\s]+?)\s*WALL', re.M)
_SCF_NUM_RE = re.compile(r'total energy\s*=\s*([-\d.]+)\s*Ry|estimated scf accuracy\s*<\s*([-\d.E+]+)\s*Ry')
_FINAL_ENERGY_RE = re.compile(r'!\s+total energy\s*=\s*([-\d.]+)\s*Ry')
_PRESSURE_RE = re.compile(r'total\s+stress\s*\([^)]*\)(?:\s*\([^)]*\))?\s*P=\s*([-\d.]+)')
_TOT_MAG_RE = re.compile(r'total magnetization\s*=\s*([-\d.]+)\s*Bohr mag/cell')
_ABS_MAG_RE = re.compile(r'absolute magnetization\s*=\s*([-\d.]+)\s*Bohr mag/cell')
_HOMO_LUMO_RE = re.compile(r'highest occupied,\s*lowest unoccupied level \(ev\):\s*([-\d.]+)\s+([-\d.]+)')
_EF_RE = re.compile(r'the Fermi energy is\s+([-\d.]+)\s*ev', re.I)
_FERMI_RE = re.compile(r'Fermi energy shift \(Ry\)\s*=\s*([-\d.E+]+)\s+([-\d.E+]+)')
_FREQ_RE = re.compile(r'freq\s*\(\s*\d+\)\s*=\s*([-\d.]+)\s*\[THz\]\s*=\s*([-\d.]+)\s*\[cm-1\]')
_THRESH_RE = re.compile(r'thresh\s*=\s*([-\d.E+]+)')
_MPI_PROCS_RE = re.compile(r'Number of MPI processes:\s*(\d+)')

DEFAULT_PROPERTY_TOL = {
    'total_energy_ry': 0.002,
    'pressure_kbar': 2.0,
    'tot_mag_bohr': 0.05,
    'abs_mag_bohr': 0.05,
    'band_gap_ev': 0.05,
    'dos_at_ef': 0.15,
}


def _norm(text):
    """Collapse all whitespace so trailing spaces, CRLF, or blank lines cannot disguise a copy."""
    return ' '.join(text.split())


def _hash_parts(parts):
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def _overlap(c1, c2):
    denom = max(sum(c1.values()), sum(c2.values()))
    return sum((c1 & c2).values()) / denom if denom else 0.0


def fingerprint(files):
    """Anti-copy fingerprint combining whitespace-normalized outputs, QE timing traces, and SCF/phonon/DOS numbers."""
    is_prop = 'dos.dat' in files and 'elph.out' not in files
    steps = PROPERTY_OUT_STEPS if is_prop else OUT_STEPS
    norm_hash = _hash_parts(_norm(files[k]) for k in steps)
    if is_prop:
        core_norm_hash = _hash_parts((_norm(files['scf.out']), _norm(files['nscf.out']), _norm(files['dos.dat'])))
        scf_keys = ('scf.out', 'nscf.out')
    else:
        core_norm_hash = _hash_parts((_norm(files['elph.out']), _norm(files['fit.out'])))
        scf_keys = ('fit.out', 'scf.out')
    timestamps = tuple(_norm(m) for k in steps for m in _TS_RE.findall(files[k]))
    scf_timings = [f'{k}:{i}:{t}' for k in scf_keys for i, t in enumerate(_SCF_ITER_RE.findall(files[k]))]
    ph_timings = [] if is_prop else [f'{i}:{it}:{t}' for i, (it, t) in enumerate(_PH_ITER_RE.findall(files['elph.out']))]
    cw_all = [(k, n, _norm(c), _norm(w)) for k in steps for n, c, w in _CW_RE.findall(files[k])]
    cw_entries = [f'{k}:{n}:{c}/{w}' for k, n, c, w in cw_all]
    cw_nontrivial = [f'{k}:{n}:{c}/{w}' for k, n, c, w in cw_all if not (c in ('0.00s', '0.01s') and w in ('0.00s', '0.01s'))]
    all_timings = scf_timings + ph_timings + cw_entries
    timing_hash = _hash_parts(all_timings) if all_timings else ''
    scf_nums = [a or b for k in scf_keys for a, b in _SCF_NUM_RE.findall(files[k])]
    if is_prop:
        elph_nums = (
            [_norm(files['dos.dat'])]
            + _FINAL_ENERGY_RE.findall(files['scf.out'])
            + _PRESSURE_RE.findall(files['scf.out'])
            + _TOT_MAG_RE.findall(files['scf.out'])
            + _ABS_MAG_RE.findall(files['scf.out'])
            + [f'{a},{b}' for a, b in (_HOMO_LUMO_RE.findall(files['nscf.out']) or _HOMO_LUMO_RE.findall(files['scf.out']))]
        )
    else:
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
    mpi_procs = max([meta_ranks] + [int(m) for k in steps for m in _MPI_PROCS_RE.findall(files[k])])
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
            if not m.isfile() or m.name not in ALL_ALLOWED_FILES or m.name in files:
                raise ValueError(f'unexpected entry {m.name[:60]!r}')
            total += m.size
            if m.size > MAX_FILE or total > MAX_ALL:
                raise ValueError('bundle is too large')
            files[m.name] = t.extractfile(m).read().decode('utf-8', 'replace')
    names = frozenset(files)
    if names not in ALLOWED_KEEP_SETS:
        target = PROPERTY_KEEP if ('dos.dat' in files or 'nscf.in' in files) and 'elph.in' not in files else run.KEEP
        extra = sorted(names - set(target))
        if extra:
            raise ValueError(f'unexpected entry {extra[0][:60]!r}')
        missing = sorted(set(target) - names)
        raise ValueError(f'missing {missing}')
    return files


def _dos_at_energy(dos_text, ef_ev):
    """Linearly interpolate total DOS (states/eV/cell) from QE dos.dat at ef_ev."""
    rows = []
    for line in dos_text.splitlines():
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        toks = s.split()
        if len(toks) < 2:
            continue
        try:
            e = float(toks[0])
            val = float(toks[1]) + float(toks[2]) if len(toks) >= 4 else float(toks[1])
            rows.append((e, val))
        except ValueError:
            continue
    if len(rows) < 2:
        raise ValueError('dos.dat has fewer than 2 numeric rows')
    rows.sort(key=lambda r: r[0])
    if ef_ev < rows[0][0] or ef_ev > rows[-1][0]:
        raise ValueError(f'Fermi energy {ef_ev:.3f} eV lies outside dos.dat range')
    for i in range(len(rows) - 1):
        e0, d0 = rows[i]
        e1, d1 = rows[i + 1]
        if e0 <= ef_ev <= e1:
            if e1 == e0:
                return round(d0, 4)
            t = (ef_ev - e0) / (e1 - e0)
            return round(d0 + t * (d1 - d0), 4)
    return round(rows[-1][1], 4)


def extract_property_metrics(files, j):
    """Parse deterministic physical observables from a 'property' (SCF + NSCF + DOS) bundle."""
    scf_out = files['scf.out']
    nscf_out = files['nscf.out']
    energies = _FINAL_ENERGY_RE.findall(scf_out)
    if not energies:
        raise ValueError('scf.out has no final total energy')
    metrics = {'total_energy_ry': round(float(energies[-1]), 6)}
    pressures = _PRESSURE_RE.findall(scf_out)
    if not pressures:
        raise ValueError('scf.out has no stress/pressure line')
    metrics['pressure_kbar'] = round(float(pressures[-1]), 2)
    if int(j.get('nspin', 1)) == 2:
        tmag = _TOT_MAG_RE.findall(scf_out)
        amag = _ABS_MAG_RE.findall(scf_out)
        if not tmag or not amag:
            raise ValueError('spin-polarized scf.out is missing magnetization lines')
        metrics['tot_mag_bohr'] = round(float(tmag[-1]), 4)
        metrics['abs_mag_bohr'] = round(float(amag[-1]), 4)
    hl = _HOMO_LUMO_RE.findall(nscf_out) or _HOMO_LUMO_RE.findall(scf_out)
    if hl:
        homo, lumo = float(hl[-1][0]), float(hl[-1][1])
        metrics['band_gap_ev'] = round(max(0.0, lumo - homo), 4)
    ef_m = _EF_RE.findall(nscf_out) or _EF_RE.findall(scf_out)
    if ef_m:
        metrics['dos_at_ef'] = _dos_at_energy(files['dos.dat'], float(ef_m[-1]))
    elif not hl:
        raise ValueError('nscf.out has neither HOMO/LUMO nor Fermi energy')
    if 'dos_at_ef' not in metrics:
        dos_rows = [l for l in files['dos.dat'].splitlines() if re.match(r'\s*-?\d', l)]
        if len(dos_rows) < 2:
            raise ValueError('dos.dat has fewer than 2 numeric rows')
    return metrics


def property_tolerances(j):
    """Per-metric agreement limits for a 'property' job (dict in agree_within, or scalar for total_energy_ry)."""
    raw = j.get('agree_within')
    tols = dict(DEFAULT_PROPERTY_TOL)
    if isinstance(raw, dict):
        for k, v in raw.items():
            tols[k] = float(v)
    elif isinstance(raw, (int, float)):
        tols['total_energy_ry'] = float(raw)
    return tols


def properties_agree(m1, m2, j):
    """True if every declared/shared property observable agrees within the job's declared tolerances."""
    tols = property_tolerances(j)
    keys = j.get('metrics') or sorted(set(m1) & set(m2))
    if not keys:
        return False
    for k in keys:
        if k not in m1 or k not in m2:
            return False
        limit = tols.get(k, 0.01)
        if abs(float(m1[k]) - float(m2[k])) > limit:
            return False
    return True


def load_tracks():
    """Load tracks.json if present (optional for tests running in isolated temp trees)."""
    tf = HERE / 'tracks.json'
    if not tf.exists():
        return []
    try:
        return json.loads(tf.read_text()).get('tracks', [])
    except Exception:
        return []


def table(text):
    return [float(x) for x in re.findall(r'lambda\s+(\d+\.\d+)\s+dos', text)]


def integrate(text):
    """2 * sum(a2F / w) * dw over the raw spectrum, and the total QE printed under it."""
    rows = [l.split() for l in text.splitlines() if re.match(r'\s*-?\d', l)]
    pts = [(float(r[0]), float(r[1])) for r in rows]
    dw = pts[1][0] - pts[0][0]
    return 2 * dw * sum(a / w for w, a in pts if w > 0), float(re.search(r'lambda\s*=\s*([\d.E+-]+)', text).group(1))


def compute_elph_diagnostics(lam, a2f_dos4_text):
    """Zero-extra-compute diagnostics from existing QE elph outputs (stdlib only).

    Computes:
      - smearing_convergence across the middle physical smearings (degauss 0.015..0.040 Ry, rows 3..8)
      - frequency-band coupling breakdown (<60 meV, 60-120 meV, >120 meV fast share) from a2F.dos4
      - omega_log (K) and Allen-Dynes Tc across mu* in {0.08, 0.10, 0.13, 0.15}
    """
    diag = {}
    if len(lam) >= 8:
        mid = [x for x in lam[2:8] if x > 0]
        if mid:
            lo_m, hi_m = min(mid), max(mid)
            ratio = hi_m / lo_m
            drift_pct = (ratio - 1.0) * 100.0
            status = 'converged' if drift_pct <= 15.0 else ('drifting' if drift_pct <= 35.0 else 'unconverged')
            diag['smearing_convergence'] = {
                'degauss_0p020_lambda': round(lam[3], 4),
                'mid_window_min': round(lo_m, 4),
                'mid_window_max': round(hi_m, 4),
                'spread_ratio': round(ratio, 3),
                'drift_pct': round(drift_pct, 1),
                'status': status,
            }
    rows = [l.split() for l in a2f_dos4_text.splitlines() if re.match(r'\s*-?\d', l)]
    pts = [(float(r[0]) * RY_TO_MEV, max(0.0, float(r[1]))) for r in rows if len(r) >= 2]
    if len(pts) >= 2:
        dw = pts[1][0] - pts[0][0]
        lam_low = lam_mid = lam_fast = 0.0
        log_sum = w2_sum = 0.0
        for w_mev, a in pts:
            if w_mev <= 0.0 or a <= 0.0:
                continue
            dl = 2.0 * a / w_mev * dw
            if w_mev < 60.0:
                lam_low += dl
            elif w_mev < 120.0:
                lam_mid += dl
            else:
                lam_fast += dl
            log_sum += dl * math.log(w_mev)
            w2_sum += dl * (w_mev ** 2)
        lam_tot = lam_low + lam_mid + lam_fast
        if lam_tot > 0.0:
            wlog_mev = math.exp(log_sum / lam_tot)
            w2_mev = math.sqrt(w2_sum / lam_tot)
            wlog_k = wlog_mev / KB_MEV_K
            ad_tc = {}
            for mu in (0.08, 0.10, 0.13, 0.15):
                denom = lam_tot - mu * (1.0 + 0.62 * lam_tot)
                if denom <= 0.0:
                    ad_tc[f'{mu:.2f}'] = 0.0
                else:
                    l1 = 2.46 * (1.0 + 3.8 * mu)
                    l2 = 1.82 * (1.0 + 6.3 * mu) * (w2_mev / max(1e-9, wlog_mev))
                    f1 = (1.0 + (lam_tot / l1) ** 1.5) ** (1.0 / 3.0)
                    f2 = 1.0 + ((w2_mev / max(1e-9, wlog_mev) - 1.0) * (lam_tot ** 2)) / (lam_tot ** 2 + l2 ** 2)
                    tc_val = (f1 * f2 * wlog_k / 1.2) * math.exp(-1.04 * (1.0 + lam_tot) / denom)
                    ad_tc[f'{mu:.2f}'] = round(tc_val, 1)
            diag['band_coupling'] = {
                'lambda_low_lt60mev': round(lam_low, 4),
                'lambda_mid_60_120mev': round(lam_mid, 4),
                'lambda_fast_gt120mev': round(lam_fast, 4),
                'fast_share': round(lam_fast / lam_tot, 4),
                'omega_log_k': round(wlog_k, 1),
                'allen_dynes_tc_k_by_mu': ad_tc,
            }
    return diag


def check(path, spec_path=None):
    try:
        f = read(path)
        meta = json.loads(f['run.json'])
        if not re.fullmatch(r'[a-z0-9-]{3,40}', str(meta.get('job'))):
            raise ValueError('bad job id')
        jf = Path(spec_path) if spec_path is not None else (HERE / 'jobs' / f"{meta['job']}.json")
        if not jf.exists():
            raise ValueError('no such job')
        j = json.loads(jf.read_text())
        if meta.get('job_sha256') != hashlib.sha256(jf.read_bytes()).hexdigest():
            raise ValueError('the job file differs from the declared one')
        if j.get('recipe') == 'property':
            if run_property is None:
                raise ValueError('run_property.py is required to judge property recipe bundles')
            runner = run_property
        else:
            runner = run
        expected_keep = set(runner.KEEP)
        if set(f) != expected_keep:
            raise ValueError(f'bundle file set does not match recipe {j.get("recipe", "mgb2")!r}')
        for name, text in runner.inputs(j).items():
            if f[name] != text:
                raise ValueError(f'{name} is not the declared input')
        for _, step in runner.STEPS:
            if 'JOB DONE' not in f[f'{step}.out']:
                raise ValueError(f'{step} did not finish')
        if j.get('recipe') == 'property':
            for step in ('scf', 'nscf'):
                if not _CW_RE.search(f[f'{step}.out']):
                    raise ValueError(f'{step}.out has no QE timing summary')
            metrics = extract_property_metrics(f, j)
            if isinstance(j.get('known'), dict) and j['known']:
                if not properties_agree(metrics, j['known'], j):
                    raise ValueError('does not reproduce the known answer')
            return {'verdict': 'unconfirmed', 'job': j['id'], 'track': j.get('track', 'superconductors'),
                    'recipe': 'property', 'metrics': metrics, 'cpu': str(meta.get('cpu'))[:80],
                    'total_seconds': meta.get('total_seconds'), 'finished': str(meta.get('finished'))[:20]}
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
                extra['sscha_watchlist_candidate'] = bool(min(fr) >= SSCHA_WATCHLIST_FLOOR_CM1)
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
        extra['diagnostics'] = compute_elph_diagnostics(lam, f['a2F.dos4'])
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
        is_prop = j.get('recipe') == 'property'
        for r in ok:
            if is_prop:
                if any(o['identity'] != r['identity'] and properties_agree(o['metrics'], r['metrics'], j) for o in ok):
                    r['verdict'] = 'confirmed'
            else:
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
        if is_prop:
            clash = len(ok) > 1 and any(not properties_agree(o['metrics'], r['metrics'], j) for o in ok for r in ok)
        else:
            clash = (len(ok) > 1 and any(max(abs(a - b) for a, b in zip(o['lambda'], r['lambda'])) > j['agree_within'] for o in ok for r in ok)) \
                or (len(soft) > 1 and any(abs(o['lowest_cm1'] - r['lowest_cm1']) > FREQ_WITHIN for o in soft for r in soft)) \
                or (ok and soft)
        state = ('disputed' if clash else 'confirmed' if good else 'confirmed unstable' if bad
                 else 'needs a second run' if ok or soft else 'open')
        jobs[j['id']] = {
            'question': j['question'],
            'material': j['material'],
            'track': j.get('track', 'superconductors'),
            'recipe': j.get('recipe', 'mgb2'),
            'state': state,
            'known_answer': bool(j['known']),
            'runs': runs,
        }
    out = {'schema': 'rtlab.board.v1', 'note': 'Computed model output, not measurements. Confirmed means two independent runs of the same recipe agree; it does not mean the recipe is right.', 'tracks': load_tracks(), 'jobs': jobs}
    (HERE / 'board.json').write_text(json.dumps(out, indent=1) + '\n')
    return out


if __name__ == '__main__':
    if sys.argv[1:2] == ['check'] and len(sys.argv) in (3, 5):
        spec_arg = sys.argv[4] if len(sys.argv) == 5 and sys.argv[3] == '--spec' else None
        if len(sys.argv) == 5 and spec_arg is None:
            sys.exit(__doc__)
        v = check(sys.argv[2], spec_path=spec_arg)
        print(json.dumps(v, indent=1))
        sys.exit(v['verdict'] == 'rejected')
    elif sys.argv[1:] == ['board']:
        for k, v in board()['jobs'].items():
            print(f"{k}: {v['state']} ({len(v['runs'])} runs)")
    else:
        sys.exit(__doc__)
