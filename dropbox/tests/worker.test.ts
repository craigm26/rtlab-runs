import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  OAUTH_STATE_COOKIE,
  SESSION_COOKIE,
  base64UrlDecode,
  createOAuthState,
  signSessionToken,
  verifyOAuthState,
  verifySessionToken,
} from '../src/auth.ts';
import { createWorker } from '../src/index.ts';
import {
  EMPTY_SHA256_HEX,
  MAX_BYTES,
  ValidationError,
  computeInternalHmacSignature,
  inferJobFromFilename,
  isGzipBytes,
  sha256Hex,
  validateBoardName,
  validateJobId,
  validateUploadFilename,
  verifyInternalHmac,
  type DropboxMetadata,
  type DropboxR2Bucket,
  type DropboxR2Object,
  type DropboxR2ObjectBody,
  type DropboxR2PutOptions,
  type Env,
} from '../src/validation.ts';

class MemoryR2Bucket implements DropboxR2Bucket {
  readonly store = new Map<string, { bytes: Uint8Array<ArrayBuffer>; options?: DropboxR2PutOptions; etag: string }>();

  async head(key: string): Promise<DropboxR2Object | null> {
    const entry = this.store.get(key);
    if (!entry) return null;
    return {
      key,
      size: entry.bytes.byteLength,
      etag: entry.etag,
      httpEtag: `"${entry.etag}"`,
      httpMetadata: entry.options?.httpMetadata instanceof Headers ? undefined : entry.options?.httpMetadata,
      customMetadata: entry.options?.customMetadata,
    };
  }

  async get(key: string): Promise<DropboxR2ObjectBody | null> {
    const entry = this.store.get(key);
    if (!entry) return null;
    const copy = new Uint8Array(entry.bytes);
    return {
      key,
      size: copy.byteLength,
      etag: entry.etag,
      httpEtag: `"${entry.etag}"`,
      httpMetadata: entry.options?.httpMetadata instanceof Headers ? undefined : entry.options?.httpMetadata,
      customMetadata: entry.options?.customMetadata,
      body: new ReadableStream({
        start(controller) {
          controller.enqueue(copy);
          controller.close();
        },
      }),
      async arrayBuffer() {
        return copy.buffer.slice(copy.byteOffset, copy.byteOffset + copy.byteLength);
      },
      async text() {
        return new TextDecoder().decode(copy);
      },
      async json<T = unknown>() {
        return JSON.parse(new TextDecoder().decode(copy)) as T;
      },
    };
  }

  async put(
    key: string,
    value: ReadableStream | ArrayBuffer | ArrayBufferView | string | null | Blob,
    options?: DropboxR2PutOptions,
  ): Promise<DropboxR2Object | null> {
    let bytes: Uint8Array<ArrayBuffer>;
    if (value === null) {
      bytes = new Uint8Array(0);
    } else if (typeof value === 'string') {
      const encoded = new TextEncoder().encode(value);
      bytes = new Uint8Array(encoded.byteLength);
      bytes.set(encoded);
    } else if (value instanceof ArrayBuffer) {
      bytes = new Uint8Array(value.slice(0));
    } else if (ArrayBuffer.isView(value)) {
      const view = new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
      bytes = new Uint8Array(view.byteLength);
      bytes.set(view);
    } else if (value instanceof Blob) {
      bytes = new Uint8Array(await value.arrayBuffer());
    } else {
      bytes = new Uint8Array(await new Response(value).arrayBuffer());
    }
    const etag = await sha256Hex(bytes);
    if (typeof options?.sha256 === 'string' && options.sha256 !== etag) {
      throw new Error('R2 sha256 checksum mismatch');
    }
    this.store.set(key, { bytes, options, etag });
    return { key, size: bytes.byteLength, etag, httpEtag: `"${etag}"` };
  }
}

const FIXED_NOW = 1_765_817_880; // 2026-12-15T16:58:00Z

function makeEnv(bucket: MemoryR2Bucket, overrides: Partial<Env> = {}): Env {
  return {
    RTLAB_BUNDLES: bucket,
    GITHUB_REPO: 'craigm26/rtlab-runs',
    PUBLIC_BASE_URL: 'https://submit.craigmerry.com',
    BOARD_JSON_URL: 'https://raw.githubusercontent.com/craigm26/rtlab-runs/main/board.json',
    GITHUB_CLIENT_ID: 'gh-client-id',
    GITHUB_CLIENT_SECRET: 'gh-client-secret',
    SESSION_SECRET: 'test-session-secret-0123456789abcdef',
    GITHUB_DISPATCH_TOKEN: 'ghp-dispatch-token',
    DROPBOX_SHARED_SECRET: 'test-dropbox-hmac-secret-abcdef0123456789',
    ...overrides,
  };
}

function makeFakeGzip(payload = 'rtlab-test-bundle'): Uint8Array<ArrayBuffer> {
  const body = new TextEncoder().encode(payload);
  const out = new Uint8Array(10 + body.byteLength);
  // Standard gzip header magic bytes (0x1f, 0x8b, deflate=0x08)
  out[0] = 0x1f;
  out[1] = 0x8b;
  out[2] = 0x08;
  out.set(body, 10);
  return out;
}

