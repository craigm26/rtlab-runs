#!/usr/bin/env python3
"""Audit completed batch_runner.py outputs and build a verified bulk handoff manifest.

Zero external dependencies (Python 3.10+ standard library only).

Scans an institutional batch output directory (either a single output folder or a
directory of shard-* folders produced by Slurm / Kubernetes), verifies every
.tgz bundle and CC-BY-4.0 sidecar .json, detects intra-institution duplicate job
runs (which would waste intake capacity under the Two-Independent-Institutions
rule), optionally re-runs local judge.py check, and writes a clean
bulk_handoff_manifest.json ready for PR, Cloudflare R2 dropbox, or maintainer-
coordinated bulk intake.

This tool never uploads files, pushes git commits, or accesses credentials.

Public-benefit mission: No room-temperature superconductor is claimed as found.
Any discovery from this project will go toward development and licensing
dedicated to benefiting humanity through humanitarian and physical-world
(environmental) funds. Donors are not paid and the lab takes no payments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

# Allow running directly as `python3 infra/batch_submit_plan.py` or imported as `infra.batch_submit_plan`.
_INFRA_DIR = Path(__file__).resolve().parent
if str(_INFRA_DIR) not in sys.path:
    sys.path.insert(0, str(_INFRA_DIR))

import batch_runner as br  # noqa: E402

MAX_BUNDLE_BYTES = 40_000_000  # matches judge.MAX_ALL and dropbox 40 MB cap
GZIP_MAGIC = b'\x1f\x8b'


def inspect_bundle_pair(
    tgz_path: Path,
    *,
    base_dir: Path,
    repo_root: Path,
    run_judge: bool = True,
) -> dict[str, Any]:
    """Validate one <job>-<hash>.tgz + .json pair on disk without executing anything inside it."""
    sidecar_path = tgz_path.with_suffix('.json')
    rel_tgz = str(tgz_path.relative_to(base_dir))
    rel_sidecar = str(sidecar_path.relative_to(base_dir)) if sidecar_path.exists() else None
    job_dir_name = tgz_path.parent.name
    issues: list[str] = []

    size = tgz_path.stat().st_size
    if size <= 0:
        issues.append('bundle is empty')
    if size > MAX_BUNDLE_BYTES:
        issues.append(f'bundle exceeds {MAX_BUNDLE_BYTES} byte cap ({size} bytes)')

    with open(tgz_path, 'rb') as f:
        head = f.read(2)
    if head != GZIP_MAGIC:
        issues.append('bundle does not start with gzip magic bytes (0x1f 0x8b)')

    sha256 = br.sha256_file(tgz_path)

    sidecar: dict[str, Any] = {}
    if not sidecar_path.is_file():
        issues.append('missing companion CC-BY-4.0 .json sidecar')
    else:
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding='utf-8'))
            if not isinstance(sidecar, dict):
                issues.append('sidecar JSON is not an object')
            else:
                if sidecar.get('ran_in_own_account') is not True:
                    issues.append('sidecar missing "ran_in_own_account": true')
                if sidecar.get('license') != 'CC-BY-4.0':
                    issues.append('sidecar missing "license": "CC-BY-4.0"')
                br.validate_board_name(sidecar.get('donor', ''))
                if 'donor_org' in sidecar and sidecar['donor_org']:
                    br.validate_donor_org(sidecar['donor_org'])
        except Exception as exc:
            issues.append(f'invalid sidecar JSON: {exc}')

    verdict: dict[str, Any] | None = None
    inferred_job = job_dir_name
    if run_judge and not issues:
        verdict = br.preverify_bundle(tgz_path, repo_root)
        if verdict.get('verdict') not in ('unconfirmed', 'unstable'):
            issues.append(f'judge rejected bundle: {verdict.get("why", verdict.get("verdict"))}')
        else:
            inferred_job = str(verdict.get('job') or job_dir_name)
            if br.JOB_RE.fullmatch(job_dir_name) and inferred_job != job_dir_name:
                issues.append(f'bundle job {inferred_job!r} does not match parent folder {job_dir_name!r}')
    elif not br.JOB_RE.fullmatch(inferred_job):
        issues.append(f'cannot infer valid job id from folder name {job_dir_name!r}')

    return {
        'job': inferred_job,
        'bundle': rel_tgz,
        'sidecar': rel_sidecar,
        'sha256': sha256,
        'bytes': size,
        'donor': (sidecar.get('donor') or 'anonymous') if isinstance(sidecar, dict) else 'anonymous',
        'donor_org': sidecar.get('donor_org') if isinstance(sidecar, dict) else None,
        'license': sidecar.get('license') if isinstance(sidecar, dict) else None,
        'r2_bundle_key': f'uploads/{inferred_job}/{sha256}.tgz',
        'r2_meta_key': f'uploads/{inferred_job}/{sha256}.json',
        'judge_verdict': verdict,
        'ready': len(issues) == 0,
        'issues': issues,
    }


def collect_bundles(out_dir: Path) -> list[Path]:
    """Find all .tgz bundles under out_dir (supporting both out/runs/<job>/ and out/shard-*/runs/<job>/)."""
    found = sorted(
        p for p in out_dir.rglob('*.tgz')
        if p.is_file() and 'work' not in p.parts and 'rejected' not in p.parts
    )
    return found


def collect_shard_manifests(out_dir: Path) -> list[dict[str, Any]]:
    """Load unique shard manifests under out_dir without double-counting root batch_manifest.json."""
    manifests: list[dict[str, Any]] = []
    seen_paths: set[Path] = set()
    seen_shards: set[tuple[int, int]] = set()

    def _add_pattern(pattern: str) -> None:
        for p in sorted(out_dir.glob(pattern)):
            rp = p.resolve()
            if rp in seen_paths or not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding='utf-8'))
            except Exception:
                continue
            if not (isinstance(data, dict) and data.get('schema') == 'rtlab.batch-manifest.v1'):
                continue
            shard_info = data.get('shard')
            if isinstance(shard_info, dict) and 'index' in shard_info and 'total' in shard_info:
                shard_key = (int(shard_info['index']), int(shard_info['total']))
                if shard_key in seen_shards:
                    continue
                seen_shards.add(shard_key)
            seen_paths.add(rp)
            manifests.append(data)

    _add_pattern('manifests/shard-*.json')
    _add_pattern('shard-*/batch_manifest.json')
    # Only fall back to root batch_manifest.json when no per-shard manifests were found.
    if not manifests:
        _add_pattern('batch_manifest.json')
    return manifests


def recommend_handoff_route(ready_count: int) -> str:
    if ready_count == 0:
        return 'none'
    if ready_count <= 5:
        return 'pr-or-dropbox'
    if ready_count <= 25:
        return 'dropbox-multi-upload'
    return 'r2-bulk-manifest'


def build_handoff_plan(
    out_dir: Path,
    repo_root: Path,
    *,
    donor_org: str = '',
    run_judge: bool = True,
) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    repo_root = repo_root.resolve()
    donor_org_clean = br.validate_donor_org(donor_org)

    shard_manifests = collect_shard_manifests(out_dir)
    bundles = collect_bundles(out_dir)

    records: list[dict[str, Any]] = []
    seen_sha: set[str] = set()
    seen_jobs: dict[str, str] = {}
    duplicate_jobs: list[dict[str, str]] = []
    duplicate_shas: list[str] = []

    for tgz in bundles:
        rec = inspect_bundle_pair(tgz, base_dir=out_dir, repo_root=repo_root, run_judge=run_judge)
        if rec['sha256'] in seen_sha:
            rec['ready'] = False
            rec['issues'].append('duplicate bundle sha256 already present in this batch')
            duplicate_shas.append(rec['sha256'])
        else:
            seen_sha.add(rec['sha256'])

        # Enforce Two-Independent-Institutions hygiene inside a single institutional batch:
        # never hand off two runs of the same job from one institution.
        if rec['ready']:
            if rec['job'] in seen_jobs:
                rec['ready'] = False
                rec['issues'].append(
                    f'duplicate job {rec["job"]!r} in same institutional batch '
                    f'(already covered by {seen_jobs[rec["job"]]}); one institution cannot self-confirm'
                )
                duplicate_jobs.append({'job': rec['job'], 'kept': seen_jobs[rec['job']], 'skipped': rec['bundle']})
            else:
                seen_jobs[rec['job']] = rec['bundle']
        records.append(rec)

    ready = [r for r in records if r['ready']]
    rejected = [r for r in records if not r['ready']]
    inferred_orgs = sorted({r['donor_org'] for r in records if r.get('donor_org')})
    effective_org = donor_org_clean or (inferred_orgs[0] if len(inferred_orgs) == 1 else '')

    return {
        'schema': 'rtlab.bulk-handoff.v1',
        'created_utc': br.utc_now(),
        'source_dir': str(out_dir),
        'donor_org': effective_org or None,
        'donor_orgs_seen': inferred_orgs,
        'license': 'CC-BY-4.0',
        'two_institution_notice': br.TWO_INSTITUTION_NOTICE,
        'recommended_route': recommend_handoff_route(len(ready)),
        'summary': {
            'shard_manifests_found': len(shard_manifests),
            'bundles_scanned': len(records),
            'verified_ready': len(ready),
            'rejected_or_skipped': len(rejected),
            'duplicate_jobs_removed': len(duplicate_jobs),
            'duplicate_shas_removed': len(duplicate_shas),
            'total_ready_bytes': sum(r['bytes'] for r in ready),
        },
        'duplicate_jobs': duplicate_jobs,
        'bundles': records,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description='Audit batch_runner.py output bundles and generate a verified RT Lab bulk handoff manifest.',
    )
    p.add_argument('out_dir', type=Path, help='Output directory written by batch_runner.py (single or multi-shard)')
    p.add_argument('--repo-root', type=Path, default=Path(__file__).resolve().parent.parent,
                   help='Path to rtlab-runs checkout (default: parent of infra/)')
    p.add_argument('--donor-org', default='', help='Optional institutional org slug override')
    p.add_argument('--skip-judge', action='store_true',
                   help='Skip local judge.py re-verification (format/sidecar/hash checks only)')
    p.add_argument('--write', type=Path, default=None,
                   help='Write bulk_handoff_manifest.json to PATH (default: <out_dir>/bulk_handoff_manifest.json)')
    p.add_argument('--no-write', action='store_true', help='Print summary only without writing manifest file')
    p.add_argument('--json', action='store_true', help='Emit full JSON handoff manifest to stdout')
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if not args.out_dir.is_dir():
            raise br.ConfigError(f'output directory does not exist: {args.out_dir}')
        plan = build_handoff_plan(
            args.out_dir,
            args.repo_root,
            donor_org=args.donor_org,
            run_judge=not args.skip_judge,
        )
        out_path: Path | None = None
        if not args.no_write:
            out_path = args.write or (args.out_dir / 'bulk_handoff_manifest.json')
            br.write_json_atomic(out_path, plan)

        if args.json:
            print(json.dumps(plan, indent=1))
        else:
            s = plan['summary']
            print(
                f'[rtlab-handoff] scanned={s["bundles_scanned"]} ready={s["verified_ready"]} '
                f'rejected={s["rejected_or_skipped"]} dup_jobs={s["duplicate_jobs_removed"]} '
                f'route={plan["recommended_route"]}'
            )
            for rec in plan['bundles']:
                state = 'READY' if rec['ready'] else f'SKIP ({"; ".join(rec["issues"])})'
                print(f'  - {rec["bundle"]} [{rec["job"]}, sha256={rec["sha256"][:12]}...]: {state}')
            if out_path is not None:
                print(f'  manifest: {out_path}')
        return 0 if plan['summary']['rejected_or_skipped'] == 0 else 1
    except (br.ConfigError, br.PinVerificationError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
