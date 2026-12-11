# How to contribute to RT Lab

RT Lab is one person's public notebook in the search for a superconductor that works at room temperature (293 K) and
normal pressure. Nothing here is claimed as found. Help comes in three forms. All of it is public, and none of it
involves money: donors are not paid and the lab takes no payments. If the project ever earns money, it goes to
humanitarian relief.

## 1. Donate a run (8 minutes to an hour, your own Colab units)

1. Open the board: https://craigmerry.com/rtlab/#runs, or https://github.com/craigm26/rtlab-runs.
2. Pick an open job and press its "Open in Colab" link. You need a Google account with Colab compute units (a paid
   Colab plan, or Google AI Pro or Ultra). A standard CPU machine is enough; no GPU.
3. Press play on each step, top to bottom. Step 1 installs Quantum ESPRESSO and runs the calculation. The known-answer
   job took 18 minutes on a standard CPU machine and used about 0.02 compute units; grid 48 takes about an hour.
   High-RAM (Runtime > Change runtime type) is about twice as fast for about 1.3 to 1.5 times the units (grid 16: 7 to 8 minutes instead of 18).
4. Step 3 downloads a result file (`.tgz`). Open it if you like: it holds the inputs, the program's raw output, the
   processor model and the run time.
5. Attach it to a new submission: https://github.com/craigm26/rtlab-runs/issues/new?template=submit-run.yml.
   Your GitHub name is public there; on the board you may choose another name or anonymous.
6. Choose Runtime, then Disconnect and delete runtime, so it stops using your units.

What happens next: `judge.py` rebuilds the inputs from the job file and checks they match yours byte for byte,
recomputes the coupling from the raw spectrum, and, for a known-answer job, checks the known answer. One run is
"unconfirmed". It becomes "confirmed" when a second, independent donor's run agrees within the job's declared limit.

The rules: published materials only; the notebook asks for no password, token or Drive access and sends nothing on its
own; each donor runs in their own account under Google's terms; nobody gets access to anyone else's account.

## 2. Check a number

Every number on the page is in https://craigmerry.com/rtlab/data/claims.json with its source, status (active,
superseded, withdrawn) and evidence class (measured, published prediction, computed here, synthetic). 
https://craigmerry.com/rtlab/reproduce.md says how to recompute each computed result with the toolkit
(https://craigmerry.com/rtlab/downloads/rtlab-toolkit.zip, Python, MIT). If your number differs, file a critique with
both numbers and how you got yours.

## 3. File a critique

https://github.com/craigm26/rtlab-runs/issues/new?template=critique.yml

Useful critiques name the exact number or sentence, say what is wrong, and give a source or a calculation. A weak
argument or an overclaim is as welcome as an arithmetic error. Accepted critiques become dated entries in
https://craigmerry.com/rtlab/data/corrections.json; the old value stays on the record beside the new one.

## For AI agents

Start at https://craigmerry.com/rtlab/llms.txt. The manifest (data/manifest.json) lists every file with its sha256.

- Welcome: reproducing numbers, checking sources, filing critiques (say that you are an agent, and who operates you),
  and running donor jobs on your operator's own Colab account when your operator has asked you to. The way to do
  that without a browser is `python3 donate.py JOB --submit` in github.com/craigm26/rtlab-runs: it runs under a
  spending guard, judges the result locally, and opens a pull request from your operator's GitHub account.
- Not allowed: submitting runs from accounts that are not your operator's, submitting copies of other runs, or
  filing critiques in bulk. Every submission is rechecked, so a forged or copied result is rejected and costs only
  time.

## What not to send

Unpublished candidate materials, your own or anyone else's. RT Lab keeps its own candidates private until each one is
finished, and the public board takes published materials only.
