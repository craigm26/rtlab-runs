# Calibration Dry-Run Specs (`dryruns/`)

These JSON files are **calibration dry-run benchmarks** for the four non-superconductor tracks on **[Matter for Humanity](https://matterforhumanity.org)**.

> **Why `dryruns/` instead of `jobs/`?**
> Only the **Superconductors** track (RT Lab) currently has reconciled kill gates, an atlas, and active donor jobs in `jobs/`. For the other four tracks (**Clean Magnets** pilot, **Batteries**, **Clean Solar**, and **Climate Catalysts**), we do **not** pretend the discovery physics is already settled. Instead, we publish concrete, SHA-256-UPF-pinned calibration dry-runs and explicit draft kill gates so domain scientists, grad students, and partner labs can inspect them, run test timings, tell us what is missing, and adopt a track as **Track Lead / Co-Lead**.

## Dry-Run Calibration Benchmarks

| Track | Maturity | Dry-run spec | Published crystal | What it calibrates (and what is still missing) |
| :--- | :--- | :--- | :--- | :--- |
| **`superconductors`** | **High-Pressure Positive Control** *(200 GPa — Colab dry-run)* | [`h3s-200gpa-dryrun.json`](h3s-200gpa-dryrun.json) | $\mathrm{H_3S}$ ($Im\bar{3}m$, 4 atoms, **200 GPa**) | Upgrades RT Lab's legacy LDA positive control to PBE PAW (`run.py`, `k=12^3, q=4^3`, verified non-overlapping PAW spheres: $2.70 < 2.819\text{ Bohr}$). Explicitly at **200 GPa** (not 1 bar) and harmonic (~30% overshoot vs 203 K at 155 GPa); see [`notes/2026-12-16-lasch-nature-2026.md`](../notes/2026-12-16-lasch-nature-2026.md). |
| **`clean-magnets`** | **Pilot Track #2** *(seeking magnetics co-lead)* | [`feni-l10-dryrun.json`](feni-l10-dryrun.json) | $\mathrm{L1_0\text{-}FeNi}$ (tetrataenite, 2 atoms, $P4/mmm$) | Collinear spin-polarized $M_s$ ($\sim 3.2\ \mu_B/\text{f.u.}, 1.48\text{ T}$) & stress. Needs Stage-2 spin-orbit (`noncolin=.true., lspinorb=.true.`) for uniaxial MAE before active permanent-magnet screening. |
| **`batteries`** | Open draft *(seeking Track Lead)* | [`nafeo2-pbe-dryrun.json`](nafeo2-pbe-dryrun.json) | $\alpha\text{-}\mathrm{NaFeO_2}$ (O3 layered cathode, 4 atoms, $R\bar{3}m$) | Spin-polarized convergence & timing baseline. Plain PBE misses redox voltages by ~0.5–1.0 V; needs DFT+U (`Hubbard U`) + paired charged/discharged cells before active voltage screening. |
| **`clean-solar`** | Open draft *(seeking Track Lead)* | [`si-diamond-dryrun.json`](si-diamond-dryrun.json) | Diamond $\mathrm{Si}$ (2 atoms, $Fd\bar{3}m$) | Fixed-occupation PBE Kohn–Sham gap (~0.6 eV vs 1.12 eV measured), transparently documenting PBE underestimation before HSE06/GW or $\mathrm{BaZrS_3}$ benchmarks. |
| **`climate-catalysts`** | Open draft *(seeking Track Lead)* | [`pt-fcc-dryrun.json`](pt-fcc-dryrun.json) | fcc $\mathrm{Pt}$ (1 atom, $Fm\bar{3}m$) | Bulk electronic DOS / $d$-band sanity check only. Real HER/OER screening requires 30–80 atom vacuum slabs ($\Delta G_{\text{H}^*}$) and Pourbaix corrosion stability on partner HPC. |

## How to Run or Inspect a Dry-Run

Inspect the exact generated Quantum ESPRESSO inputs (`scf.in`, `nscf.in`, `dos.in`) without installing anything:

```bash
python3 -c "import json, run_property; print(run_property.inputs(json.load(open('dryruns/feni-l10-dryrun.json')))['scf.in'])"
```

Run a real local/Colab dry-run test (downloads pinned Quantum ESPRESSO 7.4 and SHA-256-verified PSlibrary 1.0.0 PAW UPFs; writes nothing to the active board):

```bash
# General property dry-runs (clean-magnets, batteries, clean-solar, climate-catalysts):
python3 run_property.py dryruns/feni-l10-dryrun.json ./dryrun-out

# High-pressure superconductor positive control (4-atom Im-3m H3S at 200 GPa, crystal DFPT):
python3 run.py dryruns/h3s-200gpa-dryrun.json ./dryrun-out
```

## Give Feedback or Adopt a Track

Use the structured **[Define a track / Review dry-run benchmark](https://github.com/craigm26/rtlab-runs/issues/new?template=define-track.yml)** form to:
- Critique or replace our draft kill gates and figures of merit,
- Report dry-run timings, convergence, or better pseudopotentials / Hubbard $U$ settings,
- Propose a missing Quantum ESPRESSO physics recipe (spin-orbit MAE, DFT+U, HSE06, slabs), or
- Volunteer as a **Domain Track Lead / Co-Lead** or Scientific Advisor.

**Public-benefit mission:** No breakthrough material is claimed as found, and this project has made zero experimental measurements. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.
