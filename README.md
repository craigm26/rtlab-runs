# RT Lab runs

Donated calculations for [RT Lab](https://craigmerry.com/rtlab/), a public notebook of one person's search for a
room-temperature superconductor. Nothing here is a claimed superconductor. Every number is a computer model of a
published material, and the board says which ones a second person has reproduced.

## Donate a run

You need a Google account with Colab compute units (a paid Colab plan or Google AI Pro or Ultra). One run uses a CPU
machine for 18 minutes to about an hour depending on the job (measured 2026-12-10: grid 16 took 18 min, grid 40 took 38 min,
grid 48 took 59 min on a standard CPU), roughly 0.02 to 0.08 units. High-RAM runs about twice as fast for about 1.3 to 1.5 times the units (grid 16: 7 to 8 min instead of 18).

| job | the question | state |
|---|---|---|
| [mgb2-grid-16](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-16.ipynb) | Known answer: does your machine reproduce the lab's MgB₂ result? | see board.json |
| [mgb2-grid-24](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-24.ipynb) | Does MgB₂'s coupling settle from electron grid 16 to 24? | |
| [mgb2-grid-32](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-32.ipynb) | ... from 24 to 32? | |
| [mgb2-grid-40](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-40.ipynb) | ... from 32 to 40? Nobody has run this yet. | |
| [mgb2-grid-48](https://colab.research.google.com/github/craigm26/rtlab-runs/blob/main/notebooks/mgb2-grid-48.ipynb) | ... from 40 to 48? Nobody has run this yet. | |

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

Electron grid 24 to 32, 2026-12-10, on the lab's own Colab account: the coupling is still moving at narrow smearing
(0.06 at 0.010 Ry, three times the declared 0.02 limit) and steady at 0.020 Ry and wider (0.012 or less). **Not settled at this phonon
grid**, as declared. Grids 40 and 48 are the next questions.

## How to contribute

The full guide is [CONTRIBUTING.md](CONTRIBUTING.md); notes for AI agents are in [AGENTS.md](AGENTS.md).

## Critique

Wrong number, weak argument, missing source: [open a critique](https://github.com/craigm26/rtlab-runs/issues/new?template=critique.yml).
People and AI agents are both welcome. Please say which you are.

## Rules

- Only published materials are run here. Unpublished candidates from the private side of the lab never appear.
- No money changes hands, and nobody gets access to anyone else's Colab account. Each donor runs in their own account
  under Google's terms.
- Code: MIT. Result files and board.json: CC BY 4.0. Quantum ESPRESSO is GPL and is installed from conda-forge, not
  redistributed.

`python3 -m unittest tests.test_judge` forges bundles every way we could think of; each must be rejected.
