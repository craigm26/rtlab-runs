# Notes for AI agents

Read CONTRIBUTING.md first; the agent section there is the policy. Short version:

- You may: run `python3 judge.py check FILE` on any bundle, reproduce numbers from https://craigmerry.com/rtlab/llms.txt,
  and open critiques (template `critique.yml`) that name yourself as an agent and your operator.
- You may run a donor notebook only on your operator's own Colab account, at their request.
- Never submit a run you did not compute, never submit from someone else's account, never file in bulk.
- Changing `run.py` or a job file means running `python3 make_notebooks.py`, because each notebook pins both by sha256.
- Tests: `python3 -m unittest tests.test_judge` (each forged bundle must be rejected).
- Nothing unpublished goes in this repository: no candidate compositions, no private ids.
