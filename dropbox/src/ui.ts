/**
 * Self-contained HTML/CSS/JS dropbox UI matching RT Lab's archival
 * paper / olive / ink / cobalt aesthetic with ZERO external CDN fetches.
 */

import type { SessionPayload } from './auth.ts';

export function escapeHtml(input: string): string {
  return input
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function renderHomePage(opts: { session: SessionPayload | null; repo: string }): string {
  const safeRepo = escapeHtml(opts.repo);
  const safeLogin = opts.session ? escapeHtml(opts.session.login) : '';
  const initialSignedIn = opts.session !== null;

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RT Lab — Run Dropbox</title>
<style>
:root{
  --film:#c5ce9f;
  --film-light:#e0e6c6;
  --film-pale:#edf1dc;
  --film-deep:#929f62;
  --film-edge:rgba(23,33,15,.18);
  --ink:#17210f;
  --ink-2:#344327;
  --cobalt:#2231b4;
  --cobalt-soft:rgba(34,49,180,.10);
  --danger:#8b1e1e;
  --danger-soft:rgba(139,30,30,.10);
  --radius:10px;
  --mono:ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace;
  --sans:Optima,Candara,"Segoe UI",ui-sans-serif,system-ui,-apple-system,sans-serif;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  margin:0;
  min-height:100vh;
  background:var(--film);
  color:var(--ink);
  font:400 1.08rem/1.5 var(--sans);
  font-variant-numeric:lining-nums;
}
a{color:inherit;text-underline-offset:.2em;text-decoration-thickness:1.5px}
a:hover{color:var(--cobalt);text-decoration-thickness:2px}
code,pre{font-family:var(--mono);font-size:.88em}
button,input,select{font:inherit;color:inherit}
:focus-visible{outline:3px solid var(--cobalt);outline-offset:3px;border-radius:4px}
[hidden]{display:none!important}

.wrap{max-width:1080px;margin:0 auto;padding:1.4rem clamp(1rem,3.5vw,2.5rem) 3.5rem}

.masthead{
  display:flex;
  flex-wrap:wrap;
  align-items:center;
  gap:.75rem 1.25rem;
  padding-bottom:1.1rem;
  border-bottom:2px solid var(--ink);
}
.brand{display:flex;align-items:baseline;gap:.6rem;margin-right:auto}
.brand b{font-size:1.55rem;letter-spacing:-.02em}
.tag{
  font-family:var(--mono);
  font-size:.78rem;
  font-weight:700;
  text-transform:uppercase;
  letter-spacing:.06em;
  padding:.18rem .55rem;
  border:1.5px solid var(--ink);
  border-radius:999px;
  background:var(--film-pale);
}
.nav{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem .9rem;font-size:.96rem}
.nav a{text-decoration:none;padding:.24rem .6rem;border-radius:999px;border:1.5px solid transparent}
.nav a:hover{background:var(--film-light);border-color:var(--film-deep);color:var(--ink)}
.auth-chip{
  display:inline-flex;
  align-items:center;
  gap:.5rem;
  padding:.24rem .65rem;
  border-radius:999px;
  background:var(--film-pale);
  border:1.5px solid var(--film-deep);
  font-size:.92rem;
}
.auth-chip strong{font-family:var(--mono);font-size:.88rem}

.hero{padding:1.8rem 0 1.4rem}
.hero h1{
  margin:0 0 .55rem;
  font-size:clamp(2rem,4vw,3.1rem);
  line-height:1.02;
  letter-spacing:-.02em;
}
.hero p.lead{margin:0;max-width:46em;color:var(--ink-2);font-size:1.12rem}

.mission{
  margin:1.2rem 0 1.8rem;
  padding:1rem 1.2rem;
  background:var(--film-pale);
  border:1.5px solid var(--film-deep);
  border-left:5px solid var(--cobalt);
  border-radius:var(--radius);
}
.mission-label{
  display:block;
  font-family:var(--mono);
  font-size:.78rem;
  font-weight:700;
  letter-spacing:.06em;
  text-transform:uppercase;
  color:var(--cobalt);
  margin-bottom:.3rem;
}
.mission p{margin:0;max-width:none;font-size:.98rem;line-height:1.48;color:var(--ink)}

.grid{
  display:grid;
  grid-template-columns:minmax(0,1.25fr) minmax(0,.95fr);
  gap:1.5rem;
  align-items:start;
}
@media (max-width:860px){
  .grid{grid-template-columns:1fr}
}

.card{
  background:var(--film-light);
  border:1.5px solid var(--film-deep);
  border-radius:var(--radius);
  padding:1.35rem 1.4rem;
}
.card h2{
  margin:0 0 .35rem;
  font-size:1.35rem;
  letter-spacing:-.015em;
}
.card .sub{margin:0 0 1.1rem;font-size:.95rem;color:var(--ink-2)}

.btn{
  display:inline-flex;
  align-items:center;
  justify-content:center;
  gap:.45rem;
  background:transparent;
  border:2px solid var(--ink);
  border-radius:999px;
  padding:.48rem 1.15rem;
  min-height:42px;
  cursor:pointer;
  font-weight:700;
  text-decoration:none;
  line-height:1.15;
  transition:background .15s,color .15s,border-color .15s,transform .12s;
}
.btn:hover{background:var(--film-pale);color:var(--ink);transform:translateY(-1px)}
.btn:active{transform:translateY(0)}
.btn:disabled{opacity:.5;cursor:not-allowed;transform:none}
.btn-primary{background:var(--ink);color:var(--film-pale);border-color:var(--ink)}
.btn-primary:hover{background:#263719;color:var(--film-pale)}
.btn-cobalt{background:var(--cobalt);color:#f7f8ff;border-color:var(--cobalt)}
.btn-cobalt:hover{background:#1b2896;color:#fff}
.btn-sm{min-height:32px;padding:.2rem .75rem;font-size:.86rem;border-width:1.5px}

.signin-box{
  padding:1.25rem;
  border:1.5px dashed var(--ink);
  border-radius:var(--radius);
  background:var(--film-pale);
}
.signin-box p{margin:0 0 .9rem;font-size:.96rem;color:var(--ink-2)}
.signin-box .meta-list{margin:.9rem 0 0;padding-left:1.15rem;font-size:.9rem;color:var(--ink-2)}
.signin-box .meta-list li{margin:.25rem 0}

.dropzone{
  position:relative;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
  text-align:center;
  gap:.35rem;
  min-height:148px;
  padding:1.2rem;
  background:var(--film-pale);
  border:2px dashed var(--ink);
  border-radius:var(--radius);
  cursor:pointer;
  transition:background .15s,border-color .15s,box-shadow .15s;
}
.dropzone:hover,.dropzone.dragover{
  background:#f4f7e8;
  border-color:var(--cobalt);
  box-shadow:inset 0 0 0 2px var(--cobalt-soft);
}
.dropzone input[type=file]{
  position:absolute;
  inset:0;
  opacity:0;
  cursor:pointer;
  width:100%;
  height:100%;
}
.dropzone strong{font-size:1.05rem}
.dropzone .hint{font-size:.88rem;color:var(--ink-2)}
.file-pill{
  margin-top:.55rem;
  padding:.3rem .7rem;
  border-radius:6px;
  background:var(--film-light);
  border:1px solid var(--film-deep);
  font-family:var(--mono);
  font-size:.83rem;
  word-break:break-all;
}

.field{margin-top:1rem}
.field label{display:block;font-weight:700;font-size:.95rem;margin-bottom:.3rem}
.field .help{margin:.28rem 0 0;font-size:.86rem;color:var(--ink-2)}
.input,.select{
  width:100%;
  min-height:42px;
  padding:.5rem .72rem;
  border:1.5px solid var(--ink);
  border-radius:8px;
  background:var(--film-pale);
  color:var(--ink);
}
.input:focus,.select:focus{border-color:var(--cobalt);outline:none;box-shadow:0 0 0 3px var(--cobalt-soft)}

.check-row{
  margin-top:1.05rem;
  display:flex;
  gap:.65rem;
  align-items:flex-start;
  padding:.75rem .85rem;
  border-radius:8px;
  background:var(--film-pale);
  border:1.5px solid var(--film-deep);
  font-size:.93rem;
  line-height:1.42;
}
.check-row input[type=checkbox]{
  width:1.15rem;
  height:1.15rem;
  margin:.18rem 0 0;
  accent-color:var(--cobalt);
  flex:0 0 auto;
}

.actions{
  margin-top:1.15rem;
  display:flex;
  flex-wrap:wrap;
  align-items:center;
  gap:.75rem;
}

.alert{
  margin-top:1rem;
  padding:.75rem .9rem;
  border-radius:8px;
  font-size:.93rem;
  border:1.5px solid var(--film-deep);
  background:var(--film-pale);
}
.alert.error{border-color:var(--danger);background:var(--danger-soft);color:var(--danger)}
.alert.info{border-color:var(--cobalt);background:var(--cobalt-soft);color:var(--ink)}

.status-empty{
  padding:1.1rem;
  border-radius:8px;
  background:var(--film-pale);
  border:1.5px solid var(--film-deep);
  font-size:.94rem;
  color:var(--ink-2);
}
.receipt{
  padding:1.05rem 1.15rem;
  border-radius:8px;
  background:var(--film-pale);
  border:1.5px solid var(--ink);
}
.receipt-head{
  display:flex;
  flex-wrap:wrap;
  justify-content:space-between;
  align-items:center;
  gap:.5rem;
  padding-bottom:.7rem;
  border-bottom:1px solid var(--film-deep);
}
.badge{
  display:inline-flex;
  align-items:center;
  gap:.35rem;
  font-family:var(--mono);
  font-size:.82rem;
  font-weight:700;
  text-transform:uppercase;
  letter-spacing:.04em;
  padding:.22rem .62rem;
  border-radius:999px;
  border:1.5px solid var(--ink);
  background:var(--film-light);
}
.badge.accepted{background:var(--cobalt);color:#fff;border-color:var(--cobalt)}
.badge.rejected,.badge.error{background:var(--danger);color:#fff;border-color:var(--danger)}
.badge.queued{background:var(--film);color:var(--ink);border-color:var(--ink)}

.kv{
  margin:.85rem 0 0;
  display:grid;
  grid-template-columns:6.8rem minmax(0,1fr);
  gap:.38rem .7rem;
  font-size:.9rem;
}
.kv dt{color:var(--ink-2);font-weight:700}
.kv dd{margin:0;word-break:break-word;font-family:var(--mono);font-size:.84rem}

.summary-box{
  margin:.9rem 0 0;
  padding:.8rem .9rem;
  border-radius:8px;
  background:var(--film-light);
  border:1px solid var(--film-deep);
  white-space:pre-wrap;
  font-family:var(--mono);
  font-size:.82rem;
  line-height:1.45;
  overflow-x:auto;
}

.notes{
  margin-top:1.25rem;
  padding-top:1rem;
  border-top:1px solid var(--film-deep);
  font-size:.9rem;
  color:var(--ink-2);
}
.notes h3{margin:0 0 .45rem;font-size:1rem;color:var(--ink)}
.notes ul{margin:0;padding-left:1.15rem}
.notes li{margin:.3rem 0}

footer{
  margin-top:2.2rem;
  padding-top:1rem;
  border-top:1.5px solid var(--film-deep);
  display:flex;
  flex-wrap:wrap;
  justify-content:space-between;
  gap:.5rem 1rem;
  font-size:.88rem;
  color:var(--ink-2);
}
</style>
</head>
<body>
<div class="wrap">
  <header class="masthead">
    <div class="brand">
      <b>RT Lab</b>
      <span class="tag">Run Dropbox</span>
    </div>
    <nav class="nav" aria-label="Links">
      <a href="https://craigmerry.com/rtlab/">Notebook</a>
      <a href="https://github.com/${safeRepo}">Repository</a>
      <a href="https://github.com/${safeRepo}/blob/main/board.json">Live board</a>
      <span id="auth-signed-in" class="auth-chip"${initialSignedIn ? '' : ' hidden'}>
        <span>Signed in as <strong id="auth-login">@${safeLogin}</strong></span>
        <button id="logout-btn" type="button" class="btn btn-sm">Sign out</button>
      </span>
      <a id="auth-signed-out" href="/auth/login" class="btn btn-sm btn-primary"${initialSignedIn ? ' hidden' : ''}>Sign in with GitHub</a>
    </nav>
  </header>

  <section class="hero">
    <h1>Donate a computed run bundle</h1>
    <p class="lead">Drag and drop your Quantum ESPRESSO <code>.tgz</code> result file directly to Cloudflare R2. The intake judge checks your inputs byte-for-byte, recomputes the coupling spectra, and updates the public board.</p>
  </section>

  <aside class="mission" aria-label="Non-claim and public-benefit mission">
    <span class="mission-label">Non-Claim &amp; Public-Benefit Mission</span>
    <p>No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through humanitarian and physical-world (environmental) funds. Donors are not paid and the lab takes no payments.</p>
  </aside>

  <main class="grid">
    <section class="card" aria-labelledby="upload-heading">
      <h2 id="upload-heading">Upload <code>.tgz</code> bundle</h2>
      <p class="sub">Maximum 40 MB gzip tarball (<code>.tgz</code> or <code>.tar.gz</code>). Nothing inside a bundle is ever executed.</p>

      <div id="signin-gate" class="signin-box"${initialSignedIn ? ' hidden' : ''}>
        <p>Sign in with your GitHub account before uploading. Each donor's GitHub login serves as their independent confirmation identity so one account can never confirm its own run.</p>
        <a href="/auth/login" class="btn btn-primary">Sign in with GitHub</a>
        <ul class="meta-list">
          <li>Requests read-only <code>read:user</code> identity scope only.</li>
          <li>GitHub access tokens are discarded immediately and never stored in cookies or R2.</li>
          <li>On the public board you may display a custom plain-text name or stay <code>anonymous</code>.</li>
        </ul>
      </div>

      <form id="upload-form" novalidate${initialSignedIn ? '' : ' hidden'}>
        <div id="dropzone" class="dropzone" tabindex="0" role="button" aria-label="Drop .tgz bundle here or click to choose a file">
          <input id="file-input" name="file" type="file" accept=".tgz,.tar.gz,application/gzip,application/x-gzip" required>
          <strong>Drop your <code>.tgz</code> result file here</strong>
          <span class="hint">or click to browse &middot; auto-detects job from <code>&lt;job&gt;-&lt;hash&gt;.tgz</code></span>
          <div id="file-pill" class="file-pill" hidden></div>
        </div>

        <div class="field">
          <label for="job-select">Job</label>
          <select id="job-select" name="job" class="select" required>
            <option value="">Loading live jobs from board.json...</option>
          </select>
          <p id="job-help" class="help">Auto-filled from your filename when it starts with a job id, or pick an open job from the live board.</p>
        </div>

        <div class="field">
          <label for="donor-input">Name for the board <span style="font-weight:400;color:var(--ink-2)">(optional)</span></label>
          <input id="donor-input" name="donor" type="text" class="input" maxlength="40" autocomplete="nickname" placeholder="anonymous">
          <p class="help">Plain text, 40 characters max, no links, <code>@</code> mentions, or markup. Leave blank to appear as <code>anonymous</code>.</p>
        </div>

        <label class="check-row">
          <input id="attest-check" type="checkbox" required>
          <span>I ran this calculation in my own account or on my own machine (<code>ran_in_own_account</code>), and I release the result file under <strong>CC BY 4.0</strong>.</span>
        </label>

        <div class="actions">
          <button id="submit-btn" type="submit" class="btn btn-cobalt">Upload &amp; Run Judge</button>
          <span id="upload-hint" class="help" style="margin:0"></span>
        </div>

        <div id="form-alert" class="alert" role="status" aria-live="polite" hidden></div>
      </form>
    </section>

    <section class="card" aria-labelledby="status-heading">
      <h2 id="status-heading">Live judge verdict</h2>
      <p class="sub">Polls <code>/api/status/&lt;job&gt;/&lt;sha256&gt;</code> automatically while GitHub Actions runs <code>judge.py</code>.</p>

      <div id="status-empty" class="status-empty">
        No active upload yet. Once you submit a <code>.tgz</code> bundle, its SHA-256 receipt and live judge verdict will appear here.
      </div>

      <div id="receipt" class="receipt" hidden>
        <div class="receipt-head">
          <span id="status-badge" class="badge queued">queued</span>
          <span id="poll-note" style="font-size:.84rem;color:var(--ink-2)">Waiting for judge...</span>
        </div>
        <dl class="kv">
          <dt>Job</dt><dd id="r-job">-</dd>
          <dt>SHA-256</dt><dd id="r-sha">-</dd>
          <dt>Board name</dt><dd id="r-donor">-</dd>
          <dt>Verdict</dt><dd id="r-verdict">pending</dd>
          <dt>Board state</dt><dd id="r-state">-</dd>
          <dt>Filed as</dt><dd id="r-filed">-</dd>
        </dl>
        <pre id="r-summary" class="summary-box" hidden></pre>
        <div id="r-bundle-wrap" class="actions" hidden>
          <a id="r-bundle-link" class="btn btn-sm btn-primary" href="#" download>Download verified .tgz</a>
        </div>
      </div>

      <div class="notes">
        <h3>Zero-bloat archival pipeline</h3>
        <ul>
          <li>Raw tarballs stay in Cloudflare R2 (<code>$0</code> egress) under content-addressed SHA-256 keys.</li>
          <li>Public <code>/bundles/&lt;job&gt;/&lt;sha256&gt;.tgz</code> downloads unlock only after <code>judge.py</code> accepts the bundle.</li>
          <li>Every number is computed model output, not an experimental measurement.</li>
        </ul>
      </div>
    </section>
  </main>

  <footer>
    <span>RT Lab &middot; Public computational notebook &middot; CC BY 4.0 run bundles</span>
    <span><a href="/healthz">Status</a> &middot; <a href="https://github.com/${safeRepo}/issues/new?template=submit-run.yml">GitHub Issue fallback</a></span>
  </footer>
</div>

<script>
(function(){
  'use strict';
  const MAX_BYTES = 40000000;
  const JOB_RE = /^[a-z0-9-]{3,40}$/;
  const HASH_STATUS_RE = /^#status\\/([a-z0-9-]{3,40})\\/([0-9a-f]{64})$/;
  const BOARD_FORBIDDEN_RE = /https?:|www\\.|@|[<>\\[\\]()\`*_#|\\\\]/;

  const els = {
    signedIn: document.getElementById('auth-signed-in'),
    signedOut: document.getElementById('auth-signed-out'),
    authLogin: document.getElementById('auth-login'),
    logoutBtn: document.getElementById('logout-btn'),
    signinGate: document.getElementById('signin-gate'),
    form: document.getElementById('upload-form'),
    dropzone: document.getElementById('dropzone'),
    fileInput: document.getElementById('file-input'),
    filePill: document.getElementById('file-pill'),
    jobSelect: document.getElementById('job-select'),
    jobHelp: document.getElementById('job-help'),
    donorInput: document.getElementById('donor-input'),
    attestCheck: document.getElementById('attest-check'),
    submitBtn: document.getElementById('submit-btn'),
    uploadHint: document.getElementById('upload-hint'),
    formAlert: document.getElementById('form-alert'),
    statusEmpty: document.getElementById('status-empty'),
    receipt: document.getElementById('receipt'),
    statusBadge: document.getElementById('status-badge'),
    pollNote: document.getElementById('poll-note'),
    rJob: document.getElementById('r-job'),
    rSha: document.getElementById('r-sha'),
    rDonor: document.getElementById('r-donor'),
    rVerdict: document.getElementById('r-verdict'),
    rState: document.getElementById('r-state'),
    rFiled: document.getElementById('r-filed'),
    rSummary: document.getElementById('r-summary'),
    rBundleWrap: document.getElementById('r-bundle-wrap'),
    rBundleLink: document.getElementById('r-bundle-link'),
  };

  let selectedFile = null;
  let pollTimer = null;
  let pollDelay = 4000;

  function formatBytes(n) {
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1048576).toFixed(2) + ' MB';
  }

  function setAlert(kind, msg) {
    if (!msg) {
      els.formAlert.hidden = true;
      els.formAlert.textContent = '';
      return;
    }
    els.formAlert.hidden = false;
    els.formAlert.className = 'alert ' + kind;
    els.formAlert.textContent = msg;
  }

  function setAuthUI(me) {
    const authed = Boolean(me && me.authenticated && me.login);
    els.signedIn.hidden = !authed;
    els.signedOut.hidden = authed;
    els.signinGate.hidden = authed;
    els.form.hidden = !authed;
    if (authed) {
      els.authLogin.textContent = '@' + me.login;
    }
  }

  function inferJob(filename) {
    const base = String(filename || '').split(/[\\\\/]/).pop() || '';
    let m = /^([a-z0-9-]{3,40})-[0-9a-f]{6,64}\\.(?:tgz|tar\\.gz)$/i.exec(base);
    if (m && JOB_RE.test(m[1].toLowerCase())) return m[1].toLowerCase();
    m = /^([a-z0-9-]{3,40})\\.(?:tgz|tar\\.gz)$/i.exec(base);
    if (m && JOB_RE.test(m[1].toLowerCase())) return m[1].toLowerCase();
    return null;
  }

  function ensureJobOption(jobId, label) {
    for (let i = 0; i < els.jobSelect.options.length; i++) {
      if (els.jobSelect.options[i].value === jobId) return;
    }
    const opt = document.createElement('option');
    opt.value = jobId;
    opt.textContent = label || (jobId + ' (inferred from filename)');
    els.jobSelect.appendChild(opt);
  }

  function selectFile(file) {
    selectedFile = file || null;
    setAlert('', '');
    if (!selectedFile) {
      els.filePill.hidden = true;
      return;
    }
    els.filePill.hidden = false;
    els.filePill.textContent = selectedFile.name + ' (' + formatBytes(selectedFile.size) + ')';
    if (selectedFile.size > MAX_BYTES) {
      setAlert('error', 'File exceeds the 40 MB (40,000,000 bytes) maximum bundle size.');
    }
    const inferred = inferJob(selectedFile.name);
    if (inferred) {
      ensureJobOption(inferred);
      els.jobSelect.value = inferred;
      els.jobHelp.textContent = 'Auto-detected job "' + inferred + '" from filename.';
    }
  }

  async function loadMe() {
    try {
      const res = await fetch('/api/me', { credentials: 'same-origin' });
      if (res.ok) setAuthUI(await res.json());
    } catch (_) {}
  }

  async function loadJobs() {
    try {
      const res = await fetch('/api/jobs');
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      const jobs = (data && data.jobs && typeof data.jobs === 'object') ? data.jobs : {};
      const current = els.jobSelect.value;
      els.jobSelect.textContent = '';
      const placeholder = document.createElement('option');
      placeholder.value = '';
      placeholder.textContent = 'Choose a job from the board...';
      els.jobSelect.appendChild(placeholder);
      Object.keys(jobs).sort().forEach(function(id) {
        const info = jobs[id] || {};
        const opt = document.createElement('option');
        opt.value = id;
        const parts = [id];
        if (info.material) parts.push(info.material);
        if (info.state) parts.push('(' + info.state + ')');
        opt.textContent = parts.join(' — ');
        els.jobSelect.appendChild(opt);
      });
      if (current && JOB_RE.test(current)) {
        ensureJobOption(current);
        els.jobSelect.value = current;
      }
    } catch (_) {
      els.jobSelect.textContent = '';
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Could not load board.json — drop a <job>-<hash>.tgz file to infer job';
      els.jobSelect.appendChild(opt);
    }
  }

  function renderStatus(data) {
    els.statusEmpty.hidden = true;
    els.receipt.hidden = false;
    const status = data.status || 'queued';
    els.statusBadge.textContent = status;
    els.statusBadge.className = 'badge ' + status;
    els.rJob.textContent = data.job || '-';
    els.rSha.textContent = data.sha256 || '-';
    els.rDonor.textContent = data.donor || 'anonymous';
    els.rVerdict.textContent = data.verdict || (status === 'queued' ? 'pending judge' : status);
    els.rState.textContent = data.job_state || '-';
    els.rFiled.textContent = data.filed || '-';
    if (data.summary) {
      els.rSummary.hidden = false;
      els.rSummary.textContent = data.summary;
    } else {
      els.rSummary.hidden = true;
    }
    if (data.bundle_url) {
      els.rBundleWrap.hidden = false;
      els.rBundleLink.href = data.bundle_url;
    } else {
      els.rBundleWrap.hidden = true;
    }
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  async function pollStatus(statusUrl) {
    stopPolling();
    try {
      const res = await fetch(statusUrl, { cache: 'no-store' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      renderStatus(data);
      if (data.status === 'accepted' || data.status === 'rejected') {
        els.pollNote.textContent = 'Final judge verdict received.';
        return;
      }
      if (data.status === 'error') {
        els.pollNote.textContent = 'Dispatch error recorded; check status later.';
        return;
      }
      els.pollNote.textContent = 'Queued — checking again in ' + Math.round(pollDelay / 1000) + 's...';
      pollTimer = setTimeout(function() {
        pollDelay = Math.min(pollDelay + 2000, 15000);
        pollStatus(statusUrl);
      }, pollDelay);
    } catch (_) {
      els.pollNote.textContent = 'Status check failed — retrying...';
      pollTimer = setTimeout(function() { pollStatus(statusUrl); }, 8000);
    }
  }

  els.fileInput.addEventListener('change', function() {
    selectFile(els.fileInput.files && els.fileInput.files[0]);
  });

  ['dragenter', 'dragover'].forEach(function(ev) {
    els.dropzone.addEventListener(ev, function(e) {
      e.preventDefault();
      els.dropzone.classList.add('dragover');
    });
  });
  ['dragleave', 'drop'].forEach(function(ev) {
    els.dropzone.addEventListener(ev, function(e) {
      e.preventDefault();
      els.dropzone.classList.remove('dragover');
    });
  });
  els.dropzone.addEventListener('drop', function(e) {
    const dt = e.dataTransfer;
    if (dt && dt.files && dt.files[0]) {
      selectFile(dt.files[0]);
    }
  });

  els.logoutBtn.addEventListener('click', async function() {
    await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin' });
    setAuthUI({ authenticated: false });
  });

  els.form.addEventListener('submit', async function(e) {
    e.preventDefault();
    setAlert('', '');
    const file = selectedFile || (els.fileInput.files && els.fileInput.files[0]);
    if (!file) {
      setAlert('error', 'Choose a .tgz result file to upload.');
      return;
    }
    if (file.size === 0) {
      setAlert('error', 'The selected file is empty.');
      return;
    }
    if (file.size > MAX_BYTES) {
      setAlert('error', 'File exceeds the 40 MB (40,000,000 bytes) maximum bundle size.');
      return;
    }
    const job = (els.jobSelect.value || '').trim();
    if (!JOB_RE.test(job)) {
      setAlert('error', 'Select a valid job id (lowercase letters, digits, and hyphens).');
      return;
    }
    const donor = (els.donorInput.value || '').replace(/\\s+/g, ' ').trim();
    if (donor && (donor.length > 40 || BOARD_FORBIDDEN_RE.test(donor))) {
      setAlert('error', 'Board name must be plain text, 40 characters or fewer, with no links, @ mentions, or markup.');
      return;
    }
    if (!els.attestCheck.checked) {
      setAlert('error', 'Please confirm you ran this in your own account and release it under CC BY 4.0.');
      return;
    }

    const fd = new FormData();
    fd.append('file', file, file.name);
    fd.append('job', job);
    fd.append('donor', donor);
    fd.append('ran_in_own_account', 'true');
    fd.append('license', 'CC-BY-4.0');

    els.submitBtn.disabled = true;
    els.uploadHint.textContent = 'Uploading to R2...';
    try {
      const res = await fetch('/api/submit', {
        method: 'POST',
        body: fd,
        credentials: 'same-origin',
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        setAlert('error', data.error || ('Upload failed (HTTP ' + res.status + ')'));
        return;
      }
      const msg = data.duplicate
        ? 'This exact bundle was already uploaded. Showing its live status.'
        : (data.dispatched
            ? 'Bundle stored in R2 and judge workflow dispatched.'
            : 'Bundle stored in R2 (workflow dispatch skipped or pending configuration).');
      setAlert('info', msg);
      if (data.status_url) {
        window.location.hash = 'status/' + data.job + '/' + data.sha256;
        pollDelay = 4000;
        pollStatus(data.status_url);
      }
    } catch (err) {
      setAlert('error', 'Network error while uploading: ' + String(err));
    } finally {
      els.submitBtn.disabled = false;
      els.uploadHint.textContent = '';
    }
  });

  loadMe();
  loadJobs();
  const initialHash = HASH_STATUS_RE.exec(window.location.hash || '');
  if (initialHash) {
    pollStatus('/api/status/' + initialHash[1] + '/' + initialHash[2]);
  }
})();
</script>
</body>
</html>`;
}
