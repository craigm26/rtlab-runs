/**
 * RT Lab Cloudflare Worker + R2 Upload Dropbox.
 *
 * Public routes:
 *   GET  /                               Self-contained archival upload UI
 *   GET  /healthz                        Service liveness check
 *   GET  /auth/login                     Start GitHub OAuth 2.0 flow (CSRF state cookie)
 *   GET  /auth/callback                  Verify CSRF state, issue HMAC session cookie
 *   POST /auth/logout                    Clear session cookie
 *   GET  /api/me                         Current session identity
 *   GET  /api/jobs                       60s edge-cached proxy of live board.json
 *   POST /api/submit                     Authenticated .tgz upload -> R2 -> workflow_dispatch
 *   GET  /api/status/<job>/<sha256>      Public status & verdict summary (private fields stripped)
 *   GET  /bundles/<job>/<sha256>.tgz     Verified-only immutable public bundle download
 *
 * Internal HMAC-SHA256 authenticated routes (called by intake.py):
 *   GET  /internal/meta/<job>/<sha256>   Fetch full upload metadata JSON
 *   GET  /internal/bundle/<job>/<sha256> Stream raw .tgz bytes from R2
 *   POST /internal/verdict               Record judge.py verdict & unlock public download if accepted
 */

import {
  handleApiMe,
  handleAuthCallback,
  handleAuthLogin,
  handleAuthLogout,
  isAllowedOrigin,
  readSessionFromRequest,
} from './auth.ts';
import { renderHomePage } from './ui.ts';
import {
  DROPBOX_ID_RE,
  GITHUB_REPO_RE,
  MAX_BYTES,
  ValidationError,
  inferJobFromFilename,
  isBundlePubliclyServable,
  isGzipBytes,
  r2BundleKey,
  r2MetaKey,
  sha256Hex,
  validateBoardName,
  validateJobId,
  validateUploadFilename,
  validateVerdictPayload,
  verifyInternalHmac,
  type DropboxExecutionContext,
  type DropboxMetadata,
  type Env,
  type FetchLike,
} from './validation.ts';

const DEFAULT_GITHUB_REPO = 'craigm26/rtlab-runs';
const DEFAULT_BOARD_JSON_URL = 'https://raw.githubusercontent.com/craigm26/rtlab-runs/main/board.json';
const MAX_VERDICT_BODY_BYTES = 32_768;
const JOBS_CACHE_TTL_SECONDS = 60;

const API_STATUS_RE = /^\/api\/status\/([a-z0-9-]{3,40})\/([0-9a-f]{64})$/;
const INTERNAL_META_RE = /^\/internal\/meta\/([a-z0-9-]{3,40})\/([0-9a-f]{64})$/;
const INTERNAL_BUNDLE_RE = /^\/internal\/bundle\/([a-z0-9-]{3,40})\/([0-9a-f]{64})$/;
const PUBLIC_BUNDLE_RE = /^\/bundles\/([a-z0-9-]{3,40})\/([0-9a-f]{64})\.tgz$/;

const EMPTY_BYTES = new Uint8Array(0);

interface WorkerCache {
  match(request: Request | string): Promise<Response | undefined>;
  put(request: Request | string, response: Response): Promise<void>;
}

export interface WorkerDeps {
  fetch?: FetchLike;
  nowSec?: () => number;
}

function getEdgeCache(): WorkerCache | null {
  const cachesObj = (globalThis as { caches?: { default?: WorkerCache } }).caches;
  return cachesObj?.default ?? null;
}

