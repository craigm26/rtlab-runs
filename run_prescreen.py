#!/usr/bin/env python3
"""Stage 1 Fast-Fail Prescreen Recipe (2-5 min Colab CPU before 60-min DFPT).

    python3 run_prescreen.py dryruns/<spec>.json OUTDIR

Runs four cheap, decisive kill gates in Quantum ESPRESSO 7.4:
  1. Spin-polarized SCF (pw.x, nspin=2)  -> catches insulators & Stoner / magnetic killers.
  2. NSCF + orbital-projected DOS (projwfc.x) -> measures light-atom (H 1s or B/C/N sigma)
     share of N(E_F) in ~30 s before investing in electron-phonon matrix elements.
  3. Optional single-qpoint phonon check (ph.x at Gamma or zone boundary q_check) +
     dynmat.x -> catches soft-mode collapses in ~3 min AND yields Raman/IR fingerprints.
  4. Gate evaluation (`hydride_1bar` or `covalent_framework_1bar` profile) + automatic
     SSCHA quantum-stabilization watchlist tagging for shallow soft modes (-120..-20 cm-1).

Standard library only. Never modifies run.py. Published materials only.
"""
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import run_property

UPF_URL = run_property.UPF_URL

_FINAL_E_RE = re.compile(r'!\s+total energy\s*=\s*([-\d.]+)\s*Ry')
_PRESS_RE = re.compile(r'total\s+stress\s*\([^)]*\)(?:\s*\([^)]*\))?\s*P=\s*([-\d.]+)')
_TMAG_RE = re.compile(r'total magnetization\s*=\s*([-\d.]+)\s*Bohr mag/cell')
_AMAG_RE = re.compile(r'absolute magnetization\s*=\s*([-\d.]+)\s*Bohr mag/cell')
_EF_RE = re.compile(r'the Fermi energy is\s+([-\d.]+)\s*ev', re.I)
_FREQ_RE = re.compile(r'freq\s*\(\s*\d+\)\s*=\s*[-\d.]+\s*\[THz\]\s*=\s*([-\d.]+)\s*\[cm-1\]')

GATE_PROFILES = {
    'hydride_1bar': {
        'label': 'Hydride 1-bar Fast-Fail (Stage 1)',
        'max_abs_mag_bohr': 0.25,
        'min_dos_at_ef': 0.15,
        'target_elements': ['H'],
        'min_target_ef_share': 0.20,
        'soft_mode_cutoff_cm1': -20.0,
        'sscha_watchlist_floor_cm1': -120.0,
    },
    'covalent_framework_1bar': {
        'label': 'Covalent Light-Element Framework (Non-Hydride, Stage 1)',
        'max_abs_mag_bohr': 0.25,
        'min_dos_at_ef': 0.15,
        'target_elements': ['B', 'C', 'N'],
        'min_target_ef_share': 0.35,
        'soft_mode_cutoff_cm1': -20.0,
        'sscha_watchlist_floor_cm1': -120.0,
    },
    'strained_film_1bar': {
        'label': 'Epitaxially Strained Film (1-bar Substrate Mimic, Stage 1)',
        'max_abs_mag_bohr': 0.50,
        'min_dos_at_ef': 0.15,
        'target_elements': ['H', 'B', 'C', 'N', 'O', 'Ni', 'Cu'],
        'min_target_ef_share': 0.25,
        'soft_mode_cutoff_cm1': -20.0,
        'sscha_watchlist_floor_cm1': -120.0,
    },
    'high_pressure_control': {
        'label': 'High-Pressure Positive Control (Not 1 Bar, Stage 1)',
        'max_abs_mag_bohr': 0.25,
        'min_dos_at_ef': 0.15,
        'target_elements': ['H'],
        'min_target_ef_share': 0.20,
        'soft_mode_cutoff_cm1': -20.0,
        'sscha_watchlist_floor_cm1': -150.0,
    },
}


