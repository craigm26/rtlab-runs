# How to contribute to RT Lab

RT Lab is one person's public notebook in the search for a superconductor that works at room temperature (293 K) and
normal pressure. No room-temperature superconductor is claimed as found. Help comes in three forms, and all donor-board
contributions are public. New to superconductivity or subscribing to **Google AI Pro / Ultra**? Start with the 2-minute
plain-English guide at https://craigmerry.com/rtlab/start.html.

**Public-benefit mission:** Any discovery from this project will go toward development and licensing dedicated to
benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the
lab takes no payments.

## 1. Donate a run (three effortless ways)

Choose whichever fits you best — browser, expiring monthly Colab credits, or your own CPU/Docker:

### Option A: 1-click Auto-Donor Colab notebook (8 to 75 minutes, in your browser)

1. Open the **[Auto-Donor notebook in Colab](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/auto-donor.ipynb)**
   (or pick a specific job from the board at https://craigmerry.com/rtlab/#runs or https://github.com/craigm26/rtlab-runs).
   You need a Google account with positive Colab compute units (a paid Colab plan, Google AI Pro, or Google AI Ultra).
   A standard CPU machine is enough; no GPU. High-RAM (`Runtime > Change runtime type > High-RAM`) is about twice as
   fast for about 1.3 to 1.5 times the units (`mgb2-grid-16`: 8 min instead of 18; `li2bh6-0gpa-q2`: 34 min instead of ~75).
2. Optional: adjust the Step 1 form controls (auto-pick needed vs specific job, max time budget in minutes,
   `auto_disconnect` toggle).
3. Choose **Runtime → Run all** (or press play on each step top to bottom). The notebook fetches live `board.json` and
   `times.json`, picks a needed job (randomized to avoid donor stampedes), SHA-256-verifies the pinned `run.py` and job
   file from that job's committed notebook, runs Quantum ESPRESSO 7.4, and plots the result (or prints the softest
   vibration for unstable crystals).
4. Step 4 downloads the `.tgz` result file and displays a prefilled submission link. Open the `.tgz` first if you like:
   it holds the inputs, the program's raw output, the processor model, and the run time.
5. Step 5 automatically disconnects the Colab runtime (`google.colab.runtime.unassign()`, with fallback to the runtime
   unassign endpoint) so you don't accidentally keep burning compute units.
6. Attach the `.tgz` to https://github.com/craigm26/rtlab-runs/issues/new?template=submit-run.yml.
   Your GitHub name is public there; on the board you may choose another name or anonymous.

### Option B: Donate expiring monthly Colab units automatically (`rtlab-donate`)

If you have monthly Colab / Google AI Pro / Ultra compute units that expire unused:

```bash
pipx install git+https://github.com/craigm26/rtlab-runs.git
pip install google-colab-cli && colab usage   # sign in once yourself
gh auth login                                 # for automatic PR submission
rtlab-donate wizard                           # asks monthly cap, balance floor, machine, name, timer
```

Or configure non-interactively:

```bash
rtlab-donate setup --monthly-units 40 --machine cpu-highmem --name "your board name"
rtlab-donate timer                            # installs daily auto + 30-min watchdog (systemd / launchd / cron)
rtlab-donate status                           # shows spending, estimated runs left, and open board jobs
```

`rtlab-donate` syncs live `board.json`, `times.json`, and SHA-256-verified job/notebook pins automatically (no `git pull`
needed), sizes timeouts dynamically from `times.json`, and enforces fail-closed spending guards (never drops below
`--floor`, minimum 10 units; max 1 unit/job and 2 units/day; monthly cap; on-VM shutdown deadman timer + 30-min local
watchdog; no code path that buys units).

### Option C: Free local CPU or Docker runner (zero Colab subscription)

Run directly on your own Linux, macOS, or Windows CPU:

```bash
# Docker (any OS): auto-picks a needed job and writes <job>-<hash>.tgz to ./out
docker build -t rtlab-runner https://github.com/craigm26/rtlab-runs.git
docker run --rm -v "$PWD/out:/out" rtlab-runner auto
# Or run a specific job (e.g. mgb2-grid-16 or li2bh6-0gpa-q2):
docker run --rm -v "$PWD/out:/out" rtlab-runner li2bh6-0gpa-q2
```

On native Linux you can also run without Docker and submit via PR:

```bash
rtlab-donate auto --local --submit
# or a specific job:
rtlab-donate mgb2-grid-16 --local --submit
```

### How runs are judged and confirmed

`judge.py` rebuilds every input from the declared job file and checks they match yours byte for byte, recomputes the
coupling from the raw `a2F.dos*` spectra (for stable runs), and checks known-answer jobs against the declared known
answer. One run is **unconfirmed** (or **unstable** when a `crystal` job has a soft phonon mode below `-20 cm⁻¹`).

- A stable job becomes **confirmed** when a second, independent donor's run agrees in every row within that job's
  declared `agree_within` (`0.002` for MgB₂ grids; `0.01` for `crystal` recipe jobs like `li2bh6-0gpa-q2`).
- An unstable crystal job becomes **confirmed unstable** when a second, independent donor's run also finds a soft mode
  below `-20 cm⁻¹` and their softest phonon frequencies agree within `5 cm⁻¹`.

The rules: published materials only; the notebooks ask for no password, token, or Drive access and send nothing on their
own; each donor runs in their own account or on their own machine under Google's terms; nobody gets access to anyone
else's account.

## 2. Check a number or propose a published-material job

Every number on the site is in https://craigmerry.com/rtlab/data/claims.json with its source, status (active,
superseded, withdrawn) and evidence class (measured, published prediction, computed here, synthetic).
https://craigmerry.com/rtlab/reproduce.md says how to recompute each computed result with the toolkit
(https://craigmerry.com/rtlab/downloads/rtlab-toolkit.zip, Python, MIT). If your number differs, file a critique with
both numbers and how you got yours.

Want to propose a new published-material job for the community board? Use the job proposal form:
https://github.com/craigm26/rtlab-runs/issues/new?template=propose-job.yml

## 3. File a critique

https://github.com/craigm26/rtlab-runs/issues/new?template=critique.yml

Useful critiques name the exact number or sentence, say what is wrong, and give a source or a calculation. A weak
argument or an overclaim is as welcome as an arithmetic error. Accepted critiques become dated entries in
https://craigmerry.com/rtlab/data/corrections.json; the old value stays on the record beside the new one.

## For AI agents

Start at https://craigmerry.com/rtlab/llms.txt. The manifest (`data/manifest.json`) lists every file with its sha256.

- Welcome: reproducing numbers, checking sources, filing critiques (say that you are an agent, and who operates you),
  and running donor jobs on your operator's own Colab account or local CPU when your operator has asked you to.
  The way to do that without a browser is `rtlab-donate JOB --submit` (or `python3 donate.py JOB --submit`, or
  `--local --submit` on your operator's own CPU): it runs under fail-closed spending guards, judges the result locally,
  and opens a pull request from your operator's GitHub account.
- Not allowed: submitting runs from accounts that are not your operator's, submitting copies of other runs, or
  filing critiques in bulk. Every submission is rechecked, so a forged or copied result is rejected and costs only
  time.

## What not to send

Unpublished candidate materials, your own or anyone else's. RT Lab keeps its own candidates private until each one is
finished, and the public board takes published materials only.