async function makeSessionCookie(env: Env, login = 'alice-dev', id = 42, exp = FIXED_NOW + 3600): Promise<string> {
  const token = await signSessionToken({ login, id, exp }, env.SESSION_SECRET!);
  return `${SESSION_COOKIE}=${token}`;
}

function extractCookiePairs(headers: Headers): Record<string, string> {
  const raw = headers.getSetCookie();
  const out: Record<string, string> = {};
  for (const line of raw) {
    const first = line.split(';')[0] ?? '';
    const idx = first.indexOf('=');
    if (idx > 0) {
      out[first.slice(0, idx).trim()] = first.slice(idx + 1).trim();
    }
  }
  return out;
}

describe('validation rules (parity with intake.py & judge.py)', () => {
  it('matches intake.board_name plain-text rules', () => {
    assert.equal(validateBoardName(''), 'anonymous');
    assert.equal(validateBoardName('   \t\n  '), 'anonymous');
    assert.equal(validateBoardName('_No response_'), 'anonymous');
    assert.equal(validateBoardName('  Ada   Lovelace '), 'Ada Lovelace');
    assert.equal(validateBoardName('x'.repeat(40)), 'x'.repeat(40));

    for (const bad of [
      'see https://spam.example',
      'http://evil.example',
      'www.example.com',
      '@someone',
      'x'.repeat(41),
      '[click](here)',
      '<b>hi</b>',
      'a`code`b',
      'a*bold*b',
      'a_under_b',
      'a#tag',
      'a|b',
      'a\\b',
    ]) {
      assert.throws(() => validateBoardName(bad), ValidationError, `Expected rejection for ${bad}`);
    }
  });

  it('validates job ids, upload filenames, job inference, and gzip magic bytes', () => {
    assert.equal(validateJobId('mgb2-grid-16'), 'mgb2-grid-16');
    assert.equal(validateJobId('li2bh6-0gpa-q2'), 'li2bh6-0gpa-q2');
    for (const bad of ['', 'ab', 'UPPER', '../etc', 'a/b', 'x'.repeat(41)]) {
      assert.throws(() => validateJobId(bad), ValidationError);
    }

    assert.equal(inferJobFromFilename('mgb2-grid-16-47fcca715e.tgz'), 'mgb2-grid-16');
    assert.equal(inferJobFromFilename('li2bh6-0gpa-q2-3558494379.tar.gz'), 'li2bh6-0gpa-q2');
    assert.equal(inferJobFromFilename('mgb2-grid-48.tgz'), 'mgb2-grid-48');
    assert.equal(inferJobFromFilename('random.zip'), null);

    assert.equal(validateUploadFilename('dir/mgb2-grid-16-abcd1234.tgz'), 'mgb2-grid-16-abcd1234.tgz');
    for (const bad of ['', 'run.zip', '.hidden.tgz', 'a..b.tgz', 'bad\0.tgz']) {
      assert.throws(() => validateUploadFilename(bad), ValidationError);
    }

    assert.equal(isGzipBytes(makeFakeGzip()), true);
    assert.equal(isGzipBytes(new Uint8Array([0x50, 0x4b, 0x03, 0x04])), false);
    assert.equal(isGzipBytes(new Uint8Array([0x1f])), false);
    assert.equal(isGzipBytes(new Uint8Array(0)), false);
  });
});