function jsonResponse(body: unknown, status = 200, extraHeaders?: HeadersInit): Response {
  const headers = new Headers({
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  if (extraHeaders) {
    new Headers(extraHeaders).forEach((value, key) => headers.set(key, value));
  }
  return new Response(JSON.stringify(body), { status, headers });
}

function htmlSecurityHeaders(): Headers {
  return new Headers({
    'Content-Type': 'text/html; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'same-origin',
    'Content-Security-Policy':
      "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
  });
}

function getRepo(env: Env): string {
  const repo = (env.GITHUB_REPO || DEFAULT_GITHUB_REPO).trim();
  if (!GITHUB_REPO_RE.test(repo)) {
    throw new ValidationError('Invalid GITHUB_REPO configuration', 500);
  }
  return repo;
}

async function handleApiJobs(
  request: Request,
  env: Env,
  ctx: DropboxExecutionContext | undefined,
  fetchImpl: FetchLike,
): Promise<Response> {
  const boardUrl = (env.BOARD_JSON_URL || DEFAULT_BOARD_JSON_URL).trim();
  const cache = getEdgeCache();
  const cacheKey = new Request(new URL('/api/jobs', request.url).toString(), { method: 'GET' });

  if (cache) {
    const cached = await cache.match(cacheKey);
    if (cached) {
      return cached;
    }
  }

  let upstream: Response;
  try {
    upstream = await fetchImpl(boardUrl, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        'User-Agent': 'rtlab-dropbox',
      },
    });
  } catch {
    return jsonResponse({ ok: false, error: 'Unable to fetch live board.json' }, 502);
  }

  if (!upstream.ok) {
    return jsonResponse({ ok: false, error: `Upstream board.json returned HTTP ${upstream.status}` }, 502);
  }

  let parsed: unknown;
  try {
    parsed = await upstream.json();
  } catch {
    return jsonResponse({ ok: false, error: 'Upstream board.json is not valid JSON' }, 502);
  }

  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || !('jobs' in parsed)) {
    return jsonResponse({ ok: false, error: 'Upstream board.json is missing jobs object' }, 502);
  }

  const response = new Response(JSON.stringify(parsed), {
    status: 200,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': `public, max-age=${JOBS_CACHE_TTL_SECONDS}, s-maxage=${JOBS_CACHE_TTL_SECONDS}`,
      'X-Content-Type-Options': 'nosniff',
    },
  });

  if (cache) {
    const putPromise = cache.put(cacheKey, response.clone());
    if (ctx) {
      ctx.waitUntil(putPromise);
    } else {
      await putPromise;
    }
  }
  return response;
}

async function dispatchIntakeWorkflow(
  env: Env,
  job: string,
  sha256: string,
  fetchImpl: FetchLike,
): Promise<{ dispatched: boolean; error?: string; skipped?: boolean }> {
  const token = env.GITHUB_DISPATCH_TOKEN?.trim();
  if (!token) {
    return { dispatched: false, skipped: true };
  }
  const repo = getRepo(env);
  const dropboxId = `${job}/${sha256}`;
  if (!DROPBOX_ID_RE.test(dropboxId)) {
    throw new ValidationError('Invalid dropbox dispatch identifier', 400);
  }

  const dispatchUrl = `https://api.github.com/repos/${repo}/actions/workflows/intake.yml/dispatches`;
  try {
    const resp = await fetchImpl(dispatchUrl, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: 'application/vnd.github+json',
        'Content-Type': 'application/json',
        'User-Agent': 'rtlab-dropbox',
        'X-GitHub-Api-Version': '2022-11-28',
      },
      body: JSON.stringify({
        ref: 'main',
        inputs: {
          kind: 'dropbox',
          number: dropboxId,
          dry_run: 'false',
        },
      }),
    });
    if (resp.ok) {
      return { dispatched: true };
    }
    const text = (await resp.text()).slice(0, 200);
    return { dispatched: false, error: `GitHub dispatch HTTP ${resp.status}: ${text}` };
  } catch (err) {
    return { dispatched: false, error: `GitHub dispatch network error: ${String(err).slice(0, 160)}` };
  }
}

