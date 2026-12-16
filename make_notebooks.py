"""Regenerate notebooks/*.ipynb from jobs/*.json, plus notebooks/auto-donor.ipynb.

Run after any change to run.py or a job file: the per-job notebooks pin both by sha256,
so an old notebook refuses to run changed code. They fetch from the commit that last
changed those files, never from main: raw.githubusercontent.com caches a branch for
minutes, so a notebook reading main right after a push gets the old file (a lab run
failed exactly that way on 2026-12-10). Commit and push run.py and the job files first.

Pass --auto-only to regenerate only notebooks/auto-donor.ipynb.
"""
import argparse, hashlib, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = 'craigm26/rtlab-runs'
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s.splitlines(True)}
code = lambda s: {"cell_type": "code", "metadata": {"cellView": "form"}, "execution_count": None, "outputs": [], "source": s.splitlines(True)}
git = lambda *a: subprocess.run(['git', *a], cwd=HERE, check=True, capture_output=True, text=True).stdout.strip()


PLOT_CODE = """import re, numpy as np, matplotlib.pyplot as plt
w = '/content/donor/work/'
soft = []
for blk in open(w + 'elph.out').read().split('Diagonalizing the dynamical matrix')[1:]:
    f = sorted(float(x) for x in re.findall(r'freq \\(\\s*\\d+\\) =\\s*[-\\d.]+ \\[THz\\] =\\s*([-\\d.]+) \\[cm-1\\]', blk))
    soft += f[3:] if re.search(r'q = \\(\\s*0\\.0+\\s+0\\.0+\\s+0\\.0+\\s*\\)', blk) else f
if soft and min(soft) < -20:
    print(f'Softest vibration: {min(soft):.0f} cm-1. Negative means this crystal, as built, would not hold together:')
    print('it wants to distort. That is a real answer to the question, not a failed run. The coupling is not')
    print('defined for an unstable crystal, so there is no plot. Go on to the download step and send the file.')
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
"""

UNASSIGN_BODY = """import os, time, urllib.request
if not auto_disconnect:
    print('auto_disconnect is off; remember to choose Runtime -> Disconnect and delete runtime when done.')
elif not globals().get('_rtlab_save_link_shown'):
    print('Skipping auto-disconnect because the Save link from the previous step did not render; save your .tgz first, then choose Runtime -> Disconnect and delete runtime.')
else:
    if wait_seconds > 0:
        print(f'Waiting {wait_seconds}s so your browser finishes saving the .tgz before disconnecting (the Save link above also works after disconnect)...')
        time.sleep(wait_seconds)
    try:
        from google.colab import runtime
        print('Disconnecting runtime via google.colab.runtime.unassign() ...')
        runtime.unassign()
    except Exception as e:
        addr = os.environ.get('TBE_RUNTIME_ADDR')
        if addr:
            print(f'Fallback disconnect via http://{addr}/unassign ...')
            urllib.request.urlopen(
                urllib.request.Request(f'http://{addr}/unassign', method='POST', data=b''),
                timeout=20,
            )
        else:
            print(f'Could not auto-disconnect ({e}); please choose Runtime -> Disconnect and delete runtime.')
"""


def when(job, times_jobs):
    """'about 18 minutes on a standard CPU, 8 on High-RAM', saying which figures are estimates."""
    (c, ck), (h, hk) = times_jobs[job]['cpu'], times_jobs[job]['cpu-highmem']
    tag = lambda k: '' if k == 'measured' else ' (estimated)'
    return f'about {c} minutes on a standard CPU{tag(ck)}, {h} on High-RAM{tag(hk)}'


def about(j):
    if j.get('about'):
        return j['about']
    return ("MgB₂ is a real superconductor, measured at 39 K. Its electrons pair up because the crystal's vibrations "
            "pull on them, and the question is how strong that pull is.")


