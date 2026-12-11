#!/usr/bin/env python3
"""Run one RT Lab donor job: python3 run.py jobs/mgb2-grid-16.json OUTDIR

Installs Quantum ESPRESSO 7.4 from conda-forge, runs the calculation the job file describes
and packs the raw outputs into OUTDIR/<job>-<hash>.tgz. It sends nothing anywhere and reads
nothing from your account. Standard library only, so you can read all of it.
"""
import hashlib, json, os, platform, re, subprocess, sys, tarfile, time, urllib.request
from pathlib import Path

MM = Path(os.environ.get('RTLAB_MM', '/opt/rtlab-mm'))
UPF_URL = 'https://pseudopotentials.quantum-espresso.org/upf_files/'
# pinned, not "latest": a moving installer is a different program every few weeks
MM_URL = 'https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-linux-'
MM_SHA = {'64': '701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd',
          'aarch64': '3bb56786e21b9b24024f599fe9185b4a59dc3f9f59937a42311ee583adbbb23c'}


def retry(what, fn, tries=4):
    """Servers blink (GitHub returned a 504 to a lab run on 2026-12-10). Wait and try again before giving up."""
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            if i == tries - 1:
                raise
            print(f'\n{what} failed ({type(e).__name__}: {str(e)[:80]}); trying again in {15 * 2 ** i} s', flush=True)
            time.sleep(15 * 2 ** i)


def fetch(url, dest, sha):
    """Download, then refuse the file unless it is byte for byte the one declared."""
    retry(f'Downloading {url.rsplit("/", 1)[-1]}', lambda: urllib.request.urlretrieve(url, dest))
    got = hashlib.sha256(Path(dest).read_bytes()).hexdigest()
    if got != sha:
        sys.exit(f'{url.rsplit("/", 1)[-1]} is not the file this job was declared with ({got}); stopping')


def crystal_inputs(j):
    """Recipe 'crystal': any published structure, fixed by the job file (cell in angstrom, crystal coordinates,
    pslibrary pseudopotentials pinned by sha256). The geometry is relaxed by the lab beforehand with the same
    pseudopotentials and declared in the job, so every input here is text the judge can rebuild."""
    n = lambda v: ' '.join(map(str, v))
    sp, pos, cell = j['species'], j['positions'], j['cell_angstrom']
    masses = ', '.join(f'amass({i})={m}' for i, (_, m, _) in enumerate(sp, 1))
    pre = j['prefix']
    scf = f"""&control
 calculation='scf', prefix='{pre}', pseudo_dir='.', outdir='./tmp'
/
&system
 ibrav=0, nat={len(pos)}, ntyp={len(sp)}, ecutwfc={j['ecutwfc']}, ecutrho={j['ecutrho']},
 occupations='smearing', smearing='methfessel-paxton', degauss={j['degauss']}LA2F
/
&electrons
 conv_thr=1.0d-11, mixing_beta=0.5
/
ATOMIC_SPECIES
""" + ''.join(f'{el} {m} {upf}\n' for el, m, upf in sp) + "CELL_PARAMETERS angstrom\n" + \
        ''.join(' '.join(f'{x:.8f}' for x in v) + '\n' for v in cell) + "ATOMIC_POSITIONS crystal\n" + \
        ''.join(f'{el} ' + ' '.join(f'{x:.8f}' for x in xyz) + '\n' for el, *xyz in pos) + "K_POINTS automatic\nKMESH 0 0 0\n"
    q, m = j['q'], j['matdyn']
    return {
        'fit.in': scf.replace('LA2F', ', la2F=.true.').replace('KMESH', n(j['kfit'])),
        'scf.in': scf.replace('LA2F', '').replace('KMESH', n(j['kscf'])),
        'elph.in': f"""Electron-phonon coefficients for {j['material']}
&inputph
 tr2_ph=1.0d-14, prefix='{pre}', fildvscf='{pre}dv', {masses}, outdir='./tmp',
 fildyn='{pre}.dyn', trans=.true., electron_phonon='interpolated',
 el_ph_sigma=0.005, el_ph_nsigma=10, ldisp=.true., nq1={q[0]}, nq2={q[1]}, nq3={q[2]}
/
""",
        'q2r.in': f"""&input
 zasr='crystal', fildyn='{pre}.dyn', flfrc='{pre}.fc', la2F=.true.
/
""",
        'matdyn.in': f"""&input
 asr='crystal', {masses}, flfrc='{pre}.fc', flfrq='{pre}.freq', la2F=.true.,
 dos=.true., fldos='phonon.dos', nk1={m[0]}, nk2={m[1]}, nk3={m[2]}, ndos=200
/
"""}