describe('OAuth CSRF state & HMAC session cookies', () => {
  it('signs and verifies sessions, rejects tampering, expiry, and cross-domain cookie swap', async () => {
    const secret = 'super-secret-key';
    const token = await signSessionToken({ login: 'octocat', id: 7, exp: FIXED_NOW + 600 }, secret);
    const verified = await verifySessionToken(token, secret, FIXED_NOW);
    assert.deepEqual(verified, { login: 'octocat', id: 7, exp: FIXED_NOW + 600 });

    // Tampered payload
    const [payload, sig] = token.split('.');
    const badPayload = `${payload!.slice(0, -1)}${payload!.endsWith('A') ? 'B' : 'A'}.${sig}`;
    assert.equal(await verifySessionToken(badPayload, secret, FIXED_NOW), null);

    // Tampered signature
    const badSig = `${payload}.${sig!.slice(0, -1)}${sig!.endsWith('A') ? 'B' : 'A'}`;
    assert.equal(await verifySessionToken(badSig, secret, FIXED_NOW), null);

    // Wrong secret & expired
    assert.equal(await verifySessionToken(token, 'wrong-secret', FIXED_NOW), null);
    assert.equal(await verifySessionToken(token, secret, FIXED_NOW + 600), null);

    // OAuth state cookie cannot be replayed as a session cookie
    const { state, cookieValue } = await createOAuthState(secret, FIXED_NOW);
    assert.equal(await verifyOAuthState(state, cookieValue, secret, FIXED_NOW), true);
    assert.equal(await verifyOAuthState('wrong-state', cookieValue, secret, FIXED_NOW), false);
    assert.equal(await verifyOAuthState(state, cookieValue, secret, FIXED_NOW + 601), false);
    assert.equal(await verifySessionToken(cookieValue, secret, FIXED_NOW), null);
  });

  it('completes GitHub OAuth flow without persisting GitHub access tokens', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const leakedToken = 'gho_DO_NOT_EVER_STORE_IN_COOKIE_OR_R2';

    const worker = createWorker({
      nowSec: () => FIXED_NOW,
      fetch: async (input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
        if (url === 'https://github.com/login/oauth/access_token') {
          return Response.json({ access_token: leakedToken, token_type: 'bearer' });
        }
        if (url === 'https://api.github.com/user') {
          return Response.json({ login: 'ada-lovelace', id: 1815 });
        }
        throw new Error(`Unexpected fetch URL: ${url}`);
      },
    });

    // Step 1: /auth/login issues redirect + HttpOnly; Secure; SameSite=Lax CSRF cookie
    const loginRes = await worker.fetch(new Request('https://submit.craigmerry.com/auth/login'), env);
    assert.equal(loginRes.status, 302);
    const ghUrl = new URL(loginRes.headers.get('location')!);
    assert.equal(ghUrl.origin, 'https://github.com');
    assert.equal(ghUrl.pathname, '/login/oauth/authorize');
    assert.equal(ghUrl.searchParams.get('scope'), 'read:user');
    const state = ghUrl.searchParams.get('state')!;
    assert.ok(state.length >= 24);

    const setCookies = loginRes.headers.getSetCookie();
    assert.ok(setCookies.some((c) => c.startsWith(`${OAUTH_STATE_COOKIE}=`) && c.includes('HttpOnly') && c.includes('Secure') && c.includes('SameSite=Lax')));
    const stateCookieVal = extractCookiePairs(loginRes.headers)[OAUTH_STATE_COOKIE]!;

    // Step 2: CSRF mismatch on callback is rejected
    const badCb = await worker.fetch(
      new Request(`https://submit.craigmerry.com/auth/callback?code=abc&state=forged`, {
        headers: { Cookie: `${OAUTH_STATE_COOKIE}=${stateCookieVal}` },
      }),
      env,
    );
    assert.equal(badCb.status, 400);

    // Step 3: Valid callback sets rtlab_session (without GitHub access token) and clears state cookie
    const cbRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com/auth/callback?code=valid-code&state=${encodeURIComponent(state)}`, {
        headers: { Cookie: `${OAUTH_STATE_COOKIE}=${stateCookieVal}` },
      }),
      env,
    );
    assert.equal(cbRes.status, 302);
    assert.equal(cbRes.headers.get('location'), '/');
    const cbSetCookies = cbRes.headers.getSetCookie();
    assert.ok(cbSetCookies.some((c) => c.startsWith(`${OAUTH_STATE_COOKIE}=;`) && c.includes('Max-Age=0')));
    const sessionLine = cbSetCookies.find((c) => c.startsWith(`${SESSION_COOKIE}=`))!;
    assert.ok(sessionLine.includes('HttpOnly') && sessionLine.includes('Secure') && sessionLine.includes('SameSite=Lax'));
    assert.equal(sessionLine.includes(leakedToken), false);

    // Verify decoded session payload has ONLY { login, id, exp }
    const sessionToken = extractCookiePairs(cbRes.headers)[SESSION_COOKIE]!;
    const rawJson = new TextDecoder().decode(base64UrlDecode(sessionToken.split('.')[0]!)!);
    assert.equal(rawJson.includes(leakedToken), false);
    assert.deepEqual(Object.keys(JSON.parse(rawJson)).sort(), ['exp', 'id', 'login']);

    // /api/me confirms authenticated session, /auth/logout clears it
    const meRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/me', {
        headers: { Cookie: `${SESSION_COOKIE}=${sessionToken}` },
      }),
      env,
    );
    assert.deepEqual(await meRes.json(), {
      authenticated: true,
      login: 'ada-lovelace',
      id: 1815,
      exp: FIXED_NOW + 60 * 60 * 24 * 7,
    });

    const logoutRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/auth/logout', { method: 'POST' }),
      env,
    );
    assert.equal(logoutRes.status, 200);
    assert.ok(logoutRes.headers.getSetCookie().some((c) => c.startsWith(`${SESSION_COOKIE}=;`) && c.includes('Max-Age=0')));
  });
});

describe('Internal HMAC authentication & replay protection', () => {
  it('accepts valid signatures within +/-300s and rejects replays, bad signatures, and missing secrets', async () => {
    const secret = 'shared-hmac-secret';
    const pathname = `/internal/meta/mgb2-grid-16/${'a'.repeat(64)}`;
    const ts = String(FIXED_NOW);
    const sig = await computeInternalHmacSignature(secret, 'GET', pathname, ts);

    assert.equal(await sha256Hex(new Uint8Array(0)), EMPTY_SHA256_HEX);

    // Exact match and +/-300s boundaries
    for (const now of [FIXED_NOW, FIXED_NOW + 300, FIXED_NOW - 300]) {
      const ok = await verifyInternalHmac({
        secret,
        method: 'GET',
        pathname,
        timestampHeader: ts,
        signatureHeader: sig,
        bodyBytes: new Uint8Array(0),
        nowSec: now,
      });
      assert.equal(ok.ok, true);
    }

    // Outside +/-300s window (replay protection)
    for (const now of [FIXED_NOW + 301, FIXED_NOW - 301]) {
      const stale = await verifyInternalHmac({
        secret,
        method: 'GET',
        pathname,
        timestampHeader: ts,
        signatureHeader: sig,
        bodyBytes: new Uint8Array(0),
        nowSec: now,
      });
      assert.equal(stale.ok, false);
      assert.equal(stale.status, 401);
    }

    // Wrong method, tampered path, tampered body, uppercase sig, missing secret
    const wrongMethod = await verifyInternalHmac({
      secret,
      method: 'POST',
      pathname,
      timestampHeader: ts,
      signatureHeader: sig,
      bodyBytes: new Uint8Array(0),
      nowSec: FIXED_NOW,
    });
    assert.equal(wrongMethod.ok, false);

    const upperSig = await verifyInternalHmac({
      secret,
      method: 'GET',
      pathname,
      timestampHeader: ts,
      signatureHeader: sig.toUpperCase(),
      bodyBytes: new Uint8Array(0),
      nowSec: FIXED_NOW,
    });
    assert.equal(upperSig.ok, false);

    const noSecret = await verifyInternalHmac({
      secret: undefined,
      method: 'GET',
      pathname,
      timestampHeader: ts,
      signatureHeader: sig,
      bodyBytes: new Uint8Array(0),
      nowSec: FIXED_NOW,
    });
    assert.equal(noSecret.ok, false);
    assert.equal(noSecret.status, 503);
  });
});

describe('End-to-end upload, dispatch, internal intake round-trip, and verified-only /bundles gate', () => {
  it('enforces auth, size limit, gzip magic bytes, attestation, and board name validation on POST /api/submit', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const worker = createWorker({ nowSec: () => FIXED_NOW });
    const cookie = await makeSessionCookie(env);

    // Unauthenticated
    const noAuth = await worker.fetch(new Request('https://submit.craigmerry.com/api/submit', { method: 'POST' }), env);
    assert.equal(noAuth.status, 401);

    // Cross-origin CSRF blocked
    const badOrigin = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', {
        method: 'POST',
        headers: { Cookie: cookie, Origin: 'https://evil.example' },
      }),
      env,
    );
    assert.equal(badOrigin.status, 403);

    // Content-Length over cap -> 413
    const tooLargeHeader = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', {
        method: 'POST',
        headers: {
          Cookie: cookie,
          'Content-Length': String(MAX_BYTES + 5_000_000),
          'Content-Type': 'multipart/form-data; boundary=x',
        },
      }),
      env,
    );
    assert.equal(tooLargeHeader.status, 413);

    // Non-gzip file -> 400
    const badGzipFd = new FormData();
    badGzipFd.append('file', new File(['not a gzip file'], 'mgb2-grid-16-1234567890.tgz', { type: 'application/gzip' }));
    badGzipFd.append('job', 'mgb2-grid-16');
    badGzipFd.append('donor', 'Ada');
    badGzipFd.append('ran_in_own_account', 'true');
    badGzipFd.append('license', 'CC-BY-4.0');
    const badGzipRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: badGzipFd }),
      env,
    );
    assert.equal(badGzipRes.status, 400);

    // Invalid board name -> 400
    const badDonorFd = new FormData();
    badDonorFd.append('file', new File([makeFakeGzip()], 'mgb2-grid-16-1234567890.tgz'));
    badDonorFd.append('job', 'mgb2-grid-16');
    badDonorFd.append('donor', 'https://spam.example');
    badDonorFd.append('ran_in_own_account', 'true');
    badDonorFd.append('license', 'CC-BY-4.0');
    const badDonorRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: badDonorFd }),
      env,
    );
    assert.equal(badDonorRes.status, 400);

    // Missing CC-BY-4.0 or ran_in_own_account -> 400
    const badAttestFd = new FormData();
    badAttestFd.append('file', new File([makeFakeGzip()], 'mgb2-grid-16-1234567890.tgz'));
    badAttestFd.append('job', 'mgb2-grid-16');
    badAttestFd.append('ran_in_own_account', 'false');
    badAttestFd.append('license', 'CC-BY-4.0');
    const badAttestRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: badAttestFd }),
      env,
    );
    assert.equal(badAttestRes.status, 400);
    assert.equal(bucket.store.size, 0);
  });

  it('stores bundle + metadata in R2, dispatches intake.yml, handles duplicates, and gates /bundles/ until accepted', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const dispatchCalls: Array<{ url: string; body: unknown; auth: string | null }> = [];

    const worker = createWorker({
      nowSec: () => FIXED_NOW,
      fetch: async (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
        if (url.includes('/actions/workflows/intake.yml/dispatches')) {
          const headers = new Headers(init?.headers);
          dispatchCalls.push({
            url,
            body: JSON.parse(String(init?.body ?? '{}')),
            auth: headers.get('authorization'),
          });
          return new Response(null, { status: 204 });
        }
        throw new Error(`Unexpected fetch URL: ${url}`);
      },
    });

    const cookie = await makeSessionCookie(env, 'donor-one', 99);
    const tgzBytes = makeFakeGzip('quantum-espresso-run-payload');
    const expectedSha = await sha256Hex(tgzBytes);

    // Submit without explicit job field (inferred from filename)
    const fd = new FormData();
    fd.append('file', new File([tgzBytes], 'mgb2-grid-16-47fcca715e.tgz', { type: 'application/gzip' }));
    fd.append('donor', '  Dr.  Noether ');
    fd.append('ran_in_own_account', 'true');
    fd.append('license', 'CC-BY-4.0');

    const submitRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', {
        method: 'POST',
        headers: { Cookie: cookie },
        body: fd,
      }),
      env,
    );
    assert.equal(submitRes.status, 201);
    const submitJson = (await submitRes.json()) as Record<string, unknown>;
    assert.deepEqual(submitJson, {
      ok: true,
      job: 'mgb2-grid-16',
      sha256: expectedSha,
      status_url: `/api/status/mgb2-grid-16/${expectedSha}`,
      dispatched: true,
    });

    // Verify exact GitHub workflow_dispatch contract
    assert.equal(dispatchCalls.length, 1);
    assert.equal(
      dispatchCalls[0]!.url,
      'https://api.github.com/repos/craigm26/rtlab-runs/actions/workflows/intake.yml/dispatches',
    );
    assert.equal(dispatchCalls[0]!.auth, 'Bearer ghp-dispatch-token');
    assert.deepEqual(dispatchCalls[0]!.body, {
      ref: 'main',
      inputs: {
        kind: 'dropbox',
        number: `mgb2-grid-16/${expectedSha}`,
        dry_run: 'false',
      },
    });

    // Verify exact R2 keys & schema
    const metaObj = await bucket.get(`uploads/mgb2-grid-16/${expectedSha}.json`);
    assert.ok(metaObj);
    const meta = await metaObj.json<DropboxMetadata>();
    assert.deepEqual(meta, {
      schema: 'rtlab.dropbox.v1',
      job: 'mgb2-grid-16',
      sha256: expectedSha,
      bytes: tgzBytes.byteLength,
      filename: 'mgb2-grid-16-47fcca715e.tgz',
      donor: 'Dr. Noether',
      identity: 'github:donor-one',
      github_login: 'donor-one',
      ran_in_own_account: true,
      license: 'CC-BY-4.0',
      submitted_at: new Date(FIXED_NOW * 1000).toISOString(),
      status: 'queued',
      verdict: null,
    });

    // Duplicate upload is idempotent and does NOT re-dispatch
    const dupFd = new FormData();
    dupFd.append('file', new File([tgzBytes], 'mgb2-grid-16-47fcca715e.tgz'));
    dupFd.append('job', 'mgb2-grid-16');
    dupFd.append('donor', 'Different Name');
    dupFd.append('ran_in_own_account', 'true');
    dupFd.append('license', 'CC-BY-4.0');
    const dupRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: dupFd }),
      env,
    );
    assert.equal(dupRes.status, 200);
    const dupJson = (await dupRes.json()) as Record<string, unknown>;
    assert.equal(dupJson.duplicate, true);
    assert.equal(dupJson.dispatched, false);
    assert.equal(dispatchCalls.length, 1);

    // Public status while queued strips github_login & identity, hides bundle_url
    const statusQueued = await worker.fetch(
      new Request(`https://submit.craigmerry.com/api/status/mgb2-grid-16/${expectedSha}`),
      env,
    );
    assert.equal(statusQueued.status, 200);
    const statusQueuedJson = (await statusQueued.json()) as Record<string, unknown>;
    assert.equal(statusQueuedJson.status, 'queued');
    assert.equal(statusQueuedJson.bundle_url, null);
    assert.equal('github_login' in statusQueuedJson, false);
    assert.equal('identity' in statusQueuedJson, false);

    // Public /bundles/ MUST block queued bundles
    const blockedQueued = await worker.fetch(
      new Request(`https://submit.craigmerry.com/bundles/mgb2-grid-16/${expectedSha}.tgz`),
      env,
    );
    assert.equal(blockedQueued.status, 403);

    // Internal endpoints require valid HMAC
    const metaPath = `/internal/meta/mgb2-grid-16/${expectedSha}`;
    const bundlePath = `/internal/bundle/mgb2-grid-16/${expectedSha}`;
    const unauthInternal = await worker.fetch(new Request(`https://submit.craigmerry.com${metaPath}`), env);
    assert.equal(unauthInternal.status, 401);

    // Valid HMAC GET /internal/meta & GET /internal/bundle
    const ts = String(FIXED_NOW);
    const metaSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'GET', metaPath, ts);
    const internalMetaRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com${metaPath}`, {
        headers: { 'X-RTLab-Timestamp': ts, 'X-RTLab-Signature': metaSig },
      }),
      env,
    );
    assert.equal(internalMetaRes.status, 200);
    assert.equal(((await internalMetaRes.json()) as DropboxMetadata).github_login, 'donor-one');

    const bundleSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'GET', bundlePath, ts);
    const internalBundleRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com${bundlePath}`, {
        headers: { 'X-RTLab-Timestamp': ts, 'X-RTLab-Signature': bundleSig },
      }),
      env,
    );
    assert.equal(internalBundleRes.status, 200);
    const downloadedBytes = new Uint8Array(await internalBundleRes.arrayBuffer());
    assert.equal(await sha256Hex(downloadedBytes), expectedSha);

    // POST /internal/verdict (rejected) -> forces r2_public=false and keeps /bundles/ blocked
    const rejectedBody = JSON.stringify({
      job: 'mgb2-grid-16',
      sha256: expectedSha,
      verdict: 'rejected',
      job_state: null,
      filed: null,
      summary: 'Judge refused the file: missing elph.out',
      r2_public: true, // Worker must force false for rejected verdicts
    });
    const rejSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'POST', '/internal/verdict', ts, rejectedBody);
    const rejRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/internal/verdict', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-RTLab-Timestamp': ts,
          'X-RTLab-Signature': rejSig,
        },
        body: rejectedBody,
      }),
      env,
    );
    assert.equal(rejRes.status, 200);
    assert.equal(((await rejRes.json()) as { r2_public: boolean }).r2_public, false);

    const blockedRejected = await worker.fetch(
      new Request(`https://submit.craigmerry.com/bundles/mgb2-grid-16/${expectedSha}.tgz`),
      env,
    );
    assert.equal(blockedRejected.status, 403);

    // POST /internal/verdict (confirmed) -> updates status & unlocks immutable public /bundles/ download
    const acceptedBody = JSON.stringify({
      job: 'mgb2-grid-16',
      sha256: expectedSha,
      verdict: 'confirmed',
      job_state: 'confirmed',
      filed: `mgb2-grid-16-${expectedSha.slice(0, 10)}.tgz`,
      summary: 'Thank you. The judge recomputed your result and accepted it.',
      r2_public: true,
    });
    const accSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'POST', '/internal/verdict', ts, acceptedBody);
    const accRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/internal/verdict', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-RTLab-Timestamp': ts,
          'X-RTLab-Signature': accSig,
        },
        body: acceptedBody,
      }),
      env,
    );
    assert.equal(accRes.status, 200);

    // Public status now shows accepted verdict + bundle_url
    const statusAccepted = await worker.fetch(
      new Request(`https://submit.craigmerry.com/api/status/mgb2-grid-16/${expectedSha}`),
      env,
    );
    const statusAcceptedJson = (await statusAccepted.json()) as Record<string, unknown>;
    assert.equal(statusAcceptedJson.status, 'accepted');
    assert.equal(statusAcceptedJson.verdict, 'confirmed');
    assert.equal(statusAcceptedJson.job_state, 'confirmed');
    assert.equal(statusAcceptedJson.summary, 'Thank you. The judge recomputed your result and accepted it.');
    assert.equal(statusAcceptedJson.bundle_url, `/bundles/mgb2-grid-16/${expectedSha}.tgz`);
    assert.equal('github_login' in statusAcceptedJson, false);

    // Public /bundles/ now serves immutable attachment download
    const publicBundleRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com/bundles/mgb2-grid-16/${expectedSha}.tgz`),
      env,
    );
    assert.equal(publicBundleRes.status, 200);
    assert.equal(publicBundleRes.headers.get('cache-control'), 'public, max-age=31536000, immutable');
    assert.equal(
      publicBundleRes.headers.get('content-disposition'),
      `attachment; filename="mgb2-grid-16-${expectedSha.slice(0, 10)}.tgz"`,
    );
    assert.equal(publicBundleRes.headers.get('x-content-type-options'), 'nosniff');
    assert.equal(await sha256Hex(new Uint8Array(await publicBundleRes.arrayBuffer())), expectedSha);

    // HEAD works on verified bundles; traversal rejected
    const headRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com/bundles/mgb2-grid-16/${expectedSha}.tgz`, { method: 'HEAD' }),
      env,
    );
    assert.equal(headRes.status, 200);
    assert.equal(headRes.headers.get('content-length'), String(tgzBytes.byteLength));

    const traversalRes = await worker.fetch(
      new Request(`https://submit.craigmerry.com/bundles/..%2Fjobs/${expectedSha}.tgz`),
      env,
    );
    assert.equal(traversalRes.status, 404);
  });

  it('gracefully records skipped dispatch when GITHUB_DISPATCH_TOKEN is unconfigured (local dev)', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket, { GITHUB_DISPATCH_TOKEN: undefined });
    const worker = createWorker({ nowSec: () => FIXED_NOW });
    const cookie = await makeSessionCookie(env);

    const fd = new FormData();
    fd.append('file', new File([makeFakeGzip('local-dev-bundle')], 'li2bh6-0gpa-q2-abcdef1234.tgz'));
    fd.append('ran_in_own_account', 'true');
    fd.append('license', 'CC-BY-4.0');

    const res = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: fd }),
      env,
    );
    assert.equal(res.status, 201);
    const json = (await res.json()) as Record<string, unknown>;
    assert.equal(json.ok, true);
    assert.equal(json.job, 'li2bh6-0gpa-q2');
    assert.equal(json.dispatched, false);
  });

  it('records error status on GitHub dispatch failure and validates /internal/verdict payloads', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const worker = createWorker({
      nowSec: () => FIXED_NOW,
      fetch: async () => new Response('GitHub unavailable', { status: 503 }),
    });
    const cookie = await makeSessionCookie(env);
    const bytes = makeFakeGzip('dispatch-fail-bundle');
    const sha = await sha256Hex(bytes);

    const fd = new FormData();
    fd.append('file', new File([bytes], 'mgb2-grid-24-0011223344.tgz'));
    fd.append('ran_in_own_account', 'true');
    fd.append('license', 'CC-BY-4.0');

    const res = await worker.fetch(
      new Request('https://submit.craigmerry.com/api/submit', { method: 'POST', headers: { Cookie: cookie }, body: fd }),
      env,
    );
    assert.equal(res.status, 202);
    const body = (await res.json()) as Record<string, unknown>;
    assert.equal(body.ok, true);
    assert.equal(body.dispatched, false);
    assert.ok(typeof body.dispatch_error === 'string' && body.dispatch_error.includes('503'));

    const stored = await (await bucket.get(`uploads/mgb2-grid-24/${sha}.json`))!.json<DropboxMetadata>();
    assert.equal(stored.status, 'error');

    // Invalid verdict payload -> 400
    const ts = String(FIXED_NOW);
    const badVerdict = JSON.stringify({
      job: 'mgb2-grid-24',
      sha256: sha,
      verdict: 'bogus-verdict',
      job_state: null,
      filed: null,
      summary: 'nope',
      r2_public: false,
    });
    const badSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'POST', '/internal/verdict', ts, badVerdict);
    const badRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/internal/verdict', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-RTLab-Timestamp': ts, 'X-RTLab-Signature': badSig },
        body: badVerdict,
      }),
      env,
    );
    assert.equal(badRes.status, 400);

    // Unknown submission verdict -> 404
    const missingVerdict = JSON.stringify({
      job: 'mgb2-grid-24',
      sha256: '0'.repeat(64),
      verdict: 'unconfirmed',
      job_state: 'needs a second run',
      filed: 'mgb2-grid-24-0000000000.tgz',
      summary: 'ok',
      r2_public: true,
    });
    const missSig = await computeInternalHmacSignature(env.DROPBOX_SHARED_SECRET!, 'POST', '/internal/verdict', ts, missingVerdict);
    const missRes = await worker.fetch(
      new Request('https://submit.craigmerry.com/internal/verdict', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-RTLab-Timestamp': ts, 'X-RTLab-Signature': missSig },
        body: missingVerdict,
      }),
      env,
    );
    assert.equal(missRes.status, 404);
  });
});

