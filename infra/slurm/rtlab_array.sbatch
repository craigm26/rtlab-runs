#!/usr/bin/env bash
#SBATCH --job-name=rtlab-donor
#SBATCH --array=0-5
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=16G
#SBATCH --time=04:00:00
#SBATCH --output=logs/rtlab-%A_%a.out
#SBATCH --error=logs/rtlab-%A_%a.err
#
# RT Lab institutional Slurm job-array template (CPU-only Quantum ESPRESSO 7.4).
#
# Recommended workflow (prevents mid-array shard drift and duplicate cluster stampedes):
#   1. On the login node, freeze the job plan & SHA-256 pins once:
#        mkdir -p logs out
#        python3 infra/batch_runner.py --live-board --shard-total 6 --write-plan out/shard_plan.json
#   2. Submit the array pointing at the frozen plan (set your institutional donor_org!):
#        sbatch --export=ALL,RTLAB_PLAN=out/shard_plan.json,RTLAB_DONOR="State Univ HPC",RTLAB_DONOR_ORG="state-univ-hpc" \
#            infra/slurm/rtlab_array.sbatch
#      (Optional: add RTLAB_SIF=/path/to/rtlab.sif to run inside Apptainer/Singularity.)
#   3. After all shards finish, audit bundles & build bulk handoff manifest:
#        python3 infra/batch_submit_plan.py out/array-<JOBID>
#
# Two-Independent-Institutions Rule:
#   All nodes running under one institutional donor_org count as ONE independent institution
#   and never self-confirm. Pass --skip-donor (RTLAB_SKIP_DONOR) if your institution already
#   has runs on board.json.
#
# Tier sizing guidance:
#   - Tier 1 (current board jobs, 8-75 min): --cpus-per-task=8 --mem=16G --time=04:00:00
#   - Tier 2 (denser k/q convergence, 2-12 hr): --cpus-per-task=16 --mem=32G --time=12:00:00
#   - Tier 3 (dense q 8x8x8 / EPW / SSCHA / r2SCAN, 12-72 hr): adjust partition, --cpus-per-task=32..64, --mem=64G..128G, --time=48:00:00

set -euo pipefail

# Enforce pure MPI parallelism inside Quantum ESPRESSO (avoid OpenMP/BLAS thread oversubscription).
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export MKL_NUM_THREADS=1
export PYTHONUNBUFFERED=1

RTLAB_REPO="${RTLAB_REPO:-${SLURM_SUBMIT_DIR:-$PWD}}"
SHARD_INDEX="${RTLAB_SHARD_INDEX:-${SLURM_ARRAY_TASK_ID:-0}}"
NP="${NP:-${SLURM_CPUS_PER_TASK:-8}}"
export NP

OUT_DIR="${RTLAB_OUT:-${RTLAB_REPO}/out/array-${SLURM_ARRAY_JOB_ID:-local}}"
RTLAB_DONOR="${RTLAB_DONOR:-}"
RTLAB_DONOR_ORG="${RTLAB_DONOR_ORG:-}"
RTLAB_SKIP_DONOR="${RTLAB_SKIP_DONOR:-}"
RTLAB_PLAN="${RTLAB_PLAN:-}"
RTLAB_SIF="${RTLAB_SIF:-}"
RTLAB_DRY_RUN="${RTLAB_DRY_RUN:-0}"

# Honor explicit RTLAB_SHARD_TOTAL; when using a frozen RTLAB_PLAN without RTLAB_SHARD_TOTAL,
# omit --shard-total so single-task Slurm retries (e.g. `sbatch --array=2`) inherit plan.shard_total.
SHARD_TOTAL="${RTLAB_SHARD_TOTAL:-}"
if [[ -z "${SHARD_TOTAL}" && -z "${RTLAB_PLAN}" ]]; then
    SHARD_TOTAL="${SLURM_ARRAY_TASK_COUNT:-1}"
fi