async function handleApiSubmit(
  request: Request,
  env: Env,
  fetchImpl: FetchLike,
  nowSec: () => number,
): Promise<Response> {
  if (!isAllowedOrigin(request, env)) {
    return jsonResponse({ ok: false, error: 'Cross-origin request rejected' }, 403);
  }
  const session = await readSessionFromRequest(request, env, nowSec());
  if (!session) {
    return jsonResponse({ ok: false, error: 'Sign in with GitHub before submitting a run' }, 401);
  }

  const contentLengthHeader = request.headers.get('content-length');
  if (contentLengthHeader) {
    const contentLength = Number.parseInt(contentLengthHeader, 10);
    if (Number.isFinite(contentLength) && contentLength > MAX_BYTES + 2_000_000) {
      return jsonResponse({ ok: false, error: `Upload exceeds maximum allowed size (${MAX_BYTES} bytes)` }, 413);
    }
  }

  const contentType = request.headers.get('content-type') ?? '';
  if (!contentType.toLowerCase().includes('multipart/form-data')) {
    return jsonResponse({ ok: false, error: 'Expected multipart/form-data upload' }, 400);
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return jsonResponse({ ok: false, error: 'Malformed multipart/form-data body' }, 400);
  }

  const fileEntry = form.get('file') ?? form.get('bundle');
  if (!fileEntry || typeof fileEntry === 'string') {
    return jsonResponse({ ok: false, error: 'Missing .tgz file field' }, 400);
  }

  const rawFilename = 'name' in fileEntry && typeof fileEntry.name === 'string' ? fileEntry.name : '';
  const filename = validateUploadFilename(rawFilename);

  const rawJob = form.get('job');
  const jobCandidate =
    typeof rawJob === 'string' && rawJob.trim() ? rawJob.trim() : (inferJobFromFilename(filename) ?? '');
  const job = validateJobId(jobCandidate);

  const rawDonor = form.get('donor');
  const donor = validateBoardName(typeof rawDonor === 'string' ? rawDonor : '');

  const rawOwnAccount = form.get('ran_in_own_account');
  if (rawOwnAccount !== 'true') {
    return jsonResponse({ ok: false, error: 'ran_in_own_account must be true' }, 400);
  }

  const rawLicense = form.get('license');
  if (rawLicense !== 'CC-BY-4.0') {
    return jsonResponse({ ok: false, error: 'license must be CC-BY-4.0' }, 400);
  }

  if (fileEntry.size === 0) {
    return jsonResponse({ ok: false, error: 'Uploaded bundle file is empty' }, 400);
  }
  if (fileEntry.size > MAX_BYTES) {
    return jsonResponse({ ok: false, error: `Bundle exceeds ${MAX_BYTES} byte limit` }, 413);
  }

  const bytes = new Uint8Array(await fileEntry.arrayBuffer());
  if (bytes.byteLength === 0) {
    return jsonResponse({ ok: false, error: 'Uploaded bundle file is empty' }, 400);
  }
  if (bytes.byteLength > MAX_BYTES) {
    return jsonResponse({ ok: false, error: `Bundle exceeds ${MAX_BYTES} byte limit` }, 413);
  }
  if (!isGzipBytes(bytes)) {
    return jsonResponse({ ok: false, error: 'File is not a valid gzip-compressed .tgz archive' }, 400);
  }

  const sha256 = await sha256Hex(bytes);
  const metaKey = r2MetaKey(job, sha256);
  const bundleKey = r2BundleKey(job, sha256);
  const statusUrl = `/api/status/${job}/${sha256}`;

  // Idempotent duplicate check: do not overwrite an existing bundle/record in R2.
  const existingObj = await env.RTLAB_BUNDLES.get(metaKey);
  if (existingObj) {
    let existingStatus = 'queued';
    try {
      const existing = await existingObj.json<Partial<DropboxMetadata>>();
      if (typeof existing.status === 'string') {
        existingStatus = existing.status;
      }
    } catch {
      // keep default status label
    }
    return jsonResponse(
      {
        ok: true,
        duplicate: true,
        job,
        sha256,
        status: existingStatus,
        status_url: statusUrl,
        dispatched: false,
      },
      200,
    );
  }

  // Write the bundle BEFORE metadata so intake.py never sees metadata without a bundle.
  await env.RTLAB_BUNDLES.put(bundleKey, bytes, {
    sha256,
    httpMetadata: {
      contentType: 'application/gzip',
      contentDisposition: `attachment; filename="${job}-${sha256.slice(0, 10)}.tgz"`,
    },
    customMetadata: {
      job,
      sha256,
      donor,
      github_login: session.login,
    },
  });

  const metadata: DropboxMetadata = {
    schema: 'rtlab.dropbox.v1',
    job,
    sha256,
    bytes: bytes.byteLength,
    filename,
    donor,
    identity: `github:${session.login}`,
    github_login: session.login,
    ran_in_own_account: true,
    license: 'CC-BY-4.0',
    submitted_at: new Date(nowSec() * 1000).toISOString(),
    status: 'queued',
    verdict: null,
  };

  await env.RTLAB_BUNDLES.put(metaKey, JSON.stringify(metadata, null, 2) + '\n', {
    httpMetadata: { contentType: 'application/json; charset=utf-8' },
  });

  const dispatchResult = await dispatchIntakeWorkflow(env, job, sha256, fetchImpl);
  if (!dispatchResult.dispatched && !dispatchResult.skipped) {
    const failedMeta: DropboxMetadata = {
      ...metadata,
      status: 'error',
    };
    await env.RTLAB_BUNDLES.put(metaKey, JSON.stringify(failedMeta, null, 2) + '\n', {
      httpMetadata: { contentType: 'application/json; charset=utf-8' },
    });
    return jsonResponse(
      {
        ok: true,
        job,
        sha256,
        status_url: statusUrl,
        dispatched: false,
        dispatch_error: dispatchResult.error,
      },
      202,
    );
  }

  return jsonResponse(
    {
      ok: true,
      job,
      sha256,
      status_url: statusUrl,
      dispatched: dispatchResult.dispatched,
    },
    201,
  );
}

