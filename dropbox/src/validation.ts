/**
 * Shared validation, R2 key helpers, and internal HMAC-SHA256 authentication
 * for the RT Lab Cloudflare Worker + R2 dropbox.
 *
 * Contract parity with intake.py & judge.py in craigm26/rtlab-runs:
 * - MAX_BYTES = 40_000_000 (judge.MAX_ALL)
 * - Job id: ^[a-z0-9-]{3,40}$
 * - SHA-256: ^[0-9a-f]{64}$
 * - GitHub login: ^[A-Za-z0-9-]{1,39}$
 * - Board name: exact intake.board_name plain-text rule (<= 40 chars, no URLs/@/markup)
 * - Internal HMAC canonical string: `${METHOD}\n${PATHNAME}\n${TIMESTAMP}\n${BODY_SHA256_HEX}`
 *   headers: X-RTLab-Timestamp (Unix epoch seconds, within +/-300s), X-RTLab-Signature (lowercase hex)
 */

export const MAX_BYTES = 40_000_000;
export const BOARD_NAME_MAX_LEN = 40;
export const HMAC_MAX_SKEW_SECONDS = 300;
export const EMPTY_SHA256_HEX = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';

export const JOB_ID_RE = /^[a-z0-9-]{3,40}$/;
export const SHA256_RE = /^[0-9a-f]{64}$/;
export const DROPBOX_ID_RE = /^([a-z0-9-]{3,40})\/([0-9a-f]{64})$/;
export const GITHUB_LOGIN_RE = /^[A-Za-z0-9-]{1,39}$/;
export const GITHUB_REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
export const BOARD_NAME_FORBIDDEN_RE = /https?:|www\.|@|[<>\[\]()`*_#|\\]/;
export const FILED_NAME_RE = /^[\w.-]{1,120}$/;
export const TIMESTAMP_RE = /^\d{1,12}$/;

export type DropboxStatus = 'queued' | 'accepted' | 'rejected' | 'error';

export type VerdictLabel =
  | 'unconfirmed'
  | 'confirmed'
  | 'unstable'
  | 'confirmed unstable'
  | 'rejected'
  | 'disputed';

export const ALLOWED_VERDICTS: ReadonlySet<VerdictLabel> = new Set([
  'unconfirmed',
  'confirmed',
  'unstable',
  'confirmed unstable',
  'rejected',
  'disputed',
]);

export const ACCEPTED_VERDICTS: ReadonlySet<VerdictLabel> = new Set([
  'unconfirmed',
  'confirmed',
  'unstable',
  'confirmed unstable',
  'disputed',
]);

export interface DropboxVerdictRecord {
  verdict: VerdictLabel;
  job_state: string | null;
  filed: string | null;
  summary: string;
  r2_public: boolean;
  updated_at: string;
}

export interface DropboxMetadata {
  schema: 'rtlab.dropbox.v1';
  job: string;
  sha256: string;
  bytes: number;
  filename: string;
  donor: string;
  identity: string;
  github_login: string;
  ran_in_own_account: true;
  license: 'CC-BY-4.0';
  submitted_at: string;
  status: DropboxStatus;
  verdict: DropboxVerdictRecord | null;
}

export interface VerdictPayload {
  job: string;
  sha256: string;
  verdict: VerdictLabel;
  job_state: string | null;
  filed: string | null;
  summary: string;
  r2_public: boolean;
}

export interface DropboxR2HTTPMetadata {
  contentType?: string;
  contentDisposition?: string;
  contentEncoding?: string;
  contentLanguage?: string;
  cacheControl?: string;
  cacheExpiry?: Date;
}

export interface DropboxR2PutOptions {
  httpMetadata?: DropboxR2HTTPMetadata | Headers;
  customMetadata?: Record<string, string>;
  sha256?: ArrayBuffer | string;
}

export interface DropboxR2Object {
  key: string;
  size: number;
  etag?: string;
  httpEtag?: string;
  httpMetadata?: DropboxR2HTTPMetadata;
  customMetadata?: Record<string, string>;
}

export interface DropboxR2ObjectBody extends DropboxR2Object {
  body: ReadableStream;
  arrayBuffer(): Promise<ArrayBuffer>;
  text(): Promise<string>;
  json<T = unknown>(): Promise<T>;
}

export interface DropboxR2Bucket {
  head(key: string): Promise<DropboxR2Object | null>;
  get(key: string): Promise<DropboxR2ObjectBody | null>;
  put(
    key: string,
    value: ReadableStream | ArrayBuffer | ArrayBufferView | string | null | Blob,
    options?: DropboxR2PutOptions,
  ): Promise<DropboxR2Object | null>;
}

export interface DropboxExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
  passThroughOnException?(): void;
}

export type FetchLike = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;

export interface Env {
  RTLAB_BUNDLES: DropboxR2Bucket;
  GITHUB_REPO?: string;
  PUBLIC_BASE_URL?: string;
  BOARD_JSON_URL?: string;
  GITHUB_CLIENT_ID?: string;
  GITHUB_CLIENT_SECRET?: string;
  SESSION_SECRET?: string;
  GITHUB_DISPATCH_TOKEN?: string;
  DROPBOX_SHARED_SECRET?: string;
}

export class ValidationError extends Error {
  readonly status: number;

  constructor(message: string, status = 400) {
    super(message);
    this.name = 'ValidationError';
    this.status = status;
  }
}

const encoder = new TextEncoder();

export function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  if (bytes.buffer instanceof ArrayBuffer && bytes.byteOffset === 0 && bytes.byteLength === bytes.buffer.byteLength) {
    return bytes.buffer;
  }
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}

export function bytesToHex(bytes: Uint8Array): string {
  let out = '';
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i]!.toString(16).padStart(2, '0');
  }
  return out;
}

export function hexToBytes(hex: string): Uint8Array | null {
  if (hex.length % 2 !== 0 || !/^[0-9a-f]+$/.test(hex)) {
    return null;
  }
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

/**
 * Constant-time byte slice comparison. Uses Cloudflare Workers' native
 * crypto.subtle.timingSafeEqual when available, falling back to a constant-time
 * bitwise XOR loop in standard WebCrypto / Node runtimes.
 */
export function timingSafeEqualBytes(a: Uint8Array, b: Uint8Array): boolean {
  if (a.byteLength !== b.byteLength) {
    return false;
  }
  const subtle = crypto.subtle as typeof crypto.subtle & {
    timingSafeEqual?: (left: ArrayBufferView | ArrayBuffer, right: ArrayBufferView | ArrayBuffer) => boolean;
  };
  if (typeof subtle.timingSafeEqual === 'function') {
    return subtle.timingSafeEqual(a, b);
  }
  let diff = 0;
  for (let i = 0; i < a.byteLength; i++) {
    diff |= a[i]! ^ b[i]!;
  }
  return diff === 0;
}

export async function sha256Hex(data: Uint8Array | ArrayBuffer | string): Promise<string> {
  const buf =
    typeof data === 'string'
      ? toArrayBuffer(encoder.encode(data))
      : data instanceof Uint8Array
        ? toArrayBuffer(data)
        : data;
  const digest = await crypto.subtle.digest('SHA-256', buf);
  return bytesToHex(new Uint8Array(digest));
}

export async function hmacSha256Bytes(secret: string, message: string): Promise<Uint8Array> {
  const key = await crypto.subtle.importKey(
    'raw',
    toArrayBuffer(encoder.encode(secret)),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const sig = await crypto.subtle.sign('HMAC', key, toArrayBuffer(encoder.encode(message)));
  return new Uint8Array(sig);
}

export async function hmacSha256Hex(secret: string, message: string): Promise<string> {
  return bytesToHex(await hmacSha256Bytes(secret, message));
}

export function buildInternalCanonicalString(
  method: string,
  pathname: string,
  timestamp: string,
  bodySha256Hex: string,
): string {
  return `${method.toUpperCase()}\n${pathname}\n${timestamp}\n${bodySha256Hex}`;
}

export async function computeInternalHmacSignature(
  secret: string,
  method: string,
  pathname: string,
  timestamp: string,
  body: Uint8Array | string = new Uint8Array(0),
): Promise<string> {
  const bodySha =
    typeof body === 'string'
      ? await sha256Hex(body)
      : body.byteLength === 0
        ? EMPTY_SHA256_HEX
        : await sha256Hex(body);
  const canonical = buildInternalCanonicalString(method, pathname, timestamp, bodySha);
  return hmacSha256Hex(secret, canonical);
}

export interface HmacVerifyResult {
  ok: boolean;
  status: number;
  error?: string;
}

export async function verifyInternalHmac(opts: {
  secret: string | undefined;
  method: string;
  pathname: string;
  timestampHeader: string | null;
  signatureHeader: string | null;
  bodyBytes: Uint8Array;
  nowSec?: number;
}): Promise<HmacVerifyResult> {
  if (!opts.secret) {
    return { ok: false, status: 503, error: 'DROPBOX_SHARED_SECRET is not configured' };
  }
  const tsRaw = opts.timestampHeader?.trim() ?? '';
  const sigRaw = opts.signatureHeader?.trim() ?? '';
  if (!tsRaw || !sigRaw) {
    return { ok: false, status: 401, error: 'Missing X-RTLab-Timestamp or X-RTLab-Signature header' };
  }
  if (!TIMESTAMP_RE.test(tsRaw)) {
    return { ok: false, status: 401, error: 'Invalid X-RTLab-Timestamp header' };
  }
  const ts = Number.parseInt(tsRaw, 10);
  const nowSec = opts.nowSec ?? Math.floor(Date.now() / 1000);
  if (!Number.isSafeInteger(ts) || Math.abs(nowSec - ts) > HMAC_MAX_SKEW_SECONDS) {
    return { ok: false, status: 401, error: 'Request timestamp is outside the allowed +-300s window' };
  }
  if (!SHA256_RE.test(sigRaw)) {
    return { ok: false, status: 401, error: 'Invalid X-RTLab-Signature format' };
  }
  const receivedBytes = hexToBytes(sigRaw);
  if (!receivedBytes || receivedBytes.byteLength !== 32) {
    return { ok: false, status: 401, error: 'Invalid X-RTLab-Signature format' };
  }

  const bodySha = opts.bodyBytes.byteLength === 0 ? EMPTY_SHA256_HEX : await sha256Hex(opts.bodyBytes);
  const canonical = buildInternalCanonicalString(opts.method, opts.pathname, tsRaw, bodySha);
  const expectedBytes = await hmacSha256Bytes(opts.secret, canonical);

  if (!timingSafeEqualBytes(expectedBytes, receivedBytes)) {
    return { ok: false, status: 401, error: 'Invalid HMAC signature' };
  }
  return { ok: true, status: 200 };
}

export function validateJobId(raw: unknown): string {
  if (typeof raw !== 'string') {
    throw new ValidationError('job must match ^[a-z0-9-]{3,40}$');
  }
  const job = raw.trim();
  if (!JOB_ID_RE.test(job)) {
    throw new ValidationError('job must match ^[a-z0-9-]{3,40}$');
  }
  return job;
}

export function validateSha256(raw: unknown): string {
  if (typeof raw !== 'string') {
    throw new ValidationError('sha256 must be 64 lowercase hex characters');
  }
  const sha = raw.trim();
  if (!SHA256_RE.test(sha)) {
    throw new ValidationError('sha256 must be 64 lowercase hex characters');
  }
  return sha;
}

export function parseDropboxId(raw: string): { job: string; sha256: string } | null {
  const m = DROPBOX_ID_RE.exec(raw);
  if (!m || !m[1] || !m[2]) {
    return null;
  }
  return { job: m[1], sha256: m[2] };
}

/**
 * Exact parity with intake.board_name(raw):
 * collapses whitespace, maps empty or "_No response_" to "anonymous",
 * refuses URLs, "@" mentions, markup characters, or length > 40.
 */
export function validateBoardName(raw: unknown): string {
  if (raw !== undefined && raw !== null && typeof raw !== 'string') {
    throw new ValidationError('the board name must be plain text, 40 characters or fewer, with no links or @ mentions');
  }
  const s = (raw ?? '').replace(/\s+/g, ' ').trim();
  if (!s || s === '_No response_') {
    return 'anonymous';
  }
  if (BOARD_NAME_FORBIDDEN_RE.test(s) || s.length > BOARD_NAME_MAX_LEN) {
    throw new ValidationError('the board name must be plain text, 40 characters or fewer, with no links or @ mentions');
  }
  return s;
}

export function validateUploadFilename(raw: unknown): string {
  if (typeof raw !== 'string' || !raw.trim() || raw.includes('\0')) {
    throw new ValidationError('bundle filename must end in .tgz or .tar.gz');
  }
  const base = raw.split(/[\\/]/).pop()?.trim() ?? '';
  if (!base || !/\.(?:tgz|tar\.gz)$/i.test(base)) {
    throw new ValidationError('bundle filename must end in .tgz or .tar.gz');
  }
  if (base.startsWith('.') || base.includes('..')) {
    throw new ValidationError('invalid bundle filename');
  }
  const clean = base.replace(/[^\w.-]/g, '_').slice(0, 120);
  if (!/\.(?:tgz|tar\.gz)$/i.test(clean)) {
    throw new ValidationError('bundle filename must end in .tgz or .tar.gz');
  }
  return clean;
}

/**
 * Infer job id from typical RT Lab result filenames such as:
 *   mgb2-grid-16-47fcca715e.tgz
 *   li2bh6-0gpa-q2-3558494379.tar.gz
 *   mgb2-grid-16.tgz
 */
export function inferJobFromFilename(filename: string): string | null {
  const base = filename.split(/[\\/]/).pop()?.trim() ?? '';
  if (!base) return null;
  const withHash = /^([a-z0-9-]{3,40})-[0-9a-f]{6,64}\.(?:tgz|tar\.gz)$/i.exec(base);
  if (withHash?.[1]) {
    const candidate = withHash[1].toLowerCase();
    if (JOB_ID_RE.test(candidate)) return candidate;
  }
  const plain = /^([a-z0-9-]{3,40})\.(?:tgz|tar\.gz)$/i.exec(base);
  if (plain?.[1]) {
    const candidate = plain[1].toLowerCase();
    if (JOB_ID_RE.test(candidate)) return candidate;
  }
  return null;
}

export function isGzipBytes(bytes: Uint8Array): boolean {
  return bytes.byteLength >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b;
}

export function validateVerdictPayload(raw: unknown): VerdictPayload {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new ValidationError('verdict payload must be a JSON object');
  }
  const obj = raw as Record<string, unknown>;
  const job = validateJobId(obj.job);
  const sha256 = validateSha256(obj.sha256);

  if (typeof obj.verdict !== 'string' || !ALLOWED_VERDICTS.has(obj.verdict as VerdictLabel)) {
    throw new ValidationError('invalid verdict value');
  }
  const verdict = obj.verdict as VerdictLabel;

  let jobState: string | null = null;
  if (obj.job_state !== undefined && obj.job_state !== null) {
    if (typeof obj.job_state !== 'string' || obj.job_state.length > 64) {
      throw new ValidationError('job_state must be a string (max 64 chars) or null');
    }
    jobState = obj.job_state.trim() || null;
  }

  let filed: string | null = null;
  if (obj.filed !== undefined && obj.filed !== null) {
    if (
      typeof obj.filed !== 'string' ||
      !FILED_NAME_RE.test(obj.filed) ||
      obj.filed.startsWith('.') ||
      obj.filed.includes('..')
    ) {
      throw new ValidationError('filed must be a safe filename or null');
    }
    filed = obj.filed;
  }

  if (typeof obj.summary !== 'string') {
    throw new ValidationError('summary must be a string');
  }
  const summary = obj.summary.slice(0, 4000);

  if (typeof obj.r2_public !== 'boolean') {
    throw new ValidationError('r2_public must be a boolean');
  }
  const r2Public = verdict === 'rejected' ? false : obj.r2_public;

  return {
    job,
    sha256,
    verdict,
    job_state: jobState,
    filed,
    summary,
    r2_public: r2Public,
  };
}

export function r2BundleKey(job: string, sha256: string): string {
  return `uploads/${validateJobId(job)}/${validateSha256(sha256)}.tgz`;
}

export function r2MetaKey(job: string, sha256: string): string {
  return `uploads/${validateJobId(job)}/${validateSha256(sha256)}.json`;
}

/**
 * Only allow public downloads from /bundles/<job>/<sha256>.tgz once intake.py
 * has judged, accepted, and marked the bundle publicly servable.
 */
export function isBundlePubliclyServable(meta: DropboxMetadata | null | undefined): boolean {
  if (!meta || meta.status !== 'accepted' || !meta.verdict) {
    return false;
  }
  if (!ACCEPTED_VERDICTS.has(meta.verdict.verdict)) {
    return false;
  }
  return meta.verdict.r2_public === true;
}