def inputs(j):
    """Build deterministic QE input files for Stage-1 fast-fail prescreening."""
    n = lambda v: ' '.join(map(str, v))
    sp, pos, cell = j['species'], j['positions'], j['cell_angstrom']
    pre = j.get('prefix', 'pre')
    degauss = j.get('degauss', 0.02)
    smearing = j.get('smearing', 'methfessel-paxton')
    # Spin-polarized by default to catch Stoner / magnetic killers!
    nspin = int(j.get('prescreen_nspin', 2))
    mag_terms = []
    if nspin == 2:
        mags = j.get('starting_magnetization') or {}
        for idx, (el, _, _) in enumerate(sp, 1):
            # Seed small magnetization on every species so ferromagnetism can nucleate if favored
            val = mags.get(el, 0.2 if el not in ('H', 'Li', 'Na', 'K', 'Mg', 'Ca', 'Al') else 0.05)
            mag_terms.append(f'starting_magnetization({idx})={val}')
    mag_line = (f'\n nspin=2, {", ".join(mag_terms)}' if nspin == 2 else '')
    common_tail = (
        f"&electrons\n conv_thr={j.get('conv_thr', '1.0d-9')}, mixing_beta={j.get('mixing_beta', 0.35)}\n/\n"
        "ATOMIC_SPECIES\n"
        + ''.join(f'{el} {m} {upf}\n' for el, m, upf in sp)
        + "CELL_PARAMETERS angstrom\n"
        + ''.join(' '.join(f'{x:.8f}' for x in v) + '\n' for v in cell)
        + "ATOMIC_POSITIONS crystal\n"
        + ''.join(f'{el} ' + ' '.join(f'{x:.8f}' for x in xyz) + '\n' for el, *xyz in pos)
    )
    kscf = j.get('kscf_prescreen') or j.get('kscf') or [8, 8, 8]
    knscf = j.get('knscf_prescreen') or [min(16, max(k * 2, 12)) for k in kscf]
    sys_block = (
        f" ibrav=0, nat={len(pos)}, ntyp={len(sp)}, ecutwfc={j['ecutwfc']}, ecutrho={j['ecutrho']},\n"
        f" occupations='smearing', smearing='{smearing}', degauss={degauss}{mag_line}"
    )
    scf = (
        f"&control\n calculation='scf', prefix='{pre}', pseudo_dir='.', outdir='./tmp', "
        "tstress=.true., tprnfor=.true.\n/\n"
        f"&system\n{sys_block}\n/\n"
        + common_tail
        + f"K_POINTS automatic\n{n(kscf)} 0 0 0\n"
    )
    nscf = (
        f"&control\n calculation='nscf', prefix='{pre}', pseudo_dir='.', outdir='./tmp'\n/\n"
        f"&system\n{sys_block}\n/\n"
        + common_tail
        + f"K_POINTS automatic\n{n(knscf)} 0 0 0\n"
    )
    projwfc = (
        f"&projwfc\n prefix='{pre}', outdir='./tmp', filpdos='pdos', "
        f"degauss={j.get('dos_degauss', 0.015)}, DeltaE={j.get('dos_deltae', 0.05)}\n/\n"
    )
    out = {'scf.in': scf, 'nscf.in': nscf, 'projwfc.in': projwfc}

    # Optional single-qpoint phonon check (Gamma or zone-boundary q_check, e.g. [0.5, 0.5, 0.5])
    q_check = j.get('q_check')
    if q_check is not None:
        qx, qy, qz = [float(x) for x in q_check]
        is_gamma = abs(qx) < 1e-6 and abs(qy) < 1e-6 and abs(qz) < 1e-6
        ph_in = (
            f"Stage-1 single-q phonon spot check\n&inputph\n"
            f" prefix='{pre}', outdir='./tmp', fildyn='dyn.qcheck', tr2_ph=1.0d-12, "
            f"ldisp=.false., trans=.true.{', epsil=.false.' if is_gamma else ''}\n/\n"
            f"{qx:.6f} {qy:.6f} {qz:.6f}\n"
        )
        out['ph_spot.in'] = ph_in
        if is_gamma:
            out['dynmat.in'] = "&input\n fildyn='dyn.qcheck', asr='simple', filout='dynmat.out'\n/\n"
    return out


def _interp_pdos_total(text, ef_ev):
    """Interpolate total LDOS/DOS at ef_ev from a QE pdos_tot or pdos_atm file."""
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        toks = s.split()
        if len(toks) < 2:
            continue
        try:
            e = float(toks[0])
            # QE pdos_tot spin-polarized columns: E, dosup, dosdw, pdosup, pdosdw
            # QE pdos_atm spin-polarized columns: E, ldosup, ldosdw, ...
            val = float(toks[1]) + float(toks[2]) if len(toks) >= 3 else float(toks[1])
            rows.append((e, val))
        except ValueError:
            continue
    if len(rows) < 2:
        return None
    rows.sort(key=lambda r: r[0])
    if ef_ev < rows[0][0] or ef_ev > rows[-1][0]:
        return None
    for i in range(len(rows) - 1):
        e0, v0 = rows[i]
        e1, v1 = rows[i + 1]
        if e0 <= ef_ev <= e1:
            if e1 == e0:
                return v0
            t = (ef_ev - e0) / (e1 - e0)
            return v0 + t * (v1 - v0)
    return rows[-1][1]


