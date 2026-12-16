#!/usr/bin/env python3
"""Deterministic, shard-aware batch runner for RT Lab institutional/HPC/cloud partners.

Zero external dependencies (Python 3.10+ standard library only).

Given a local or live board.json (or a frozen shard plan manifest) and a shard
assignment (--shard-index K --shard-total N, or auto-detected from
SLURM_ARRAY_TASK_ID / JOB_COMPLETION_INDEX / AWS_BATCH_JOB_ARRAY_INDEX):

  1. Selects eligible open/unconfirmed jobs deterministically so parallel cluster
     nodes never duplicate the same job.
  2. Enforces the Two-Independent-Institutions rule by skipping jobs where the
     partner's donor/institution name already appears on board.json (when
     --skip-donor is provided) and recording donor_org provenance in every
     CC-BY-4.0 sidecar and batch_manifest.json.
  3. Verifies SHA-256 hashes of run.py and every assigned jobs/<job>.json against
     committed notebook pins (or an explicit --pins / --manifest file) BEFORE
     execution (fail-closed by default), plus verifies published=true and valid
     UPF SHA-256 pins.
  4. In normal mode, executes the verified copy of run.py on CPU (OMP_NUM_THREADS=1),
     pre-verifies every output .tgz with local judge.py, and writes clean
     runs/<job>/<bundle>.tgz + CC-BY-4.0 sidecar .json + batch_manifest.json ready
     for PR, dropbox, or R2 bulk handoff.
  5. In --dry-run mode, performs sharding and SHA-256 verification without
     requiring Quantum ESPRESSO or running calculations.

Public-benefit mission: No room-temperature superconductor is claimed as found.
Any discovery from this project will go toward development and licensing
dedicated to benefiting humanity through humanitarian and physical-world
(environmental) funds. Donors are not paid and the lab takes no payments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = 'craigm26/rtlab-runs'
RAW_MAIN = f'https://raw.githubusercontent.com/{REPO}/main/'
USER_AGENT = 'rtlab-batch-runner/1.0 (+https://github.com/craigm26/rtlab-runs)'

DEFAULT_STATES = ('open', 'needs a second run')
VALID_TRACKS = ('all', 'superconductors', 'batteries', 'climate-catalysts', 'clean-magnets', 'clean-solar')
STATE_PRIORITY = {
    'open': 0,
    'needs a second run': 1,
    'disputed': 2,
    'confirmed': 3,
    'confirmed unstable': 4,
}

JOB_RE = re.compile(r'^[a-z0-9-]{3,40}$')
SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
ORG_RE = re.compile(r'^[a-z0-9][a-z0-9._-]{1,62}$')
BAD_BOARD_NAME_RE = re.compile(r'https?:|www\.|@|[<>\[\]()`*_#|\\]')
NOTEBOOK_PIN_RE = re.compile(r"'([^']+)':\s*'([0-9a-f]{64})'")

TWO_INSTITUTION_NOTICE = (
    'All runs produced under one institutional donor_org (or GitHub account) count as ONE '
    'independent institution and can never self-confirm; confirmation requires a second '
    'independent institution or independent donor account.'
)


class PinVerificationError(RuntimeError):
    """Raised when SHA-256 verification fails or required pins are missing."""


class ConfigError(ValueError):
    """Raised on invalid CLI arguments, URLs, donor metadata, or shard bounds."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 16):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, indent=1) + '\n').encode('utf-8')
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-rtlab-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def validate_board_name(raw: str | None) -> str:
    """Match intake.py board_name rules: plain text, <=40 chars, no links or @ mentions."""
    s = re.sub(r'\s+', ' ', raw or '').strip()
    if not s or s == '_No response_':
        return ''
    if BAD_BOARD_NAME_RE.search(s) or len(s) > 40:
        raise ConfigError(
            'donor board name must be plain text, 40 characters or fewer, with no links or @ mentions'
        )
    return s


def validate_donor_org(raw: str | None) -> str:
    s = (raw or '').strip().lower()
    if not s:
        return ''
    if not ORG_RE.fullmatch(s):
        raise ConfigError(
            f'invalid donor_org {raw!r}: use 2-63 lowercase letters, digits, dots, underscores, or hyphens'
        )
    return s


def _validate_url(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or '').lower()
    if p.scheme == 'https' and host:
        return url
    if p.scheme == 'http' and host in ('127.0.0.1', 'localhost'):
        return url
    raise ConfigError(f'URL must use https:// (or http://127.0.0.1 / localhost for local tests): {url!r}')


