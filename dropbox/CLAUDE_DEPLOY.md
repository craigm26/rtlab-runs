# Claude Deployment Handoff: RT Lab Cloudflare Worker + R2 Dropbox

This runbook lets Claude (e.g., Claude Code) complete the live deployment of the RT Lab upload dropbox (`submit.craigmerry.com`) and wire it into `craigm26/rtlab-runs` and `craigmerry.com/rtlab/`.

> **Scientific honesty & mission invariant (never drop or weaken):** No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through **humanitarian** and **physical-world (environmental)** funds. Donors are not paid and the lab takes no payments. Published materials only.

---

## What Is Already Committed, Pushed, and Live

1. **`craigm26/rtlab-runs` (`main`)**:
   - Full `dropbox/` Cloudflare Worker + R2 + GitHub OAuth scaffold (`wrangler.jsonc`, `src/{index,auth,validation,ui}.ts`, `tests/worker.test.ts`, `README.md`).
   - Additive `dropbox` intake mode in `intake.py` + `.github/workflows/intake.yml` (HMAC-SHA256 verified, `93/93` Python tests + `11/11` Worker tests passing).
2. **`craigm26/personalsite` (`master`, live at `https://craigmerry.com/rtlab/`)**:
   - Exploratory front page + workbench redesign, live `board.json` hydration, 3-path Contribute switcher + Colab Credit Calculator, public scripts archive, reconciled scorers.
3. **`craigm26/antigravity-plugins` (`main`, live at `https://craigm26.github.io/antigravity-plugins/` and installed locally at `~/.gemini/config/plugins/rtlab`)**:
   - `rtlab` Antigravity Science Plugin + `rtlab_workbench` FastMCP server + interactive MCP App + 4 composable Science skills + `rtlab-skeptic` subagent.

---

## Remaining Steps for Claude to Execute

### Guardrails
- **Never print, echo, log, or commit secret values** (`SESSION_SECRET`, `DROPBOX_SHARED_SECRET`, `GITHUB_CLIENT_SECRET`, `GITHUB_DISPATCH_TOKEN`). Generate secrets directly into shell variables or pipe straight into `wrangler secret put` / `gh secret set`.
- **Never commit `dropbox/node_modules/` or `dropbox/.wrangler/`** (both are in `.gitignore`).
- **Keep `craigmerry.com` DNS verification explicit:** check whether `craigmerry.com` is an active zone in the authenticated Cloudflare account before enabling the custom domain route.

---

### Step 1: Verify local toolchain, install devDeps, and typecheck
```bash
cd /home/craigm26/projects/craigm26/rtlab-runs/dropbox
npm install
npm run typecheck
npm test
cd /home/craigm26/projects/craigm26/rtlab-runs
python3 -m unittest discover -s tests
```
All commands must exit `0` (`11/11` Worker tests, `93/93` Python tests, clean `tsc --noEmit`).
`npm run typecheck` first generates the Worker runtime types into the git-ignored `.wrangler/types/` (`npm run types`); without them `tsc` cannot find `HeadersInit`.

### Step 2: Check Wrangler auth, Cloudflare zone, and create R2 bucket
```bash
cd /home/craigm26/projects/craigm26/rtlab-runs/dropbox
npx wrangler whoami
```
- If not logged in, prompt Craig to run `npx wrangler login`.
- Create the R2 bucket (idempotent if it already exists — ignore "already exists"):
```bash
npx wrangler r2 bucket create rtlab-bundles
```
- Check whether `craigmerry.com` is on Cloudflare DNS in this account (decide whether to bind `submit.craigmerry.com` via `custom_domain: true` in `wrangler.jsonc`, or temporarily deploy to `https://rtlab-dropbox.<subdomain>.workers.dev` and add DNS later).

### Step 3: Have Craig create the 2 GitHub credentials in the browser
Claude cannot create GitHub OAuth Apps or fine-grained PATs via CLI; ask Craig to create both and confirm when ready (or paste via a secure prompt / terminal `read -rs` — never write them to files):

1. **GitHub OAuth App** (`https://github.com/settings/developers` → OAuth Apps → New OAuth App):
   - **Application name:** `RT Lab Run Dropbox`
   - **Homepage URL:** `https://submit.craigmerry.com` *(or the `workers.dev` URL if deferring DNS)*
   - **Authorization callback URL:** `https://submit.craigmerry.com/auth/callback` *(must match the deployed origin exactly)*
   - Outputs needed: `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.
2. **Fine-grained PAT** (`https://github.com/settings/personal-access-tokens/new`):
   - **Repository access:** Only select repositories → `craigm26/rtlab-runs`
   - **Repository permissions:** **Actions: Read and write** (nothing else needed!)
   - Output needed: `GITHUB_DISPATCH_TOKEN`.

