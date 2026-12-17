# Matter for Humanity / RT Lab runs

Donated Quantum ESPRESSO calculations powering **[Matter for Humanity](https://matterforhumanity.org)** (5 humanitarian & environmental materials tracks) and its flagship room-temperature superconductivity notebook, **[RT Lab](https://craigmerry.com/rtlab/)**. No room-temperature superconductor is claimed as found, and this project has made zero experimental measurements. Every number is a computer model of a published material, and the board says which ones a second independent person has reproduced.

> **New here? Have Google AI Pro or Google AI Ultra?**
> Your plan already includes monthly Google Colab compute units that expire if unused. Visit **[matterforhumanity.org/donate](https://matterforhumanity.org/donate/)** to see what your spare credits do across 5 humanitarian materials tracks — and how a single 10-minute browser click (zero coding, ~0.03–0.15 of one unit) independently double-checks real physics.

**Public-benefit mission:** Any discovery from this project will go toward development and licensing dedicated to
benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the
lab takes no payments.

## Three effortless ways to contribute a run

### 1. One-click Auto-Donor Colab notebook (in your browser)

Open **[Donate a run (Auto-Donor) in Colab](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/auto-donor.ipynb)**
and choose **Runtime → Run all**.

- **Choose a humanitarian materials research track:** filter to `all active tracks`, `superconductors` (6 active jobs today), `batteries`, `climate-catalysts`, `clean-magnets`, or `clean-solar` right in Step 1 (see [tracks.json](tracks.json) and **[matterforhumanity.org/tracks](https://matterforhumanity.org/tracks/)**).
- Supports both **single runs** and **bounded bulk batches**: set `max_runs` (`1..10`), fail-closed `max_credit_units` (hard-clamped `<= 5.0` units per browser session), and `max_minutes_budget` right in Step 1 to run multiple distinct needed jobs back-to-back without repeating a job.
- Downloads and SHA-256-verifies the pinned `run.py` and job file from each job's committed notebook, runs Quantum ESPRESSO 7.4 on CPU (no GPU needed; High-RAM is ~2x faster), plots your results, downloads each `.tgz` (with direct per-run Save links), prints a prefilled submission link, and **automatically disconnects the VM** when done so no extra compute units are burned.
- Asks for no password, token, or Drive access and sends nothing on its own.

You need a Google account with positive Colab compute units (a paid Colab plan, Google AI Pro, or Google AI Ultra).
Or pick a specific job directly:

| job | the question | minutes, standard CPU / High-RAM |
|---|---|---|
| [mgb2-grid-16](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-16.ipynb) | Known answer: does your machine reproduce the lab's MgB₂ result? | 18 / 8 |
| [mgb2-grid-24](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-24.ipynb) | Does MgB₂'s coupling settle from electron grid 16 to 24? | about 25 / 8 |
| [mgb2-grid-32](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-32.ipynb) | ... from 24 to 32? | about 30 / 12 |
| [mgb2-grid-40](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-40.ipynb) | ... from 32 to 40? | 38 / about 18 |
| [mgb2-grid-48](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-48.ipynb) | ... from 40 to 48? | 59 / about 27 |
| [li2bh6-0gpa-q2](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/li2bh6-0gpa-q2.ipynb) | Does Li₂BH₆ hold together at ordinary pressure? (Alexandria vs Sun et al. PRB 2026) | about 75 / 34 |

"About" means estimated from a run on the other machine ([times.json](times.json)). The live state of each job is in
[board.json](board.json). Every per-job notebook also includes an optional disconnect cell at the end to stop billing
automatically. Then drop one or multiple downloaded `.tgz` files at once on **[submit.craigmerry.com](https://submit.craigmerry.com)**
(sign in with GitHub; the page detects each job from inside the file and shows live verdicts), or attach it to a
[GitHub issue](https://github.com/craigm26/rtlab-runs/issues/new?template=submit-run.yml) instead.

### 2. Donate expiring monthly Colab units automatically (`rtlab-donate`)

Have Google AI Pro / Ultra or Colab Pro compute units that expire at the end of the month? Set a hard monthly cap once
and let `rtlab-donate` handle new jobs automatically (zero `git pull` needed — it fetches live `board.json`,
`times.json`, and SHA-256-verified job/notebook pins from GitHub):

```bash
pipx install git+https://github.com/craigm26/rtlab-runs.git
pip install google-colab-cli && colab usage   # sign in once yourself
gh auth login                                 # for automatic PR submission

rtlab-donate wizard                           # interactive setup (cap, floor, machine, timer)
# or non-interactive:
rtlab-donate setup --monthly-units 40 --machine cpu-highmem --name "your board name"
rtlab-donate timer                            # daily auto-run + 30-min watchdog (systemd / launchd / cron)
rtlab-donate status                           # spending, estimated runs left, open board jobs
```

Or donate a single run or bounded multi-job batch from a terminal or AI agent:

```bash
rtlab-donate mgb2-grid-40 --submit --name "your board name"
rtlab-donate auto --track superconductors --max-runs 4 --budget-units 0.5 --submit --name "your board name"
# (or from a checkout: python3 donate.py auto --track batteries --max-runs 4 --budget-units 0.5 --submit)
```

**Fail-closed spending guards:** never starts if your balance is below `--floor` (minimum 10 units), never spends more
than 1 unit on a job or 2 units in a day, enforces your `--monthly-units` cap, computes dynamic timeouts from
`times.json`, refuses GPUs (CPU-only QE build), arms an on-VM self-shutdown deadman timer plus a 30-minute local
watchdog, and has no code path that purchases units. It judges the result locally and opens a pull request adding
exactly two files: `runs/<job>/<file>.tgz` and `runs/<job>/<file>.json`. Without `--submit` it keeps the `.tgz`.

### 3. Free local CPU or Docker runner (no Colab account needed)

Donate directly on your own Linux, macOS, or Windows machine with zero Colab subscription:

```bash
# Any OS with Docker (auto-picks a needed job and writes <job>-<hash>.tgz to ./out):
docker build -t rtlab-runner https://github.com/craigm26/rtlab-runs.git
docker run --rm -v "$PWD/out:/out" rtlab-runner auto
# Or run a specific job (set -e NP=4 to control MPI ranks):
docker run --rm -e NP=4 -v "$PWD/out:/out" rtlab-runner li2bh6-0gpa-q2
```

Or on native Linux without Docker:

```bash
rtlab-donate auto --local --submit            # or: python3 donate.py mgb2-grid-16 --local [--submit]
```

You can also open a pull request by hand; the sidecar `.json` is
`{"donor": "", "ran_in_own_account": true, "license": "CC-BY-4.0"}`.
For the optional Cloudflare Worker + R2 browser upload dropbox (GitHub sign-in, single or multi-file drag-and-drop `.tgz` upload, automatic
`intake.yml` dispatch), see [dropbox/](dropbox/README.md).

### 4. Partner labs, HPC clusters, and large compute grants

Representing a university HPC cluster, national lab (ACCESS / NERSC / EuroHPC), or cloud-credit sponsor? See
**[PARTNER_LABS.md](PARTNER_LABS.md)** and **[infra/](infra/README.md)** for the Two-Independent-Institutions confirmation rule, Tier 1–3 job scaling, R2/NOMAD archival architecture, and ready-to-run **Slurm**, **Apptainer/Singularity**, **Kubernetes IndexedJob**, and sharded `batch_runner.py` templates.

## How a result is trusted

1. **Recheck.** `judge.py` rebuilds every input from the job file (`run.py` for `mgb2`/`crystal` electron-phonon jobs, `run_property.py` for general `property` SCF + NSCF + DOS / magnetism / band-gap jobs) and requires the donor's inputs to match byte for byte.
   For stable electron-phonon runs, it integrates the raw `a2F.dos*` spectra and requires them to agree with the `lambda` table QE printed. For `property` runs, it extracts total energy, hydrostatic pressure, spin magnetization (when `nspin=2`), band gap, and Fermi-level DOS from `scf.out`/`nscf.out`/`dos.dat`.
   Known-answer jobs must match the known answer within the job's declared `agree_within`.
2. **Reproduce.** One run is only *unconfirmed* (or *unstable* if a `crystal` job has a soft phonon mode below
   `-20 cm⁻¹`, excluding the three acoustic modes at Γ).
   - A stable result becomes **confirmed** when a second, independent donor's run agrees in every row within the job's
     declared `agree_within` (`0.002` for the MgB₂ grids; `0.01` for `crystal` recipe jobs like `li2bh6-0gpa-q2`).
   - A dynamically unstable crystal becomes **confirmed unstable** when a second, independent donor's run also finds a
     soft mode below `-20 cm⁻¹` and their softest phonon frequencies agree within `5 cm⁻¹`.
   - Copies of someone else's bundle are rejected.
3. **Declared first.** Each question, input recipe, and confirmation tolerance is fixed in `jobs/<job>.json` before
   anyone runs it.

**After you submit.** `intake.py` downloads the attached file (or the pull request's two files by commit, or an
HMAC-authenticated dropbox upload) with a size cap, runs `judge.py` on it without executing anything from the bundle,
files it under `runs/<job>/` with your chosen board name (or *anonymous*) and your GitHub login as the identity,
rebuilds `board.json`, and replies with the verdict.
A pull request is closed, not merged, because the file is filed under its own content-hashed name. Your login is what
makes your run independent: two runs from one account never confirm each other, and the lab's own runs count as one
identity.

What **confirmed** (or **confirmed unstable**) means: a second, independent donor ran the same recipe and got the same
numbers within that job's declared tolerance (`agree_within` for coupling, or `5 cm⁻¹` for soft modes). It does not
mean the recipe is the right physics. MgB₂ has two superconducting gaps that this simple isotropic recipe cannot see,
for example.

## Results so far

All runs below are from the lab's own Colab account, so none of them is confirmed yet — each needs a second independent
account. Each MgB₂ step was judged by a rule written down before it ran: the coupling may move by at most `0.02` at
every smearing from `0.010` to `0.030 Ry`.

- **MgB₂ grid 24 to 32: not settled.** It moved `0.06` at `0.010 Ry`, three times the limit; `0.012` or less from `0.020 Ry` up.
- **MgB₂ grid 32 to 40: not settled.** It moved `0.023` at `0.010 Ry`, just over the limit; at most `0.004` from `0.015 Ry` up.
- **MgB₂ grid 40 to 48: settled.** The largest move in the window was `0.0011`.
- **Li₂BH₆ at 0 GPa (`li2bh6-0gpa-q2`): unstable (`-82.2 cm⁻¹` soft mode, unconfirmed).** On the lab's Colab run
  (2026-12-11), `Li2BH6` showed a `-82.2 cm⁻¹` imaginary phonon mode at 1 bar, matching Sun et al. (PRB 113, 184501,
  2026) rather than Alexandria's dynamically stable listing; awaits a second independent run agreeing within `5 cm⁻¹`.

These are computer models on coarse phonon grids, not experimental measurements.

## 4-Stage Fast-Fail Search, Hypothesis & Testing Cycle

To avoid wasting 30–75 minutes of donor DFPT on candidates that fail in under 2 minutes, Matter for Humanity runs a staged funnel documented on [matterforhumanity.org/research](https://matterforhumanity.org/research/):

1. **Stage 0 (`preflight.py`, `<1 s`):** Primitive-cell check (`spglib` or built-in centering check), PAW core-sphere non-overlap check, Colab CPU wall-time & tier estimate, Alexandria PBE vs. PBEsol hull check, and zero-cost simulated Cu K-α powder XRD peaks (`--xrd`).
2. **Stage 1 (`run_prescreen.py`, `2–5 min`):** Spin-polarized SCF (`nspin=2`, kills Stoner magnets), `projwfc.x` light-atom / σ-orbital $E_F$ share check, and optional single-$q$ phonon + `dynmat.x` Raman/IR spot check across `hydride_1bar`, `covalent_framework_1bar`, and `strained_film_1bar` gate profiles. Shallow soft modes (`-120..-20 cm⁻¹`) are automatically routed to the **SSCHA Watchlist** instead of silently discarded.
3. **Stage 2 (`run.py` / `run_property.py` + `judge.py`, `10–60 min`):** Two-donor verification with automatic zero-cost smearing-spread convergence diagnostics, frequency-band $\lambda$ split (`<60 / 60–120 / >120 meV`), and Allen–Dynes $\mu^*$ sweeps. Try all 5 calibration benchmarks in 1 click via [`notebooks/dryrun-bench.ipynb`](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/dryrun-bench.ipynb).
4. **Stage 3 (`tier3_handoff.py`, Partner HPC):** Auto-generates SHA-256-anchored starter packs for **EPW** (anisotropic/full-bandwidth Eliashberg), **python-sscha** (quantum ZPE anharmonicity), and **293 K AIMD** kinetic survival.

Structured hypotheses, machine-readable failure codes, gate profiles, and the SSCHA watchlist live in [hypotheses.json](hypotheses.json); weekly human-reviewed arXiv triage lives in [tools/literature_radar.py](tools/literature_radar.py); experimentalists can request a published-structure verification or XRD/hull check via [request-verification.yml](https://github.com/craigm26/rtlab-runs/issues/new?template=request-verification.yml).

## How to contribute

The full guide is [CONTRIBUTING.md](CONTRIBUTING.md); notes for AI agents are in [AGENTS.md](AGENTS.md).
- **Define a track, critique draft kill gates, or volunteer as Domain Track Lead:** use [define-track.yml](https://github.com/craigm26/rtlab-runs/issues/new?template=define-track.yml) and inspect our 5 SHA-256-UPF-pinned calibration benchmarks in [dryruns/](dryruns/README.md) (`h3s-200gpa-dryrun`, `feni-l10-dryrun`, `nafeo2-pbe-dryrun`, `si-diamond-dryrun`, `pt-fcc-dryrun`) or on [matterforhumanity.org/collaborate](https://matterforhumanity.org/collaborate/).
- **Request a verification calculation or XRD/hull fingerprint (experimentalists):** use [request-verification.yml](https://github.com/craigm26/rtlab-runs/issues/new?template=request-verification.yml).
- **Suggest a new published-material calculation for the board:** open a [job proposal](https://github.com/craigm26/rtlab-runs/issues/new?template=propose-job.yml).

### Use RT Lab inside Antigravity

Explore RT Lab's Eliashberg solver, 27,187-spectrum Alexandria Atlas, live donor board, 6 kill gates, local `.tgz` bundle judge, and adversarial `rtlab-skeptic` reviewer directly inside **Antigravity** (Side-Pane and Full-Page MCP App):

```bash
curl -fsSL https://raw.githubusercontent.com/craigm26/antigravity-plugins/main/install.sh | bash -s -- --plugin rtlab
```

Requires Python 3.10+ with `mcp` and `numpy` (`pip install mcp numpy`). The plugin pairs cleanly with Antigravity's official **Science** plugins (`scientific-literature`, `chemistry`, `science-overview`) for literature-to-job pipelines, automated claim/DOI audits, and light-element framework screening, while enforcing operator review before any run or GitHub submission. Source: [`craigm26/antigravity-plugins`](https://github.com/craigm26/antigravity-plugins/tree/main/plugins/rtlab).

## Critique

Wrong number, weak argument, missing source: [open a critique](https://github.com/craigm26/rtlab-runs/issues/new?template=critique.yml).
People and AI agents are both welcome. Please say which you are.

## Rules

- Only published materials are run here. Unpublished candidates from the private side of the lab never appear.
- **Public-benefit mission & no payments:** Any discovery from this project will go toward development and licensing
  dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are
  not paid and the lab takes no payments; donor-board results are public so anyone can check and build on the open
  benchmarks.
- Nobody gets access to anyone else's Colab account. Each donor runs in their own account under Google's terms.
- Code: MIT. Result files and `board.json`: CC BY 4.0. Quantum ESPRESSO is GPL and is installed from conda-forge, not
  redistributed.

`python3 -m unittest discover -s tests` tests bundle forgery, anti-copy checks, unstable crystals, intake rules, and
donor CLI safety guards.

## Lab notes

Dated notes on what the lab computed and learned, for later scientists and agents: [notes/](notes/README.md), including the **[Scientific Techniques & Computational Roadmap](notes/techniques-roadmap.md)** (EPW, SSCHA, SCDFT, kinetic metastability, MLIP caveats, unconventional mechanisms, and pre-registered next jobs).
Tools used in them: `tools/eliashberg.py`, `tools/pbe_hull.py`.
