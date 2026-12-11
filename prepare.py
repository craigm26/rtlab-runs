#!/usr/bin/env python3
"""Turn a published structure into a 'crystal' donor job.   (lab side; donors never run this)

    python3 prepare.py spec.json OUTDIR [--np 2]

spec.json: {"id", "material", "question", "source": "where the structure is published",
            "cell_angstrom": [[3x3]], "positions": [["El", x, y, z], ...] (crystal),
            "pseudo": {"El": ["mass", "file.UPF"]}, "ecutwfc", "ecutrho", "degauss",
            "kscf", "kfit", "q", "matdyn", "relax_k", "press_kbar"}

It downloads and pins each pseudopotential (sha256 recorded in the job), relaxes cell and atoms with exactly those
files at the declared pressure (vc-relax, BFGS), and writes jobs/<id>.json with the relaxed geometry, so the job's
inputs are fixed text the judge can rebuild. The relaxation output is kept in OUTDIR as the record of where the
geometry came from.
"""
import hashlib, json, os, re, subprocess, sys, urllib.request
from pathlib import Path
import run


def relax(spec, work, np_):
    sp = [[el, float(m), f] for el, (m, f) in spec['pseudo'].items()]
    nat, ntyp = len(spec['positions']), len(sp)
    k = ' '.join(map(str, spec['relax_k']))
    text = f"""&control
 calculation='vc-relax', prefix='rx', pseudo_dir='.', outdir='./tmp', forc_conv_thr=1.0d-4, etot_conv_thr=1.0d-6, nstep=150
/
&system
 ibrav=0, nat={nat}, ntyp={ntyp}, ecutwfc={spec['ecutwfc']}, ecutrho={spec['ecutrho']},
 occupations='smearing', smearing='methfessel-paxton', degauss={spec['degauss']}
/
&electrons
 conv_thr=1.0d-10, mixing_beta=0.5
/
&ions
/
&cell
 press={spec.get('press_kbar', 0.0)}, press_conv_thr=0.2
/
ATOMIC_SPECIES
""" + ''.join(f'{el} {m} {f}\n' for el, m, f in sp) + 'CELL_PARAMETERS angstrom\n' + \
        ''.join(' '.join(f'{x:.8f}' for x in v) + '\n' for v in spec['cell_angstrom']) + 'ATOMIC_POSITIONS crystal\n' + \
        ''.join(f'{el} ' + ' '.join(f'{x:.8f}' for x in xyz) + '\n' for el, *xyz in spec['positions']) + f'K_POINTS automatic\n{k} 0 0 0\n'
    (work / 'relax.in').write_text(text)
    qe = run.install()
    env = {**os.environ, 'OMP_NUM_THREADS': '1', 'PATH': f'{qe}:{os.environ["PATH"]}'}
    with open(work / 'relax.out', 'w') as o:
        subprocess.run(['mpirun', '-np', str(np_), 'pw.x', '-in', 'relax.in'], cwd=work, env=env, stdout=o, stderr=o)
    out = (work / 'relax.out').read_text(errors='replace')
    if 'End final coordinates' not in out:
        sys.exit(f'relaxation did not converge; see {work}/relax.out')
    final = out[out.rindex('Begin final coordinates'):out.rindex('End final coordinates')]
    alat = re.search(r'CELL_PARAMETERS \((alat=\s*([\d.]+)|angstrom)\)', final)
    rows = re.findall(r'^\s*(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$', final.split('ATOMIC_POSITIONS')[0], re.M)
    scale = float(alat.group(2)) * 0.529177210903 if alat.group(2) else 1.0
    cell = [[round(float(x) * scale, 8) + 0.0 for x in r] for r in rows[-3:]]
    pos = [[m[0], *(round(float(x), 8) + 0.0 for x in m[1:])] for m in
           re.findall(r'^(\w+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$', final.split('ATOMIC_POSITIONS')[1], re.M)]
    p = re.findall(r'P=\s*(-?[\d.]+)', out)
    return cell, pos, float(p[-1]) if p else None


def main(specfile, outdir, np_=2):
    spec = json.loads(Path(specfile).read_text())
    work = Path(outdir).resolve() / spec['id']
    work.mkdir(parents=True, exist_ok=True)
    upf = {}
    for el, (m, f) in spec['pseudo'].items():
        dest = work / f
        if not dest.exists():
            run.retry(f'Downloading {f}', lambda: urllib.request.urlretrieve(run.UPF_URL + f, dest))
        upf[f] = hashlib.sha256(dest.read_bytes()).hexdigest()
    cell, pos, p = relax(spec, work, np_)
    job = {'id': spec['id'], 'schema': 'rtlab.donor-job.v1', 'material': spec['material'], 'published': True,
           'source': spec['source'], 'recipe': 'crystal', 'prefix': 'x',
           'species': [[el, float(m), f] for el, (m, f) in spec['pseudo'].items()],
           'cell_angstrom': cell, 'positions': pos, 'relaxed_pressure_kbar': p,
           'ecutwfc': spec['ecutwfc'], 'ecutrho': spec['ecutrho'], 'degauss': spec['degauss'],
           'kscf': spec['kscf'], 'kfit': spec['kfit'], 'q': spec['q'], 'matdyn': spec['matdyn'], 'upf': upf,
           'agree_within': spec.get('agree_within', 0.01), 'spectrum_within': 0.06,
           'question': spec['question'], 'known': None}
    Path('jobs', f"{spec['id']}.json").write_text(json.dumps(job, indent=1) + '\n')
    print(json.dumps({'job': f"jobs/{spec['id']}.json", 'pressure_kbar': p, 'cell': cell}, indent=1))


if __name__ == '__main__':
    a = sys.argv[1:]
    main(a[0], a[1], int(a[a.index('--np') + 1]) if '--np' in a else 2)
