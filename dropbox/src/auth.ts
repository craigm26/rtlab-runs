/**
 * GitHub OAuth 2.0 + HMAC-SHA256 signed session cookie handling.
 *
 * Security invariants:
 * - OAuth CSRF state is a 192-bit random nonce bound to an HMAC-signed cookie
 *   (`rtlab_oauth_state`, HttpOnly; Secure; SameSite=Lax; 10 min TTL).
 * - Session cookie (`rtlab_session`) stores ONLY `{ login, id, exp }`, signed
 *   with HMAC-SHA256 using `SESSION_SECRET` and verified in constant time.
 * - GitHub OAuth access tokens are used once in memory to call `/user` and are
 *   NEVER persisted in cookies, R2, or logs.
 */

import {
  GITHUB_LOGIN_RE,
  hmacSha256Bytes,
  timingSafeEqualBytes,
  type Env,
  type FetchLike,
} from './validation.ts';

export const SESSION_COOKIE = 'rtlab_session';
export const OAUTH_STATE_COOKIE = 'rtlab_oauth_state';
export const SESSION_TTL_SECONDS = 60 * 60 * 24 * 7; // 7 days
export const OAUTH_STATE_TTL_SECONDS = 60 * 10; // 10 minutes

const SESSION_DOMAIN_PREFIX = 'rtlab.session.v1.';
const OAUTH_STATE_DOMAIN_PREFIX = 'rtlab.oauth-state.v1.';

export interface SessionPayload {
  login: string;
  id: number;
  exp: number;
}

interface OAuthStatePayload {
  nonce: string;
  exp: number;
}

const encoder = new TextEncoder();
const decoder = new TextDecoder();

export function base64UrlEncode(bytes: Uint8Array): string {
  let binary = '';
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]!);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

export function base64UrlDecode(input: string): Uint8Array | null {
  if (!/^[A-Za-z0-9_-]+$/.test(input)) {
    return null;
  }
  const padLen = (4 - (input.length % 4)) % 4;
  const b64 = input.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat(padLen);
  try {
    const binary = atob(b64);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      out[i] = binary.charCodeAt(i);
    }
    return out;
  } catch {
    return null;
  }
}

export function parseCookies(cookieHeader: string | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!cookieHeader) return out;
  for (const part of cookieHeader.split(';')) {
    const idx = part.indexOf('=');
    if (idx <= 0) continue;
    const name = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    if (name) {
      out[name] = val;
    }
  }
  return out;
}

