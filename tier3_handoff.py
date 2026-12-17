#!/usr/bin/env python3
"""Stage 3 Automated Partner HPC Handoff Pack Generator (EPW, SSCHA, 300 K AIMD).

    python3 tier3_handoff.py jobs/li2bh6-0gpa-q2.json ./handoff-out --methods sscha epw aimd

Generates reproducible, SHA-256-anchored Tier-3 Partner HPC starter packs so university
or national-lab clusters can immediately pick up:
  - Tier-1 hits that cleared all 6 kill gates -> EPW anisotropic / FBW Migdal-Eliashberg
  - Tier-1 shallow soft-mode near-misses (-120..-20 cm-1) -> python-sscha quantum ZPE
  - Metastable 1-bar phases -> 300 K finite-temperature AIMD kinetic survival test

Pure Python stdlib. Emits templates only (never claims computed measurements).
"""
import argparse
import hashlib
import json
from pathlib import Path


def _common_crystal_block(spec):
    sp = spec['species']
    cell = spec['cell_angstrom']
    pos = spec['positions']
    return (
        "ATOMIC_SPECIES\n"
        + ''.join(f'{el} {m} {upf}\n' for el, m, upf in sp)
        + "CELL_PARAMETERS angstrom\n"
        + ''.join(' '.join(f'{x:.8f}' for x in v) + '\n' for v in cell)
        + "ATOMIC_POSITIONS crystal\n"
        + ''.join(f'{el} ' + ' '.join(f'{x:.8f}' for x in xyz) + '\n' for el, *xyz in pos)
    )


def build_epw_pack(spec):
    """Generate anisotropic / full-bandwidth Migdal-Eliashberg EPW starter templates."""
    pre = spec.get('prefix', 'x')
    nat = len(spec['positions'])
    ntyp = len(spec['species'])
    kscf = ' '.join(map(str, spec.get('kscf', [12, 12, 12])))
    q = spec.get('q', [4, 4, 4])
    tail = _common_crystal_block(spec)

    scf = (
        f"&control\n calculation='scf', prefix='{pre}', pseudo_dir='./upf', outdir='./tmp'\n/\n"
        f"&system\n ibrav=0, nat={nat}, ntyp={ntyp}, ecutwfc={spec['ecutwfc']}, ecutrho={spec['ecutrho']},\n"
        f" occupations='smearing', smearing='methfessel-paxton', degauss={spec.get('degauss', 0.02)}\n/\n"
        f"&electrons\n conv_thr=1.0d-12\n/\n{tail}K_POINTS automatic\n{kscf} 0 0 0\n"
    )
    ph = (
        f"EPW coarse DFPT phonons for {spec['id']}\n&inputph\n"
        f" prefix='{pre}', outdir='./tmp', fildyn='{pre}.dyn', fildvscf='dvscf',\n"
        f" ldisp=.true., tr2_ph=1.0d-14, nq1={q[0]}, nq2={q[1]}, nq3={q[2]}\n/\n"
    )
    epw = (
        f"! EPW anisotropic / full-bandwidth Migdal-Eliashberg starter for {spec['id']}\n"
        f"! Verify Wannier90 disentanglement (<10-15 meV error near E_F) before trusting Delta_nk(T).\n"
        f"&inputepw\n"
        f"  prefix='{pre}', outdir='./tmp', dvscf_dir='./save',\n"
        f"  elph=.true., epbwrite=.true., epbread=.false., epwwrite=.true., epwread=.false.,\n"
        f"  wannierize=.true., auto_projections=.true., scdm_proj=.true.,\n"
        f"  eliashberg=.true., laniso=.true., limag=.true., fbw=.true.,\n"
        f"  muc=0.10, wscut=1.0, fsthick=0.4, degaussw=0.05, degaussq=0.5,\n"
        f"  nk1={spec.get('kscf', [12,12,12])[0]}, nk2={spec.get('kscf', [12,12,12])[1]}, nk3={spec.get('kscf', [12,12,12])[2]},\n"
        f"  nq1={q[0]}, nq2={q[1]}, nq3={q[2]},\n"
        f"  nkf1=36, nkf2=36, nkf3=36, nqf1=18, nqf2=18, nqf3=18\n/\n"
    )
    slurm = (
        "#!/bin/bash\n"
        f"#SBATCH --job-name=rtlab-epw-{spec['id']}\n"
        "#SBATCH --nodes=2\n#SBATCH --ntasks-per-node=64\n#SBATCH --time=24:00:00\n"
        "set -euo pipefail\n"
        "# Run inside QE 7.4 + EPW container/module\n"
        "srun pw.x -nk 4 -in scf.in > scf.out\n"
        "srun ph.x -nk 4 -in ph.in > ph.out\n"
        "# Run pp.py (from QE EPW/bin) to populate ./save before epw.x\n"
        "srun epw.x -nk 64 -in epw.in > epw.out\n"
    )
    return {'scf.in': scf, 'ph.in': ph, 'epw.in': epw, 'submit_epw.slurm': slurm}