async function handleApiStatus(env: Env, job: string, sha256: string): Promise<Response> {
  const obj = await env.RTLAB_BUNDLES.get(r2MetaKey(job, sha256));
  if (!obj) {
    return jsonResponse({ ok: false, error: 'Submission not found' }, 404);
  }
  const meta = await obj.json<DropboxMetadata>();
  const bundleUrl = isBundlePubliclyServable(meta) ? `/bundles/${meta.job}/${meta.sha256}.tgz` : null;

  // Strip private/internal fields (github_login, identity) from public status responses.
  return jsonResponse({
    ok: true,
    job: meta.job,
    sha256: meta.sha256,
    bytes: meta.bytes,
    donor: meta.donor,
    submitted_at: meta.submitted_at,
    status: meta.status,
    verdict: meta.verdict?.verdict ?? null,
    job_state: meta.verdict?.job_state ?? null,
    filed: meta.verdict?.filed ?? null,
    summary: meta.verdict?.summary ?? null,
    bundle_url: bundleUrl,
  });
}

async function handleInternalRoute(
  request: Request,
  url: URL,
  env: Env,
  nowSec: () => number,
): Promise<Response> {
  const method = request.method.toUpperCase();
  const pathname = url.pathname;

  let bodyBytes: Uint8Array = EMPTY_BYTES;
  if (method === 'POST') {
    const clHeader = request.headers.get('content-length');
    if (clHeader) {
      const cl = Number.parseInt(clHeader, 10);
      if (Number.isFinite(cl) && cl > MAX_VERDICT_BODY_BYTES) {
        return jsonResponse({ ok: false, error: 'Request body too large' }, 413);
      }
    }
    const raw = new Uint8Array(await request.arrayBuffer());
    if (raw.byteLength > MAX_VERDICT_BODY_BYTES) {
      return jsonResponse({ ok: false, error: 'Request body too large' }, 413);
    }
    bodyBytes = raw;
  } else if (method !== 'GET') {
    return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
  }

  const auth = await verifyInternalHmac({
    secret: env.DROPBOX_SHARED_SECRET,
    method,
    pathname,
    timestampHeader: request.headers.get('X-RTLab-Timestamp'),
    signatureHeader: request.headers.get('X-RTLab-Signature'),
    bodyBytes,
    nowSec: nowSec(),
  });
  if (!auth.ok) {
    return jsonResponse({ ok: false, error: auth.error ?? 'Unauthorized' }, auth.status);
  }

  if (method === 'GET') {
    const metaMatch = INTERNAL_META_RE.exec(pathname);
    if (metaMatch?.[1] && metaMatch[2]) {
      const obj = await env.RTLAB_BUNDLES.get(r2MetaKey(metaMatch[1], metaMatch[2]));
      if (!obj) {
        return jsonResponse({ ok: false, error: 'Metadata not found' }, 404);
      }
      return new Response(await obj.text(), {
        status: 200,
        headers: {
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
        },
      });
    }

    const bundleMatch = INTERNAL_BUNDLE_RE.exec(pathname);
    if (bundleMatch?.[1] && bundleMatch[2]) {
      const job = bundleMatch[1];
      const sha256 = bundleMatch[2];
      const obj = await env.RTLAB_BUNDLES.get(r2BundleKey(job, sha256));
      if (!obj) {
        return jsonResponse({ ok: false, error: 'Bundle not found' }, 404);
      }
      return new Response(obj.body, {
        status: 200,
        headers: {
          'Content-Type': 'application/gzip',
          'Content-Length': String(obj.size),
          'Content-Disposition': `attachment; filename="${job}-${sha256.slice(0, 10)}.tgz"`,
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
        },
      });
    }

    return jsonResponse({ ok: false, error: 'Internal endpoint not found' }, 404);
  }

  if (method === 'POST' && pathname === '/internal/verdict') {
    let parsed: unknown;
    try {
      parsed = JSON.parse(new TextDecoder().decode(bodyBytes));
    } catch {
      return jsonResponse({ ok: false, error: 'Invalid JSON body' }, 400);
    }

    const payload = validateVerdictPayload(parsed);
    const metaKey = r2MetaKey(payload.job, payload.sha256);
    const obj = await env.RTLAB_BUNDLES.get(metaKey);
    if (!obj) {
      return jsonResponse({ ok: false, error: 'Submission metadata not found' }, 404);
    }

    const existing = await obj.json<DropboxMetadata>();
    if (existing.job !== payload.job || existing.sha256 !== payload.sha256) {
      return jsonResponse({ ok: false, error: 'Metadata identifier mismatch' }, 409);
    }

    const nextStatus = payload.verdict === 'rejected' ? 'rejected' : 'accepted';
    const updated: DropboxMetadata = {
      ...existing,
      status: nextStatus,
      verdict: {
        verdict: payload.verdict,
        job_state: payload.job_state,
        filed: payload.filed,
        summary: payload.summary,
        r2_public: payload.verdict === 'rejected' ? false : payload.r2_public,
        updated_at: new Date(nowSec() * 1000).toISOString(),
      },
    };

    await env.RTLAB_BUNDLES.put(metaKey, JSON.stringify(updated, null, 2) + '\n', {
      httpMetadata: { contentType: 'application/json; charset=utf-8' },
    });

    return jsonResponse({
      ok: true,
      job: updated.job,
      sha256: updated.sha256,
      status: updated.status,
      verdict: updated.verdict?.verdict ?? null,
      r2_public: updated.verdict?.r2_public ?? false,
    });
  }

  return jsonResponse({ ok: false, error: 'Internal endpoint not found' }, 404);
}