export function buildCookie(name: string, value: string, maxAge: number): string {
  return `${name}=${value}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;
}

export function clearCookie(name: string): string {
  return `${name}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax`;
}

async function signStructuredPayload(domainPrefix: string, payload: unknown, secret: string): Promise<string> {
  const payloadB64 = base64UrlEncode(encoder.encode(JSON.stringify(payload)));
  const mac = await hmacSha256Bytes(secret, `${domainPrefix}${payloadB64}`);
  return `${payloadB64}.${base64UrlEncode(mac)}`;
}

async function verifyStructuredPayload<T>(
  domainPrefix: string,
  token: string | undefined,
  secret: string | undefined,
): Promise<T | null> {
  if (!token || !secret) return null;
  const parts = token.split('.');
  if (parts.length !== 2) return null;
  const [payloadB64, sigB64] = parts;
  if (!payloadB64 || !sigB64) return null;

  const receivedSig = base64UrlDecode(sigB64);
  if (!receivedSig || receivedSig.byteLength !== 32) {
    return null;
  }
  const expectedSig = await hmacSha256Bytes(secret, `${domainPrefix}${payloadB64}`);
  if (!timingSafeEqualBytes(expectedSig, receivedSig)) {
    return null;
  }
  const payloadBytes = base64UrlDecode(payloadB64);
  if (!payloadBytes) return null;
  try {
    return JSON.parse(decoder.decode(payloadBytes)) as T;
  } catch {
    return null;
  }
}

export async function signSessionToken(session: SessionPayload, secret: string): Promise<string> {
  // Explicitly pick ONLY { login, id, exp } so access tokens can never leak into cookies.
  const minimal: SessionPayload = {
    login: session.login,
    id: session.id,
    exp: session.exp,
  };
  return signStructuredPayload(SESSION_DOMAIN_PREFIX, minimal, secret);
}

export async function verifySessionToken(
  token: string | undefined,
  secret: string | undefined,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<SessionPayload | null> {
  const parsed = await verifyStructuredPayload<Record<string, unknown>>(SESSION_DOMAIN_PREFIX, token, secret);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return null;
  }
  const { login, id, exp } = parsed;
  if (typeof login !== 'string' || !GITHUB_LOGIN_RE.test(login)) {
    return null;
  }
  if (typeof id !== 'number' || !Number.isInteger(id) || id <= 0) {
    return null;
  }
  if (typeof exp !== 'number' || !Number.isFinite(exp) || exp <= nowSec) {
    return null;
  }
  return { login, id, exp };
}

export async function createOAuthState(
  secret: string,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<{ state: string; cookieValue: string }> {
  const randomBytes = new Uint8Array(24);
  crypto.getRandomValues(randomBytes);
  const nonce = base64UrlEncode(randomBytes);
  const payload: OAuthStatePayload = {
    nonce,
    exp: nowSec + OAUTH_STATE_TTL_SECONDS,
  };
  const cookieValue = await signStructuredPayload(OAUTH_STATE_DOMAIN_PREFIX, payload, secret);
  return { state: nonce, cookieValue };
}

export async function verifyOAuthState(
  stateParam: string | null,
  cookieValue: string | undefined,
  secret: string | undefined,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<boolean> {
  if (!stateParam || !cookieValue || !secret) {
    return false;
  }
  const parsed = await verifyStructuredPayload<Record<string, unknown>>(OAUTH_STATE_DOMAIN_PREFIX, cookieValue, secret);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return false;
  }
  const { nonce, exp } = parsed;
  if (typeof nonce !== 'string' || nonce.length < 16) {
    return false;
  }
  if (typeof exp !== 'number' || !Number.isFinite(exp) || exp <= nowSec) {
    return false;
  }
  return timingSafeEqualBytes(encoder.encode(stateParam), encoder.encode(nonce));
}

export async function readSessionFromRequest(
  request: Request,
  env: Env,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<SessionPayload | null> {
  const cookies = parseCookies(request.headers.get('cookie'));
  return verifySessionToken(cookies[SESSION_COOKIE], env.SESSION_SECRET, nowSec);
}

export function resolvePublicOrigin(request: Request, env: Env): string {
  const reqUrl = new URL(request.url);
  if (reqUrl.hostname === '127.0.0.1' || reqUrl.hostname === 'localhost') {
    return reqUrl.origin;
  }
  if (env.PUBLIC_BASE_URL) {
    try {
      return new URL(env.PUBLIC_BASE_URL).origin;
    } catch {
      // fall through to request origin
    }
  }
  return reqUrl.origin;
}

export function isAllowedOrigin(request: Request, env: Env): boolean {
  const origin = request.headers.get('origin');
  if (!origin) return true;
  const reqOrigin = new URL(request.url).origin;
  if (origin === reqOrigin) return true;
  if (env.PUBLIC_BASE_URL) {
    try {
      if (origin === new URL(env.PUBLIC_BASE_URL).origin) return true;
    } catch {
      // ignore invalid config
    }
  }
  return false;
}

export async function handleAuthLogin(
  request: Request,
  env: Env,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<Response> {
  if (!env.GITHUB_CLIENT_ID || !env.SESSION_SECRET) {
    return Response.json(
      { ok: false, error: 'GitHub OAuth is not configured on this worker' },
      { status: 503, headers: { 'Cache-Control': 'no-store' } },
    );
  }
  const { state, cookieValue } = await createOAuthState(env.SESSION_SECRET, nowSec);
  const redirectUri = `${resolvePublicOrigin(request, env)}/auth/callback`;
  const authUrl = new URL('https://github.com/login/oauth/authorize');
  authUrl.searchParams.set('client_id', env.GITHUB_CLIENT_ID);
  authUrl.searchParams.set('redirect_uri', redirectUri);
  authUrl.searchParams.set('state', state);
  authUrl.searchParams.set('scope', 'read:user');

  const headers = new Headers({
    Location: authUrl.toString(),
    'Cache-Control': 'no-store',
  });
  headers.append('Set-Cookie', buildCookie(OAUTH_STATE_COOKIE, cookieValue, OAUTH_STATE_TTL_SECONDS));
  return new Response(null, { status: 302, headers });
}

export async function handleAuthCallback(
  request: Request,
  env: Env,
  fetchImpl: FetchLike = fetch,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<Response> {
  const clearStateHeader = clearCookie(OAUTH_STATE_COOKIE);

  if (!env.GITHUB_CLIENT_ID || !env.GITHUB_CLIENT_SECRET || !env.SESSION_SECRET) {
    return Response.json(
      { ok: false, error: 'GitHub OAuth is not configured on this worker' },
      {
        status: 503,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const url = new URL(request.url);
  const oauthError = url.searchParams.get('error');
  if (oauthError) {
    return Response.json(
      { ok: false, error: `GitHub sign-in cancelled or denied (${oauthError.slice(0, 64)})` },
      {
        status: 400,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const code = url.searchParams.get('code')?.trim() ?? '';
  const state = url.searchParams.get('state');
  const cookies = parseCookies(request.headers.get('cookie'));
  const validState = await verifyOAuthState(state, cookies[OAUTH_STATE_COOKIE], env.SESSION_SECRET, nowSec);

  if (!code || !validState) {
    return Response.json(
      { ok: false, error: 'Invalid or expired OAuth CSRF state' },
      {
        status: 400,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const redirectUri = `${resolvePublicOrigin(request, env)}/auth/callback`;
  const tokenResp = await fetchImpl('https://github.com/login/oauth/access_token', {
    method: 'POST',
    headers: {
      Accept: 'application/json',
      'Content-Type': 'application/json',
      'User-Agent': 'rtlab-dropbox',
    },
    body: JSON.stringify({
      client_id: env.GITHUB_CLIENT_ID,
      client_secret: env.GITHUB_CLIENT_SECRET,
      code,
      redirect_uri: redirectUri,
    }),
  });

  if (!tokenResp.ok) {
    return Response.json(
      { ok: false, error: 'Failed to exchange GitHub authorization code' },
      {
        status: 502,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const tokenData = (await tokenResp.json()) as { access_token?: unknown; error?: unknown };
  if (typeof tokenData.access_token !== 'string' || !tokenData.access_token) {
    return Response.json(
      { ok: false, error: 'GitHub did not return an access token' },
      {
        status: 400,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  // Use the access token once in memory to fetch identity; never persist it.
  const userResp = await fetchImpl('https://api.github.com/user', {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${tokenData.access_token}`,
      Accept: 'application/vnd.github+json',
      'User-Agent': 'rtlab-dropbox',
      'X-GitHub-Api-Version': '2022-11-28',
    },
  });

  if (!userResp.ok) {
    return Response.json(
      { ok: false, error: 'Failed to verify GitHub identity' },
      {
        status: 502,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const user = (await userResp.json()) as { login?: unknown; id?: unknown };
  if (
    typeof user.login !== 'string' ||
    !GITHUB_LOGIN_RE.test(user.login) ||
    typeof user.id !== 'number' ||
    !Number.isInteger(user.id) ||
    user.id <= 0
  ) {
    return Response.json(
      { ok: false, error: 'GitHub returned an invalid account profile' },
      {
        status: 502,
        headers: { 'Cache-Control': 'no-store', 'Set-Cookie': clearStateHeader },
      },
    );
  }

  const exp = nowSec + SESSION_TTL_SECONDS;
  const sessionToken = await signSessionToken({ login: user.login, id: user.id, exp }, env.SESSION_SECRET);

  const headers = new Headers({
    Location: '/',
    'Cache-Control': 'no-store',
  });
  headers.append('Set-Cookie', clearStateHeader);
  headers.append('Set-Cookie', buildCookie(SESSION_COOKIE, sessionToken, SESSION_TTL_SECONDS));
  return new Response(null, { status: 302, headers });
}

export async function handleAuthLogout(request: Request, env: Env): Promise<Response> {
  if (!isAllowedOrigin(request, env)) {
    return Response.json({ ok: false, error: 'Cross-origin request rejected' }, { status: 403 });
  }
  const headers = new Headers({
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  headers.append('Set-Cookie', clearCookie(SESSION_COOKIE));
  headers.append('Set-Cookie', clearCookie(OAUTH_STATE_COOKIE));
  return new Response(JSON.stringify({ ok: true }), { status: 200, headers });
}

export async function handleApiMe(
  request: Request,
  env: Env,
  nowSec: number = Math.floor(Date.now() / 1000),
): Promise<Response> {
  const session = await readSessionFromRequest(request, env, nowSec);
  if (!session) {
    return Response.json({ authenticated: false }, { status: 200, headers: { 'Cache-Control': 'no-store' } });
  }
  return Response.json(
    {
      authenticated: true,
      login: session.login,
      id: session.id,
      exp: session.exp,
    },
    { status: 200, headers: { 'Cache-Control': 'no-store' } },
  );
}