def build_job_notebook(jf, times_jobs, rev):
    j, job = json.loads(Path(jf).read_text()), Path(jf).stem
    why = ("The lab already has this answer, so your run tests whether the method gives the same result on another machine."
           if j['known'] else "The lab needs two people who do not know each other's answer to get the same number.")
    why += (" Step 2 also prints the softest vibration it found." if j.get('recipe') == 'crystal' else '')
    cells = [
        md(f"""# Donate a run to RT Lab

**No coding or physics degree needed.** If you have **Google AI Pro**, **Google AI Ultra**, or **Colab Pro**, your plan already includes monthly Google Colab compute units that expire if unused (check yours via **Runtime → View resources**). Running this notebook uses roughly **0.03 to 0.15 of one unit** on CPU to independently double-check a real published crystal calculation — helping a transparent public search for room-temperature superconductivity. New here? Read the 2-minute plain-English guide at **[craigmerry.com/rtlab/start.html](https://craigmerry.com/rtlab/start.html)**.

**The question:** {j['question']}

{about(j)} This notebook computes it with a standard open-source physics program called Quantum ESPRESSO. {why}

**What it uses:** a Colab CPU machine in your own account, on your own compute units, for {when(job, times_jobs)}. No GPU is needed: the program uses only the CPU, so a GPU costs more and does nothing. For a faster run, choose **Runtime → Change runtime type → High-RAM**. Please use an account with a positive compute unit balance, because Google restricts distributed computing on free accounts.

**What it does not do:** it asks for no password, token or Drive access, and it sends nothing on its own. At the end you get a file, and you decide whether to share it.

**Public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

**Quick steps:** Choose **Runtime → Run all** (click *Run anyway* on Colab's standard GitHub warning), keep this tab open until step 3 downloads your `.tgz` file, and drop it on **[submit.craigmerry.com](https://submit.craigmerry.com/?job={job})**."""),
        code(f"""#@title 1. Run the calculation
import hashlib, importlib, sys, urllib.request
BASE = 'https://raw.githubusercontent.com/{REPO}/{rev}/'
for path, sha in {{'run.py': '{sha(HERE / 'run.py')}', 'jobs/{job}.json': '{sha(jf)}'}}.items():
    data = urllib.request.urlopen(BASE + path).read()
    assert hashlib.sha256(data).hexdigest() == sha, path + ' has changed since this notebook was made. Please open the newest notebook.'
    open('/content/' + path.split('/')[-1], 'wb').write(data)
sys.path.insert(0, '/content')
import run; importlib.reload(run)
result = run.main('/content/{job}.json', '/content/donor')
"""),
        code("#@title 2. See your result\n" + PLOT_CODE),
        code("""#@title 3. Download the result file
import base64, html
from IPython.display import HTML, display
from google.colab import files
_rtlab_save_link_shown = False
# A save link that carries the file itself, so it still works if the download below stalls or the runtime disconnects.
_b64 = base64.b64encode(result.read_bytes()).decode()
display(HTML(f'<p style="font-size:1.1em"><a download="{html.escape(result.name, quote=True)}" href="data:application/gzip;base64,{_b64}" '
             f'style="padding:8px 14px;border-radius:999px;background:#17210f;color:#edf1dc;text-decoration:none;font-weight:700">'
             f'Save {html.escape(result.name)}</a> &nbsp;If it did not download by itself, click this. It works even after the runtime disconnects.</p>'))
_rtlab_save_link_shown = True
print('Your browser is saving', result.name, 'to its Downloads folder. Send that file in step 4.')
files.download(str(result))
"""),
        md(f"""## 4. Send it back, if you want to

Open **[submit.craigmerry.com](https://submit.craigmerry.com/?job={job})**, sign in with GitHub, and drop in the file from step 3 (in your Downloads folder, named `{job}-` and ending in `.tgz`). The page checks it and shows the verdict in a few minutes. On the board you can choose a name, or anonymous.

No GitHub sign-in on that page? [Send it as a GitHub issue](https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{job}) instead. Issues are public, and so is your GitHub name there.

The file holds the inputs, the program's raw output, the processor model and the run time. You can open it and look before you send it.

Run the optional disconnect cell below (or choose **Runtime → Disconnect and delete runtime**) so this VM stops using your compute units."""),
        code(
            "#@title 4b. Disconnect runtime and stop billing (optional)\n"
            "auto_disconnect = True #@param {type:\"boolean\"}\n"
            "wait_seconds = 60 #@param {type:\"integer\"}\n"
            + UNASSIGN_BODY
        ),
    ]
    return {
        "cells": cells,
        "metadata": {
            "colab": {"name": f"RT Lab: {job}"},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }


def build_auto_donor_notebook():
    """Single one-click Colab notebook that auto-picks an open/needed job and verifies SHA-256 pins."""
    cells = [
        md(f"""# Donate a run to RT Lab — 1-click Auto-Donor

**No coding or physics background needed.** If you subscribe to **Google AI Pro**, **Google AI Ultra**, or **Colab Pro**, your plan already includes monthly Google Colab compute units that expire if unused (check yours right now via **Runtime → View resources**). Pressing **Runtime → Run all** uses a tiny slice of one unit (~0.03 to 0.15 units, CPU-only, 8–34 minutes) to independently double-check one published crystal calculation for [RT Lab](https://craigmerry.com/rtlab/).

Want the 2-minute plain-English story of why room-temperature superconductivity could transform clean power grids, helium-free medical MRIs, and fusion magnets? Read **[craigmerry.com/rtlab/start.html](https://craigmerry.com/rtlab/start.html)**.

**Quick 3-step guide (zero coding):**
1. Choose **Runtime → Run all** above (if Colab shows its standard reminder that this notebook came from GitHub, click **Run anyway**). Optional: **Runtime → Change runtime type → High-RAM** runs ~2x faster.
2. Keep this tab open for ~10–30 minutes while your cloud CPU checks one published crystal and saves a `.tgz` file to your Downloads folder (the VM disconnects itself automatically when done so no extra units are burned).
3. Drop the `.tgz` file on **[submit.craigmerry.com](https://submit.craigmerry.com)** (sign in with GitHub so nobody can confirm their own run; pick any board name or stay anonymous).

**Public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

**What it does not do:** asks for no password, token, or Google Drive access, never uses expensive GPUs, and sends nothing on its own.

**Under the hood (for physicists & auditors):**
- Reads live [board.json](https://github.com/{REPO}/blob/main/board.json) and [times.json](https://github.com/{REPO}/blob/main/times.json) to pick an `open` or `needs a second run` job within your time budget (randomized to avoid stampedes).
- Reads commit-pinned SHA-256 hashes from that job's committed notebook for `run.py` and `jobs/<job>.json`, downloads both from that pinned commit, and refuses to run if a single byte differs.
- Runs Quantum ESPRESSO 7.4 on CPU, plots the result, downloads the `.tgz`, prints a direct dropbox + GitHub submission link, and auto-disconnects the Colab runtime."""),
        code(f"""#@title 1. Settings & pick an open job
job_mode = "auto-pick needed" #@param ["auto-pick needed", "specific job"]
specific_job = "" #@param {{type:"string"}}
max_minutes_budget = 60 #@param {{type:"slider", min:15, max:180, step:5}}
auto_disconnect = True #@param {{type:"boolean"}}

import hashlib, json, os, random, re, urllib.request
from pathlib import Path

REPO = '{REPO}'
RAW_MAIN = f'https://raw.githubusercontent.com/{{REPO}}/main/'

# Detect whether this Colab runtime is High-RAM (~8+ vCPUs / >=24 GB RAM) or standard CPU.
mem_gb = 0.0
try:
    m = re.search(r'MemTotal:\\s*(\\d+)\\s*kB', Path('/proc/meminfo').read_text())
    if m:
        mem_gb = int(m.group(1)) / (1024 * 1024)
except Exception:
    pass
machine = 'cpu-highmem' if (os.cpu_count() or 2) >= 6 or mem_gb >= 24 else 'cpu'
print(f'Runtime detected: {{machine}} ({{os.cpu_count()}} vCPUs, ~{{mem_gb:.1f}} GB RAM)')

board = json.loads(urllib.request.urlopen(RAW_MAIN + 'board.json', timeout=30).read())
times = json.loads(urllib.request.urlopen(RAW_MAIN + 'times.json', timeout=30).read())
time_jobs = times.get('jobs', {{}})

def est_minutes(job_id):
    entry = time_jobs.get(job_id, {{}})
    val = entry.get(machine)
    if isinstance(val, list) and val:
        return float(val[0])
    return None

if job_mode == 'specific job':
    JOB = specific_job.strip()
    assert re.fullmatch(r'[a-z0-9-]{{3,40}}', JOB) and JOB in board['jobs'], (
        f'Unknown job {{JOB!r}}. Available jobs: {{", ".join(sorted(board["jobs"]))}}'
    )
else:
    open_jobs = [j for j, v in board['jobs'].items() if v.get('state') == 'open' and re.fullmatch(r'[a-z0-9-]{{3,40}}', j)]
    second_jobs = [j for j, v in board['jobs'].items() if v.get('state') == 'needs a second run' and re.fullmatch(r'[a-z0-9-]{{3,40}}', j)]
    def fits(jobs):
        return sorted(j for j in jobs if est_minutes(j) is None or est_minutes(j) <= max_minutes_budget)
    pool = fits(open_jobs) or fits(second_jobs)
    if not pool:
        all_needed = sorted(open_jobs + second_jobs)
        assert all_needed, 'Every job on the board is already confirmed! Thank you.'
        shortest = min(all_needed, key=lambda j: est_minutes(j) or 999)
        raise SystemExit(
            f'No needed job fits max_minutes_budget={{max_minutes_budget}} min on {{machine}}. '
            f'Shortest needed job is {{shortest}} (~{{est_minutes(shortest):.0f}} min). '
            'Raise max_minutes_budget or switch to Runtime > Change runtime type > High-RAM.'
        )
    JOB = random.choice(pool)

info = board['jobs'][JOB]
est = est_minutes(JOB)
print(f'Selected job: {{JOB}} (state: {{info["state"]}}, ~{{est:.0f}} min on {{machine}})' if est else f'Selected job: {{JOB}} (state: {{info["state"]}})')
print('Question:', info['question'])

# Fetch the job's committed per-job notebook and verify commit-pinned SHA-256 hashes for run.py & jobs/<JOB>.json.
nb = json.loads(urllib.request.urlopen(f'{{RAW_MAIN}}notebooks/{{JOB}}.ipynb', timeout=30).read())
cell1 = ''.join(next(c for c in nb['cells'] if c['cell_type'] == 'code')['source'])
base_m = re.search(rf"BASE\\s*=\\s*'(https://raw\\.githubusercontent\\.com/{{re.escape(REPO)}}/[0-9a-f]{{{{40}}}}/)'", cell1)
assert base_m, f'Could not find commit-pinned BASE URL in notebooks/{{JOB}}.ipynb'
PINNED_BASE = base_m.group(1)
pins = dict(re.findall(r"'([^']+)':\\s*'([0-9a-f]{{64}})'", cell1))
assert 'run.py' in pins and f'jobs/{{JOB}}.json' in pins, f'Missing SHA-256 pins in notebooks/{{JOB}}.ipynb'

for path in ('run.py', f'jobs/{{JOB}}.json'):
    data = urllib.request.urlopen(PINNED_BASE + path, timeout=60).read()
    got = hashlib.sha256(data).hexdigest()
    assert got == pins[path], f'{{path}} SHA-256 mismatch (got {{got}}, expected {{pins[path]}})'
    Path('/content/' + path.split('/')[-1]).write_bytes(data)
    print(f'Verified {{path}} (sha256 {{got[:12]}}...)')
"""),
        code("""#@title 2. Run the calculation
import importlib, sys
sys.path.insert(0, '/content')
import run; importlib.reload(run)
result = run.main(f'/content/{JOB}.json', '/content/donor')
"""),
        code("#@title 3. See your result\n" + PLOT_CODE),
        code(f"""#@title 4. Download result & get submission link
import base64
from google.colab import files
_rtlab_save_link_shown = False
submit_url = f'https://submit.craigmerry.com/?job={{JOB}}'
try:
    import html as _h
    from IPython.display import HTML as _H, display as _d
    # A save link that carries the file itself, so it still works if the download stalls or the runtime disconnects.
    _b64 = base64.b64encode(result.read_bytes()).decode()
    _d(_H(f'<p style="font-size:1.1em"><a download="{{_h.escape(result.name, quote=True)}}" href="data:application/gzip;base64,{{_b64}}" '
          f'style="padding:8px 14px;border-radius:999px;background:#17210f;color:#edf1dc;text-decoration:none;font-weight:700">'
          f'Save {{_h.escape(result.name)}}</a> &nbsp;If it did not download by itself, click this. It works even after the runtime disconnects.</p>'))
    _rtlab_save_link_shown = True
except Exception:
    pass
print('Saving', result.name, 'to your browser Downloads folder...')
files.download(str(result))
issue_url = f'https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{{JOB}}'
print('\\nSubmit your result file here (drag in ' + result.name + '):')
print(submit_url)
print('No GitHub sign-in on that page? Send it as a GitHub issue instead:', issue_url)
try:
    import html
    from IPython.display import HTML, display
    display(HTML(
        f'<p style="font-size:1.05em"><strong>Next step:</strong> '
        f'<a href="{{html.escape(submit_url, quote=True)}}" target="_blank" rel="noopener">Open the RT Lab dropbox for {{html.escape(JOB)}}</a>, '
        f'sign in with GitHub and drop in <code>{{html.escape(result.name)}}</code> from your Downloads folder.</p>'
    ))
except Exception:
    pass
"""),
        code(
            "#@title 5. Disconnect runtime and stop billing\n"
            "wait_seconds = 60 #@param {type:\"integer\"}\n"
            "auto_disconnect = bool(globals().get('auto_disconnect', True))\n"
            + UNASSIGN_BODY
        ),
    ]
    return {
        "cells": cells,
        "metadata": {
            "colab": {"name": "RT Lab: Donate a run (auto-pick)"},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--auto-only', action='store_true', help='only regenerate notebooks/auto-donor.ipynb')
    a = p.parse_args(argv)
    nb_dir = HERE / 'notebooks'
    nb_dir.mkdir(exist_ok=True)
    if not a.auto_only:
        times_jobs = json.loads((HERE / 'times.json').read_text())['jobs']
        for jf in sorted((HERE / 'jobs').glob('*.json')):
            rel_jf = str(jf.relative_to(HERE))
            if git('status', '--porcelain', '--', 'run.py', rel_jf):
                raise SystemExit(f'commit run.py and {rel_jf} before making notebooks')
            rev = git('log', '-1', '--format=%H', '--', 'run.py', rel_jf)
            if git('branch', '-r', '--contains', rev) == '':
                raise SystemExit(f'push {rev[:7]} before making notebooks: they fetch from that commit')
            nb = build_job_notebook(jf, times_jobs, rev)
            (nb_dir / f'{jf.stem}.ipynb').write_text(json.dumps(nb, indent=1, ensure_ascii=False) + '\n')
            print(jf.stem)
    auto_nb = build_auto_donor_notebook()
    (nb_dir / 'auto-donor.ipynb').write_text(json.dumps(auto_nb, indent=1, ensure_ascii=False) + '\n')
    print('auto-donor')


if __name__ == '__main__':
    main()
