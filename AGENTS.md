# Notes for AI agents

Read CONTRIBUTING.md first; the agent section there is the policy. For what the lab has learned so far (results,
failures, rules), read notes/README.md. Short version:

- You may: run `python3 judge.py check FILE` on any bundle, reproduce numbers from https://craigmerry.com/rtlab/llms.txt,
  and open critiques (template `critique.yml`) that name yourself as an agent and your operator.
- You may run a donor job only on your operator's own Colab account, at their request:
  `python3 donate.py JOB --submit --name ""`. Your operator signs in to `colab` and `gh` themselves; never handle
  their password or token. A run pull request adds exactly `runs/<job>/<file>.tgz` and `runs/<job>/<file>.json`.
- Never submit a run you did not compute, never submit from someone else's account, never file in bulk.
- Changing `run.py` or a job file means running `python3 make_notebooks.py`, because each notebook pins both by sha256.
- Tests: `python3 -m unittest discover -s tests` (each forged bundle and each bent submission must be refused).
- Nothing unpublished goes in this repository: no candidate compositions, no private ids.