def load_json_source(source: str | Path, timeout: int = 30) -> dict[str, Any]:
    s = str(source)
    if s.startswith(('http://', 'https://')):
        _validate_url(s)
        req = urllib.request.Request(s, headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8'))
    else:
        data = json.loads(Path(s).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ConfigError(f'JSON source {source} must decode to an object')
    return data


def resolve_shard(
    shard_index: int | None,
    shard_total: int | None,
    env: dict[str, str] | None = None,
) -> tuple[int, int, str]:
    """Resolve (shard_index, shard_total, source) from CLI flags or HPC/K8s/Cloud env vars."""
    e = os.environ if env is None else env
    idx_source = 'cli'
    if shard_index is None:
        for var in (
            'RTLAB_SHARD_INDEX',
            'SLURM_ARRAY_TASK_ID',
            'JOB_COMPLETION_INDEX',
            'AWS_BATCH_JOB_ARRAY_INDEX',
            'BATCH_TASK_INDEX',
        ):
            val = e.get(var, '').strip()
            if val != '':
                try:
                    shard_index = int(val)
                except ValueError as exc:
                    raise ConfigError(f'environment variable {var}={val!r} is not an integer') from exc
                idx_source = f'env:{var}'
                break
        if shard_index is None:
            shard_index = 0
            idx_source = 'default'

    if shard_total is None:
        for var in (
            'RTLAB_SHARD_TOTAL',
            'SLURM_ARRAY_TASK_COUNT',
            'JOB_COMPLETION_TOTAL',
            'AWS_BATCH_JOB_ARRAY_SIZE',
            'BATCH_TASK_COUNT',
        ):
            val = e.get(var, '').strip()
            if val != '':
                try:
                    shard_total = int(val)
                except ValueError as exc:
                    raise ConfigError(f'environment variable {var}={val!r} is not an integer') from exc
                break
        if shard_total is None:
            shard_total = 1

    if shard_total < 1:
        raise ConfigError(f'shard_total must be >= 1, got {shard_total}')
    if shard_index < 0 or shard_index >= shard_total:
        raise ConfigError(
            f'shard_index ({shard_index}) out of range for shard_total ({shard_total}); expected 0..{shard_total - 1}'
        )
    return shard_index, shard_total, idx_source


def resolve_mpi_ranks(explicit_np: int | None, env: dict[str, str] | None = None) -> int | None:
    if explicit_np is not None:
        if explicit_np < 1:
            raise ConfigError(f'--np must be >= 1, got {explicit_np}')
        return explicit_np
    e = os.environ if env is None else env
    for var in ('NP', 'SLURM_NTASKS', 'SLURM_CPUS_PER_TASK'):
        val = e.get(var, '').strip()
        if val.isdigit() and int(val) >= 1:
            return int(val)
    return None


def estimate_minutes(job_id: str, times_data: dict[str, Any] | None) -> float | None:
    if not isinstance(times_data, dict):
        return None
    entry = (times_data.get('jobs') or {}).get(job_id)
    if not isinstance(entry, dict):
        return None
    for key in ('cpu', 'cpu-highmem'):
        val = entry.get(key)
        if isinstance(val, (list, tuple)) and val:
            return float(val[0])
        if isinstance(val, (int, float)):
            return float(val)
    return None


def validate_track(raw: str | None) -> str:
    t = (raw or 'all').strip().lower()
    if not t:
        return 'all'
    if t not in VALID_TRACKS:
        raise ConfigError(f'unknown research track {raw!r}: choose one of {", ".join(VALID_TRACKS)}')
    return t


def extract_notebook_pins(notebook_path: Path, job_id: str) -> dict[str, str]:
    """Read run.py (or run_property.py) and jobs/<job>.json SHA-256 pins from a committed per-job notebook."""
    nb = json.loads(notebook_path.read_text(encoding='utf-8'))
    cells = nb.get('cells') if isinstance(nb, dict) else None
    if not isinstance(cells, list):
        raise PinVerificationError(f'malformed notebook: {notebook_path}')
    code_cells = [c for c in cells if isinstance(c, dict) and c.get('cell_type') == 'code']
    if not code_cells:
        raise PinVerificationError(f'notebook has no code cells: {notebook_path}')
    src = code_cells[0].get('source', '')
    code = ''.join(src) if isinstance(src, list) else str(src)
    pins = dict(NOTEBOOK_PIN_RE.findall(code))
    job_rel = f'jobs/{job_id}.json'
    runner_file = 'run_property.py' if 'run_property.py' in pins else 'run.py'
    if runner_file not in pins or job_rel not in pins:
        raise PinVerificationError(f'notebook {notebook_path.name} is missing SHA-256 pins for {runner_file} or {job_rel}')
    return {runner_file: pins[runner_file], job_rel: pins[job_rel]}


def load_explicit_pins(pins_path: Path | None, manifest_data: dict[str, Any] | None) -> dict[str, str]:
    """Collect explicit SHA-256 pins from --pins JSON and/or --manifest JSON."""
    pins: dict[str, str] = {}
    if manifest_data:
        if isinstance(manifest_data.get('pins'), dict):
            for k, v in manifest_data['pins'].items():
                if not isinstance(v, str) or not SHA256_RE.fullmatch(v):
                    raise PinVerificationError(f'invalid SHA-256 pin in manifest for {k!r}')
                pins[k] = v
        if isinstance(manifest_data.get('run_py_sha256'), str):
            val = manifest_data['run_py_sha256']
            if not SHA256_RE.fullmatch(val):
                raise PinVerificationError(f'invalid run_py_sha256 in manifest: {val!r}')
            pins['run.py'] = val
        for entry in manifest_data.get('jobs', []) if isinstance(manifest_data.get('jobs'), list) else []:
            if isinstance(entry, dict) and 'id' in entry and 'sha256' in entry:
                val = entry['sha256']
                if not isinstance(val, str) or not SHA256_RE.fullmatch(val):
                    raise PinVerificationError(f'invalid sha256 in manifest for job {entry["id"]!r}')
                pins[f'jobs/{entry["id"]}.json'] = val
    if pins_path is not None:
        raw = json.loads(pins_path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            raise PinVerificationError(f'pins file {pins_path} must be a JSON object')
        mapping = raw.get('pins') if isinstance(raw.get('pins'), dict) else raw
        for k, v in mapping.items():
            if not isinstance(v, str) or not SHA256_RE.fullmatch(v):
                raise PinVerificationError(f'invalid SHA-256 pin in {pins_path} for {k!r}')
            pins[k] = v
    return pins


def select_eligible_jobs(
    board_data: dict[str, Any],
    repo_root: Path,
    *,
    allowed_states: set[str],
    explicit_jobs: list[str] | None = None,
    manifest_data: dict[str, Any] | None = None,
    times_data: dict[str, Any] | None = None,
    skip_donors: list[str] | None = None,
    track: str = 'all',
) -> list[dict[str, Any]]:
    """Return a deterministically ordered list of eligible jobs before sharding."""
    chosen_track = validate_track(track)
    board_jobs = board_data.get('jobs')
    if not isinstance(board_jobs, dict):
        raise ConfigError('board.json is missing a "jobs" mapping')

    candidate_ids: list[str] = []
    if explicit_jobs:
        candidate_ids = list(dict.fromkeys(explicit_jobs))
    elif manifest_data and isinstance(manifest_data.get('jobs'), list):
        for entry in manifest_data['jobs']:
            jid = entry['id'] if isinstance(entry, dict) else str(entry)
            if jid not in candidate_ids:
                candidate_ids.append(jid)
    else:
        candidate_ids = sorted(board_jobs.keys())

    skip_tokens = [s.strip().lower() for s in (skip_donors or []) if s and s.strip()]
    eligible: list[dict[str, Any]] = []
    for job_id in candidate_ids:
        if not JOB_RE.fullmatch(job_id):
            raise ConfigError(f'invalid job id: {job_id!r}')
        job_file = repo_root / 'jobs' / f'{job_id}.json'
        if not job_file.is_file():
            raise ConfigError(f'job file not found: {job_file}')
        b_entry = board_jobs.get(job_id) or {}
        state = str(b_entry.get('state', 'open'))
        job_track = str(b_entry.get('track') or 'superconductors')
        # When explicit --jobs or --manifest is NOT given, filter strictly by allowed_states and track.
        if not explicit_jobs and not manifest_data:
            if state not in allowed_states:
                continue
            if chosen_track != 'all' and job_track != chosen_track:
                continue
        elif allowed_states and explicit_jobs is None and manifest_data is not None:
            # Manifest may freeze a pre-filtered list; still honor explicit state/track filtering when present
            if b_entry and state not in allowed_states:
                continue
            if chosen_track != 'all' and job_track != chosen_track:
                continue

        # Self-confirmation avoidance: if this institution/donor already has an accepted run on this job, skip it.
        if skip_tokens and isinstance(b_entry.get('runs'), list):
            already_ran = False
            for r in b_entry['runs']:
                if not isinstance(r, dict) or r.get('verdict') == 'rejected':
                    continue
                donor_text = str(r.get('donor', '')).lower()
                if any(tok in donor_text for tok in skip_tokens):
                    already_ran = True
                    break
            if already_ran:
                continue

        est = estimate_minutes(job_id, times_data)
        eligible.append({
            'id': job_id,
            'state': state,
            'track': job_track,
            'material': b_entry.get('material'),
            'est_minutes': est,
            'job_file': job_file,
        })

    # Longest-Processing-Time (LPT) first within each state priority, then lexical job ID.
    # Combined with round-robin sharding (idx % shard_total == shard_index), this balances
    # wall-clock load across shards while remaining 100% deterministic across all nodes.
    eligible.sort(
        key=lambda item: (
            STATE_PRIORITY.get(item['state'], 99),
            -(item['est_minutes'] if item['est_minutes'] is not None else 0.0),
            item['id'],
        )
    )
    return eligible


def shard_jobs(
    eligible: list[dict[str, Any]],
    shard_index: int,
    shard_total: int,
    max_jobs: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministic round-robin partition: pairwise disjoint shards whose union is eligible."""
    if shard_total < 1 or not (0 <= shard_index < shard_total):
        raise ConfigError(f'invalid shard {shard_index}/{shard_total}')
    assigned = [item for i, item in enumerate(eligible) if i % shard_total == shard_index]
    if max_jobs is not None:
        if max_jobs < 0:
            raise ConfigError(f'--max-jobs-per-shard must be >= 0, got {max_jobs}')
        assigned = assigned[:max_jobs]
    return assigned


def verify_job_and_pins(
    repo_root: Path,
    job_id: str,
    *,
    explicit_pins: dict[str, str],
    explicit_run_sha: str | None = None,
    allow_unpinned: bool = False,
) -> dict[str, Any]:
    """Verify runner (run.py or run_property.py) and jobs/<job>.json bytes against SHA-256 pins and recipe invariants."""
    job_file = repo_root / 'jobs' / f'{job_id}.json'
    if not job_file.is_file():
        raise PinVerificationError(f'missing job file at {job_file}')

    job_data = json.loads(job_file.read_text(encoding='utf-8'))
    if not isinstance(job_data, dict):
        raise PinVerificationError(f'jobs/{job_id}.json is not a JSON object')
    runner_file = 'run_property.py' if job_data.get('recipe') == 'property' else 'run.py'
    run_py = repo_root / runner_file
    if not run_py.is_file():
        raise PinVerificationError(f'missing {runner_file} at {run_py}')

    actual_run_sha = sha256_file(run_py)
    actual_job_sha = sha256_file(job_file)
    job_rel = f'jobs/{job_id}.json'

    expected_run_sha: str | None = None
    expected_job_sha: str | None = None
    pin_source = 'unpinned'

    if explicit_pins:
        expected_run_sha = explicit_pins.get(runner_file)
        expected_job_sha = explicit_pins.get(job_rel)
        pin_source = 'explicit-pins'
        if not expected_run_sha or not expected_job_sha:
            nb_path = repo_root / 'notebooks' / f'{job_id}.ipynb'
            if nb_path.is_file():
                nb_pins = extract_notebook_pins(nb_path, job_id)
                expected_run_sha = expected_run_sha or nb_pins.get(runner_file)
                expected_job_sha = expected_job_sha or nb_pins.get(job_rel)
                pin_source = f'explicit-pins+notebooks/{job_id}.ipynb'
    else:
        nb_path = repo_root / 'notebooks' / f'{job_id}.ipynb'
        if nb_path.is_file():
            nb_pins = extract_notebook_pins(nb_path, job_id)
            expected_run_sha = nb_pins.get(runner_file)
            expected_job_sha = nb_pins.get(job_rel)
            pin_source = f'notebooks/{job_id}.ipynb'

    if explicit_run_sha and runner_file == 'run.py':
        if not SHA256_RE.fullmatch(explicit_run_sha):
            raise PinVerificationError(f'invalid --run-sha256: {explicit_run_sha!r}')
        if expected_run_sha and expected_run_sha != explicit_run_sha:
            raise PinVerificationError(
                f'--run-sha256 ({explicit_run_sha}) conflicts with pinned {runner_file} ({expected_run_sha})'
            )
        expected_run_sha = explicit_run_sha

    if not expected_run_sha or not expected_job_sha:
        if not allow_unpinned:
            raise PinVerificationError(
                f'no SHA-256 pin found for {job_id} (missing notebooks/{job_id}.ipynb and --pins); '
                'refusing to run unpinned code (pass --allow-unpinned only for local unpublished dev)'
            )
    else:
        if actual_run_sha != expected_run_sha:
            raise PinVerificationError(
                f'{runner_file} SHA-256 mismatch for {job_id}: expected {expected_run_sha}, got {actual_run_sha}'
            )
        if actual_job_sha != expected_job_sha:
            raise PinVerificationError(
                f'{job_rel} SHA-256 mismatch: expected {expected_job_sha}, got {actual_job_sha}'
            )

    if job_data.get('id') != job_id:
        raise PinVerificationError(f'{job_rel} declares id={job_data.get("id")!r}, expected {job_id!r}')
    if job_data.get('published') is not True:
        raise PinVerificationError(f'{job_rel} does not declare "published": true (published materials only)')
    upfs = job_data.get('upf')
    if not isinstance(upfs, dict) or not upfs:
        raise PinVerificationError(f'{job_rel} has no pinned pseudopotentials ("upf")')
    for fname, upf_sha in upfs.items():
        if not isinstance(upf_sha, str) or not SHA256_RE.fullmatch(upf_sha):
            raise PinVerificationError(f'{job_rel} has invalid UPF SHA-256 for {fname!r}')

    return {
        'job': job_id,
        'material': job_data.get('material'),
        'track': job_data.get('track', 'superconductors'),
        'recipe': job_data.get('recipe', 'mgb2'),
        'runner_file': runner_file,
        'published': True,
        'run_sha256': actual_run_sha,
        'expected_run_sha256': expected_run_sha,
        'job_sha256': actual_job_sha,
        'expected_job_sha256': expected_job_sha,
        'pin_source': pin_source,
        'pins_verified': bool(expected_run_sha and expected_job_sha),
    }


def preverify_bundle(bundle_path: Path, repo_root: Path) -> dict[str, Any]:
    """Run local judge.py check on a freshly computed bundle in an isolated subprocess."""
    judge_py = repo_root / 'judge.py'
    proc = subprocess.run(
        [sys.executable, str(judge_py), 'check', str(bundle_path)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    try:
        verdict = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f'judge.py check produced invalid JSON (rc={proc.returncode}): {proc.stdout[:200]} {proc.stderr[:200]}'
        ) from exc
    if not isinstance(verdict, dict) or 'verdict' not in verdict:
        raise RuntimeError(f'unexpected judge.py output: {verdict!r}')
    return verdict


def build_sidecar(donor: str, donor_org: str) -> dict[str, Any]:
    """Build an intake.py-compatible CC-BY-4.0 sidecar JSON object."""
    sidecar: dict[str, Any] = {
        'donor': donor,
        'ran_in_own_account': True,
        'license': 'CC-BY-4.0',
    }
    if donor_org:
        sidecar['donor_org'] = donor_org
    return sidecar


def execute_verified_job(
    repo_root: Path,
    job_id: str,
    pin_info: dict[str, Any],
    out_dir: Path,
    *,
    donor: str,
    donor_org: str,
    np_ranks: int | None = None,
    scratch_base: Path | None = None,
    keep_work: bool = False,
) -> dict[str, Any]:
    """Copy verified run.py + job json to scratch (TOCTOU-safe), execute QE, judge, and stage outputs."""
    t0 = time.monotonic()
    scratch_root = scratch_base or Path(tempfile.gettempdir())
    scratch_root.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f'rtlab-{job_id}-', dir=scratch_root))
    try:
        # Snapshot and re-hash verified bytes inside private scratch dir to eliminate TOCTOU on shared NFS.
        runner_file = pin_info.get('runner_file', 'run.py')
        run_bytes = (repo_root / runner_file).read_bytes()
        job_bytes = (repo_root / 'jobs' / f'{job_id}.json').read_bytes()
        if sha256_bytes(run_bytes) != pin_info['run_sha256']:
            raise PinVerificationError(f'{runner_file} changed between verification and execution')
        if sha256_bytes(job_bytes) != pin_info['job_sha256']:
            raise PinVerificationError(f'jobs/{job_id}.json changed between verification and execution')

        staged_run = stage_dir / runner_file
        staged_job = stage_dir / f'{job_id}.json'
        run_out = stage_dir / 'out'
        staged_run.write_bytes(run_bytes)
        staged_job.write_bytes(job_bytes)
        run_out.mkdir(parents=True, exist_ok=True)

        env = dict(os.environ)
        env['OMP_NUM_THREADS'] = '1'
        env['PYTHONUNBUFFERED'] = '1'
        if np_ranks is not None:
            env['NP'] = str(np_ranks)

        proc = subprocess.run(
            [sys.executable, str(staged_run), str(staged_job), str(run_out)],
            cwd=str(stage_dir),
            env=env,
        )
        elapsed = round(time.monotonic() - t0, 1)
        if proc.returncode != 0:
            return {
                'status': 'error',
                'error': f'run.py exited with status {proc.returncode}',
                'elapsed_seconds': elapsed,
                'bundle': None,
                'bundle_sha256': None,
                'sidecar': None,
                'judge_verdict': None,
            }

        bundles = sorted(run_out.glob(f'{job_id}-*.tgz'))
        if len(bundles) != 1:
            return {
                'status': 'error',
                'error': f'expected 1 bundle matching {job_id}-*.tgz, found {len(bundles)}',
                'elapsed_seconds': elapsed,
                'bundle': None,
                'bundle_sha256': None,
                'sidecar': None,
                'judge_verdict': None,
            }

        bundle_src = bundles[0]
        bundle_sha = sha256_file(bundle_src)
        verdict = preverify_bundle(bundle_src, repo_root)

        accepted = verdict.get('verdict') in ('unconfirmed', 'unstable')
        if accepted:
            dest_dir = out_dir / 'runs' / job_id
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_tgz = dest_dir / bundle_src.name
            dest_json = dest_tgz.with_suffix('.json')
            shutil.copy2(bundle_src, dest_tgz)
            write_json_atomic(dest_json, build_sidecar(donor, donor_org))
            rel_bundle = f'runs/{job_id}/{dest_tgz.name}'
            rel_sidecar = f'runs/{job_id}/{dest_json.name}'
            status = 'verified'
        else:
            # Quarantine rejected bundles outside runs/ so they can never be uploaded accidentally.
            rej_dir = out_dir / 'rejected' / job_id
            rej_dir.mkdir(parents=True, exist_ok=True)
            dest_tgz = rej_dir / bundle_src.name
            shutil.copy2(bundle_src, dest_tgz)
            rel_bundle = f'rejected/{job_id}/{dest_tgz.name}'
            rel_sidecar = None
            status = 'rejected'

        return {
            'status': status,
            'elapsed_seconds': elapsed,
            'bundle': rel_bundle,
            'bundle_bytes': dest_tgz.stat().st_size,
            'bundle_sha256': bundle_sha,
            'sidecar': rel_sidecar,
            'judge_verdict': verdict,
        }
    finally:
        if not keep_work:
            shutil.rmtree(stage_dir, ignore_errors=True)


def write_frozen_plan(
    plan_path: Path,
    eligible: list[dict[str, Any]],
    repo_root: Path,
    *,
    explicit_pins: dict[str, str],
    explicit_run_sha: str | None,
    allow_unpinned: bool,
    shard_total: int,
    board_source: str,
) -> dict[str, Any]:
    """Freeze eligible jobs, SHA-256 pins, and shard assignments into an immutable plan JSON."""
    run_sha = sha256_file(repo_root / 'run.py')
    jobs_out = []
    pins_map: dict[str, str] = {'run.py': run_sha}
    for idx, item in enumerate(eligible):
        info = verify_job_and_pins(
            repo_root,
            item['id'],
            explicit_pins=explicit_pins,
            explicit_run_sha=explicit_run_sha,
            allow_unpinned=allow_unpinned,
        )
        pins_map[info['runner_file']] = info['run_sha256']
        pins_map[f'jobs/{item["id"]}.json'] = info['job_sha256']
        jobs_out.append({
            'id': item['id'],
            'material': info['material'],
            'track': info['track'],
            'recipe': info['recipe'],
            'state': item['state'],
            'est_minutes': item['est_minutes'],
            'sha256': info['job_sha256'],
            'pin_source': info['pin_source'],
            'assigned_shard': idx % shard_total,
        })
    plan = {
        'schema': 'rtlab.shard-plan.v1',
        'created_utc': utc_now(),
        'board_source': board_source,
        'shard_total': shard_total,
        'run_py_sha256': run_sha,
        'pins': pins_map,
        'jobs': jobs_out,
    }
    write_json_atomic(plan_path, plan)
    return plan


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='Deterministic shard-aware RT Lab batch runner for HPC, Kubernetes, and cloud partners.',
    )
    p.add_argument('--repo-root', type=Path, default=Path(__file__).resolve().parent.parent,
                   help='Path to rtlab-runs checkout (default: parent of infra/)')
    p.add_argument('--board', default=None,
                   help='Path or https:// URL to board.json (default: <repo-root>/board.json)')
    p.add_argument('--live-board', action='store_true',
                   help='Fetch live board.json and times.json from GitHub main')
    p.add_argument('--times', default=None,
                   help='Path or https:// URL to times.json (default: <repo-root>/times.json if present)')
    p.add_argument('--manifest', type=Path, default=None,
                   help='Optional frozen shard plan or job manifest JSON file')
    p.add_argument('--pins', type=Path, default=None,
                   help='Optional explicit SHA-256 pins JSON file (overrides notebook pins)')
    p.add_argument('--run-sha256', default=None,
                   help='Optional expected 64-hex SHA-256 of run.py (fail-closed if mismatch)')
    p.add_argument('--jobs', default=None,
                   help='Comma-separated list of job IDs to run (overrides board state discovery)')
    p.add_argument('--states', default=','.join(DEFAULT_STATES),
                   help='Comma-separated board.json states to select (default: "open,needs a second run")')
    p.add_argument('--track', default=os.environ.get('RTLAB_TRACK') or 'all',
                   help=f'Materials research track filter ({", ".join(VALID_TRACKS)}; default: all or $RTLAB_TRACK)')
    p.add_argument('--shard-index', type=int, default=None,
                   help='0-based shard index (auto-read from SLURM_ARRAY_TASK_ID / JOB_COMPLETION_INDEX if omitted)')
    p.add_argument('--shard-total', type=int, default=None,
                   help='Total number of shards (auto-read from SLURM_ARRAY_TASK_COUNT / JOB_COMPLETION_TOTAL if omitted)')
    p.add_argument('--max-jobs-per-shard', type=int, default=None,
                   help='Optional cap on how many jobs this shard will run')
    p.add_argument('--donor', default='',
                   help='Plain-text board name (<=40 chars, no links or @ mentions; empty => anonymous)')
    p.add_argument('--donor-org', default='',
                   help='Institutional org slug (e.g. univ-example-hpc) for provenance & 2-institution accounting')
    p.add_argument('--skip-donor', action='append', default=[],
                   help='Skip jobs where this donor/institution string already has an accepted run on board.json (repeatable)')
    p.add_argument('--np', type=int, default=None,
                   help='MPI rank count passed as NP to run.py (default: NP / SLURM_NTASKS / run.py auto)')
    p.add_argument('--scratch', type=Path, default=None,
                   help='Scratch directory for QE work files (default: $TMPDIR / system temp)')
    p.add_argument('--out', type=Path, default=None,
                   help='Output directory for bundles, sidecar .json files, and batch_manifest.json')
    p.add_argument('--write-plan', type=Path, default=None,
                   help='Freeze eligible jobs + SHA-256 pins + shard map to PATH on the login node and exit')
    p.add_argument('--dry-run', action='store_true',
                   help='Verify pins and shard assignments without running Quantum ESPRESSO')
    p.add_argument('--allow-unpinned', action='store_true',
                   help='Allow jobs without a committed notebook or explicit --pins entry (local dev only)')
    p.add_argument('--keep-work', action='store_true',
                   help='Keep scratch work directories after packing .tgz bundles')
    p.add_argument('--continue-on-error', action='store_true',
                   help='Continue remaining shard jobs if a QE run fails (SHA-256 mismatches still abort immediately)')
    p.add_argument('--json', action='store_true',
                   help='Print the full batch manifest JSON to stdout')
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        repo_root = args.repo_root.resolve()
        donor = validate_board_name(args.donor)
        donor_org = validate_donor_org(args.donor_org)
        np_ranks = resolve_mpi_ranks(args.np)

        manifest_data = load_json_source(args.manifest) if args.manifest else None
        is_frozen_plan = (
            isinstance(manifest_data, dict)
            and manifest_data.get('schema') == 'rtlab.shard-plan.v1'
            and isinstance(manifest_data.get('jobs'), list)
        )
        effective_shard_total = args.shard_total
        if effective_shard_total is None and is_frozen_plan and manifest_data.get('shard_total'):
            effective_shard_total = int(manifest_data['shard_total'])
        shard_index, shard_total, shard_source = resolve_shard(args.shard_index, effective_shard_total)

        board_source = (RAW_MAIN + 'board.json') if args.live_board else (args.board or str(repo_root / 'board.json'))
        board_data = load_json_source(board_source)

        times_data: dict[str, Any] | None = None
        if args.times:
            times_data = load_json_source(args.times)
        elif args.live_board:
            try:
                times_data = load_json_source(RAW_MAIN + 'times.json')
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                times_data = None
        elif (repo_root / 'times.json').is_file():
            times_data = load_json_source(repo_root / 'times.json')

        explicit_pins = load_explicit_pins(args.pins, manifest_data)
        explicit_jobs = [j.strip() for j in args.jobs.split(',') if j.strip()] if args.jobs else None
        allowed_states = {s.strip() for s in args.states.split(',') if s.strip()}
        chosen_track = validate_track(args.track)

        skip_donors = list(args.skip_donor or []) or None

        if is_frozen_plan:
            plan_total = int(manifest_data.get('shard_total', 0))
            if plan_total != shard_total:
                raise ConfigError(
                    f'frozen plan specifies shard_total={plan_total}, but this task has shard_total={shard_total}'
                )
            eligible = []
            assigned = []
            for entry in manifest_data['jobs']:
                jid = str(entry['id'])
                if not JOB_RE.fullmatch(jid):
                    raise ConfigError(f'invalid job id in frozen plan: {jid!r}')
                item = {
                    'id': jid,
                    'state': str(entry.get('state', 'open')),
                    'material': entry.get('material'),
                    'est_minutes': entry.get('est_minutes'),
                    'job_file': repo_root / 'jobs' / f'{jid}.json',
                }
                eligible.append(item)
                if int(entry['assigned_shard']) == shard_index:
                    assigned.append(item)
            if args.max_jobs_per_shard is not None:
                if args.max_jobs_per_shard < 0:
                    raise ConfigError(f'--max-jobs-per-shard must be >= 0, got {args.max_jobs_per_shard}')
                assigned = assigned[:args.max_jobs_per_shard]
        else:
            eligible = select_eligible_jobs(
                board_data,
                repo_root,
                allowed_states=allowed_states,
                explicit_jobs=explicit_jobs,
                manifest_data=manifest_data,
                times_data=times_data,
                skip_donors=skip_donors,
                track=chosen_track,
            )

            if args.write_plan:
                plan = write_frozen_plan(
                    args.write_plan,
                    eligible,
                    repo_root,
                    explicit_pins=explicit_pins,
                    explicit_run_sha=args.run_sha256,
                    allow_unpinned=args.allow_unpinned,
                    shard_total=shard_total,
                    board_source=str(board_source),
                )
                if args.json:
                    print(json.dumps(plan, indent=1))
                else:
                    print(
                        f'Wrote frozen shard plan to {args.write_plan} '
                        f'({len(plan["jobs"])} jobs across {shard_total} shards)'
                    )
                return 0

            assigned = shard_jobs(eligible, shard_index, shard_total, max_jobs=args.max_jobs_per_shard)

        # Always verify run.py pin if explicitly supplied, even for an idle shard.
        run_py = repo_root / 'run.py'
        if not run_py.is_file():
            raise PinVerificationError(f'missing run.py at {run_py}')
        actual_run_sha = sha256_file(run_py)
        expected_run_sha_global = args.run_sha256 or explicit_pins.get('run.py')
        if expected_run_sha_global:
            if not SHA256_RE.fullmatch(expected_run_sha_global):
                raise PinVerificationError(f'invalid expected run.py SHA-256: {expected_run_sha_global!r}')
            if actual_run_sha != expected_run_sha_global:
                raise PinVerificationError(
                    f'run.py SHA-256 mismatch: expected {expected_run_sha_global}, got {actual_run_sha}'
                )

        # Phase 1 (fail-closed): verify EVERY assigned job's SHA-256 pins before executing anything.
        verified_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for item in assigned:
            pin_info = verify_job_and_pins(
                repo_root,
                item['id'],
                explicit_pins=explicit_pins,
                explicit_run_sha=args.run_sha256,
                allow_unpinned=args.allow_unpinned,
            )
            verified_items.append((item, pin_info))

        out_dir: Path | None = args.out
        if out_dir is None and not args.dry_run:
            env_out = os.environ.get('RTLAB_OUT', '').strip()
            out_dir = Path(env_out) if env_out else Path.cwd() / 'rtlab-out'
        if out_dir is not None:
            out_dir = out_dir.resolve()

        job_records: list[dict[str, Any]] = []
        had_failure = False

        for item, pin_info in verified_items:
            rec: dict[str, Any] = {
                'job': item['id'],
                'material': pin_info['material'],
                'track': pin_info['track'],
                'recipe': pin_info['recipe'],
                'board_state': item['state'],
                'published': pin_info['published'],
                'job_sha256': pin_info['job_sha256'],
                'expected_job_sha256': pin_info['expected_job_sha256'],
                'pin_source': pin_info['pin_source'],
                'pins_verified': pin_info['pins_verified'],
                'est_minutes_colab': item['est_minutes'],
            }
            if args.dry_run:
                rec.update({
                    'status': 'dry_run_ready',
                    'bundle': None,
                    'bundle_sha256': None,
                    'sidecar': None,
                    'judge_verdict': None,
                })
                job_records.append(rec)
                continue

            assert out_dir is not None
            res = execute_verified_job(
                repo_root,
                item['id'],
                pin_info,
                out_dir,
                donor=donor,
                donor_org=donor_org,
                np_ranks=np_ranks,
                scratch_base=args.scratch,
                keep_work=args.keep_work,
            )
            rec.update(res)
            job_records.append(rec)
            if res['status'] != 'verified':
                had_failure = True
                if not args.continue_on_error:
                    break

        overall_status = (
            'idle' if not assigned
            else ('dry_run' if args.dry_run else ('partial_or_failed' if had_failure else 'ok'))
        )
        manifest = {
            'schema': 'rtlab.batch-manifest.v1',
            'created_utc': utc_now(),
            'status': overall_status,
            'dry_run': bool(args.dry_run),
            'donor': donor or 'anonymous',
            'donor_org': donor_org or None,
            'track': chosen_track,
            'license': 'CC-BY-4.0',
            'host': {
                'platform': platform.platform(),
                'machine': platform.machine(),
                'cpu_count': os.cpu_count(),
                'np_ranks': np_ranks,
            },
            'shard': {
                'index': shard_index,
                'total': shard_total,
                'source': shard_source,
                'eligible_total': len(eligible),
                'assigned_count': len(assigned),
            },
            'run_py': {
                'path': 'run.py',
                'sha256': actual_run_sha,
                'expected_sha256': (
                    verified_items[0][1]['expected_run_sha256']
                    if verified_items else expected_run_sha_global
                ),
                'verified': bool(
                    verified_items[0][1]['pins_verified']
                    if verified_items else (expected_run_sha_global is not None)
                ),
            },
            'two_institution_notice': TWO_INSTITUTION_NOTICE,
            'jobs': job_records,
        }

        if out_dir is not None:
            shard_manifest_path = out_dir / 'manifests' / f'shard-{shard_index}-of-{shard_total}.json'
            write_json_atomic(shard_manifest_path, manifest)
            write_json_atomic(out_dir / 'batch_manifest.json', manifest)

        if args.json:
            print(json.dumps(manifest, indent=1))
        else:
            mode = 'DRY-RUN' if args.dry_run else 'RUN'
            print(
                f'[rtlab-batch {mode}] shard {shard_index}/{shard_total} ({shard_source}): '
                f'{len(assigned)} of {len(eligible)} eligible job(s) assigned; run.py sha256={actual_run_sha[:12]}...'
            )
            if not assigned:
                print('  (empty shard: no jobs assigned to this shard index; exiting cleanly)')
            for rec in job_records:
                pin_tag = 'pins=OK' if rec['pins_verified'] else 'pins=UNPINNED'
                extra = ''
                if rec.get('bundle'):
                    v = (rec.get('judge_verdict') or {}).get('verdict', 'unknown')
                    extra = f' -> {rec["bundle"]} [judge={v}]'
                elif rec.get('error'):
                    extra = f' -> ERROR: {rec["error"]}'
                print(f'  - {rec["job"]} ({rec["board_state"]}, {pin_tag}, {rec["status"]}){extra}')
            if out_dir is not None:
                print(f'  manifest: {out_dir / "batch_manifest.json"}')

        return 1 if had_failure else 0
    except (PinVerificationError, ConfigError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
