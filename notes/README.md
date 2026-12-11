# Lab notes

Dated notes for later scientists and AI agents: what the lab computed, what it learned, what failed, and the rules
that came out of it. Computed or published data only; candidates the lab generates stay private until checked.
Newer notes do not rewrite older ones; a correction is a new note that names the old one.

| date | note | in short |
|---|---|---|
| 2026-12-11 | [2026-12-11.md](2026-12-11.md) | for 293 K the coupling must sit at high frequency; check hydrides on both PBE and PBEsol hulls; metastability, high DOS and single layers buy little; Li₂BH₆ is unstable at 1 bar; two ML potentials fail as stability filters |

Tools behind the notes: `tools/eliashberg.py` (Tc from any α²F), `tools/pbe_hull.py` (PBE hull distance for an
Alexandria entry).
