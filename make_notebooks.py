"""Regenerate notebooks/*.ipynb from jobs/*.json. Run after any change to run.py or a job file:
the notebooks pin both by sha256, so an old notebook refuses to run changed code.
They fetch from the commit that last changed those files, never from main: raw.githubusercontent.com
caches a branch for minutes, so a notebook reading main right after a push gets the old file
(a lab run failed exactly that way on 2026-12-10). Commit and push run.py and the job files first."""
import hashlib, json, subprocess
from pathlib import Path
REPO = 'craigm26/rtlab-runs'
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s.splitlines(True)}
code = lambda s: {"cell_type": "code", "metadata": {"cellView": "form"}, "execution_count": None, "outputs": [], "source": s.splitlines(True)}
git = lambda *a: subprocess.run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()
TIMES = json.loads(Path('times.json').read_text())['jobs']


def when(job):
    """'about 18 minutes on a standard CPU, 8 on High-RAM', saying which figures are estimates."""
    (c, ck), (h, hk) = TIMES[job]['cpu'], TIMES[job]['cpu-highmem']
    tag = lambda k: '' if k == 'measured' else ' (estimated)'
    return f'about {c} minutes on a standard CPU{tag(ck)}, {h} on High-RAM{tag(hk)}'
def about(j):
    if j.get('about'):
        return j['about']
    return ("MgB₂ is a real superconductor, measured at 39 K. Its electrons pair up because the crystal's vibrations "
            "pull on them, and the question is how strong that pull is.")


for jf in sorted(Path('jobs').glob('*.json')):
    j, job = json.loads(jf.read_text()), jf.stem
    if git('status', '--porcelain', '--', 'run.py', str(jf)):
        raise SystemExit(f'commit run.py and {jf} before making notebooks')
    rev = git('log', '-1', '--format=%H', '--', 'run.py', str(jf))
    if git('branch', '-r', '--contains', rev) == '':
        raise SystemExit(f'push {rev[:7]} before making notebooks: they fetch from that commit')
    why = ("The lab already has this answer, so your run tests whether the method gives the same result on another machine."
           if j['known'] else "The lab needs two people who do not know each other's answer to get the same number.")
    why += (" Step 2 also prints the softest vibration it found." if j.get('recipe') == 'crystal' else '')
    cells = [md(f"""# Donate a run to RT Lab

**The question:** {j['question']}

{about(j)} This notebook computes it with a standard physics program called Quantum ESPRESSO. {why}

**What it uses:** a Colab CPU machine in your own account, on your own compute units, for {when(job)}. No GPU is needed: the program uses only the CPU, so a GPU costs more and does nothing. For a faster run, choose Runtime > Change runtime type > High-RAM. Please use an account with a positive compute unit balance, because Google restricts distributed computing on free accounts.

**What it does not do:** it asks for no password, token or Drive access, and it sends nothing. At the end you get a file, and you decide whether to share it.

Press the play button on each step, top to bottom. Keep this tab open while step 1 runs."""),
    code(f"""#@title 1. Run the calculation
import hashlib, importlib, sys, urllib.request
BASE = 'https://raw.githubusercontent.com/{REPO}/{rev}/'
for path, sha in {{'run.py': '{sha('run.py')}', 'jobs/{job}.json': '{sha(jf)}'}}.items():
    data = urllib.request.urlopen(BASE + path).read()
    assert hashlib.sha256(data).hexdigest() == sha, path + ' has changed since this notebook was made. Please open the newest notebook.'
    open('/content/' + path.split('/')[-1], 'wb').write(data)
sys.path.insert(0, '/content')
import run; importlib.reload(run)
result = run.main('/content/{job}.json', '/content/donor')
"""),
    code("""#@title 2. See your result
import re, numpy as np, matplotlib.pyplot as plt
w = '/content/donor/work/'
soft = []
for blk in open(w + 'elph.out').read().split('Diagonalizing the dynamical matrix')[1:]:
    f = sorted(float(x) for x in re.findall(r'freq \\(\\s*\\d+\\) =\\s*[-\\d.]+ \\[THz\\] =\\s*([-\\d.]+) \\[cm-1\\]', blk))
    soft += f[3:] if re.search(r'q = \\(\\s*0\\.0+\\s+0\\.0+\\s+0\\.0+\\s*\\)', blk) else f
if soft and min(soft) < -20:
    print(f'Softest vibration: {min(soft):.0f} cm-1. Negative means this crystal, as built, would not hold together:')
    print('it wants to distort. That is a real answer to the question, not a failed run. The coupling is not')
    print('defined for an unstable crystal, so there is no plot. Go on to step 3 and send the file.')
else:
    lam = []
    for x in re.findall(r'lambda\\s+(\\S+)\\s+dos', open(w + 'lambda').read()):
        try: lam.append(float(x))
        except ValueError: lam.append(float('nan'))
    d = np.array([[float(v) for v in l.split()[:2]] for l in open(w + 'a2F.dos4') if re.match(r'\\s*-?\\d', l)])
    mev, a2f = d[:, 0] * 13605.693, d[:, 1].clip(0)
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 3.8))
    a.fill_between(mev, a2f, color='#c8452c', lw=0); a.set(xlabel='vibration energy (meV)', ylabel='pull on the electrons', title='Which vibrations do the work'); a.set_ylim(0)
    b.plot(np.arange(1, len(lam) + 1) * .005, lam, 'o-', color='#1d1d1b'); b.set(xlabel='averaging width (Ry)', ylabel='total coupling', title='A settled answer would be a flat line'); b.set_ylim(0)
    for x in (a, b): x.spines[['top', 'right']].set_visible(False)
    plt.tight_layout(); plt.show()
    if soft: print(f'Softest vibration: {min(soft):.0f} cm-1 (negative means the crystal is unstable there)')
"""),
    code("""#@title 3. Download the result file
from google.colab import files
print('Your browser is saving', result.name, 'to its Downloads folder. Send that file in step 4.')
files.download(str(result))
"""),
    md(f"""## 4. Send it back, if you want to

Open [a new submission](https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{job}) and drag in the file from step 3 (in your Downloads folder, named `{job}-` and ending in `.tgz`). Issues are public, and so is your GitHub name there. On the board you can choose another name, or anonymous.

The file holds the inputs, the program's raw output, the processor model and the run time. You can open it and look before you send it.

Then choose **Runtime → Disconnect and delete runtime** so it stops using your units.""")]
    nb = {"cells": cells, "metadata": {"colab": {"name": f"RT Lab: {job}"}, "kernelspec": {"name": "python3", "display_name": "Python 3"}}, "nbformat": 4, "nbformat_minor": 0}
    Path(f'notebooks/{job}.ipynb').write_text(json.dumps(nb, indent=1, ensure_ascii=False) + '\n')
    print(job)
