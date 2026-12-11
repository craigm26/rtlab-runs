# RT Lab runs

Donated calculations for [RT Lab](https://craigmerry.com/rtlab/), a public notebook of one person's search for a
room-temperature superconductor. Nothing here is a claimed superconductor. Every number is a computer model of a
published material, and the board says which ones a second person has reproduced.

## Donate a run

You need a Google account with Colab compute units (a paid Colab plan or Google AI Pro or Ultra). One run uses a CPU
machine for 18 minutes to about an hour depending on the job (measured 2026-12-10: grid 16 took 18 min, grid 40 took 38 min,
grid 48 took 59 min on a standard CPU), roughly 0.02 to 0.08 units. High-RAM runs about twice as fast for about 1.3 to 1.5 times the units (grid 16: 7 to 8 min instead of 18).

Every job below has one run, from the lab's own account. Each needs a run from a different account before it counts,
so any of them is useful. Grid 16 is the quickest; grid 48 checks the newest result.

| job | the question | minutes, standard CPU / High-RAM |
|---|---|---|
| [mgb2-grid-16](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-16.ipynb) | Known answer: does your machine reproduce the lab's MgB₂ result? | 18 / 8 |
| [mgb2-grid-24](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-24.ipynb) | Does MgB₂'s coupling settle from electron grid 16 to 24? | about 25 / 8 |
| [mgb2-grid-32](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-32.ipynb) | ... from 24 to 32? | about 30 / 12 |
| [mgb2-grid-40](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-40.ipynb) | ... from 32 to 40? | 38 / about 18 |
| [mgb2-grid-48](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-48.ipynb) | ... from 40 to 48? | 59 / about 27 |

"About" means estimated from a run on the other machine ([times.json](times.json)). The live state of each job is in
[board.json](board.json).

Open a link, press play on each step, download the file, then attach it to a
[submission](https://github.com/craigm26/rtlab-runs/issues/new?template=submit-run.yml). The notebook asks for no
password, token or Drive access and sends nothing on its own.

**From a terminal, or as an AI agent acting for you.** Sign in once to the official Colab CLI
(`pip install google-colab-cli`, then `colab usage`) and to `gh`, then:

    python3 donate.py mgb2-grid-40 --submit --name "your board name"

It runs the job on your own compute units through the same quota guard the lab uses (it never takes your
balance below 10 units, never spends more than 1 unit on a job or 2 in a day, and a timer on the VM releases it
even if your machine or the network dies), judges the result on your machine, and opens a pull request that adds
exactly two files: `runs/<job>/<file>.tgz` and `runs/<job>/<file>.json`. Without `--submit` it keeps the file.
You can also open that pull request by hand; the `.json` is
`{"donor": "", "ran_in_own_account": true, "license": "CC-BY-4.0"}`.

## How a result is trusted

1. **Recheck.** `judge.py` rebuilds every input from the job file and requires the donor's inputs to match byte for byte.
   It integrates the raw spectrum and requires it to agree with the table the program printed. Known-answer jobs must
   match the known answer.
2. **Reproduce.** One run is only *unconfirmed*. A result becomes *confirmed* when a second, independent donor's run
   agrees within the job's declared limit (0.002 in every row). A copy of someone else's file is rejected.
3. **Declared first.** Each question and its pass limit are fixed in the job file before anyone runs it.

**After you submit.** `intake.py` downloads the attached file (or the pull request's two files, by commit) with a size cap, runs the judge on it, files it under
`runs/<job>/` with the name you gave (or *anonymous*) and your GitHub login as the identity, rebuilds `board.json`, and
replies with the verdict. A pull request is closed, not merged, because the file is filed under its own name. Your login is what makes your run independent: two runs from one account never
confirm each other, and the lab's own runs count as one identity.

What *confirmed* means: a second, independent donor ran the same recipe and got the same numbers (every coupling within 0.002). It does not mean the recipe is the
right physics. MgB₂ has two superconducting gaps that this simple recipe cannot see, for example.

## Results so far

All on the lab's own Colab account, 2026-12-10, so none of them counts yet. Each step was judged by a rule written
down before it ran: the coupling may move by at most 0.02 at every smearing from 0.010 to 0.030 Ry.

- **Grid 24 to 32: not settled.** It moved 0.06 at 0.010 Ry, three times the limit; 0.012 or less from 0.020 Ry up.
- **Grid 32 to 40: not settled.** It moved 0.023 at 0.010 Ry, just over the limit; at most 0.004 from 0.015 Ry up.
- **Grid 40 to 48: settled.** The largest move in the window was 0.0011.

These are about one coarse phonon grid, and they are computer models, not measurements.

## How to contribute

The full guide is [CONTRIBUTING.md](CONTRIBUTING.md); notes for AI agents are in [AGENTS.md](AGENTS.md).

## Critique

Wrong number, weak argument, missing source: [open a critique](https://github.com/craigm26/rtlab-runs/issues/new?template=critique.yml).
People and AI agents are both welcome. Please say which you are.

## Rules

- Only published materials are run here. Unpublished candidates from the private side of the lab never appear.
- No money changes hands. Donors are not paid, and the lab takes no payments; results are public because everyone
  benefits from this work being open. If the project ever earns money, it goes to humanitarian relief.
- Nobody gets access to anyone else's Colab account. Each donor runs in their own account under Google's terms.
- Code: MIT. Result files and board.json: CC BY 4.0. Quantum ESPRESSO is GPL and is installed from conda-forge, not
  redistributed.

`python3 -m unittest tests.test_judge` forges bundles every way we could think of; each must be rejected.

## Lab notes

Dated notes on what the lab computed and learned, for later scientists and agents: [notes/](notes/README.md).
Tools used in them: `tools/eliashberg.py`, `tools/pbe_hull.py`.