### Step 4: Generate shared secrets and provision Worker + GitHub Actions secrets
Generate `SESSION_SECRET` and `DROPBOX_SHARED_SECRET` locally without printing them, push all 5 secrets to Cloudflare Workers, and set `DROPBOX_BASE_URL` + `DROPBOX_SHARED_SECRET` on `craigm26/rtlab-runs`:

```bash
cd /home/craigm26/projects/craigm26/rtlab-runs/dropbox

# 1. Generate and set the two shared cryptographic secrets directly (never echoed)
openssl rand -hex 32 | npx wrangler secret put SESSION_SECRET

DROPBOX_SHARED_SECRET="$(openssl rand -hex 32)"
printf '%s' "$DROPBOX_SHARED_SECRET" | npx wrangler secret put DROPBOX_SHARED_SECRET
printf '%s' "$DROPBOX_SHARED_SECRET" | gh secret set DROPBOX_SHARED_SECRET --repo craigm26/rtlab-runs
unset DROPBOX_SHARED_SECRET

# 2. Prompt interactively (silent read) for the 3 GitHub secrets
npx wrangler secret put GITHUB_CLIENT_ID
npx wrangler secret put GITHUB_CLIENT_SECRET
npx wrangler secret put GITHUB_DISPATCH_TOKEN

# 3. Set the public base URL variable on GitHub Actions
gh variable set DROPBOX_BASE_URL \
  --body "https://submit.craigmerry.com" \
  --repo craigm26/rtlab-runs
```
*(If using a `workers.dev` URL first, set `DROPBOX_BASE_URL` to that URL and update it once `submit.craigmerry.com` is bound.)*

### Step 5: Bind custom domain (if `craigmerry.com` is on Cloudflare) & deploy
If `craigmerry.com` is an active Cloudflare zone, uncomment the `routes` block in `/home/craigm26/projects/craigm26/rtlab-runs/dropbox/wrangler.jsonc`:
```jsonc
  "routes": [
    { "pattern": "submit.craigmerry.com", "custom_domain": true }
  ]
```
Then deploy (if wrangler stops on `workers/scripts/rtlab-dropbox/subdomain` with code 10013, the Worker version is still uploaded: attach the domain with `PUT /accounts/{account_id}/workers/domains`, body `{hostname, service, zone_id, environment: "production"}`, which is what happened on 2026-12-15):
```bash
cd /home/craigm26/projects/craigm26/rtlab-runs/dropbox
npx wrangler deploy
```

### Step 6: End-to-end live verification
1. **Health & jobs check:**
   ```bash
   curl -sS https://submit.craigmerry.com/healthz
   # Expected: {"ok":true,"service":"rtlab-dropbox"}
   curl -sS https://submit.craigmerry.com/api/jobs | head -c 300
   ```
2. **Unauthenticated & unverified safety checks:**
   ```bash
   curl -sI https://submit.craigmerry.com/internal/meta/mgb2-grid-16/0000000000000000000000000000000000000000000000000000000000000000 | head -n 1
   # Expected: HTTP/2 401
   ```
3. **Live browser round-trip:**
   - Open `https://submit.craigmerry.com` → click **Sign in with GitHub**.
   - Upload `/home/craigm26/projects/craigm26/rtlab-runs/tests/real.tgz` (already filed as a lab run, so `intake.py` will judge it cleanly and report idempotently without duplicating `board.json`!).
   - Watch `gh run list -R craigm26/rtlab-runs -L 3` confirm `.github/workflows/intake.yml` triggered with `kind=dropbox` and completed green.
   - Verify the live status page on `submit.craigmerry.com` updates with the judge verdict.

### Step 7 (Optional follow-up once live & verified): Link the dropbox from the site & Colab notebooks
Once `https://submit.craigmerry.com` passes Step 6:
1. In `/home/craigm26/projects/craigm26/rtlab-runs`:
   - Commit the uncommented `routes` block in `dropbox/wrangler.jsonc`.
   - Optionally add `https://submit.craigmerry.com` as the primary browser-upload link alongside the GitHub issue fallback in `make_notebooks.py` (then run `python3 make_notebooks.py`) and `README.md` / `CONTRIBUTING.md`.
   - Optional future storage optimization (when `runs/` grows past ~100 MB): set `RTLAB_R2_PUBLIC_URL=https://submit.craigmerry.com` as a repo variable on `craigm26/rtlab-runs` so filed `.json` metadata records the immutable R2 download link.
2. In `/home/craigm26/projects/craigm26/personalsite-rtlab` (`rtlab-redesign` → `origin/master`):
   - Add the `https://submit.craigmerry.com` button to `#runs` in `public/rtlab/index.html` / `scripts/rtlab/front.py` and `public/rtlab/contribute.md`.
   - Rebuild generated files (`python3 scripts/rtlab/front.py`, `python3 scripts/rtlab/agent_layer.py`), verify `node --test test/rtlab.test.mjs`, commit, and push `HEAD:master`.