def inputs(j):
    """Every input file, as text. The judge rebuilds these and compares them with yours."""
    if j.get('recipe') == 'crystal':
        return crystal_inputs(j)
    n = lambda v: ' '.join(map(str, v))
    scf = f"""&control
 calculation='scf', prefix='mgb2', pseudo_dir='.', outdir='./tmp'
/
&system
 ibrav=4, celldm(1)=5.8260, celldm(3)=1.1420, nat=3, ntyp=2, ecutwfc=40.0,
 occupations='smearing', smearing='methfessel-paxton', degauss=0.02LA2F
/
&electrons
 conv_thr=1.0d-10, mixing_beta=0.7
/
ATOMIC_SPECIES
Mg 24.305 Mg.pz-n-vbc.UPF
B  10.811 B.pz-vbc.UPF
ATOMIC_POSITIONS crystal
Mg 0.000000 0.000000 0.000000
B  0.333333 0.666667 0.500000
B  0.666667 0.333333 0.500000
K_POINTS automatic
KMESH 0 0 0
"""
    q, m = j['q'], j['matdyn']
    return {
        'fit.in': scf.replace('LA2F', ', la2F=.true.').replace('KMESH', n(j['kfit'])),
        'scf.in': scf.replace('LA2F', '').replace('KMESH', n(j['kscf'])),
        'elph.in': f"""Electron-phonon coefficients for MgB2
&inputph
 tr2_ph=1.0d-12, prefix='mgb2', fildvscf='mgb2dv', amass(1)=24.305, amass(2)=10.811, outdir='./tmp',
 fildyn='mgb2.dyn', trans=.true., electron_phonon='interpolated',
 el_ph_sigma=0.005, el_ph_nsigma=10, ldisp=.true., nq1={q[0]}, nq2={q[1]}, nq3={q[2]}
/
""",
        'q2r.in': """&input
 zasr='simple', fildyn='mgb2.dyn', flfrc='mgb2.fc', la2F=.true.
/
""",
        'matdyn.in': f"""&input
 asr='simple', amass(1)=24.305, amass(2)=10.811, flfrc='mgb2.fc', flfrq='mgb2.freq', la2F=.true.,
 dos=.true., fldos='phonon.dos', nk1={m[0]}, nk2={m[1]}, nk3={m[2]}, ndos=100
/
"""}


STEPS = [('pw.x', 'fit'), ('pw.x', 'scf'), ('ph.x', 'elph'), ('q2r.x', 'q2r'), ('matdyn.x', 'matdyn')]
KEEP = ['fit.in', 'scf.in', 'elph.in', 'q2r.in', 'matdyn.in', 'fit.out', 'scf.out', 'elph.out', 'q2r.out',
        'matdyn.out', 'lambda', 'phonon.dos', 'run.json'] + [f'a2F.dos{i}' for i in range(1, 11)]


def install():
    qe = MM / 'root/envs/qe/bin'
    if not (qe / 'ph.x').exists():
        MM.mkdir(parents=True, exist_ok=True)
        arch = {'x86_64': '64', 'aarch64': 'aarch64'}[platform.machine()]
        fetch(MM_URL + arch, MM / 'micromamba', MM_SHA[arch])
        (MM / 'micromamba').chmod(0o755)
        retry('Installing Quantum ESPRESSO', lambda: subprocess.run(
            [str(MM / 'micromamba'), 'create', '-y', '-q', '-n', 'qe', '-c', 'conda-forge', 'qe=7.4'],
            check=True, env={**os.environ, 'MAMBA_ROOT_PREFIX': str(MM / 'root')}))
    return qe


def main(jobfile, out):
    j = json.loads(Path(jobfile).read_text())
    out = Path(out).resolve()
    work = out / 'work'
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    print('Installing Quantum ESPRESSO ...', flush=True)
    qe = install()
    for f, sha in j['upf'].items():
        fetch(UPF_URL + f, work / f, sha)
    for name, text in inputs(j).items():
        (work / name).write_text(text)
    ranks = int(os.environ.get('NP', max(1, (os.cpu_count() or 2) // 2)))
    env = {**os.environ, 'OMP_NUM_THREADS': '1', 'PATH': f'{qe}:{os.environ["PATH"]}', 'OMPI_ALLOW_RUN_AS_ROOT': '1',
           'OMPI_ALLOW_RUN_AS_ROOT_CONFIRM': '1', 'OMPI_MCA_rmaps_base_oversubscribe': '1'}
    seconds = {}
    for exe, step in STEPS:
        t = time.time()
        print(f'{step} ...', end=' ', flush=True)
        with open(work / f'{step}.out', 'w') as o:
            rc = subprocess.run(['mpirun', '-np', str(ranks), exe, '-in', f'{step}.in'], cwd=work, env=env, stdout=o, stderr=o).returncode
        seconds[step] = round(time.time() - t, 1)
        print(f'{seconds[step]} s', flush=True)
        if rc or 'JOB DONE' not in (work / f'{step}.out').read_text(errors='replace'):
            sys.exit(f'{step} did not finish; the last lines of {work}/{step}.out say why')
    cpu = re.search(r'model name\s*:\s*(.+)', Path('/proc/cpuinfo').read_text())
    # no hostname, no user name, no account: only what explains a numerical difference
    (work / 'run.json').write_text(json.dumps({
        'schema': 'rtlab.donor-run.v1', 'job': j['id'], 'job_sha256': hashlib.sha256(Path(jobfile).read_bytes()).hexdigest(),
        'finished': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'cpu': cpu.group(1) if cpu else platform.machine(),
        'ranks': ranks, 'step_seconds': seconds, 'total_seconds': round(time.time() - t0, 1)}, indent=1))
    tmp = out / 'bundle.tgz'
    with tarfile.open(tmp, 'w:gz') as t:
        for f in KEEP:
            t.add(work / f, arcname=f)
    final = out / f"{j['id']}-{hashlib.sha256(tmp.read_bytes()).hexdigest()[:10]}.tgz"
    tmp.rename(final)
    print(f'\nDone in {(time.time() - t0) / 60:.0f} min. Result file: {final}')
    return final


if __name__ == '__main__':
    main(*sys.argv[1:3])
