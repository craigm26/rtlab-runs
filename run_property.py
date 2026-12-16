#!/usr/bin/env python3
"""Run one RT Lab general-property donor job: python3 run_property.py jobs/<job>.json OUTDIR

Installs Quantum ESPRESSO 7.4 from conda-forge, runs a published-crystal electronic/magnetic
property benchmark (pw.x scf -> pw.x nscf -> dos.x dos) for non-superconductor humanitarian
materials tracks (batteries, climate catalysts, rare-earth-free magnets, clean solar/electronics),
and packs the raw outputs into OUTDIR/<job>-<hash>.tgz. Sends nothing anywhere and reads nothing
from your account. Standard library only, so you can read all of it.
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
    """Wait and retry transient network errors before giving up."""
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


def inputs(j):
    """Recipe 'property': general published-crystal DFT benchmark (SCF + NSCF + DOS).
    Supports optional spin polarization (nspin=2 + starting_magnetization) and fixed or smeared
    occupations. The judge rebuilds every input text from the job JSON and compares byte-for-byte."""
    n = lambda v: ' '.join(map(str, v))
    sp, pos, cell = j['species'], j['positions'], j['cell_angstrom']
    pre = j['prefix']
    occ = j.get('occupations', 'smearing')
    sys_lines = [
        f" ibrav=0, nat={len(pos)}, ntyp={len(sp)}, ecutwfc={j['ecutwfc']}, ecutrho={j['ecutrho']},",
    ]
    if occ == 'fixed':
        nbnd_part = f", nbnd={int(j['nbnd'])}" if j.get('nbnd') else ''
        sys_lines.append(f" occupations='fixed'{nbnd_part},")
    else:
        sm = j.get('smearing', 'methfessel-paxton')
        sys_lines.append(f" occupations='smearing', smearing='{sm}', degauss={j.get('degauss', 0.02)},")
    if int(j.get('nspin', 1)) == 2:
        mags = j.get('starting_magnetization') or {}
        mag_terms = []
        for idx, (el, _, _) in enumerate(sp, 1):
            val = mags.get(el, mags.get(str(idx)))
            if val is not None:
                mag_terms.append(f"starting_magnetization({idx})={val}")
        mag_str = (', ' + ', '.join(mag_terms)) if mag_terms else ''
        sys_lines.append(f" nspin=2{mag_str},")
    sys_lines[-1] = sys_lines[-1].rstrip(',')
    sys_block = '\n'.join(sys_lines)
    conv_thr = j.get('conv_thr', '1.0d-9')
    mixing_beta = j.get('mixing_beta', 0.4)
    common_tail = (
        f"&electrons\n conv_thr={conv_thr}, mixing_beta={mixing_beta}\n/\n"
        "ATOMIC_SPECIES\n"
        + ''.join(f'{el} {m} {upf}\n' for el, m, upf in sp)
        + "CELL_PARAMETERS angstrom\n"
        + ''.join(' '.join(f'{x:.8f}' for x in v) + '\n' for v in cell)
        + "ATOMIC_POSITIONS crystal\n"
        + ''.join(f'{el} ' + ' '.join(f'{x:.8f}' for x in xyz) + '\n' for el, *xyz in pos)
    )
    scf = (
        f"&control\n calculation='scf', prefix='{pre}', pseudo_dir='.', outdir='./tmp', "
        "tstress=.true., tprnfor=.true.\n/\n"
        f"&system\n{sys_block}\n/\n"
        + common_tail
        + f"K_POINTS automatic\n{n(j['kscf'])} 0 0 0\n"
    )
    nscf = (
        f"&control\n calculation='nscf', prefix='{pre}', pseudo_dir='.', outdir='./tmp'\n/\n"
        f"&system\n{sys_block}\n/\n"
        + common_tail
        + f"K_POINTS automatic\n{n(j.get('knscf') or j['kscf'])} 0 0 0\n"
    )
    dos_degauss = j.get('dos_degauss', 0.01)
    dos_deltae = j.get('dos_deltae', 0.05)
    dos = (
        f"&dos\n prefix='{pre}', outdir='./tmp', fildos='dos.dat', "
        f"degauss={dos_degauss}, DeltaE={dos_deltae}\n/\n"
    )
    return {'scf.in': scf, 'nscf.in': nscf, 'dos.in': dos}


STEPS = [('pw.x', 'scf'), ('pw.x', 'nscf'), ('dos.x', 'dos')]
KEEP = ['scf.in', 'nscf.in', 'dos.in', 'scf.out', 'nscf.out', 'dos.out', 'dos.dat', 'run.json']


def install():
    qe = MM / 'root/envs/qe/bin'
    if not (qe / 'dos.x').exists():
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
    meta = {
        'schema': 'rtlab.donor-run.v1', 'job': j['id'], 'job_sha256': hashlib.sha256(Path(jobfile).read_bytes()).hexdigest(),
        'finished': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()), 'cpu': cpu.group(1) if cpu else platform.machine(),
        'ranks': ranks, 'step_seconds': seconds, 'total_seconds': round(time.time() - t0, 1),
        'recipe': 'property',
    }
    if j.get('track'):
        meta['track'] = j['track']
    (work / 'run.json').write_text(json.dumps(meta, indent=1))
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