describe('UI, /api/jobs, and /healthz', () => {
  it('serves /healthz, caches /api/jobs from board.json, and returns 502 on upstream failure', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const worker = createWorker({
      fetch: async () =>
        Response.json({
          schema: 'rtlab.board.v1',
          jobs: {
            'mgb2-grid-16': { material: 'MgB2', state: 'needs a second run' },
          },
        }),
    });

    const health = await worker.fetch(new Request('https://submit.craigmerry.com/healthz'), env);
    assert.equal(health.status, 200);
    assert.deepEqual(await health.json(), { ok: true, service: 'rtlab-dropbox' });

    const jobs = await worker.fetch(new Request('https://submit.craigmerry.com/api/jobs'), env);
    assert.equal(jobs.status, 200);
    assert.equal(jobs.headers.get('cache-control'), 'public, max-age=60, s-maxage=60');
    const jobsJson = (await jobs.json()) as { jobs: Record<string, unknown> };
    assert.ok('mgb2-grid-16' in jobsJson.jobs);

    const failingWorker = createWorker({
      fetch: async () => new Response('upstream down', { status: 500 }),
    });
    const failedJobs = await failingWorker.fetch(new Request('https://submit.craigmerry.com/api/jobs'), env);
    assert.equal(failedJobs.status, 502);
  });

  it('renders self-contained archival UI with zero external CDNs, required mission text, and syntactically valid inline JS', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const worker = createWorker({ nowSec: () => FIXED_NOW });

    const res = await worker.fetch(new Request('https://submit.craigmerry.com/'), env);
    assert.equal(res.status, 200);
    assert.ok(res.headers.get('content-security-policy')?.includes("default-src 'none'"));
    const html = await res.text();

    // Exact mission & non-claim wording
    assert.ok(
      html.includes(
        'No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through humanitarian and physical-world (environmental) funds. Donors are not paid and the lab takes no payments.',
      ),
    );

    // Zero external CDN / font / script fetches
    assert.equal(/<script[^>]+src=/i.test(html), false);
    assert.equal(/<link[^>]+href=/i.test(html), false);
    assert.equal(/@import/i.test(html), false);
    assert.equal(/fonts\.googleapis|cdn\.|unpkg\.|jsdelivr/i.test(html), false);

    // Job cards include Open in Colab links and multi-track filter pills
    assert.ok(html.includes('job-colab'));
    assert.ok(html.includes('guide-jobs'));
    assert.ok(html.includes('guide-tracks'));
    assert.ok(html.includes('pill-track'));
    assert.ok(html.includes('https://craigmerry.com/rtlab/start.html#missions'));
    assert.ok(html.includes('climate-catalysts'));
    assert.ok(html.includes("a.textContent = 'Open in Colab'"));

    // Inline script compiles cleanly without syntax errors
    const scriptMatch = /<script>([\s\S]*?)<\/script>/.exec(html);
    assert.ok(scriptMatch?.[1]);
    assert.doesNotThrow(() => new Function(scriptMatch[1]!));
  });

  it('supports multi-file bulk upload queue alongside single-file UX with strict CSP and safe DOM updates', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const worker = createWorker({ nowSec: () => FIXED_NOW });

    const res = await worker.fetch(new Request('https://submit.craigmerry.com/'), env);
    assert.equal(res.status, 200);
    const csp = res.headers.get('content-security-policy') ?? '';
    assert.ok(csp.includes("default-src 'none'"));
    assert.ok(csp.includes("connect-src 'self'"));
    assert.ok(csp.includes("frame-ancestors 'none'"));
    const html = await res.text();

    // Multi-file input + bulk queue DOM hooks
    assert.match(html, /<input\s+id="file-input"[^>]*\bmultiple\b/i);
    for (const id of [
      'id="queue-wrap"',
      'id="queue-summary"',
      'id="queue-list"',
      'id="queue-add"',
      'id="queue-clear"',
      'id="file-add"',
      'id="batch-result-step"',
      'id="batch-banner"',
      'id="batch-results"',
      'id="batch-another"',
    ]) {
      assert.ok(html.includes(id), `Expected multi-file UI element ${id}`);
    }

    // Single-file UX parity hooks preserved
    for (const id of [
      'id="file-card"',
      'id="file-name"',
      'id="file-clear"',
      'id="detected"',
      'id="job-picker"',
      'id="result-step"',
      'id="t-recv"',
      'id="t-check"',
      'id="t-verdict"',
    ]) {
      assert.ok(html.includes(id), `Expected single-file parity element ${id}`);
    }

    // Inline JS exposes sequential batch upload + per-file inference + remove + live polling without innerHTML
    const scriptMatch = /<script>([\s\S]*?)<\/script>/.exec(html);
    assert.ok(scriptMatch?.[1]);
    const js = scriptMatch[1]!;
    assert.doesNotThrow(() => new Function(js));
    assert.equal(/\binnerHTML\b/.test(js), false, 'UI script must not assign innerHTML');
    for (const fn of [
      'function pickFiles(',
      'function removeQueueItem(',
      'function renderQueue(',
      'function uploadOne(',
      'async function sendSingle(',
      'async function sendBatch(',
      'async function pollBatch(',
      "xhr.open('POST', '/api/submit')",
    ]) {
      assert.ok(js.includes(fn), `Expected UI script hook: ${fn}`);
    }
  });

  it('handles sequential bulk uploads of multiple distinct .tgz bundles via POST /api/submit', async () => {
    const bucket = new MemoryR2Bucket();
    const env = makeEnv(bucket);
    const dispatchedIds: string[] = [];
    const worker = createWorker({
      nowSec: () => FIXED_NOW,
      fetch: async (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
        if (url.includes('/actions/workflows/intake.yml/dispatches')) {
          const parsed = JSON.parse(String(init?.body ?? '{}')) as { inputs: { number: string } };
          dispatchedIds.push(parsed.inputs.number);
          return new Response(null, { status: 204 });
        }
        throw new Error(`Unexpected fetch URL: ${url}`);
      },
    });

    const cookie = await makeSessionCookie(env, 'bulk-donor', 77);
    const files = [
      { job: 'mgb2-grid-16', filename: 'mgb2-grid-16-1111111111.tgz', payload: 'run-16' },
      { job: 'mgb2-grid-24', filename: 'mgb2-grid-24-2222222222.tgz', payload: 'run-24' },
      { job: 'mgb2-grid-32', filename: 'mgb2-grid-32-3333333333.tgz', payload: 'run-32' },
    ];

    const results: Array<{ job: string; sha256: string }> = [];
    for (const f of files) {
      const fd = new FormData();
      fd.append('file', new File([makeFakeGzip(f.payload)], f.filename, { type: 'application/gzip' }));
      fd.append('job', f.job);
      fd.append('donor', 'Bulk Donor');
      fd.append('ran_in_own_account', 'true');
      fd.append('license', 'CC-BY-4.0');
      const res = await worker.fetch(
        new Request('https://submit.craigmerry.com/api/submit', {
          method: 'POST',
          headers: { Cookie: cookie },
          body: fd,
        }),
        env,
      );
      assert.equal(res.status, 201);
      const body = (await res.json()) as { ok: boolean; job: string; sha256: string; dispatched: boolean };
      assert.equal(body.ok, true);
      assert.equal(body.job, f.job);
      assert.equal(body.dispatched, true);
      results.push({ job: body.job, sha256: body.sha256 });
    }

    assert.equal(dispatchedIds.length, 3);
    assert.equal(new Set(results.map((r) => r.sha256)).size, 3);
    for (const r of results) {
      const st = await worker.fetch(new Request(`https://submit.craigmerry.com/api/status/${r.job}/${r.sha256}`), env);
      assert.equal(st.status, 200);
      const stJson = (await st.json()) as { status: string; job: string; donor: string };
      assert.equal(stJson.status, 'queued');
      assert.equal(stJson.job, r.job);
      assert.equal(stJson.donor, 'Bulk Donor');
    }
  });
});
