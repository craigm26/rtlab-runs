# RT Lab Alternative-Infrastructure Runner Scaffolding (`infra/`)

Zero-dependency Python 3.10+ batch tooling and production templates for running RT Lab's Quantum ESPRESSO 7.4 donor jobs on **Slurm HPC**, **Apptainer/Singularity**, **Kubernetes**, and **Cloud Spot/Preemptible VMs**.

For institutional onboarding, compute tiers, intake scaling, licensing, and the Two-Independent-Institutions rule, read [`PARTNER_LABS.md`](../PARTNER_LABS.md).

> **Scientific honesty & public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments.

---

## Contents

| Path | Purpose |
|---|---|
| [`batch_runner.py`](batch_runner.py) | Stdlib-only CLI: deterministic non-overlapping job sharding, fail-closed SHA-256 verification of `run.py` + `jobs/<job>.json`, `--dry-run`, `--write-plan`, `run.py` execution, local `judge.py` pre-verification, CC-BY-4.0 sidecars, and `batch_manifest.json`. |
| [`batch_submit_plan.py`](batch_submit_plan.py) | Stdlib-only post-run auditor: scans single- or multi-shard outputs, validates gzip/size/sidecar/judge verdicts, detects intra-institution duplicate jobs, and writes `bulk_handoff_manifest.json`. |
| [`slurm/rtlab_array.sbatch`](slurm/rtlab_array.sbatch) | Slurm job-array template (`OMP_NUM_THREADS=1`, MPI rank sizing, `$TMPDIR` node-local scratch cleanup, Apptainer or Conda QE). |
| [`apptainer/rtlab.def`](apptainer/rtlab.def) | Apptainer/Singularity definition mirroring root `Dockerfile` (CPU-only QE 7.4 from `conda-forge`, zero Docker daemon needed on HPC). |
| [`k8s/rtlab-job.yaml`](k8s/rtlab-job.yaml) | Kubernetes `batch/v1` `Indexed` Job (`JOB_COMPLETION_INDEX`) with CPU-only requests/limits, non-root security context, scratch `emptyDir`, and output PVC mount. |

---

## 1. Quick Start & Dry-Run Verification (No QE Required)

Verify deterministic sharding and SHA-256 pins locally before allocating any cluster nodes:

```bash
python3 infra/batch_runner.py --dry-run --shard-index 0 --shard-total 3
python3 infra/batch_runner.py --dry-run --shard-index 1 --shard-total 3
python3 infra/batch_runner.py --dry-run --shard-index 2 --shard-total 3
```

Key guarantees:
- **Zero duplicate assignments:** Eligible jobs are sorted deterministically (Longest-Processing-Time first within each board state priority, broken by job ID) and partitioned by `idx % shard_total == shard_index`.
- **Graceful empty shards:** If `shard_index >= len(eligible)` (e.g., 10 shards for 6 open jobs), idle shards write an `"idle"` manifest and exit `0`.
- **Fail-closed SHA-256 pins:** Refuses to run if `run.py` or any `jobs/<job>.json` disagrees with its committed `notebooks/<job>.ipynb` pin (or explicit `--pins` / `--manifest` file), or if `"published": true` is missing.
- **No mid-array drift:** On multi-node clusters, always freeze a plan once on the login node:
  ```bash
  python3 infra/batch_runner.py --live-board --shard-total 6 --write-plan out/shard_plan.json
  ```
  Each shard then passes `--manifest out/shard_plan.json` so shard indices stay immutable even if `board.json` changes while jobs wait in queue.

---

## 2. Slurm HPC + Apptainer / Singularity

Most university and national HPC clusters disallow the Docker daemon; build an Apptainer `.sif` image once from the repository root (on a login/build node or local machine):

```bash
apptainer build rtlab.sif infra/apptainer/rtlab.def
apptainer test rtlab.sif
```

Freeze the shard plan and submit the Slurm job array (remember to set your institutional `RTLAB_DONOR_ORG` so your cluster obeys the **Two-Independent-Institutions Rule**):

```bash
mkdir -p logs out
python3 infra/batch_runner.py --live-board --shard-total 6 --write-plan out/shard_plan.json

sbatch \
  --export=ALL,RTLAB_SIF="$PWD/rtlab.sif",RTLAB_PLAN="$PWD/out/shard_plan.json",RTLAB_DONOR="State Univ HPC",RTLAB_DONOR_ORG="state-univ-hpc" \
  infra/slurm/rtlab_array.sbatch
```