async function handlePublicBundle(
  request: Request,
  env: Env,
  job: string,
  sha256: string,
): Promise<Response> {
  const metaObj = await env.RTLAB_BUNDLES.get(r2MetaKey(job, sha256));
  if (!metaObj) {
    return jsonResponse({ ok: false, error: 'Bundle not found' }, 404);
  }
  const meta = await metaObj.json<DropboxMetadata>();
  if (!isBundlePubliclyServable(meta)) {
    return jsonResponse({ ok: false, error: 'Bundle is not verified for public download' }, 403);
  }

  const bundleKey = r2BundleKey(job, sha256);
  const headers = new Headers({
    'Content-Type': 'application/gzip',
    'Cache-Control': 'public, max-age=31536000, immutable',
    'Content-Disposition': `attachment; filename="${job}-${sha256.slice(0, 10)}.tgz"`,
    'X-Content-Type-Options': 'nosniff',
  });

  if (request.method === 'HEAD') {
    const headObj = await env.RTLAB_BUNDLES.head(bundleKey);
    if (!headObj) {
      return jsonResponse({ ok: false, error: 'Bundle object missing' }, 404);
    }
    headers.set('Content-Length', String(headObj.size));
    if (headObj.httpEtag) {
      headers.set('ETag', headObj.httpEtag);
    }
    return new Response(null, { status: 200, headers });
  }

  const bundleObj = await env.RTLAB_BUNDLES.get(bundleKey);
  if (!bundleObj) {
    return jsonResponse({ ok: false, error: 'Bundle object missing' }, 404);
  }
  headers.set('Content-Length', String(bundleObj.size));
  if (bundleObj.httpEtag) {
    headers.set('ETag', bundleObj.httpEtag);
  }
  return new Response(bundleObj.body, { status: 200, headers });
}

