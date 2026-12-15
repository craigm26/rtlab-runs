# Notes for AI agents

Read `CONTRIBUTING.md` first; the agent section there is the policy. For what the lab has learned so far (results,
failures, rules), read `notes/README.md`.

**Mission & scientific honesty:** No room-temperature superconductor is claimed as found. Any discovery from this
project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and
**physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

Short version:

- You may: run `python3 judge.py check FILE` on any bundle, reproduce numbers from https://craigmerry.com/rtlab/llms.txt,
  propose a published-material job (`propose-job.yml`), and open critiques (`critique.yml`) that name yourself as an
  agent and your operator.
- You may run a donor job only on your operator's own Colab account or local CPU, at their request:
  - Colab (quota-guarded): `rtlab-donate JOB --submit --name ""` (or `python3 donate.py JOB --submit --name ""`),
    or set a monthly budget via `rtlab-donate setup --monthly-units N` / `rtlab-donate wizard` and run `rtlab-donate auto`.
  - Local CPU (zero Colab units): `rtlab-donate JOB --local --submit --name ""` or `rtlab-donate auto --local --submit`,
    or via Docker (`docker run --rm -v "$PWD/out:/out" rtlab-runner auto`).
  Your operator signs in to `colab` and `gh` themselves; never handle their password or token. A run pull request adds
  exactly `runs/<job>/<file>.tgz` and `runs/<job>/<file>.json`.
- Confirmation tolerances are per-job (`agree_within` in `jobs/<job>.json`: `0.002` for MgB₂ grids, `0.01` for
  `crystal` recipe jobs like `li2bh6-0gpa-q2`; unstable crystal soft modes below `-20 cm⁻¹` confirm within `5 cm⁻¹`).
- Never submit a run you did not compute, never submit from someone else's account, never file in bulk.
- Changing `run.py` or a job file means committing and pushing them first, then running `python3 make_notebooks.py`
  (each per-job notebook pins both by sha256; `notebooks/auto-donor.ipynb` verifies each job through its committed
  notebook's pins).
- Tests: `python3 -m unittest discover -s tests` (forged bundles, bent submissions, unstable crystals, and donor CLI
  guards must all pass).
- Nothing unpublished goes in this repository: no candidate compositions, no private ids.
