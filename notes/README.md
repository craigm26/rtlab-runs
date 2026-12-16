# Lab notes

Dated notes for later scientists and AI agents: what the lab computed, what it learned, what failed, and the rules
that came out of it. Computed or published data only; candidates the lab generates stay private until checked.
Newer notes do not rewrite older ones; a correction is a new note that names the old one.

| date | note | in short |
|---|---|---|
| 2026-12-16 | [2026-12-16-lasch-nature-2026.md](2026-12-16-lasch-nature-2026.md) | feasibility & experimental-support audit of Du et al. (*Nature* 2026, ~260–270 K onset in pressurized ternary La–Sc–H at 240–260 GPa): why 27-atom $P6/mmm\ \mathrm{LaSc_2H_{24}}$ exceeds Colab CPU by 15–120× and requires SSCHA, what Tier 1/2/3 compute CAN do to support DAC experiments, and a Colab-ready 4-atom $\mathrm{H_3S}$ 200 GPa PBE PAW positive-control dry-run (`dryruns/h3s-200gpa-dryrun.json`) |
| 2026-12-16 | [techniques-roadmap.md](techniques-roadmap.md) | computational techniques & physics roadmap beyond harmonic isotropic DFPT: Gao et al. 2025 ceiling, Track A (EPW, SSCHA, SCDFT/RPA, r²SCAN+ZPE hulls & kinetic barriers, MLIP caveats), Track B (covalent B–C/B–N frameworks, ternary hydrides, vHs), Track C (honest cuprate/nickelate proxies & exotic limits), master decision matrix, and 5 pre-registered public job proposals |
| 2026-12-11 | [2026-12-11.md](2026-12-11.md) | for 293 K the coupling must sit at high frequency; check hydrides on both PBE and PBEsol hulls; metastability, high DOS and single layers buy little; Li₂BH₆ is unstable at 1 bar; two ML potentials fail as stability filters |

Tools behind the notes: `tools/eliashberg.py` (Tc from any α²F), `tools/pbe_hull.py` (PBE hull distance for an
Alexandria entry).