export function createWorker(deps: WorkerDeps = {}) {
  return {
    async fetch(request: Request, env: Env, ctx?: DropboxExecutionContext): Promise<Response> {
      const fetchImpl: FetchLike = deps.fetch ?? globalThis.fetch;
      const nowSec = deps.nowSec ?? (() => Math.floor(Date.now() / 1000));
      const url = new URL(request.url);
      const method = request.method.toUpperCase();
      const pathname = url.pathname;

      try {
        if (pathname === '/healthz' && (method === 'GET' || method === 'HEAD')) {
          if (method === 'HEAD') {
            return new Response(null, { status: 200, headers: { 'Cache-Control': 'no-store' } });
          }
          return jsonResponse({ ok: true, service: 'rtlab-dropbox' });
        }

        if (pathname === '/' && (method === 'GET' || method === 'HEAD')) {
          const session = await readSessionFromRequest(request, env, nowSec());
          const html = renderHomePage({ session, repo: getRepo(env) });
          return new Response(method === 'HEAD' ? null : html, {
            status: 200,
            headers: htmlSecurityHeaders(),
          });
        }

        if (pathname === '/auth/login') {
          if (method !== 'GET') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleAuthLogin(request, env, nowSec());
        }

        if (pathname === '/auth/callback') {
          if (method !== 'GET') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleAuthCallback(request, env, fetchImpl, nowSec());
        }

        if (pathname === '/auth/logout') {
          if (method !== 'POST') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleAuthLogout(request, env);
        }

        if (pathname === '/api/me') {
          if (method !== 'GET') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleApiMe(request, env, nowSec());
        }

        if (pathname === '/api/jobs') {
          if (method !== 'GET') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleApiJobs(request, env, ctx, fetchImpl);
        }

        if (pathname === '/api/submit') {
          if (method !== 'POST') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          return await handleApiSubmit(request, env, fetchImpl, nowSec);
        }

        if (pathname.startsWith('/api/status/')) {
          if (method !== 'GET') return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          const match = API_STATUS_RE.exec(pathname);
          if (!match?.[1] || !match[2]) {
            return jsonResponse({ ok: false, error: 'Invalid status path' }, 400);
          }
          return await handleApiStatus(env, match[1], match[2]);
        }

        if (pathname.startsWith('/internal/')) {
          return await handleInternalRoute(request, url, env, nowSec);
        }

        if (pathname.startsWith('/bundles/')) {
          if (method !== 'GET' && method !== 'HEAD') {
            return jsonResponse({ ok: false, error: 'Method not allowed' }, 405);
          }
          const match = PUBLIC_BUNDLE_RE.exec(pathname);
          if (!match?.[1] || !match[2]) {
            return jsonResponse({ ok: false, error: 'Bundle not found' }, 404);
          }
          return await handlePublicBundle(request, env, match[1], match[2]);
        }

        return jsonResponse({ ok: false, error: 'Not found' }, 404);
      } catch (err) {
        if (err instanceof ValidationError) {
          return jsonResponse({ ok: false, error: err.message }, err.status);
        }
        return jsonResponse({ ok: false, error: 'Internal server error' }, 500);
      }
    },
  };
}

export default createWorker();
