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
from pathlib import Path
w = '/content/donor/work/'
if Path(w + 'dos.dat').is_file() and not Path(w + 'elph.out').is_file():
    scf = Path(w + 'scf.out').read_text(errors='replace')
    nscf = Path(w + 'nscf.out').read_text(errors='replace')
    e_m = re.findall(r'!\\s+total energy\\s*=\\s*([-\\d.]+)\\s*Ry', scf)
    p_m = re.findall(r'total\\s+stress\\s*\\([^)]*\\)(?:\\s*\\([^)]*\\))?\\s*P=\\s*([-\\d.]+)', scf)
    tm_m = re.findall(r'total magnetization\\s*=\\s*([-\\d.]+)\\s*Bohr mag/cell', scf)
    am_m = re.findall(r'absolute magnetization\\s*=\\s*([-\\d.]+)\\s*Bohr mag/cell', scf)
    hl_m = re.findall(r'highest occupied,\\s*lowest unoccupied level \\(ev\\):\\s*([-\\d.]+)\\s+([-\\d.]+)', nscf) or re.findall(r'highest occupied,\\s*lowest unoccupied level \\(ev\\):\\s*([-\\d.]+)\\s+([-\\d.]+)', scf)
    ef_m = re.findall(r'the Fermi energy is\\s+([-\\d.]+)\\s*ev', nscf, re.I) or re.findall(r'the Fermi energy is\\s+([-\\d.]+)\\s*ev', scf, re.I)
    if e_m: print(f'Total energy: {float(e_m[-1]):.6f} Ry')
    if p_m: print(f'Hydrostatic pressure: {float(p_m[-1]):.2f} kbar')
    if tm_m and am_m: print(f'Magnetization: total {float(tm_m[-1]):.4f}, absolute {float(am_m[-1]):.4f} Bohr mag/cell')
    if hl_m:
        homo, lumo = float(hl_m[-1][0]), float(hl_m[-1][1])
        print(f'Kohn-Sham band gap: {max(0.0, lumo - homo):.4f} eV (HOMO {homo:.3f}, LUMO {lumo:.3f} eV)')
    rows = [[float(v) for v in l.split()] for l in open(w + 'dos.dat') if re.match(r'\\s*-?\\d', l)]
    d = np.array(rows)
    e = d[:, 0]
    dos_tot = (d[:, 1] + d[:, 2]) if d.shape[1] >= 4 else d[:, 1]
    fig, ax = plt.subplots(figsize=(8.5, 3.8))
    ax.fill_between(e, dos_tot, color='#2231b4', alpha=0.22)
    ax.plot(e, dos_tot, color='#17210f', lw=1.4)
    if ef_m:
        ef = float(ef_m[-1])
        ax.axvline(ef, color='#c8452c', ls='--', lw=1.2, label=f'E_F = {ef:.2f} eV')
        ax.legend(frameon=False)
    ax.set(xlabel='Energy (eV)', ylabel='Electronic DOS (states / eV / cell)', title='Electronic density of states (property benchmark)')
    ax.set_ylim(0)
    ax.spines[['top', 'right']].set_visible(False)
    plt.tight_layout(); plt.show()
