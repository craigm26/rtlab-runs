# RT Lab Upload Dropbox (Cloudflare Worker + R2)

Browser upload dropbox for [RT Lab](https://craigmerry.com/rtlab/) (`submit.craigmerry.com`). Donors sign in with GitHub, drag and drop a Quantum ESPRESSO `.tgz` result bundle (up to 40 MB), and watch live judge verdicts while raw tarballs live in Cloudflare R2 (**$0 egress**) instead of bloating Git.

> **Non-claim & public-benefit mission:** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through humanitarian and physical-world (environmental) funds. Donors are not paid and the lab takes no payments.

## Architecture

1. **Donor signs in** via GitHub OAuth 2.0 (`read:user` scope only). The Worker verifies an HMAC-signed CSRF state cookie (`rtlab_oauth_state`), exchanges the code in memory, fetches `{login, id}`, discards the GitHub access token immediately, and sets an HMAC-SHA256 signed `HttpOnly; Secure; SameSite=Lax` session cookie (`rtlab_session`).
2. **Donor drops a `.tgz` bundle** on `POST /api/submit`. The Worker enforces the 40 MB (`40,000,000` byte) cap, gzip magic bytes (`0x1f 0x8b`), job id regex, `intake.board_name` plain-text rule, `ran_in_own_account === true`, and `license === "CC-BY-4.0"`, computes SHA-256 via WebCrypto, checks for duplicates, writes to R2:
   - `uploads/<job>/<sha256>.tgz`
   - `uploads/<job>/<sha256>.json` (`schema: "rtlab.dropbox.v1"`)
3. **Worker dispatches intake CI** via GitHub `workflow_dispatch` on `.github/workflows/intake.yml` with `{"ref": "main", "inputs": {"kind": "dropbox", "number": "<job>/<sha256>", "dry_run": "false"}}`.
4. **`intake.py` fetches & judges** the bundle over HMAC-SHA256 authenticated internal routes (`GET /internal/meta/<job>/<sha256>`, `GET /internal/bundle/<job>/<sha256>`), runs `judge.py` without executing anything from the bundle, files accepted runs, rebuilds `board.json`, and posts the verdict back to `POST /internal/verdict`.
5. **Verified-only public downloads:** `GET /bundles/<job>/<sha256>.tgz` refuses queued or rejected bundles (`403`) and serves immutable downloads (`Cache-Control: public, max-age=31536000, immutable`, `Content-Disposition: attachment`) only after `intake.py` marks the verdict accepted and `r2_public: true`.

## Zero-cost tier footprint

- **Cloudflare Workers Free:** 100,000 requests/day, zero external dependencies, pure WebCrypto (no `nodejs_compat` cold-start overhead).
- **Cloudflare R2 Free:** 10 GB-month storage, 1M Class A writes/month, 10M Class B reads/month, **$0 egress**.

## Step-by-step deployment setup

### 1. Local test & typecheck

Node 22.6+ / 24 runs the Worker test suite natively with zero external runtime dependencies:

```bash
cd dropbox
npm test
```

When you are ready to deploy or run Wrangler / TypeScript typechecking locally:

```bash
npm install
npm run typecheck
```

### 2. Authenticate Wrangler and create the R2 bucket

```bash
npx wrangler login
npx wrangler r2 bucket create rtlab-bundles
```

(`wrangler.jsonc` binds this bucket as `RTLAB_BUNDLES`.)

### 3. Create a GitHub OAuth App

In GitHub → **Settings → Developer settings → OAuth Apps → New OAuth App**:

- **Application name:** `RT Lab Run Dropbox`
- **Homepage URL:** `https://submit.craigmerry.com`
- **Authorization callback URL:** `https://submit.craigmerry.com/auth/callback`

Copy the generated **Client ID** and create a **Client Secret**.

### 4. Create a minimal GitHub dispatch token

Create a fine-grained Personal Access Token (PAT) restricted to:

- **Repository access:** Only select repositories → `craigm26/rtlab-runs`
- **Repository permissions:** **Actions: Read and write** (required to trigger `workflow_dispatch` on `intake.yml`; no code/contents write access needed).

### 5. Generate shared cryptographic secrets

Generate two independent 256-bit random hex secrets:

```bash
SESSION_SECRET="$(openssl rand -hex 32)"
DROPBOX_SHARED_SECRET="$(openssl rand -hex 32)"
```

Keep `DROPBOX_SHARED_SECRET` handy for Step 8 (GitHub Actions repository secret).

### 6. Provision Cloudflare Worker secrets

Never commit secrets into `wrangler.jsonc`. Set all five secrets via `wrangler secret put`:

```bash
cd dropbox
npx wrangler secret put GITHUB_CLIENT_ID
npx wrangler secret put GITHUB_CLIENT_SECRET
npx wrangler secret put SESSION_SECRET
npx wrangler secret put GITHUB_DISPATCH_TOKEN
npx wrangler secret put DROPBOX_SHARED_SECRET
```

### 7. Deploy and bind `submit.craigmerry.com`

First deploy to verify the Worker builds and runs cleanly:

```bash
npx wrangler deploy
```

Then bind the custom domain `submit.craigmerry.com`:

- **Option A (`wrangler.jsonc`):** Ensure `craigmerry.com` is an active zone in your Cloudflare account, uncomment the `routes` block in `dropbox/wrangler.jsonc`:
  ```jsonc
  "routes": [
    { "pattern": "submit.craigmerry.com", "custom_domain": true }
  ]
  ```
  and run `npx wrangler deploy` again.
- **Option B (Cloudflare Dashboard):** Workers & Pages → `rtlab-dropbox` → **Settings → Domains & Routes → Add Custom Domain** → `submit.craigmerry.com`.

Verify the live deployment:

```bash
curl -sS https://submit.craigmerry.com/healthz
# {"ok":true,"service":"rtlab-dropbox"}
```

### 8. Wire GitHub Actions repo variable and secret (`craigm26/rtlab-runs`)

Configure `craigm26/rtlab-runs` so `.github/workflows/intake.yml` can fetch bundles from and post verdicts back to your Worker:

```bash
gh variable set DROPBOX_BASE_URL \
  --body "https://submit.craigmerry.com" \
  --repo craigm26/rtlab-runs

printf '%s' "$DROPBOX_SHARED_SECRET" | gh secret set DROPBOX_SHARED_SECRET \
  --repo craigm26/rtlab-runs
```

(Alternatively set them in GitHub → `craigm26/rtlab-runs` → **Settings → Secrets and variables → Actions**.)

## Local development

```bash
cd dropbox
npx wrangler dev
```

In local dev without `GITHUB_DISPATCH_TOKEN`, `POST /api/submit` still writes `.tgz` and `.json` to local Miniflare R2 and returns `{ "ok": true, "dispatched": false }` cleanly without failing. You can then run `intake.py` locally against `http://127.0.0.1:8787`:

```bash
DROPBOX_BASE_URL="http://127.0.0.1:8787" \
DROPBOX_SHARED_SECRET="$DROPBOX_SHARED_SECRET" \
python3 ../intake.py dropbox <job>/<sha256>
```

## HTTP & HMAC Contract Reference

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /` | Public | Self-contained archival RT Lab UI (zero external CDNs, strict CSP) |
| `GET /healthz` | Public | Returns `{"ok": true, "service": "rtlab-dropbox"}` |
| `GET /auth/login` | Public | Starts GitHub OAuth 2.0 flow with signed CSRF state cookie |
| `GET /auth/callback` | CSRF state cookie | Verifies state, exchanges code, sets signed `rtlab_session` cookie |
| `POST /auth/logout` | Same-origin | Clears `rtlab_session` and `rtlab_oauth_state` cookies |
| `GET /api/me` | Session cookie | Returns `{authenticated, login, id, exp}` or `{authenticated: false}` |
| `GET /api/jobs` | Public | 60s edge-cached proxy of live `board.json` |
| `POST /api/submit` | Session cookie | Validates & stores `.tgz` + `.json` in R2 and dispatches `intake.yml` |
| `GET /api/status/<job>/<sha256>` | Public | Public status/verdict summary (`github_login` and `identity` stripped) |
| `GET /bundles/<job>/<sha256>.tgz` | Verified-only | Immutable public `.tgz` download (returns `403` unless accepted & `r2_public: true`) |
| `GET /internal/meta/<job>/<sha256>` | Internal HMAC | Returns `uploads/<job>/<sha256>.json` for `intake.py` |
| `GET /internal/bundle/<job>/<sha256>` | Internal HMAC | Streams raw `uploads/<job>/<sha256>.tgz` bytes for `intake.py` |
| `POST /internal/verdict` | Internal HMAC | Updates stored verdict/status and unlocks `/bundles/` when accepted |

### Internal HMAC-SHA256 signing format

Every `/internal/*` request must include:

- `X-RTLab-Timestamp`: Unix epoch seconds (must be within `±300` seconds of server time)
- `X-RTLab-Signature`: lowercase 64-character hex `HMAC-SHA256(DROPBOX_SHARED_SECRET, canonical)` where:
  ```text
  ${METHOD}\n${PATHNAME}\n${TIMESTAMP}\n${BODY_SHA256_HEX}
  ```
  For empty `GET` bodies, `BODY_SHA256_HEX` is `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`. Verification uses constant-time byte comparison.