def evaluate_prescreen(outputs, spec):
    """Evaluate Stage-1 kill gates offline from parsed QE outputs (scf.out, nscf.out, pdos_*, ph_spot.out).

    Returns a structured verdict:
      - 'PASS_TO_STAGE2_DFPT'
      - 'KILL_MAGNETIC'
      - 'KILL_INSULATOR'
      - 'KILL_LOW_LIGHT_ATOM_EF_SHARE'
      - 'KILL_SOFT_MODE_HARD'
      - 'WATCHLIST_SHALLOW_SOFT_MODE_SSCHA'
    """
    profile_id = spec.get('gate_profile') or (
        'high_pressure_control' if float(spec.get('pressure_gpa', 0.0) or 0.0) > 1.0 else 'hydride_1bar'
    )
    prof = GATE_PROFILES.get(profile_id, GATE_PROFILES['hydride_1bar'])
    scf_out = outputs.get('scf.out', '')
    nscf_out = outputs.get('nscf.out', '')

    energies = _FINAL_E_RE.findall(scf_out)
    pressures = _PRESS_RE.findall(scf_out)
    tmag = _TMAG_RE.findall(scf_out)
    amag = _AMAG_RE.findall(scf_out)
    ef_m = _EF_RE.findall(nscf_out) or _EF_RE.findall(scf_out)

    metrics = {
        'total_energy_ry': round(float(energies[-1]), 6) if energies else None,
        'pressure_kbar': round(float(pressures[-1]), 2) if pressures else None,
        'tot_mag_bohr': round(float(tmag[-1]), 4) if tmag else 0.0,
        'abs_mag_bohr': round(float(amag[-1]), 4) if amag else 0.0,
        'fermi_ev': round(float(ef_m[-1]), 4) if ef_m else None,
    }

    kills = []
    notes = []

    # Gate 1: Magnetism / Stoner killer
    if metrics['abs_mag_bohr'] > prof['max_abs_mag_bohr']:
        kills.append(
            f"stoner_magnetic: abs_mag={metrics['abs_mag_bohr']:.3f} > {prof['max_abs_mag_bohr']} Bohr/cell"
        )

    # Gate 2: Metallicity + target light-atom / sigma-band E_F share from projwfc PDOS
    if metrics['fermi_ev'] is not None and 'pdos.pdos_tot' in outputs:
        dos_tot = _interp_pdos_total(outputs['pdos.pdos_tot'], metrics['fermi_ev'])
        if dos_tot is not None:
            metrics['dos_at_ef'] = round(dos_tot, 4)
            if dos_tot < prof['min_dos_at_ef']:
                kills.append(f"insulator_or_pseudogap: N(E_F)={dos_tot:.3f} < {prof['min_dos_at_ef']} states/eV")
            # Sum projected LDOS for target elements (filenames like pdos.pdos_atm#2(H)_wfc#1(s))
            target_sum = 0.0
            found_atm = False
            for fname, text in outputs.items():
                m_el = re.search(r'pdos_atm#\d+\(([A-Za-z]+)\)', fname)
                if not m_el:
                    continue
                found_atm = True
                if m_el.group(1) in prof['target_elements']:
                    val = _interp_pdos_total(text, metrics['fermi_ev'])
                    if val is not None:
                        target_sum += val
            if found_atm and dos_tot > 0:
                share = target_sum / dos_tot
                metrics['target_ef_share'] = round(share, 4)
                if share < prof['min_target_ef_share']:
                    kills.append(
                        f"low_fast_mode_share: {'/'.join(prof['target_elements'])} E_F share={share:.2f} "
                        f"< {prof['min_target_ef_share']}"
                    )

    # Gate 3: Optional single-q phonon spot check + Raman/IR extraction
    sscha_watchlist = False
    if 'ph_spot.out' in outputs:
        freqs = sorted(float(x) for x in _FREQ_RE.findall(outputs['ph_spot.out']))
        q_check = spec.get('q_check') or [0.0, 0.0, 0.0]
        is_gamma = all(abs(float(x)) < 1e-6 for x in q_check)
        optical = freqs[3:] if (is_gamma and len(freqs) > 3) else freqs
        if optical:
            lowest = round(min(optical), 1)
            metrics['q_check'] = q_check
            metrics['lowest_qcheck_cm1'] = lowest
            if is_gamma:
                metrics['gamma_optical_cm1'] = [round(x, 1) for x in optical if x > 10.0]
            if lowest < prof['soft_mode_cutoff_cm1']:
                if lowest >= prof['sscha_watchlist_floor_cm1']:
                    sscha_watchlist = True
                    notes.append(
                        f'Shallow soft mode ({lowest} cm-1 in [{prof["sscha_watchlist_floor_cm1"]}, '
                        f'{prof["soft_mode_cutoff_cm1"]}] cm-1): tag for Tier-3 SSCHA quantum-stabilization watchlist.'
                    )
                    kills.append(f'shallow_soft_mode_sscha_needed: lowest={lowest} cm-1')
                else:
                    kills.append(f'harmonic_soft_mode: deep instability lowest={lowest} cm-1')

    if not kills:
        verdict = 'PASS_TO_STAGE2_DFPT'
    elif sscha_watchlist and len(kills) == 1:
        verdict = 'WATCHLIST_SHALLOW_SOFT_MODE_SSCHA'
    elif any(k.startswith('stoner_magnetic') for k in kills):
        verdict = 'KILL_MAGNETIC'
    elif any(k.startswith('insulator') for k in kills):
        verdict = 'KILL_INSULATOR'
    elif any(k.startswith('low_fast_mode_share') for k in kills):
        verdict = 'KILL_LOW_LIGHT_ATOM_EF_SHARE'
    else:
        verdict = 'KILL_SOFT_MODE_HARD'

    return {
        'schema': 'rtlab.prescreen.v1',
        'id': spec.get('id'),
        'gate_profile': profile_id,
        'verdict': verdict,
        'pass_to_stage2': verdict == 'PASS_TO_STAGE2_DFPT',
        'sscha_watchlist_candidate': sscha_watchlist,
        'metrics': metrics,
        'kills': kills,
        'notes': notes,
    }