def build_sscha_pack(spec):
    """Generate python-sscha quantum zero-point anharmonic stability starter pack."""
    script = f'''#!/usr/bin/env python3
"""Tier-3 python-sscha Quantum Anharmonic Stability Starter for {spec['id']} ({spec['material']}).

Tests whether quantum zero-point motion (SSCHA free-energy Hessian with 3rd/4th-order bubble)
stabilizes harmonic soft modes (or hardens harmonic phonons and lowers Tc).
Kill gates (notes/techniques-roadmap.md):
  - Kong-Liu effective sample size ratio >= 0.5 on final DFT population
  - Free-energy gradient converged
  - Free-energy Hessian minimum frequency >= -20 cm-1 across commensurate q-grid
  - Final force ensemble evaluated at full DFT (never MLIP-only without DFT reweighting)
"""
import json
from pathlib import Path

SPEC = json.loads(Path("source_spec.json").read_text())

def main():
    try:
        import cellconstructor as CC
        import cellconstructor.Phonons
        import sscha, sscha.Ensemble, sscha.SchaMinimizer, sscha.Relax
    except ImportError as exc:
        raise SystemExit(
            f"Install python-sscha and CellConstructor on your Tier-3 HPC environment: {{exc}}"
        )
    print(f"Loaded {{SPEC['id']}} ({{SPEC['material']}}): {{len(SPEC['positions'])}} atoms/primitive cell")
    print("Next steps on HPC:")
    print("  1. Initialize CellConstructor dynamical matrix from harmonic QE q-mesh (e.g. 2x2x2 supercell).")
    print("  2. Attach ASE Espresso calculator using the exact SHA-256 pinned UPFs in source_spec.json.")
    print("  3. Run sscha.Relax (T=0 K & T=300 K), verify kong_liu_ratio >= 0.5, then compute")
    print("     ensemble.get_free_energy_hessian(include_v4=True) for true quantum stability verdict.")

if __name__ == "__main__":
    main()
'''
    slurm = (
        "#!/bin/bash\n"
        f"#SBATCH --job-name=rtlab-sscha-{spec['id']}\n"
        "#SBATCH --nodes=4\n#SBATCH --ntasks-per-node=64\n#SBATCH --time=48:00:00\n"
        "set -euo pipefail\n"
        "python3 run_sscha_template.py\n"
    )
    return {'run_sscha_template.py': script, 'submit_sscha.slurm': slurm}


def build_aimd_pack(spec):
    """Generate 300 K finite-temperature Born-Oppenheimer MD starter to test kinetic trapping."""
    pre = spec.get('prefix', 'x')
    nat = len(spec['positions'])
    ntyp = len(spec['species'])
    tail = _common_crystal_block(spec)
    # 20 dt ~ 1 fs -> nstep=5000 (~5 ps initial kinetic survival smoke test; expand to 2x2x2 supercell on HPC)
    aimd = (
        f"! Stage-3 kinetic survival BOMD starter (293 K ambient temperature check for {spec['id']})\n"
        f"! Expand to a 2x2x2 supercell on Partner HPC and run >=10-20 ps to test H2 dimerization/collapse.\n"
        f"&control\n calculation='md', prefix='{pre}', pseudo_dir='./upf', outdir='./tmp',\n"
        f" dt=20.0, nstep=5000, tprnfor=.true., tstress=.true.\n/\n"
        f"&system\n ibrav=0, nat={nat}, ntyp={ntyp}, ecutwfc={spec['ecutwfc']}, ecutrho={spec['ecutrho']},\n"
        f" occupations='smearing', smearing='methfessel-paxton', degauss={spec.get('degauss', 0.02)}\n/\n"
        f"&electrons\n conv_thr=1.0d-8, mixing_beta=0.4\n/\n"
        f"&ions\n ion_temperature='rescaling', tempw=293.0, tolp=20.0\n/\n"
        f"{tail}K_POINTS automatic\n4 4 4 0 0 0\n"
    )
    return {'aimd_293k.in': aimd}


def generate_handoff(spec_path, out_dir, methods=('epw', 'sscha', 'aimd')):
    raw = Path(spec_path).read_bytes()
    spec = json.loads(raw.decode('utf-8'))
    if spec.get('published') is not True:
        raise ValueError('Refusing Tier-3 handoff for unpublished spec (published materials only).')
    if not spec.get('cell_angstrom') or not spec.get('positions'):
        raise ValueError('Spec must contain explicit cell_angstrom and positions.')

    dest = Path(out_dir).resolve() / f"{spec['id']}-tier3-handoff"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / 'source_spec.json').write_bytes(raw)

    builders = {'epw': build_epw_pack, 'sscha': build_sscha_pack, 'aimd': build_aimd_pack}
    created = {}
    for m in methods:
        if m not in builders:
            raise ValueError(f'Unknown handoff method {m!r}')
        sub = dest / m
        sub.mkdir(parents=True, exist_ok=True)
        files = builders[m](spec)
        for fn, text in files.items():
            (sub / fn).write_text(text, encoding='utf-8')
        created[m] = sorted(files)

    manifest = {
        'schema': 'rtlab.tier3-handoff.v1',
        'evidence_class': 'handoff_template',
        'note': 'Starter calculation inputs only — not a measurement or computed result. No room-temperature superconductor is claimed as found.',
        'source_job_id': spec['id'],
        'material': spec.get('material'),
        'pressure_gpa': float(spec.get('pressure_gpa', 0.0) or 0.0),
        'source_spec_sha256': hashlib.sha256(raw).hexdigest(),
        'upf_pins': spec.get('upf', {}),
        'methods_generated': created,
        'two_institution_policy': 'Any Tier-3 confirmation requires independent reproduction by a second institution or donor account.',
    }
    (dest / 'HANDOFF_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return dest, manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description='Generate Tier-3 Partner HPC handoff packs (EPW, SSCHA, AIMD)')
    ap.add_argument('spec', help='Path to published jobs/<id>.json or dryruns/<id>.json')
    ap.add_argument('outdir', help='Output directory')
    ap.add_argument('--methods', nargs='+', default=['epw', 'sscha', 'aimd'], choices=['epw', 'sscha', 'aimd'])
    args = ap.parse_args(argv)
    dest, manifest = generate_handoff(args.spec, args.outdir, methods=tuple(args.methods))
    print(f"Generated Tier-3 handoff pack at {dest}")
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