else:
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
    runner_file = 'run_property.py' if j.get('recipe') == 'property' else 'run.py'
    runner_mod = 'run_property' if j.get('recipe') == 'property' else 'run'
    why = ("The lab already has this answer, so your run tests whether the method gives the same result on another machine."
           if j['known'] else "The lab needs two people who do not know each other's answer to get the same number.")
    why += (" Step 2 also prints the softest vibration it found." if j.get('recipe') == 'crystal' else '')
    cells = [
        md(f"""# Donate a run to RT Lab

**No coding or physics degree needed.** If you have **Google AI Pro**, **Google AI Ultra**, or **Colab Pro**, your plan already includes monthly Google Colab compute units that expire if unused (check yours via **Runtime → View resources**). Running this notebook uses roughly **0.03 to 0.15 of one unit** on CPU to independently double-check a real published crystal calculation — helping a transparent public search for room-temperature superconductivity and other open materials research tracks that benefit humanity. New here? Read the 2-minute plain-English guide at **[craigmerry.com/rtlab/start.html](https://craigmerry.com/rtlab/start.html)**.

**The question:** {j['question']}

{about(j)} This notebook computes it with a standard open-source physics program called Quantum ESPRESSO. {why}

**What it uses:** a Colab CPU machine in your own account, on your own compute units, for {when(job, times_jobs)}. No GPU is needed: the program uses only the CPU, so a GPU costs more and does nothing. For a faster run, choose **Runtime → Change runtime type → High-RAM**. Please use an account with a positive compute unit balance, because Google restricts distributed computing on free accounts.

**What it does not do:** it asks for no password, token or Drive access, and it sends nothing on its own. At the end you get a file, and you decide whether to share it.

**Public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

**Quick steps:** Choose **Runtime → Run all** (click *Run anyway* on Colab's standard GitHub warning), keep this tab open until step 3 downloads your `.tgz` file, and drop it on **[submit.craigmerry.com](https://submit.craigmerry.com/?job={job})**."""),
        code(f"""#@title 1. Run the calculation
import hashlib, importlib, sys, urllib.request
BASE = 'https://raw.githubusercontent.com/{REPO}/{rev}/'
for path, sha in {{'{runner_file}': '{sha(HERE / runner_file)}', 'jobs/{job}.json': '{sha(jf)}'}}.items():
    data = urllib.request.urlopen(BASE + path).read()
    assert hashlib.sha256(data).hexdigest() == sha, path + ' has changed since this notebook was made. Please open the newest notebook.'
    open('/content/' + path.split('/')[-1], 'wb').write(data)
sys.path.insert(0, '/content')
import {runner_mod} as _runner; importlib.reload(_runner)
result = _runner.main('/content/{job}.json', '/content/donor')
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
    """One-click Colab notebook supporting single runs or credit-capped bulk batches with SHA-256 verification."""
    cells = [
        md(f"""# Donate runs to RT Lab — 1-click Auto-Donor (Single or Bulk)

**No coding or physics background needed.** If you subscribe to **Google AI Pro**, **Google AI Ultra**, or **Colab Pro**, your plan already includes monthly Google Colab compute units that expire if unused (check yours right now via **Runtime → View resources**). Pressing **Runtime → Run all** uses a tiny slice of one unit (~0.03 to 0.16 units per job, CPU-only, 8–34 minutes) to independently double-check published crystal calculations for [RT Lab](https://craigmerry.com/rtlab/).

**Choose a humanitarian materials research track (Step 1):** Start with `"all active tracks"` (or `"superconductors"` for the active room-temperature superconductivity board) or filter to `"batteries"`, `"climate-catalysts"`, `"clean-magnets"`, or `"clean-solar"` as published jobs are added to those tracks. Explore all 5 tracks at **[craigmerry.com/rtlab/start.html#missions](https://craigmerry.com/rtlab/start.html#missions)**.

**Single run or bulk batch in one tab:** Leave `max_runs = 1` for a single quick run, or raise `max_runs` (up to 10) together with `max_credit_units` (hard-clamped fail-closed to **<= 5.0 units** per session) and `max_minutes_budget` (15–240 min) to donate a bounded batch of distinct needed jobs automatically. The notebook re-checks remaining credit and wall-clock budgets before every next job, stops fail-closed before exceeding either cap, and auto-disconnects the VM when done.

Want the 2-minute plain-English story of why room-temperature superconductivity could transform clean power grids, helium-free medical MRIs, and fusion magnets? Read **[craigmerry.com/rtlab/start.html](https://craigmerry.com/rtlab/start.html)**.

**Quick 3-step guide (zero coding):**
1. Choose your caps in Step 1 (defaults: 1 run, 0.5 units, 60 min) and press **Runtime → Run all** (click **Run anyway** on Colab's standard GitHub notice). Optional: **Runtime → Change runtime type → High-RAM** runs ~2x faster.
2. Keep this tab open while your cloud CPU checks the crystal(s), saves each `.tgz` file to your Downloads folder (plus clickable offline Save buttons), and disconnects the VM automatically so no extra units are burned.
3. Drop your `.tgz` file — or drag **all `.tgz` files from a bulk session at once** — onto **[submit.craigmerry.com](https://submit.craigmerry.com)** (sign in with GitHub so nobody can confirm their own run; pick any board name or stay anonymous).

**Public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

**What it does not do:** asks for no password, token, or Google Drive access, never uses expensive GPUs, never buys units, and sends nothing on its own.

**Under the hood (for physicists & auditors):**
- Reads live [board.json](https://github.com/{REPO}/blob/main/board.json) and [times.json](https://github.com/{REPO}/blob/main/times.json) to pick `open` or `needs a second run` jobs that fit your remaining credit and time budgets (randomized to avoid stampedes; never repeats a job in the same session).
- Uses measured Colab burn rates (`cpu`: 0.08 u/hr, `cpu-highmem`: 0.26 u/hr, plus 3 min setup overhead) and hard-clamps `max_credit_units <= 5.0`, `max_runs <= 10`, and `max_minutes_budget <= 240` fail-closed.
- Before EVERY job in the session, reads commit-pinned SHA-256 hashes from that job's committed notebook for `run.py` and `jobs/<job>.json`, downloads both from that pinned commit, and refuses to run if a single byte differs.
- Runs Quantum ESPRESSO 7.4 on CPU in an isolated directory per job, plots each result, downloads every `.tgz` with persistent Save links, and auto-disconnects the Colab runtime."""),
        code(f"""#@title 1. Settings, research track, credit budget & verify first job
research_track = "all active tracks" #@param ["all active tracks", "superconductors", "batteries", "climate-catalysts", "clean-magnets", "clean-solar"]
job_mode = "auto-pick needed" #@param ["auto-pick needed", "specific job"]
specific_job = "" #@param {{type:"string"}}
max_runs = 1 #@param {{type:"slider", min:1, max:10, step:1}}
max_credit_units = 0.5 #@param {{type:"slider", min:0.05, max:5.0, step:0.05}}
max_minutes_budget = 60 #@param {{type:"slider", min:15, max:240, step:5}}
auto_disconnect = True #@param {{type:"boolean"}}

import hashlib, json, math, os, random, re, time, urllib.request
from pathlib import Path

REPO = '{REPO}'
RAW_MAIN = f'https://raw.githubusercontent.com/{{REPO}}/main/'
VALID_TRACKS = ('all active tracks', 'superconductors', 'batteries', 'climate-catalysts', 'clean-magnets', 'clean-solar')
if research_track not in VALID_TRACKS:
    raise SystemExit(f'Unknown research_track={{research_track!r}}. Choose one of: {{", ".join(VALID_TRACKS)}}')
_JOB_RUNNERS = {{}}

# Hard fail-closed browser-session caps so an unattended tab can never drain an account.
MAX_SESSION_RUNS = 10
MAX_SESSION_CREDIT_UNITS = 5.0
MAX_SESSION_MINUTES = 240.0
MEASURED_UNITS_PER_HOUR = {{'cpu': 0.08, 'cpu-highmem': 0.26}}
SETUP_OVERHEAD_MINUTES = 3.0
DEFAULT_UNKNOWN_MINUTES = 60.0

if isinstance(max_runs, bool) or not isinstance(max_runs, (int, float)) or not math.isfinite(max_runs) or int(max_runs) < 1:
    raise SystemExit(f'Invalid max_runs={{max_runs!r}}: must be a finite integer >= 1.')
if int(max_runs) > MAX_SESSION_RUNS:
    print(f'Clamped max_runs from {{int(max_runs)}} to hard session cap {{MAX_SESSION_RUNS}}.')
max_runs = min(int(max_runs), MAX_SESSION_RUNS)

if isinstance(max_credit_units, bool) or not isinstance(max_credit_units, (int, float)) or not math.isfinite(max_credit_units) or float(max_credit_units) <= 0:
    raise SystemExit(f'Invalid max_credit_units={{max_credit_units!r}}: must be a finite number > 0.')
if float(max_credit_units) > MAX_SESSION_CREDIT_UNITS:
    print(f'Clamped max_credit_units from {{float(max_credit_units):.2f}} to hard browser-session cap {{MAX_SESSION_CREDIT_UNITS:.2f}} units.')
max_credit_units = min(float(max_credit_units), MAX_SESSION_CREDIT_UNITS)

if isinstance(max_minutes_budget, bool) or not isinstance(max_minutes_budget, (int, float)) or not math.isfinite(max_minutes_budget) or float(max_minutes_budget) <= 0:
    raise SystemExit(f'Invalid max_minutes_budget={{max_minutes_budget!r}}: must be a finite number > 0.')
if float(max_minutes_budget) > MAX_SESSION_MINUTES:
    print(f'Clamped max_minutes_budget from {{float(max_minutes_budget):.0f}} to hard session cap {{MAX_SESSION_MINUTES:.0f}} min.')
max_minutes_budget = min(float(max_minutes_budget), MAX_SESSION_MINUTES)

# Detect whether this Colab runtime is High-RAM (~8+ vCPUs / >=24 GB RAM) or standard CPU.
mem_gb = 0.0
try:
    m = re.search(r'MemTotal:\\s*(\\d+)\\s*kB', Path('/proc/meminfo').read_text())
    if m:
        mem_gb = int(m.group(1)) / (1024 * 1024)
except Exception:
    pass
machine = 'cpu-highmem' if (os.cpu_count() or 2) >= 6 or mem_gb >= 24 else 'cpu'
UNIT_RATE = MEASURED_UNITS_PER_HOUR[machine]
_clock = time.monotonic
SESSION_START = _clock()
print(f'Runtime detected: {{machine}} ({{os.cpu_count()}} vCPUs, ~{{mem_gb:.1f}} GB RAM, ~{{UNIT_RATE:.2f}} units/hr)')
print(f'Session caps: up to {{max_runs}} run(s), <= {{max_credit_units:.2f}} units (hard max {{MAX_SESSION_CREDIT_UNITS:.1f}}), <= {{max_minutes_budget:.0f}} min')

board = json.loads(urllib.request.urlopen(RAW_MAIN + 'board.json', timeout=30).read())
times = json.loads(urllib.request.urlopen(RAW_MAIN + 'times.json', timeout=30).read())
time_jobs = times.get('jobs', {{}})

def est_minutes(job_id):
    entry = time_jobs.get(job_id, {{}})
    val = entry.get(machine)
    if isinstance(val, list) and val:
        return float(val[0])
    if machine == 'cpu' and isinstance(entry.get('cpu-highmem'), list) and entry['cpu-highmem']:
        return float(entry['cpu-highmem'][0]) * 2.2
    if machine == 'cpu-highmem' and isinstance(entry.get('cpu'), list) and entry['cpu']:
        return float(entry['cpu'][0])
    return None

def est_run_minutes(job_id):
    base = est_minutes(job_id)
    return (base if (base is not None and base > 0) else DEFAULT_UNKNOWN_MINUTES) + SETUP_OVERHEAD_MINUTES

def est_run_units(job_id):
    return (est_run_minutes(job_id) / 60.0) * UNIT_RATE

def session_spent():
    elapsed_min = max(0.0, (_clock() - SESSION_START) / 60.0)
    return elapsed_min, (elapsed_min / 60.0) * UNIT_RATE

def pick_next_job(completed_jobs, remaining_minutes, remaining_units, live_board=None):
    b = live_board if live_board is not None else board
    if remaining_minutes <= 0 or remaining_units <= 0:
        return None, f'session budget exhausted ({{remaining_minutes:.1f}} min / {{remaining_units:.3f}} units left)'
    if job_mode == 'specific job':
        j = specific_job.strip()
        assert re.fullmatch(r'[a-z0-9-]{{3,40}}', j) and j in b['jobs'], (
            f'Unknown job {{j!r}}. Available jobs: {{", ".join(sorted(b["jobs"]))}}'
        )
        if j in completed_jobs:
            return None, f'specific job {{j}} already completed in this session'
        need_min, need_u = est_run_minutes(j), est_run_units(j)
        if need_min > remaining_minutes + 1e-9:
            return None, f'{{j}} needs ~{{need_min:.0f}} min (incl. setup), over remaining {{remaining_minutes:.0f}} min budget'
        if need_u > remaining_units + 1e-9:
            return None, f'{{j}} needs ~{{need_u:.3f}} units, over remaining {{remaining_units:.3f}} unit cap'
        return j, None
    def matches_track(v):
        if research_track == 'all active tracks':
            return True
        return (v.get('track') or 'superconductors') == research_track
    open_jobs = [
        j for j, v in b['jobs'].items()
        if v.get('state') == 'open' and matches_track(v) and j not in completed_jobs and re.fullmatch(r'[a-z0-9-]{{3,40}}', j)
    ]
    second_jobs = [
        j for j, v in b['jobs'].items()
        if v.get('state') == 'needs a second run' and matches_track(v) and j not in completed_jobs and re.fullmatch(r'[a-z0-9-]{{3,40}}', j)
    ]
    def fits(jobs):
        return sorted(
            j for j in jobs
            if est_run_minutes(j) <= remaining_minutes + 1e-9 and est_run_units(j) <= remaining_units + 1e-9
        )
    pool = fits(open_jobs) or fits(second_jobs)
    if not pool:
        all_needed = sorted(open_jobs + second_jobs)
        if not all_needed:
            if completed_jobs:
                return None, 'all needed jobs on the board for this track are already completed in this session!'
            if research_track != 'all active tracks':
                return None, (
                    f'No open or unconfirmed jobs are currently queued in the "{{research_track}}" track yet. '
                    f'Propose the first published crystal job for {{research_track}} at '
                    f'https://github.com/{{REPO}}/issues/new?template=propose-job.yml '
                    f'— or switch research_track to "all active tracks" to donate a run today.'
                )
            return None, 'Every job on the board is already confirmed! Thank you.'
        shortest = min(all_needed, key=est_run_minutes)
        return None, (
            f'No remaining needed job fits remaining budget ({{remaining_minutes:.0f}} min, {{remaining_units:.3f}} units on {{machine}}). '
            f'Shortest remaining job is {{shortest}} (~{{est_run_minutes(shortest):.0f}} min, ~{{est_run_units(shortest):.3f}} units).'
        )
    return random.choice(pool), None

def fetch_and_verify_job(job_id):
    # Fetch the job's committed per-job notebook and verify commit-pinned SHA-256 hashes for run.py/run_property.py & jobs/<job_id>.json.
    nb = json.loads(urllib.request.urlopen(f'{{RAW_MAIN}}notebooks/{{job_id}}.ipynb', timeout=30).read())
    cell1 = ''.join(next(c for c in nb['cells'] if c['cell_type'] == 'code')['source'])
    base_m = re.search(rf"BASE\\s*=\\s*'(https://raw\\.githubusercontent\\.com/{{re.escape(REPO)}}/[0-9a-f]{{{{40}}}}/)'", cell1)
    assert base_m, f'Could not find commit-pinned BASE URL in notebooks/{{job_id}}.ipynb'
    pinned_base = base_m.group(1)
    pins = dict(re.findall(r"'([^']+)':\\s*'([0-9a-f]{{64}})'", cell1))
    runner_file = 'run_property.py' if 'run_property.py' in pins else 'run.py'
    assert runner_file in pins and f'jobs/{{job_id}}.json' in pins, f'Missing SHA-256 pins in notebooks/{{job_id}}.ipynb'
    for path in (runner_file, f'jobs/{{job_id}}.json'):
        data = urllib.request.urlopen(pinned_base + path, timeout=60).read()
        got = hashlib.sha256(data).hexdigest()
        assert got == pins[path], f'{{path}} SHA-256 mismatch (got {{got}}, expected {{pins[path]}})'
        Path('/content/' + path.split('/')[-1]).write_bytes(data)
        print(f'Verified {{path}} (sha256 {{got[:12]}}...)')
    _JOB_RUNNERS[job_id] = 'run_property' if runner_file == 'run_property.py' else 'run'
    return pins

JOB, _first_stop = pick_next_job(set(), max_minutes_budget, max_credit_units, board)
if JOB is None:
    raise SystemExit(_first_stop)

info = board['jobs'][JOB]
print(
    f'First selected job: {{JOB}} (state: {{info["state"]}}, '
    f'~{{est_run_minutes(JOB):.0f}} min incl. setup, ~{{est_run_units(JOB):.3f}} units on {{machine}})'
)
print('Question:', info['question'])
fetch_and_verify_job(JOB)
"""),
        code("""#@title 2. Run the calculation(s)
import importlib, json, shutil, sys, urllib.request
from pathlib import Path

CONTENT_DIR = Path('/content/')
DONOR_ROOT = Path('/content/donor')
if str(CONTENT_DIR) not in sys.path:
    sys.path.insert(0, str(CONTENT_DIR))

COMPLETED_JOBS = set()
FINISHED_RUNS = []
STOP_REASON = None
live_board = board

for run_idx in range(1, max_runs + 1):
    elapsed_min, spent_units = session_spent()
    rem_min = max_minutes_budget - elapsed_min
    rem_units = max_credit_units - spent_units

    if run_idx == 1:
        current_job = JOB
        need_min, need_u = est_run_minutes(current_job), est_run_units(current_job)
        if need_min > rem_min + 1e-9 or need_u > rem_units + 1e-9:
            STOP_REASON = (
                f'stopped fail-closed before {current_job}: needs ~{need_min:.0f} min / ~{need_u:.3f} units, '
                f'only {rem_min:.0f} min / {rem_units:.3f} units left'
            )
            print(STOP_REASON)
            break
    else:
        if rem_min <= 0 or rem_units <= 0:
            STOP_REASON = f'session cap reached ({elapsed_min:.1f}/{max_minutes_budget:.0f} min, {spent_units:.3f}/{max_credit_units:.2f} units)'
            print('Stopping batch:', STOP_REASON)
            break
        try:
            live_board = json.loads(urllib.request.urlopen(RAW_MAIN + 'board.json', timeout=30).read())
        except Exception:
            pass
        current_job, STOP_REASON = pick_next_job(COMPLETED_JOBS, rem_min, rem_units, live_board)
        if current_job is None:
            print(f'Stopping batch after {len(FINISHED_RUNS)} run(s): {STOP_REASON}')
            break
        assert current_job not in COMPLETED_JOBS, f'Refusing to repeat {current_job} in the same session'
        print(
            f'\\n=== Run {run_idx}/{max_runs}: {current_job} '
            f'(est ~{est_run_minutes(current_job):.0f} min, ~{est_run_units(current_job):.3f} units; '
            f'remaining budget ~{rem_min:.0f} min / ~{rem_units:.3f} units) ==='
        )
        fetch_and_verify_job(current_job)

    if run_idx == 1:
        print(
            f'=== Run 1/{max_runs}: {current_job} '
            f'(est ~{est_run_minutes(current_job):.0f} min, ~{est_run_units(current_job):.3f} units) ==='
        )

    run = importlib.import_module(_JOB_RUNNERS.get(current_job, 'run'))
    importlib.reload(run)
    job_out = DONOR_ROOT / current_job
    shutil.rmtree(job_out / 'work', ignore_errors=True)
    job_out.mkdir(parents=True, exist_ok=True)
    t0 = _clock()
    res_path = Path(run.main(str(CONTENT_DIR / f'{current_job}.json'), str(job_out)))
    dt_min = max(0.0, (_clock() - t0) / 60.0)
    COMPLETED_JOBS.add(current_job)
    FINISHED_RUNS.append({
        'job': current_job,
        'path': res_path,
        'work_dir': job_out / 'work',
        'elapsed_min': dt_min,
        'est_units': (dt_min / 60.0) * UNIT_RATE,
        'question': (live_board or board)['jobs'].get(current_job, {}).get('question', ''),
    })
    JOB = current_job
    result = res_path

tot_min, tot_units = session_spent()
print(f'\\nBatch summary: {len(FINISHED_RUNS)}/{max_runs} run(s) finished in {tot_min:.1f} min (~{tot_units:.3f}/{max_credit_units:.2f} est. units on {machine})')
for idx, r in enumerate(FINISHED_RUNS, 1):
    print(f'  {idx}. {r["job"]:18} {r["elapsed_min"]:5.1f} min  ~{r["est_units"]:.3f} u  {r["path"].name}')
if STOP_REASON:
    print('Stop note:', STOP_REASON)
"""),
        code("""#@title 3. See your result(s)
import re, numpy as np, matplotlib.pyplot as plt
from pathlib import Path

_runs_to_plot = list(globals().get('FINISHED_RUNS') or [])
if not _runs_to_plot and Path('/content/donor/work/elph.out').is_file():
    _runs_to_plot = [{'job': globals().get('JOB', 'run'), 'work_dir': Path('/content/donor/work')}]

if not _runs_to_plot:
    print('No completed runs to plot yet.')
else:
    for _r in _runs_to_plot:
        _job = _r['job']
        w = str(_r['work_dir']).rstrip('/') + '/'
        print(f'\\n--- {_job} ---')
        if Path(w + 'dos.dat').is_file() and not Path(w + 'elph.out').is_file():
            scf = Path(w + 'scf.out').read_text(errors='replace')
            nscf = Path(w + 'nscf.out').read_text(errors='replace')
            e_m = re.findall(r'!\\s+total energy\\s*=\\s*([-\\d.]+)\\s*Ry', scf)
            p_m = re.findall(r'total\\s+stress\\s*\\([^)]*\\)(?:\\s*\\([^)]*\\))?\\s*P=\\s*([-\\d.]+)', scf)
            tm_m = re.findall(r'total magnetization\\s*=\\s*([-\\d.]+)\\s*Bohr mag/cell', scf)
            am_m = re.findall(r'absolute magnetization\\s*=\\s*([-\\d.]+)\\s*Bohr mag/cell', scf)
            hl_m = re.findall(r'highest occupied,\\s*lowest unoccupied level \\(ev\\):\\s*([-\\d.]+)\\s+([-\\d.]+)', nscf) or re.findall(r'highest occupied,\\s*lowest unoccupied level \\(ev\\):\\s*([-\\d.]+)\\s+([-\\d.]+)', scf)
            ef_m = re.findall(r'the Fermi energy is\\s+([-\\d.]+)\\s*ev', nscf, re.I) or re.findall(r'the Fermi energy is\\s+([-\\d.]+)\\s*ev', scf, re.I)
            if e_m: print(f'Total energy: {float(e_m[-1]):.6f} Ry')
            if p_m: print(f'Hydrostatic pressure: {float(p_m[-1]):.2f} kbar')
            if tm_m and am_m: print(f'Magnetization: total {float(tm_m[-1]):.4f}, absolute {float(am_m[-1]):.4f} Bohr mag/cell')
            if hl_m:
                homo, lumo = float(hl_m[-1][0]), float(hl_m[-1][1])
                print(f'Kohn-Sham band gap: {max(0.0, lumo - homo):.4f} eV')
            d = np.array([[float(v) for v in l.split()] for l in open(w + 'dos.dat') if re.match(r'\\s*-?\\d', l)])
            e = d[:, 0]
            dos_tot = (d[:, 1] + d[:, 2]) if d.shape[1] >= 4 else d[:, 1]
            fig, ax = plt.subplots(figsize=(8.5, 3.8))
            ax.fill_between(e, dos_tot, color='#2231b4', alpha=0.22)
            ax.plot(e, dos_tot, color='#17210f', lw=1.4)
            if ef_m:
                ef = float(ef_m[-1])
                ax.axvline(ef, color='#c8452c', ls='--', lw=1.2, label=f'E_F = {ef:.2f} eV')
                ax.legend(frameon=False)
            ax.set(xlabel='Energy (eV)', ylabel='Electronic DOS (states / eV / cell)', title=f'{_job}: Electronic density of states')
            ax.set_ylim(0)
            ax.spines[['top', 'right']].set_visible(False)
            plt.tight_layout(); plt.show()
            continue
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
            a.fill_between(mev, a2f, color='#c8452c', lw=0); a.set(xlabel='vibration energy (meV)', ylabel='pull on the electrons', title=f'{_job}: Which vibrations do the work'); a.set_ylim(0)
            b.plot(np.arange(1, len(lam) + 1) * .005, lam, 'o-', color='#1d1d1b'); b.set(xlabel='averaging width (Ry)', ylabel='total coupling', title=f'{_job}: A settled answer would be a flat line'); b.set_ylim(0)
            for x in (a, b): x.spines[['top', 'right']].set_visible(False)
            plt.tight_layout(); plt.show()
            if soft: print(f'Softest vibration: {min(soft):.0f} cm-1 (negative means the crystal is unstable there)')
"""),
        code(f"""#@title 4. Download result(s) & get submission link
import base64, html as _h, time
from pathlib import Path
from google.colab import files
_rtlab_save_link_shown = False

_runs = list(globals().get('FINISHED_RUNS') or [])
if not _runs and 'result' in globals() and globals()['result'] is not None:
    _runs = [{{'job': globals().get('JOB', 'run'), 'path': Path(globals()['result']), 'elapsed_min': 0.0, 'est_units': 0.0}}]

if not _runs:
    print('No completed result files to download. Check step 2 output above.')
else:
    _tot_min, _tot_units = session_spent() if 'session_spent' in globals() else (sum(r.get('elapsed_min', 0.0) for r in _runs), sum(r.get('est_units', 0.0) for r in _runs))
    _buttons = []
    for _r in _runs:
        _p = Path(_r['path'])
        _b64 = base64.b64encode(_p.read_bytes()).decode()
        _meta = f' ({{_r.get("elapsed_min", 0.0):.1f}} min, ~{{_r.get("est_units", 0.0):.3f}} u)' if _r.get('elapsed_min') else ''
        _buttons.append(
            f'<p style="font-size:1.05em;margin:8px 0">'
            f'<a download="{{_h.escape(_p.name, quote=True)}}" href="data:application/gzip;base64,{{_b64}}" '
            f'style="padding:8px 14px;border-radius:999px;background:#17210f;color:#edf1dc;text-decoration:none;font-weight:700">'
            f'Save {{_h.escape(_p.name)}}</a>'
            f' &nbsp;<code>{{_h.escape(_r["job"])}}</code>{{_h.escape(_meta)}}</p>'
        )
    try:
        from IPython.display import HTML as _H, display as _d
        _hdr = (
            f'<p style="font-size:1.05em"><strong>{{len(_runs)}} finished run(s)</strong> '
            f'(session ~{{_tot_min:.1f}} min, ~{{_tot_units:.3f}} est. units). '
            f'If any file did not auto-download, click its Save button below — it works even after disconnect:</p>'
        )
        _d(_H(_hdr + ''.join(_buttons)))
        _rtlab_save_link_shown = True
    except Exception:
        pass

    for _i, _r in enumerate(_runs):
        _p = Path(_r['path'])
        print(f'Saving {{_p.name}} ({{_i + 1}}/{{len(_runs)}}) to your browser Downloads folder...')
        files.download(str(_p))
        if _i + 1 < len(_runs):
            time.sleep(1.5)

    if len(_runs) == 1:
        _j0 = _runs[0]['job']
        _n0 = Path(_runs[0]['path']).name
        submit_url = f'https://submit.craigmerry.com/?job={{_j0}}'
        issue_url = f'https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{{_j0}}'
        print('\\nSubmit your result file here (drag in ' + _n0 + '):')
        print(submit_url)
        print('No GitHub sign-in on that page? Send it as a GitHub issue instead:', issue_url)
        try:
            from IPython.display import HTML, display
            display(HTML(
                f'<p style="font-size:1.05em"><strong>Next step:</strong> '
                f'<a href="{{_h.escape(submit_url, quote=True)}}" target="_blank" rel="noopener">Open the RT Lab dropbox for {{_h.escape(_j0)}}</a>, '
                f'sign in with GitHub and drop in <code>{{_h.escape(_n0)}}</code> from your Downloads folder.</p>'
            ))
        except Exception:
            pass
    else:
        submit_url = 'https://submit.craigmerry.com'
        print(f'\\nSubmit ALL {{len(_runs)}} .tgz files in one drag-and-drop here:')
        print(submit_url)
        print('No GitHub sign-in on that page? Per-run GitHub issue links:')
        for _r in _runs:
            print(f"  {{_r['job']}}: https://github.com/{REPO}/issues/new?template=submit-run.yml&title=Run:+{{_r['job']}}")
        try:
            from IPython.display import HTML, display
            _names = ', '.join(f'<code>{{_h.escape(Path(r["path"]).name)}}</code>' for r in _runs)
            display(HTML(
                f'<p style="font-size:1.05em"><strong>Next step:</strong> '
                f'<a href="{{_h.escape(submit_url, quote=True)}}" target="_blank" rel="noopener">Open the RT Lab dropbox</a>, '
                f'sign in with GitHub, and drag all {{len(_runs)}} files ({{_names}}) in at once.</p>'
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
            "colab": {"name": "RT Lab: Donate runs (auto-pick & bulk)"},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }


def build_dryrun_bench_notebook():
    """1-click Colab Dry-Run Lab Bench covering all 5 calibration dry-run specs across all 5 tracks."""
    cells = [
        md(
            "# Matter for Humanity — 1-Click Calibration Dry-Run Bench\n\n"
            "Run any of our **5 published calibration dry-runs** across all five Quantum ESPRESSO tracks in one click — "
            "with **Stage-0 preflight** (PAW core-overlap check, primitive-cell check, and simulated Cu K-alpha XRD) "
            "plus **local judge diagnostics** (smearing convergence, frequency-band coupling, or spin/DOS/gap observables) "
            "before we promote a benchmark to the live two-donor board.\n\n"
            "- `h3s-200gpa-dryrun` — Superconductors high-pressure positive control: 4-atom $Im\\bar{3}m$ H3S at 200 GPa (~15–35 min High-RAM; NOT 1 bar)\n"
            "- `feni-l10-dryrun` — Clean Magnets Pilot #2: $L1_0$-FeNi tetrataenite collinear magnetic baseline (~6–25 min)\n"
            "- `nafeo2-pbe-dryrun` — Batteries: O3 $\\alpha$-NaFeO2 spin-polarized cathode baseline (~8–25 min)\n"
            "- `si-diamond-dryrun` — Clean Solar: diamond Si Kohn-Sham gap baseline (~1–3 min)\n"
            "- `pt-fcc-dryrun` — Climate Catalysts: FCC Pt bulk d-band reference metal (~2–8 min)\n\n"
            "> **Scientific honesty & public-benefit mission:** No room-temperature superconductor is claimed as found. "
            "Every calculation here is a computer model of a published crystal structure, never an experimental measurement. "
            "Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through "
            "**humanitarian** and **physical-world (environmental) funds**. Donors are not paid and the lab takes no payments.\n\n"
            "Pick a dry-run below, make sure **Runtime → Change runtime type** is **CPU** (High-RAM recommended for H3S/FeNi/NaFeO2; GPU is refused automatically), "
            "and click **Runtime → Run all**."
        ),
        code(
            "#@title 1. Choose a calibration dry-run & verify CPU-only runtime\n"
            "dryrun_id = 'si-diamond-dryrun' #@param ['si-diamond-dryrun', 'pt-fcc-dryrun', 'feni-l10-dryrun', 'nafeo2-pbe-dryrun', 'h3s-200gpa-dryrun']\n"
            "auto_disconnect = True #@param {type:'boolean'}\n"
            "import os, shutil\n"
            "if shutil.which('nvidia-smi') and os.system('nvidia-smi -L >/dev/null 2>&1') == 0:\n"
            "    raise SystemExit('GPU runtime detected! Switch to Runtime -> Change runtime type -> CPU (no GPU) to protect your Colab compute units.')\n"
            "ram_gb = 0.0\n"
            "for line in open('/proc/meminfo'):\n"
            "    if line.startswith('MemTotal:'):\n"
            "        ram_gb = int(line.split()[1]) / (1024 * 1024)\n"
            "print(f'Selected dry-run: {dryrun_id} | CPUs: {os.cpu_count()} | RAM: {ram_gb:.1f} GB (CPU-only verified)')\n"
        ),
        code(
            "#@title 2. Fetch spec & run Stage-0 Preflight (PAW overlap, primitive cell, XRD & cost)\n"
            "import json, subprocess, sys, urllib.request\n"
            "from pathlib import Path\n"
            f"RAW = 'https://raw.githubusercontent.com/{REPO}/main/'\n"
            "bench = Path('/content/dryrun_bench'); bench.mkdir(parents=True, exist_ok=True)\n"
            "for fn in ('preflight.py', 'run.py', 'run_property.py', 'judge.py'):\n"
            "    urllib.request.urlretrieve(RAW + fn, bench / fn)\n"
            "spec_path = bench / f'{dryrun_id}.json'\n"
            "urllib.request.urlretrieve(RAW + f'dryruns/{dryrun_id}.json', spec_path)\n"
            "spec = json.loads(spec_path.read_text())\n"
            "print('Material:', spec.get('material'), '| Recipe:', spec.get('recipe'), '| Pressure (GPa):', spec.get('pressure_gpa', 0.0))\n"
            "rc = subprocess.run([sys.executable, str(bench / 'preflight.py'), str(spec_path), '--xrd']).returncode\n"
            "if rc != 0:\n"
            "    raise SystemExit('Stage-0 preflight found a hard blocker; refusing to launch Quantum ESPRESSO.')\n"
        ),
        code(
            "#@title 3. Run Quantum ESPRESSO dry-run & inspect local judge diagnostics\n"
            "import glob, json, subprocess, sys\n"
            "from pathlib import Path\n"
            "out_dir = Path('/content/donor'); out_dir.mkdir(parents=True, exist_ok=True)\n"
            "runner = 'run_property.py' if spec.get('recipe') == 'property' else 'run.py'\n"
            "print(f'Launching {runner} on {dryrun_id} ...')\n"
            "subprocess.run([sys.executable, str(bench / runner), str(spec_path), str(out_dir)], check=True)\n"
            "bundles = sorted(out_dir.glob(f'{dryrun_id}-*.tgz'))\n"
            "assert bundles, 'No output bundle produced'\n"
            "bundle_path = bundles[-1]\n"
            "print('\\nRunning local judge.py diagnostics (--spec dryrun):')\n"
            "res = subprocess.run([sys.executable, str(bench / 'judge.py'), 'check', str(bundle_path), '--spec', str(spec_path)], capture_output=True, text=True)\n"
            "print(res.stdout)\n"
            "if res.stderr: print(res.stderr)\n"
        ),
        code(
            "#@title 4. Plot results, save .tgz & open dry-run feedback link\n"
            + PLOT_CODE
            + "\nimport base64, urllib.parse\n"
            "from google.colab import files\n"
            "from IPython.display import HTML, display\n"
            "b64 = base64.b64encode(bundle_path.read_bytes()).decode('ascii')\n"
            "fb_q = urllib.parse.urlencode({'template': 'define-track.yml', 'title': f'Dry-run timing & review: {dryrun_id}'})\n"
            f"fb_url = f'https://github.com/{REPO}/issues/new?{{fb_q}}'\n"
            "display(HTML(\n"
            "    f'<p><a download=\"{bundle_path.name}\" href=\"data:application/gzip;base64,{b64}\" '\n"
            "    f'style=\"display:inline-block;padding:10px 16px;background:#0e5a49;color:#fff;border-radius:8px;text-decoration:none;font-weight:600\">'\n"
            "    f'Save {bundle_path.name}</a> &nbsp; '\n"
            "    f'<a href=\"{fb_url}\" target=\"_blank\" rel=\"noopener\">Post Dry-Run Timing &amp; Calibration Feedback on GitHub &rarr;</a></p>'\n"
            "))\n"
            "_rtlab_save_link_shown = True\n"
            "files.download(str(bundle_path))\n"
        ),
        code(
            "#@title 5. Disconnect runtime and stop billing\n"
            "wait_seconds = 60 #@param {type:'integer'}\n"
            "auto_disconnect = bool(globals().get('auto_disconnect', True))\n"
            + UNASSIGN_BODY
        ),
    ]
    return {
        "cells": cells,
        "metadata": {
            "colab": {"name": "Matter for Humanity: 1-Click Calibration Dry-Run Bench"},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--auto-only', action='store_true', help='only regenerate notebooks/auto-donor.ipynb and notebooks/dryrun-bench.ipynb')
    a = p.parse_args(argv)
    nb_dir = HERE / 'notebooks'
    nb_dir.mkdir(exist_ok=True)
    if not a.auto_only:
        times_jobs = json.loads((HERE / 'times.json').read_text())['jobs']
        for jf in sorted((HERE / 'jobs').glob('*.json')):
            j_meta = json.loads(jf.read_text())
            runner_file = 'run_property.py' if j_meta.get('recipe') == 'property' else 'run.py'
            rel_jf = str(jf.relative_to(HERE))
            if git('status', '--porcelain', '--', runner_file, rel_jf):
                raise SystemExit(f'commit {runner_file} and {rel_jf} before making notebooks')
            rev = git('log', '-1', '--format=%H', '--', runner_file, rel_jf)
            if git('branch', '-r', '--contains', rev) == '':
                raise SystemExit(f'push {rev[:7]} before making notebooks: they fetch from that commit')
            nb = build_job_notebook(jf, times_jobs, rev)
            (nb_dir / f'{jf.stem}.ipynb').write_text(json.dumps(nb, indent=1, ensure_ascii=False) + '\n')
            print(jf.stem)
    auto_nb = build_auto_donor_notebook()
    (nb_dir / 'auto-donor.ipynb').write_text(json.dumps(auto_nb, indent=1, ensure_ascii=False) + '\n')
    print('auto-donor')
    dryrun_nb = build_dryrun_bench_notebook()
    (nb_dir / 'dryrun-bench.ipynb').write_text(json.dumps(dryrun_nb, indent=1, ensure_ascii=False) + '\n')
    print('dryrun-bench')


if __name__ == '__main__':
    main()