def main(specfile, out):
    spec = json.loads(Path(specfile).read_text(encoding='utf-8'))
    out = Path(out).resolve()
    work = out / 'work'
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    qe = run_property.install()
    for f, sha in spec['upf'].items():
        run_property.fetch(UPF_URL + f, work / f, sha)
    ins = inputs(spec)
    for name, text in ins.items():
        (work / name).write_text(text)

    steps = [('pw.x', 'scf'), ('pw.x', 'nscf'), ('projwfc.x', 'projwfc')]
    if 'ph_spot.in' in ins:
        steps.append(('ph.x', 'ph_spot'))
    if 'dynmat.in' in ins:
        steps.append(('dynmat.x', 'dynmat'))

    ranks = int(os.environ.get('NP', max(1, (os.cpu_count() or 2) // 2)))
    env = {
        **os.environ, 'OMP_NUM_THREADS': '1', 'PATH': f'{qe}:{os.environ["PATH"]}',
        'OMPI_ALLOW_RUN_AS_ROOT': '1', 'OMPI_ALLOW_RUN_AS_ROOT_CONFIRM': '1',
        'OMPI_MCA_rmaps_base_oversubscribe': '1',
    }
    seconds = {}
    for exe, step in steps:
        t = time.time()
        print(f'[prescreen] {step} ...', end=' ', flush=True)
        with open(work / f'{step}.out', 'w') as o:
            rc = subprocess.run(['mpirun', '-np', str(ranks), exe, '-in', f'{step}.in'],
                                cwd=work, env=env, stdout=o, stderr=o).returncode
        seconds[step] = round(time.time() - t, 1)
        print(f'{seconds[step]} s', flush=True)
        if rc or 'JOB DONE' not in (work / f'{step}.out').read_text(errors='replace'):
            sys.exit(f'{step} did not finish; see {work}/{step}.out')

    outputs = {}
    for p in work.iterdir():
        if p.name.endswith('.out') or p.name.startswith('pdos.pdos_'):
            outputs[p.name] = p.read_text(errors='replace')
    verdict = evaluate_prescreen(outputs, spec)
    verdict['step_seconds'] = seconds
    verdict['total_seconds'] = round(time.time() - t0, 1)
    verdict['finished'] = time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime())
    (work / 'prescreen_verdict.json').write_text(json.dumps(verdict, indent=2) + '\n')

    bundle = out / f"{spec['id']}-prescreen.tgz"
    with tarfile.open(bundle, 'w:gz') as tar:
        for name in list(ins) + [f'{s}.out' for _, s in steps] + ['prescreen_verdict.json']:
            if (work / name).exists():
                tar.add(work / name, arcname=name)
        for p in sorted(work.glob('pdos.pdos_*')):
            tar.add(p, arcname=p.name)
    print(json.dumps(verdict, indent=2))
    print(f'\nPrescreen bundle: {bundle}')
    return bundle


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit('usage: python3 run_prescreen.py <spec.json> <outdir>')
    main(sys.argv[1], sys.argv[2])