Without Apptainer (using Micromamba/Conda QE 7.4 in `$HOME/.rtlab-mm` or a shared `$RTLAB_MM` directory), simply omit `RTLAB_SIF`:

```bash
sbatch \
  --export=ALL,RTLAB_MM="$HOME/.rtlab-mm",RTLAB_PLAN="$PWD/out/shard_plan.json",RTLAB_DONOR="State Univ HPC",RTLAB_DONOR_ORG="state-univ-hpc" \
  infra/slurm/rtlab_array.sbatch
```

---

## 3. Kubernetes (`Indexed` Job)

1. Build a container image containing both the base runner (`Dockerfile`) and `infra/` (note: the root `Dockerfile` packages `donate.py`/`run.py`/`judge.py`; add `COPY infra/ /app/infra/` in your institutional image build) and push it to your registry pinned by digest.
2. Create a PersistentVolumeClaim named `rtlab-bundles-pvc` (ReadWriteMany, e.g., NFS / EFS / Filestore / CephFS) for `/out`.
3. Update `image`, `RTLAB_DONOR`, `RTLAB_DONOR_ORG`, `completions`, and `RTLAB_SHARD_TOTAL` in `infra/k8s/rtlab-job.yaml`, then apply:

```bash
kubectl apply -f infra/k8s/rtlab-job.yaml
kubectl get pods -l app.kubernetes.io/name=rtlab-runner -w
```

Kubernetes injects `JOB_COMPLETION_INDEX` (`0 .. completions-1`) into each pod, so every pod processes a disjoint shard and writes its shard manifest atomically to `/out/manifests/shard-<K>-of-<N>.json` plus bundles to `/out/runs/<job>/`.

---

## 4. Cloud Spot / Preemptible VMs (GCP / AWS / Azure / Modal / Colab Enterprise)

`infra/batch_runner.py` automatically detects standard cloud array-job environment variables when `--shard-index` / `--shard-total` are omitted:

| Platform | Shard Index Env Var | Shard Total Env Var | Notes |
|---|---|---|---|
| **Slurm** | `SLURM_ARRAY_TASK_ID` | `SLURM_ARRAY_TASK_COUNT` | Use `infra/slurm/rtlab_array.sbatch`. |
| **Kubernetes** | `JOB_COMPLETION_INDEX` | `RTLAB_SHARD_TOTAL` (or `JOB_COMPLETION_TOTAL`) | Use `infra/k8s/rtlab-job.yaml`. |
| **GCP Batch** | `BATCH_TASK_INDEX` | `BATCH_TASK_COUNT` | Run inside CPU-only spot VMs (`n2-standard-8` or `c3-standard-8`), sync `/out` to GCS. |
| **AWS Batch** | `AWS_BATCH_JOB_ARRAY_INDEX` | `AWS_BATCH_JOB_ARRAY_SIZE` | Run CPU-only Fargate Spot or EC2 Spot (`c7i.2xlarge`), sync `/out` to S3. |
| **Modal / Azure Batch / Colab Enterprise** | `RTLAB_SHARD_INDEX` | `RTLAB_SHARD_TOTAL` | Pass `--shard-index` and `--shard-total` explicitly on CPU-only workers (never allocate GPUs). |

**Preemption hygiene:** Because each job finishes inside a private scratch directory and copies its verified `.tgz` + `.json` atomically to persistent output storage (`--out`) only after `judge.py` succeeds, preempted spot shards can be safely retried without leaving half-written bundles. Always pass a frozen `--manifest shard_plan.json` so retried shards compute the exact same job slice.

---

## 5. Post-Run Audit & Bulk Handoff

After all shards finish, audit the entire output tree before uploading anything:

```bash
python3 infra/batch_submit_plan.py out/array-<JOBID>
```

`batch_submit_plan.py`:
- Verifies every `.tgz` (size `<= 40 MB`, gzip magic bytes, SHA-256) and CC-BY-4.0 sidecar `.json`.
- Re-runs local `judge.py check` on each bundle (rejecting broken runs before upload).
- Removes any accidental intra-institution duplicate job runs (enforcing the **Two-Independent-Institutions Rule**: one institution never submits two runs of the same job).
- Writes `bulk_handoff_manifest.json` with target R2 object keys (`uploads/<job>/<sha256>.tgz` and `.json`) and recommends the right handoff path (`pr-or-dropbox`, `dropbox-multi-upload`, or `r2-bulk-manifest`).
