# Institutional Compute Partners & Large-Grant Playbook

This guide is for university HPC administrators, national supercomputing centers (**ACCESS**, **NERSC**, **EuroHPC**), cloud credit sponsors (**GCP**, **AWS**, **Azure**, **Modal**, **Colab Enterprise**), and industrial research labs interested in donating large CPU allocations or alternative infrastructure to [RT Lab](https://craigmerry.com/rtlab/).

> **Scientific honesty & public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

Every job on this public board computes a **published material** using pinned, open-source Quantum ESPRESSO recipes, and every accepted output is published under **CC BY 4.0** so anyone can inspect, reproduce, or critique it.

---

## 1. Three Compute Tiers

RT Lab separates calculations into three hardware tiers so each donor's compute matches the physics question without wasting GPU hours (all current donor jobs run a **CPU-only** build of Quantum ESPRESSO 7.4; GPUs are never used and should not be allocated).

| Tier | Target Infrastructure | Typical Wall Time / Job | Recommended Resources / Job | Scientific Scope & Recipes |
|---|---|---|---|---|
| **Tier 1** | Google Colab CPU / High-RAM, laptops, Docker | 8–75 min | 2–8 vCPU, 4–16 GB RAM, CPU-only | Current `rtlab.donor-job.v1` board jobs: `mgb2-grid-16` through `mgb2-grid-48` (`q 4×4×3`), coarse `crystal` stability checks such as `li2bh6-0gpa-q2` (`q 2×2×2`). |
| **Tier 2** | Departmental Slurm clusters, workstations, Kubernetes, Cloud Spot/Preemptible VMs (GCP/AWS/Azure/Modal/Colab Enterprise) | 2–12 hr | 8–32 CPU cores, 16–64 GB RAM, `OMP_NUM_THREADS=1` | Denser `k`/`q` convergence series (`q 4×4×4` to `6×6×6`), tighter phonon thresholds (`tr2_ph <= 1.0d-14`), multi-pressure sweeps resolving published stability disagreements, and large-scale independent confirmation sweeps across dozens of published crystals. |
| **Tier 3** | National & leadership HPC (ACCESS, NERSC Perlmutter CPU, EuroHPC LUMI-C / MareNostrum 5 / Leonardo CPU) | 12–72 hr | 32–128+ CPU cores, 64–256 GB RAM, fast node-local `$TMPDIR` scratch | High-accuracy physics beyond coarse harmonic DFPT: dense **`q 8×8×8`** phonon grids, **EPW** Wannier-interpolated anisotropic Eliashberg calculations (e.g., resolving two-gap superconductivity in MgB₂), **anharmonic SSCHA** (stochastic self-consistent harmonic approximation for light-element/hydride dynamics where harmonic DFPT yields spurious soft modes), and **r²SCAN** meta-GGA structural relaxations and enthalpy cross-checks. |

### Recipe & Judge Compatibility Note for Tier 2 and Tier 3

- Today's `run.py` and `judge.py` validate `rtlab.donor-job.v1` harmonic DFPT pipelines (`pw.x` → `ph.x` → `q2r.x` → `matdyn.x`) with byte-for-byte input regeneration and `a2F.dos*` spectral integration, while `run_property.py` + `judge.py` validate general `recipe: "property"` published-crystal DFT benchmarks (`pw.x` SCF → `pw.x` NSCF → `dos.x` DOS, supporting spin polarization, cell stress, and band gaps across non-superconductor humanitarian tracks in `tracks.json`). Pass `--track <slug>` (or `RTLAB_TRACK`) to `infra/batch_runner.py` to scope an HPC shard sweep to a specific materials track (`superconductors`, `batteries`, `climate-catalysts`, `clean-magnets`, `clean-solar`, or `all`).
- **Tier 2** denser `k`/`q` DFPT jobs fit `rtlab.donor-job.v1` directly once declared in `jobs/<job>.json` and pinned by SHA-256.
- **Tier 3** workflows (**EPW**, **SSCHA**, **r²SCAN**) require a pre-declared versioned job schema (e.g., `rtlab.donor-job.v2-*`) and corresponding deterministic verifier in `judge.py` *before* execution. RT Lab follows a strict **"declared first"** rule: tolerances, inputs, and pass/fail checks are committed before any cluster runs the job.

---

## 2. The Two-Independent-Institutions Rule

RT Lab's board never trusts a single calculation, regardless of how large the machine is:

- **One valid run** is marked **unconfirmed** (or **unstable** when a `crystal` job finds a soft phonon mode below `-20 cm⁻¹`, excluding the three acoustic modes at Γ).
- **Confirmed** means **two independent donors** ran the exact declared recipe and agreed in all 10 coupling rows within the job's declared `agree_within` (`0.002` for MgB₂ grids; `0.01` for `crystal` recipe jobs such as `li2bh6-0gpa-q2`).
- **Confirmed unstable** means **two independent donors** both found a soft phonon mode below `-20 cm⁻¹` agreeing within `5 cm⁻¹` (`judge.FREQ_WITHIN`).
- **Confirmed** means two independent runs of the same recipe agree — **not** that the recipe is the right physical model.

### How Institutional Clusters Map to Independence (`donor_org`)

At individual donor scale, `intake.py` keys independence on the submitting GitHub account (`identity: "github:<login>"`, with the lab's own account mapped to `rtlab-lab`). At institutional scale, **account separation alone is not enough**:

> **Two-Independent-Institutions Rule:** 200 nodes — or 20 researchers sharing an allocation, container image, MPI/BLAS build, and pseudopotential mirror — at **University A** count as **ONE independent institution (`donor_org`)**. Runs from University A **never confirm each other**. Confirmation requires a second, independent institution (`donor_org_B != donor_org_A`) or an independent individual donor account running on separate hardware.

Why this matters scientifically:

1. **Correlated failure modes:** A miscompiled BLAS/FFT library, corrupted node image, faulty interconnect, or stale container layer on Cluster A would produce identical wrong numbers across all 200 nodes and falsely "self-confirm" if nodes were treated as independent.
2. **Anti-copy enforcement still applies:** Even across distinct accounts, `judge.py`'s `fingerprint()` / `same_run()` detector rejects copied outputs, identical timestamps, `>= 80%` QE timing trace overlap, and suspicious multi-rank identical numeric traces.
3. **Operational hygiene (never waste cluster hours on self-confirmation):**
   - Pick one stable lowercase `donor_org` slug for your institution (for example, `state-univ-hpc` or `nersc-alloc-m1234`) and pass `--donor-org` to `infra/batch_runner.py`.
   - Submit **at most one run per job** from your institution. `infra/batch_runner.py` enforces this via deterministic non-overlapping sharding (`--shard-index K --shard-total N`, plus optional `--skip-donor` to skip jobs your institution already ran on `board.json`), and `infra/batch_submit_plan.py` strips any accidental intra-institution duplicate jobs before handoff.
   - Pair with a second independent partner (or individual Colab/local donors) so **Institution A** provides Run 1 and **Institution B** provides Run 2 across a shared sweep of 50–1,000 jobs.

---

## 3. Scaling Intake & Storage (100–10,000 Donated Bundles)

The current GitHub-native intake flow (`.github/workflows/intake.yml` + `intake.py`) is simple, auditable, and zero-cost at tens of runs, but hits **two concrete bottlenecks** when institutional partners submit 100–10,000 bundles:

1. **Git repository bloat:** Storing raw `.tgz` tarballs inside `runs/<job>/*.tgz` works for small batches (~55 KB–10 MB per bundle), but 1,000–10,000 bundles (5–100+ GB) degrades `git clone` for everyone and crosses GitHub's repository size limits.
2. **GitHub Actions serial queue saturation:** `.github/workflows/intake.yml` intentionally locks `concurrency: { group: rtlab-runs-intake, cancel-in-progress: false }` so parallel commits never race on `board.json`. GitHub retains at most one pending workflow run per concurrency group — firing 500 `workflow_dispatch` or PR events in minutes drops queued triggers and stalls for hours.

### Concrete Architecture for 100–10,000 Bundles

RT Lab's codebase already has the key building blocks (`dropbox/`, `intake.py`'s `RTLAB_STORE_TGZ=0` / `RTLAB_R2_PUBLIC_URL` support, and `nomad_share.py`). Scaling to thousands of institutional bundles extends these primitives in four layers:

```text
[Partner Cluster / Cloud Fleet]
  infra/batch_runner.py (deterministic shards, SHA-256 pins, local judge.py)
        │
        ▼
  infra/batch_submit_plan.py (dedupes jobs, verifies sidecars, writes bulk_handoff_manifest.json)
        │
        ├─ 1–25 bundles ───► submit.craigmerry.com (Cloudflare Worker + R2) or GitHub PR
        │
        └─ 25–10,000 bundles
                │
                ▼
  [Cloudflare R2 Staging Bucket ($0 egress)]
    uploads/<job>/<sha256>.tgz  +  uploads/<job>/<sha256>.json
                │
                ▼
  [Batched Judge Worker (GitHub Actions bulk dispatch OR dedicated Cloud/HPC judge)]
    Streams each bundle (<= 40 MB, zero code exec), runs judge.py + anti-copy check,
    writes tiny ~200B sidecar metadata to Git (RTLAB_STORE_TGZ=0) + bundle_url in R2,
    rebuilds board.json ONCE per batch commit.
                │
                ▼
  [NOMAD Archival Export (nomad_share.py)]
    Confirmed / confirmed-unstable jobs exported to nomad-lab.eu (CC BY 4.0, citable DOI).
```

#### Scaling Thresholds & Recommended Handoff Path

| Batch Size | Storage in Git | Recommended Transfer & Intake Path |
|---|---|---|
| **1–5 bundles** | `.tgz` + `.json` (or R2 metadata-only) | Individual GitHub PR (`runs/<job>/<name>.tgz` + `.json`) or drag-and-drop at [submit.craigmerry.com](https://submit.craigmerry.com). |
| **6–25 bundles** | R2-backed (`RTLAB_STORE_TGZ=0`) | Multi-file upload on [submit.craigmerry.com](https://submit.craigmerry.com) (Cloudflare Worker + R2, $0 egress, verified-only public downloads at `/bundles/<job>/<sha256>.tgz`). |
| **26–500 bundles** | R2-backed metadata-only in Git (`~200 B` sidecar + `board.json`) | Generate `bulk_handoff_manifest.json` with `infra/batch_submit_plan.py`; coordinate a scoped R2 staging upload with RT Lab; maintainer runs a single batched intake pass committing all verdicts and `board.json` in one Git commit. |
| **500–10,000 bundles** | R2-backed + Parquet/JSONL index + NOMAD archival | Dedicated stateless judge worker (containerized on Cloud Run, Fly.io, Modal, or a partner VM) consuming an R2 upload queue, running `judge.py` in parallel, publishing verified bundles on R2, committing rolled-up `board.json` snapshots every 15 minutes, and exporting confirmed jobs to **NOMAD** via `nomad_share.py`. |

#### Why Cloudflare R2 + NOMAD?

- **Cloudflare R2 (`$0` egress):** Raw QE outputs stay publicly downloadable by any scientist or agent at `GET /bundles/<job>/<sha256>.tgz` (only unlocked after `judge.py` accepts the bundle) without egress billing spikes when downstream datasets mirror the archive.
- **Git stays fast and lightweight:** Setting `RTLAB_STORE_TGZ=0` and `RTLAB_R2_PUBLIC_URL` in `intake.py` stores only the verified JSON sidecar (pointing to the immutable content-addressed R2 URL) and `board.json` in Git, keeping `git clone` under a few megabytes even at 10,000 runs.
- **NOMAD (`nomad-lab.eu`):** `nomad_share.py` already packages confirmed jobs into NOMAD-native ZIP archives that NOMAD parses directly as Quantum ESPRESSO entries under CC BY 4.0 with permanent DOIs.

---

## 4. Security, Licensing & Scientific Integrity

Institutional security teams and grant officers can audit the full execution surface in under 10 minutes — `run.py`, `judge.py`, `intake.py`, and `infra/batch_runner.py` are all single-file, zero-dependency Python scripts.

### Security Guarantees

1. **Published materials only:** Every `jobs/<job>.json` must set `"published": true` and reference a public literature DOI or open database record (such as Alexandria CC BY 4.0). Unpublished candidate structures never appear in this repository or on partner clusters.
2. **SHA-256 pinning end-to-end (fail-closed):**
   - `infra/batch_runner.py` verifies the exact SHA-256 of `run.py` and every assigned `jobs/<job>.json` against committed `notebooks/<job>.ipynb` pins (or a login-node frozen `shard_plan.json` / `--pins` file) **before** launching Quantum ESPRESSO.
   - Verified bytes are copied and re-hashed into a private node-local scratch directory before execution to prevent TOCTOU swaps on shared NFS/Lustre filesystems.
   - Inside `run.py`, both the `micromamba` installer binary and every UPF pseudopotential file (`j['upf']`) are verified byte-for-byte against declared SHA-256 digests.
3. **Zero untrusted code execution:**
   - `judge.py` and `intake.py` never execute anything inside a donated `.tgz`. Tarballs are stream-read (`tarfile.open(..., 'r|gz')`) with strict filename allowlisting (`run.KEEP`) and hard size caps (`8 MB` per file, `40 MB` total) to block tar bombs and path traversal.
   - `.github/workflows/intake.yml` checks out **only** trusted `main` and never checks out untrusted PR code.
4. **Zero credential sharing:**
   - Partner clusters never share SSH keys, Slurm tokens, cloud IAM roles, or HPC accounts with RT Lab.
   - `infra/batch_runner.py` and `infra/batch_submit_plan.py` never transmit results or invoke `gh`/`git push` automatically; admins inspect outputs and initiate handoff explicitly.
5. **Network footprint & air-gapped compute nodes (important HPC note):**
   - Once Quantum ESPRESSO 7.4 is baked into `rtlab.sif` (via `infra/apptainer/rtlab.def`) or pre-installed in `RTLAB_MM`, `run.py` does **not** contact GitHub or conda-forge during execution.
   - **Caveat for strictly air-gapped compute nodes:** `run.py` currently downloads each job's pinned `.UPF` pseudopotentials from `https://pseudopotentials.quantum-espresso.org/upf_files/` into the job's working directory and checks their SHA-256. Compute nodes therefore need outbound HTTPS to `pseudopotentials.quantum-espresso.org` (or an institutional HTTPS proxy). If your cluster blocks all outbound traffic on compute nodes, contact RT Lab before submitting so we can coordinate a pinned offline UPF mirror flag in `run.py` without breaking SHA-256 verification.

### Licensing

| Component | License | Notes |
|---|---|---|
| Runner, judge, intake, and `infra/` scripts | **MIT** | Permissive; inspectable stdlib-only Python. |
| Result bundles (`.tgz`), sidecar metadata, `board.json`, NOMAD exports | **CC BY 4.0** | Open scientific data; clean public-science posture for university TTOs and grant compliance. |
| Quantum ESPRESSO 7.4 | **GPL** | Installed unmodified from `conda-forge` inside the partner's container/env; not redistributed by RT Lab. |

### Co-Authorship, Attribution & Acknowledgment Norms

- **Board & archive attribution:** Every accepted run records your chosen plain-text board name (`donor`, up to 40 characters) and institutional slug (`donor_org`), carried into `board.json` and permanent NOMAD `README.md` archives.
- **Grant & allocation acknowledgments:** Publications referencing partner-confirmed benchmarks acknowledge the contributing center, cluster name, grant/allocation identifier (e.g., ACCESS/NERSC/EuroHPC award ID), and NOMAD DOI.
- **Co-authorship:** Partners whose researchers contribute scientific design, Tier-2/Tier-3 recipes (e.g., EPW, SSCHA, r²SCAN workflows), verification code, or physical analysis are invited as co-authors under standard CRediT academic authorship norms.
- **Public-benefit mission & zero payments:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

---

## 5. Partner Onboarding Quick-Start

Ready to test RT Lab on your cluster or cloud allocation? Every step below can be validated safely with `--dry-run` before consuming a single core-hour.

1. **Clone and test sharding locally (zero QE install required):**
   ```bash
   git clone https://github.com/craigm26/rtlab-runs.git
   cd rtlab-runs
   python3 infra/batch_runner.py --dry-run --shard-index 0 --shard-total 3
   python3 infra/batch_runner.py --dry-run --shard-index 1 --shard-total 3
   python3 infra/batch_runner.py --dry-run --shard-index 2 --shard-total 3
   ```
2. **Freeze an immutable shard plan on the login node** (prevents mid-array shard drift if `board.json` updates while jobs wait in queue):
   ```bash
   mkdir -p logs out
   python3 infra/batch_runner.py --live-board --shard-total 6 --write-plan out/shard_plan.json
   ```
3. **Run on your infrastructure** using the ready-made templates in [`infra/`](infra/README.md):
   - **Slurm + Apptainer (or Conda QE):** [`infra/slurm/rtlab_array.sbatch`](infra/slurm/rtlab_array.sbatch) + [`infra/apptainer/rtlab.def`](infra/apptainer/rtlab.def)
   - **Kubernetes `Indexed` Job:** [`infra/k8s/rtlab-job.yaml`](infra/k8s/rtlab-job.yaml)
   - **Cloud Spot / Preemptible VMs (GCP/AWS/Azure/Modal/Colab Enterprise):** see [`infra/README.md`](infra/README.md)
4. **Audit outputs and generate the verified handoff manifest:**
   ```bash
   python3 infra/batch_submit_plan.py out/array-<JOBID>
   ```
5. **Coordinate handoff & independent pairing:**
   - For **<= 25 bundles**, upload directly via [submit.craigmerry.com](https://submit.craigmerry.com) (using a dedicated institutional GitHub account representing your `donor_org`) or individual PRs.
   - For **> 25 bundles**, Tier-2/Tier-3 allocations, or pairing your `donor_org` with a second independent institution, open a [job proposal / coordination issue](https://github.com/craigm26/rtlab-runs/issues/new?template=propose-job.yml) referencing your `bulk_handoff_manifest.json` summary and desired compute tier.