# Use fast node-local scratch ($TMPDIR / $SLURM_TMPDIR) for QE tmp/ wavefunctions and clean up on exit.
SCRATCH_ROOT="${TMPDIR:-${SLURM_TMPDIR:-/tmp}}"
SCRATCH_DIR="${SCRATCH_ROOT}/rtlab-${SLURM_ARRAY_JOB_ID:-local}-${SHARD_INDEX}"
mkdir -p "${OUT_DIR}" "${SCRATCH_DIR}"
trap 'rm -rf "${SCRATCH_DIR}"' EXIT

echo "[rtlab-slurm] host=$(hostname) job=${SLURM_ARRAY_JOB_ID:-local} shard=${SHARD_INDEX}/${SHARD_TOTAL:-from-plan} np=${NP} omp=${OMP_NUM_THREADS}"
echo "[rtlab-slurm] out=${OUT_DIR} scratch=${SCRATCH_DIR}"

RUNNER_ARGS=(
    --shard-index "${SHARD_INDEX}"
    --np "${NP}"
)
if [[ -n "${SHARD_TOTAL}" ]]; then
    RUNNER_ARGS+=(--shard-total "${SHARD_TOTAL}")
fi

if [[ -n "${RTLAB_DONOR}" ]]; then
    RUNNER_ARGS+=(--donor "${RTLAB_DONOR}")
fi
if [[ -n "${RTLAB_DONOR_ORG}" ]]; then
    RUNNER_ARGS+=(--donor-org "${RTLAB_DONOR_ORG}")
fi
if [[ -n "${RTLAB_SKIP_DONOR}" ]]; then
    RUNNER_ARGS+=(--skip-donor "${RTLAB_SKIP_DONOR}")
fi
if [[ "${RTLAB_DRY_RUN}" == "1" ]]; then
    RUNNER_ARGS+=(--dry-run)
fi

if [[ -n "${RTLAB_SIF}" ]]; then
    if [[ ! -r "${RTLAB_SIF}" ]]; then
        echo "ERROR: RTLAB_SIF=${RTLAB_SIF} is not readable" >&2
        exit 2
    fi
    CONTAINER_BIN="$(command -v apptainer || command -v singularity || true)"
    if [[ -z "${CONTAINER_BIN}" ]]; then
        echo "ERROR: RTLAB_SIF is set, but neither apptainer nor singularity was found in PATH" >&2
        exit 2
    fi
    BIND_ARGS=(
        --bind "${OUT_DIR}:/out"
        --bind "${SCRATCH_DIR}:/scratch"
    )
    CONTAINER_RUNNER_ARGS=("${RUNNER_ARGS[@]}" --repo-root /app --scratch /scratch --out /out)
    if [[ -n "${RTLAB_PLAN}" ]]; then
        PLAN_ABS="$(cd "$(dirname "${RTLAB_PLAN}")" && pwd)/$(basename "${RTLAB_PLAN}")"
        BIND_ARGS+=(--bind "${PLAN_ABS}:/plan/shard_plan.json:ro")
        CONTAINER_RUNNER_ARGS+=(--manifest /plan/shard_plan.json)
    fi
    "${CONTAINER_BIN}" exec --cleanenv \
        --env "OMP_NUM_THREADS=1,OPENBLAS_NUM_THREADS=1,MKL_NUM_THREADS=1,NP=${NP},PYTHONUNBUFFERED=1" \
        "${BIND_ARGS[@]}" \
        "${RTLAB_SIF}" \
        python3 /app/infra/batch_runner.py "${CONTAINER_RUNNER_ARGS[@]}"
else
    # Native host execution using Micromamba/Conda Quantum ESPRESSO 7.4 (set RTLAB_MM to a shared or local dir).
    export RTLAB_MM="${RTLAB_MM:-${HOME:-${SCRATCH_DIR}}/.rtlab-mm}"
    HOST_RUNNER_ARGS=(
        --repo-root "${RTLAB_REPO}"
        --scratch "${SCRATCH_DIR}"
        --out "${OUT_DIR}"
        "${RUNNER_ARGS[@]}"
    )
    if [[ -n "${RTLAB_PLAN}" ]]; then
        HOST_RUNNER_ARGS+=(--manifest "${RTLAB_PLAN}")
    fi
    python3 "${RTLAB_REPO}/infra/batch_runner.py" "${HOST_RUNNER_ARGS[@]}"
fi
