/**
 * Self-contained HTML/CSS/JS dropbox UI matching RT Lab's archival
 * paper / olive / ink / cobalt aesthetic with ZERO external CDN fetches.
 *
 * One guided flow: 1 sign in, 2 drop the file (job detected from the name or
 * picked from plain-language cards), 3 confirm and send (with upload progress),
 * then a live result timeline. `?job=<id>` preselects a job (for notebook links);
 * `#status/<job>/<sha256>` reopens a result. Recent uploads are remembered in
 * this browser only (localStorage), never on the server.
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
<title>RT Lab — Send a run</title>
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
  --ok:#1f5f2a;
  --ok-soft:rgba(31,95,42,.12);
  --danger:#8b1e1e;
  --danger-soft:rgba(139,30,30,.10);
  --radius:14px;
  --mono:ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace;
  --sans:Optima,Candara,"Segoe UI",ui-sans-serif,system-ui,-apple-system,sans-serif;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;min-height:100vh;background:var(--film);color:var(--ink);font:400 1.08rem/1.5 var(--sans);font-variant-numeric:lining-nums}
a{color:inherit;text-underline-offset:.2em;text-decoration-thickness:1.5px}
a:hover{color:var(--cobalt)}
code{font-family:var(--mono);font-size:.88em}
button,input{font:inherit;color:inherit}
:focus-visible{outline:3px solid var(--cobalt);outline-offset:3px;border-radius:6px}
[hidden]{display:none!important}
.wrap{max-width:720px;margin:0 auto;padding:20px 20px 56px}
.masthead{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-bottom:14px;border-bottom:2px solid var(--ink)}
.brand{font-size:1.25rem}
.brand b{font-weight:700}
.brand span{color:var(--ink-2)}
.nav{display:flex;align-items:center;gap:16px;flex-wrap:wrap;font-size:.95rem}
.nav a{text-decoration:none}
.nav a:hover{text-decoration:underline}
h1{font-size:clamp(1.9rem,5vw,2.6rem);line-height:1.1;margin:28px 0 8px;letter-spacing:-.01em}
.lead{margin:0 0 22px;color:var(--ink-2);max-width:56ch}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:48px;padding:0 22px;border-radius:999px;border:2px solid var(--ink);background:var(--ink);color:var(--film-pale);font-weight:700;text-decoration:none;cursor:pointer}
.btn:hover{background:var(--cobalt);border-color:var(--cobalt);color:#fff}
.btn:disabled{opacity:.5;cursor:not-allowed;background:var(--ink);border-color:var(--ink)}
.btn-ghost{background:transparent;color:var(--ink);min-height:36px;padding:0 14px;font-weight:600;font-size:.92rem}
.btn-ghost:hover{background:var(--film-light);color:var(--ink);border-color:var(--ink)}
.btn-big{width:100%;min-height:56px;font-size:1.1rem}
.step{background:var(--film-pale);border:1px solid var(--film-edge);border-radius:var(--radius);padding:18px 20px;margin:0 0 14px}
.step-head{display:flex;align-items:center;gap:12px}
.step-num{flex:0 0 auto;width:32px;height:32px;border-radius:50%;display:grid;place-items:center;font-weight:700;background:var(--film-deep);color:var(--film-pale)}
.step.done .step-num{background:var(--ok);color:#fff}
.step.active .step-num{background:var(--cobalt);color:#fff}
.step.locked{opacity:.55}
.step h2{font-size:1.15rem;margin:0;flex:1}
.step-sum{color:var(--ink-2);font-size:.95rem}
.step-body{margin-top:14px}
.muted{color:var(--ink-2);font-size:.92rem;margin:8px 0 0}
.dropzone{position:relative;display:grid;place-items:center;text-align:center;gap:6px;min-height:170px;padding:22px;border:2.5px dashed var(--film-deep);border-radius:var(--radius);background:var(--film-light);cursor:pointer;transition:background .15s,border-color .15s}
.dropzone:hover,.dropzone.dragover{border-color:var(--cobalt);background:var(--cobalt-soft)}
.dropzone input{position:absolute;inset:0;opacity:0;cursor:pointer}
.dz-icon{font-size:2rem;line-height:1}
.dz-main{font-weight:700;font-size:1.1rem}
.file-card{display:flex;align-items:center;gap:12px;padding:12px 14px;border-radius:10px;background:var(--film-light);border:1px solid var(--film-edge)}
.file-card .name{font-family:var(--mono);font-size:.9rem;word-break:break-all;flex:1}
.jobs{display:grid;gap:8px;margin-top:12px}
.job{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap;padding:12px 14px;border:2px solid var(--film-edge);border-radius:10px;background:var(--film-pale);cursor:pointer}
.job:hover{border-color:var(--film-deep)}
.job input{margin-top:5px;width:18px;height:18px;accent-color:var(--cobalt)}
.job.sel{border-color:var(--cobalt);background:var(--cobalt-soft)}
.job-body{flex:1 1 220px;min-width:0}
.job-colab{flex:0 0 auto;align-self:center;white-space:nowrap}
.job .jid{font-family:var(--mono);font-size:.85rem;color:var(--ink-2)}
.job .q{display:block}
.pill{display:inline-block;font-size:.78rem;padding:1px 8px;border-radius:999px;background:var(--film-light);border:1px solid var(--film-edge);margin-left:6px}
.detected{padding:12px 14px;border-radius:10px;background:var(--ok-soft);border:1px solid rgba(31,95,42,.3);margin-top:12px}
.field{margin:0 0 14px}
.field label{display:block;font-weight:700;margin-bottom:4px}
.input{width:100%;min-height:46px;padding:0 14px;border:2px solid var(--film-edge);border-radius:10px;background:#fff}
.input:focus{border-color:var(--cobalt);outline:none}
.check-row{display:flex;gap:12px;align-items:flex-start;padding:12px 14px;border-radius:10px;background:var(--film-light);margin:0 0 16px;cursor:pointer}
.check-row input{width:22px;height:22px;margin-top:2px;accent-color:var(--cobalt);flex:0 0 auto}
.alert{padding:12px 14px;border-radius:10px;margin:12px 0 0;font-weight:600}
.alert.error{background:var(--danger-soft);color:var(--danger);border:1px solid rgba(139,30,30,.3)}
.alert.info{background:var(--cobalt-soft);color:var(--cobalt)}
.progress{height:10px;border-radius:999px;background:var(--film-light);overflow:hidden;margin-top:12px}
.progress span{display:block;height:100%;width:0;background:var(--cobalt);transition:width .2s}
.timeline{list-style:none;margin:16px 0 0;padding:0}
.timeline li{position:relative;padding:0 0 18px 36px;color:var(--ink-2)}
.timeline li::before{content:"";position:absolute;left:8px;top:4px;width:16px;height:16px;border-radius:50%;border:2px solid var(--film-deep);background:var(--film-pale)}
.timeline li::after{content:"";position:absolute;left:15px;top:22px;bottom:2px;width:2px;background:var(--film-edge)}
.timeline li:last-child::after{display:none}
.timeline li.done{color:var(--ink)}
.timeline li.done::before{background:var(--ok);border-color:var(--ok)}
.timeline li.now{color:var(--ink);font-weight:700}
.timeline li.now::before{border-color:var(--cobalt);background:var(--cobalt);animation:pulse 1.4s ease-in-out infinite}
.timeline li.bad::before{background:var(--danger);border-color:var(--danger)}
@keyframes pulse{50%{opacity:.35}}
@media (prefers-reduced-motion:reduce){.timeline li.now::before{animation:none}.progress span{transition:none}}
.result{padding:16px 18px;border-radius:var(--radius);margin-top:6px}
.result.ok{background:var(--ok-soft);border:1px solid rgba(31,95,42,.35)}
.result.bad{background:var(--danger-soft);border:1px solid rgba(139,30,30,.35)}
.result.wait{background:var(--cobalt-soft)}
.result h3{margin:0 0 4px;font-size:1.2rem}
.result p{margin:0}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
details{margin-top:12px;font-size:.92rem}
summary{cursor:pointer;color:var(--ink-2)}
.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:10px 0 0}
.kv dt{color:var(--ink-2)}
.kv dd{margin:0;font-family:var(--mono);font-size:.85rem;word-break:break-all}
pre.summary-box{white-space:pre-wrap;background:var(--film-light);padding:10px 12px;border-radius:8px;font-size:.82rem;margin:10px 0 0}
.recent{margin-top:28px}
.recent h2{font-size:1rem;margin:0 0 8px}
.recent ul{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.recent a{display:flex;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:var(--film-pale);border:1px solid var(--film-edge);text-decoration:none}
.recent a:hover{border-color:var(--cobalt)}
.mission{margin-top:28px;padding:14px 16px;border-left:4px solid var(--cobalt);background:var(--film-pale);border-radius:0 10px 10px 0;font-size:.92rem;color:var(--ink-2)}
.mission p{margin:0}
footer{margin-top:22px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:.88rem;color:var(--ink-2)}
.guide{margin-top:14px;padding:12px 14px;border-radius:10px;background:var(--film-light);border:1px solid var(--film-edge)}
.guide summary{color:var(--ink);font-size:1rem}
.guide-steps{margin:12px 0 0;padding-left:22px;display:grid;gap:10px}
.drop-veil{position:fixed;inset:0;background:rgba(34,49,180,.18);border:4px dashed var(--cobalt);display:grid;place-items:center;font-size:1.6rem;font-weight:700;color:var(--cobalt);z-index:10;pointer-events:none}
</style>
</head>
<body>
<div id="drop-veil" class="drop-veil" hidden>Drop the .tgz anywhere</div>
<div class="wrap">
  <header class="masthead">
    <div class="brand"><b>RT Lab</b> <span>· Send a run</span></div>
    <nav class="nav" aria-label="Links">
      <a href="https://craigmerry.com/rtlab/start.html">Why it matters</a>
      <a href="https://craigmerry.com/rtlab/">Notebook</a>
      <a href="https://github.com/${safeRepo}/blob/main/board.json">Board</a>
      <a href="https://github.com/${safeRepo}">Code</a>
    </nav>
  </header>

  <h1>Send us your finished run</h1>
  <p class="lead">Drop the <code>.tgz</code> file your notebook made. We check it automatically and, if it holds up, put it on the public board. It usually takes a few minutes.</p>

  <main>
    <section id="step-1" class="step" aria-labelledby="s1-h">
      <div class="step-head">
        <span class="step-num" aria-hidden="true">1</span>
        <h2 id="s1-h">Sign in with GitHub</h2>
        <span id="s1-sum" class="step-sum" hidden></span>
      </div>
      <div id="s1-out" class="step-body"${initialSignedIn ? ' hidden' : ''}>
        <a href="/auth/login" id="login-link" class="btn">Sign in with GitHub</a>
        <p class="muted">We only read your public GitHub name. It keeps the board honest: nobody can confirm their own run.</p>
      </div>
      <div id="s1-in" class="step-body"${initialSignedIn ? '' : ' hidden'}>
        <span>Signed in as <strong id="auth-login">@${safeLogin}</strong></span>
        <button id="logout-btn" type="button" class="btn btn-ghost">Sign out</button>
      </div>
    </section>

    <section id="step-2" class="step" aria-labelledby="s2-h">
      <div class="step-head">
        <span class="step-num" aria-hidden="true">2</span>
        <h2 id="s2-h">Drop your file</h2>
        <span id="s2-sum" class="step-sum" hidden></span>
      </div>
      <div class="step-body">
        <label id="dropzone" class="dropzone">
          <input id="file-input" type="file" accept=".tgz,.tar.gz,application/gzip,application/x-gzip">
          <span class="dz-icon" aria-hidden="true">⬇</span>
          <span class="dz-main">Drop the .tgz here, or tap to choose it</span>
          <span class="muted" style="margin:0">Up to 40 MB. Nothing inside it is ever run.</span>
        </label>
        <div id="file-card" class="file-card" hidden>
          <span class="name" id="file-name"></span>
          <button id="file-clear" type="button" class="btn btn-ghost">Change</button>
        </div>
        <div id="detected" class="detected" hidden></div>
        <div id="job-picker" hidden>
          <p class="muted" style="margin-top:14px"><strong style="color:var(--ink)">Which job is this run for?</strong> <span id="job-why"></span></p>
          <div id="jobs" class="jobs" role="radiogroup" aria-label="Job"></div>
        </div>
        <div id="file-alert" class="alert error" role="alert" hidden></div>
        <details id="make-guide" class="guide">
          <summary><strong>No file yet? Make one in Google Colab</strong> (10 to 30 min, zero coding — Google AI Pro / Ultra credits work)</summary>
          <p class="muted" style="margin-top:8px">Have <strong>Google AI Pro</strong> or <strong>Google AI Ultra</strong>? Your plan already includes monthly Colab compute units that expire unused. One CPU run uses ~0.03–0.15 of a single unit to independently double-check a published crystal calculation. New to superconductivity? <a href="https://craigmerry.com/rtlab/start.html" target="_blank" rel="noopener">Read the 2-minute plain-English guide</a>.</p>
          <ol class="guide-steps">
            <li><strong>Check you have Colab compute units.</strong> Open <a href="https://colab.research.google.com/" target="_blank" rel="noopener">Colab</a> and choose <em>Runtime &rarr; View resources</em> to see your balance. Even 0.2 units is plenty.</li>
            <li><strong>Open the 1-click Auto-Donor notebook</strong> (or run <span id="guide-job">a job that needs a run</span> directly):
              <div class="row" style="margin-top:8px"><a class="btn" target="_blank" rel="noopener" href="https://colab.research.google.com/github/${safeRepo}/blob/main/notebooks/auto-donor.ipynb">Launch 1-Click Auto-Donor</a><a id="guide-open" class="btn btn-ghost" target="_blank" rel="noopener" href="https://colab.research.google.com/github/${safeRepo}/blob/main/notebooks/mgb2-grid-24.ipynb">Open selected job in Colab</a></div>
              <details id="guide-all-wrap" hidden><summary>Or pick another job</summary><div id="guide-jobs" class="jobs"></div></details></li>
            <li><strong>Press Runtime &rarr; Run all.</strong> Colab warns that the notebook is not from Google. It comes from the public <a href="https://github.com/${safeRepo}">rtlab-runs</a> repository and verifies SHA-256 hashes, so choose <em>Run anyway</em>.</li>
            <li><strong>Wait for the download.</strong> Keep the tab open. The notebook plots your result, saves a <code>.tgz</code> to your Downloads folder, and disconnects the VM automatically so no extra units are burned.</li>
            <li><strong>Come back here</strong> and drop that file above.</li>
          </ol>
          <p class="muted">The notebook asks for no password, token or Drive access, and it sends nothing on its own. Using Antigravity? The <a href="https://github.com/craigm26/antigravity-plugins">rtlab plugin</a> can pick a job and check the file before you send it.</p>
        </details>
      </div>
    </section>

    <section id="step-3" class="step" aria-labelledby="s3-h">
      <div class="step-head">
        <span class="step-num" aria-hidden="true">3</span>
        <h2 id="s3-h">Send it</h2>
      </div>
      <form id="upload-form" class="step-body" novalidate>
        <div class="field">
          <label for="donor-input">Name on the board <span style="font-weight:400;color:var(--ink-2)">(optional)</span></label>
          <input id="donor-input" type="text" class="input" maxlength="40" autocomplete="nickname" placeholder="anonymous">
        </div>
        <label class="check-row">
          <input id="attest-check" type="checkbox">
          <span>I ran this myself, on my own Colab account or computer, and I share the result under CC BY 4.0.</span>
        </label>
        <button id="submit-btn" type="submit" class="btn btn-big" disabled>Send run</button>
        <p id="submit-why" class="muted" style="text-align:center"></p>
        <div id="progress" class="progress" hidden><span id="progress-bar"></span></div>
        <div id="form-alert" class="alert" role="status" aria-live="polite" hidden></div>
      </form>
    </section>

    <section id="result-step" class="step" aria-labelledby="r-h" hidden>
      <div class="step-head">
        <span class="step-num" aria-hidden="true">✓</span>
        <h2 id="r-h">Result</h2>
      </div>
      <div class="step-body" aria-live="polite">
        <div id="result" class="result wait"><h3 id="result-title">Checking your run</h3><p id="result-text">This page updates by itself. You can close it and come back with the link below.</p></div>
        <ol class="timeline">
          <li id="t-recv">Received</li>
          <li id="t-check">Checking the inputs and recomputing</li>
          <li id="t-verdict">Verdict</li>
        </ol>
        <div class="row">
          <button id="copy-link" type="button" class="btn btn-ghost">Copy link to this result</button>
          <a id="r-bundle-link" class="btn btn-ghost" href="#" download hidden>Download the checked file</a>
          <button id="another" type="button" class="btn btn-ghost">Send another run</button>
        </div>
        <details>
          <summary>Details</summary>
          <dl class="kv">
            <dt>Job</dt><dd id="r-job">-</dd>
            <dt>File fingerprint</dt><dd id="r-sha">-</dd>
            <dt>Name on board</dt><dd id="r-donor">-</dd>
            <dt>Board state</dt><dd id="r-state">-</dd>
            <dt>Filed as</dt><dd id="r-filed">-</dd>
          </dl>
          <pre id="r-summary" class="summary-box" hidden></pre>
        </details>
      </div>
    </section>

    <section id="recent" class="recent" hidden>
      <h2>Your recent runs (saved in this browser only)</h2>
      <ul id="recent-list"></ul>
    </section>
  </main>

  <aside class="mission" aria-label="Non-claim and public-benefit mission">
    <p>No room-temperature superconductor is claimed as found. Any discovery from this project will go toward development and licensing dedicated to benefiting humanity through humanitarian and physical-world (environmental) funds. Donors are not paid and the lab takes no payments.</p>
    <p style="margin-top:6px">Every number on the board is computed model output, not a measurement.</p>
  </aside>

  <footer>
    <span>RT Lab · run files shared under CC BY 4.0</span>
    <span><a href="https://github.com/${safeRepo}/issues/new?template=submit-run.yml">Send by GitHub issue instead</a></span>
  </footer>
</div>

<script>
(function(){
  'use strict';
  var MAX_BYTES = 40000000;
  var JOB_RE = /^[a-z0-9-]{3,40}$/;
  var SHA_RE = /^[0-9a-f]{64}$/;
  var BOARD_FORBIDDEN_RE = /https?:|www\\.|@|[<>\\[\\]()\`*_#|\\\\]/;
  var RECENT_KEY = 'rtlab-dropbox-recent';
  var $ = function(id){ return document.getElementById(id); };

  var state = { fromFile: false, authed: ${initialSignedIn ? 'true' : 'false'}, file: null, job: '', jobs: {}, preset: '', sending: false, pollTimer: null, pollDelay: 4000, statusUrl: '' };

  function show(el, on){ el.hidden = !on; }
  function fmtBytes(n){ return n < 1048576 ? (n/1024).toFixed(0) + ' KB' : (n/1048576).toFixed(1) + ' MB'; }
  function alertBox(el, kind, msg){ if (!msg){ el.hidden = true; el.textContent = ''; return; } el.hidden = false; el.className = 'alert ' + kind; el.textContent = msg; }

  function inferJob(name){
    var base = String(name || '').split('/').pop().split('\\\\').pop().toLowerCase();
    var stem = base.replace(/\\.tar\\.gz$/, '').replace(/\\.tgz$/, '');
    if (stem === base) return null;
    if (JOB_RE.test(stem) && state.jobs[stem]) return stem;
    var parts = stem.split('-');
    for (var i = parts.length - 1; i > 0; i--){
      var cand = parts.slice(0, i).join('-');
      if (JOB_RE.test(cand) && state.jobs[cand]) return cand;
    }
    var m = /^([a-z0-9-]{3,40})-[0-9a-f]{6,64}$/.exec(stem);
    return m ? m[1] : (JOB_RE.test(stem) ? stem : null);
  }

  // Read run.json from inside the bundle (gzip + tar, streamed, stops early). Browser-only, nothing sent.
  async function jobFromBundle(file){
    if (typeof DecompressionStream === 'undefined' || !file.stream) return null;
    var reader = file.stream().pipeThrough(new DecompressionStream('gzip')).getReader();
    var buf = new Uint8Array(0), want = null, skip = 0, dec = new TextDecoder(), total = 0;
    function str(b, a, n){ var x = b.subarray(a, a + n), e = x.indexOf(0); return dec.decode(e < 0 ? x : x.subarray(0, e)); }
    try {
      while (true){
        var r = await reader.read(); if (r.done) break;
        total += r.value.length; if (total > 200000000) break;
        var nb = new Uint8Array(buf.length + r.value.length); nb.set(buf); nb.set(r.value, buf.length); buf = nb;
        while (true){
          if (skip > 0){ var k = Math.min(skip, buf.length); buf = buf.subarray(k); skip -= k; if (skip > 0) break; }
          if (want){
            if (buf.length < want.size) break;
            var meta = JSON.parse(dec.decode(buf.subarray(0, want.size)));
            reader.cancel().catch(function(){});
            return (meta && typeof meta.job === 'string' && JOB_RE.test(meta.job)) ? meta.job : null;
          }
          if (buf.length < 512) break;
          var h = buf.subarray(0, 512);
          if (h.every(function(c){ return c === 0; })){ reader.cancel().catch(function(){}); return null; }
          var name = str(h, 0, 100), prefix = str(h, 345, 155), size = parseInt(str(h, 124, 12).trim() || '0', 8) || 0;
          var full = (prefix ? prefix + '/' : '') + name;
          buf = buf.subarray(512);
          var base = full.split('/').pop();
          if (base === 'run.json' && size > 0 && size < 1000000){ want = { size: size }; }
          else { skip = Math.ceil(size / 512) * 512; }
        }
      }
    } catch (_){}
    try { reader.cancel(); } catch (_){}
    return null;
  }

  function jobQuestion(id){ var j = state.jobs[id]; return j && j.question ? j.question : ''; }

  function setStep(id, cls){ var el = $(id); el.classList.remove('done','active','locked'); if (cls) el.classList.add(cls); }

  function refresh(){
    setStep('step-1', state.authed ? 'done' : 'active');
    $('s1-sum').hidden = true;
    show($('s1-out'), !state.authed); show($('s1-in'), state.authed);

    var hasFile = !!state.file;
    var hasJob = JOB_RE.test(state.job);
    setStep('step-2', !state.authed ? 'locked' : (hasFile && hasJob ? 'done' : 'active'));
    var ready = state.authed && hasFile && hasJob;
    setStep('step-3', ready ? 'active' : 'locked');

    var why = '';
    if (!state.authed) why = 'Sign in first.';
    else if (!hasFile) why = 'Drop your .tgz file in step 2.';
    else if (!hasJob) why = 'Pick the job this run is for.';
    else if (!$('attest-check').checked) why = 'Tick the box above to send.';
    $('submit-why').textContent = why;
    $('submit-btn').disabled = state.sending || !ready || !$('attest-check').checked;
  }

  function colabUrl(id){ return 'https://colab.research.google.com/github/${safeRepo}/blob/main/notebooks/' + encodeURIComponent(id) + '.ipynb'; }

  function makeColabBtn(id){
    var a = document.createElement('a');
    a.className = 'btn btn-ghost job-colab';
    a.target = '_blank';
    a.rel = 'noopener';
    a.href = colabUrl(id);
    a.textContent = 'Open in Colab';
    a.addEventListener('click', function(e){ e.stopPropagation(); });
    return a;
  }

  function renderJobs(){
    var box = $('jobs'); box.textContent = '';
    Object.keys(state.jobs).sort().forEach(function(id){
      var j = state.jobs[id] || {};
      var lab = document.createElement('label'); lab.className = 'job' + (state.job === id ? ' sel' : '');
      var r = document.createElement('input'); r.type = 'radio'; r.name = 'job'; r.value = id; r.checked = state.job === id;
      r.addEventListener('change', function(){ chooseJob(id, false); });
      var txt = document.createElement('span'); txt.className = 'job-body';
      var q = document.createElement('span'); q.className = 'q'; q.textContent = j.question || id;
      var meta = document.createElement('span'); meta.className = 'jid'; meta.textContent = id;
      if (j.state){ var p = document.createElement('span'); p.className = 'pill'; p.textContent = j.state; meta.appendChild(p); }
      txt.appendChild(q); txt.appendChild(meta);
      lab.appendChild(r); lab.appendChild(txt); lab.appendChild(makeColabBtn(id)); box.appendChild(lab);
    });
  }

  function chooseJob(id, auto){
    state.job = id;
    var det = $('detected');
    if (auto && id){
      det.hidden = false; det.textContent = '';
      var b = document.createElement('strong'); b.textContent = (state.fromFile ? 'Found in the file: ' : 'Job: ') + id;
      det.appendChild(b);
      var q = jobQuestion(id);
      if (q){ det.appendChild(document.createElement('br')); det.appendChild(document.createTextNode(q)); }
      var wrong = document.createElement('button'); wrong.type = 'button'; wrong.className = 'btn btn-ghost'; wrong.style.marginTop = '8px'; wrong.textContent = 'Not this job?';
      wrong.addEventListener('click', function(){ det.hidden = true; $('job-why').textContent = ''; show($('job-picker'), true); renderJobs(); });
      det.appendChild(document.createElement('br')); det.appendChild(wrong);
      show($('job-picker'), false);
    } else {
      renderJobs();
    }
    refresh();
  }

  async function pickFile(f){
    alertBox($('file-alert'), 'error', '');
    if (!f) return;
    if (!state.authed){ alertBox($('file-alert'), 'error', 'Sign in with GitHub first (step 1), then drop the file again.'); return; }
    if (!/\\.(tgz|tar\\.gz)$/i.test(f.name)){ alertBox($('file-alert'), 'error', 'That is not a .tgz file. Look for the file your notebook saved, named like mgb2-grid-24-....tgz.'); return; }
    if (f.size === 0){ alertBox($('file-alert'), 'error', 'That file is empty.'); return; }
    if (f.size > MAX_BYTES){ alertBox($('file-alert'), 'error', 'That file is ' + fmtBytes(f.size) + '. The limit is 40 MB.'); return; }
    state.file = f;
    $('file-name').textContent = f.name + ' · ' + fmtBytes(f.size);
    show($('dropzone'), false); show($('file-card'), true);
    show($('job-picker'), false);
    var det = $('detected'); det.hidden = false; det.textContent = 'Reading the file...';
    var fromFile = await jobFromBundle(f);
    if (state.file !== f) return;
    if (fromFile){ state.fromFile = true; chooseJob(fromFile, true); refresh(); return; }
    state.fromFile = false;
    var inferred = state.preset || inferJob(f.name);
    if (inferred && (state.jobs[inferred] || !Object.keys(state.jobs).length)){ chooseJob(inferred, true); }
    else { det.hidden = true; $('job-why').textContent = 'We could not find it inside the file.'; show($('job-picker'), true); chooseJob('', false); }
    refresh();
  }

  function clearFile(){
    state.file = null; if (!state.preset) state.job = '';
    $('file-input').value = '';
    show($('dropzone'), true); show($('file-card'), false); show($('job-picker'), false); $('detected').hidden = true;
    refresh();
  }

  // ---- recent uploads (this browser only) ----
  function recentLoad(){ try { var v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(v) ? v : []; } catch (_){ return []; } }
  function recentSave(item){
    var list = recentLoad().filter(function(x){ return x && x.sha !== item.sha; });
    list.unshift(item); list = list.slice(0, 8);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch (_){}
    recentRender();
  }
  function recentRender(){
    var list = recentLoad().filter(function(x){ return x && JOB_RE.test(x.job) && SHA_RE.test(x.sha); });
    var ul = $('recent-list'); ul.textContent = '';
    list.forEach(function(x){
      var li = document.createElement('li'); var a = document.createElement('a');
      a.href = '#status/' + x.job + '/' + x.sha;
      var l = document.createElement('span'); l.textContent = x.job + ' · ' + (x.name || x.sha.slice(0, 10));
      var r = document.createElement('span'); r.textContent = x.status || 'sent';
      a.appendChild(l); a.appendChild(r); li.appendChild(a); ul.appendChild(li);
    });
    show($('recent'), list.length > 0);
  }

  // ---- result ----
  var LABELS = {
    queued: ['Checking your run', 'The checker is working on it. This page updates by itself, so you can leave it open or come back later with the link.'],
    accepted: ['Accepted. Thank you.', 'Your run passed the checks and is on the public board.'],
    rejected: ['Not accepted', 'The checker found a problem with this file. The reason is in Details below. Nothing was added to the board.'],
    error: ['Stuck on our side', 'Your file is safely stored, but the checker could not be started. Nothing for you to do: it will be retried. Check back later.']
  };
  function tl(id, cls){ var el = $(id); el.className = cls || ''; }

  function renderStatus(d){
    show($('result-step'), true);
    var s = d.status || 'queued';
    var lab = LABELS[s] || LABELS.queued;
    $('result').className = 'result ' + (s === 'accepted' ? 'ok' : (s === 'rejected' || s === 'error') ? 'bad' : 'wait');
    $('result-title').textContent = lab[0]; $('result-text').textContent = lab[1];
    tl('t-recv', 'done');
    if (s === 'queued'){ tl('t-check', 'now'); tl('t-verdict', ''); }
    else if (s === 'accepted'){ tl('t-check', 'done'); tl('t-verdict', 'done'); }
    else if (s === 'rejected'){ tl('t-check', 'done'); tl('t-verdict', 'bad'); }
    else { tl('t-check', 'bad'); tl('t-verdict', ''); }
    $('r-job').textContent = d.job || '-'; $('r-sha').textContent = d.sha256 || '-';
    $('r-donor').textContent = d.donor || 'anonymous'; $('r-state').textContent = d.job_state || '-'; $('r-filed').textContent = d.filed || '-';
    if (d.summary){ $('r-summary').hidden = false; $('r-summary').textContent = d.summary; if (s === 'rejected') $('result-step').querySelector('details').open = true; } else { $('r-summary').hidden = true; }
    if (d.bundle_url){ $('r-bundle-link').hidden = false; $('r-bundle-link').href = d.bundle_url; } else { $('r-bundle-link').hidden = true; }
    if (d.job && d.sha256){ var list = recentLoad(); for (var i = 0; i < list.length; i++){ if (list[i].sha === d.sha256 && list[i].status !== s){ list[i].status = s; try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch (_){} recentRender(); } } }
  }

  function stopPolling(){ if (state.pollTimer !== null){ clearTimeout(state.pollTimer); state.pollTimer = null; } }
  async function poll(url){
    stopPolling(); state.statusUrl = url;
    try {
      var res = await fetch(url, { cache: 'no-store' });
      if (res.status === 404){ renderStatus({ status: 'error' }); $('result-title').textContent = 'Result not found'; $('result-text').textContent = 'This link does not match an uploaded file.'; return; }
      if (!res.ok) throw new Error('HTTP ' + res.status);
      var d = await res.json(); renderStatus(d);
      if (d.status === 'accepted' || d.status === 'rejected') return;
      state.pollTimer = setTimeout(function(){ state.pollDelay = Math.min(state.pollDelay + 2000, 15000); poll(url); }, state.pollDelay);
    } catch (_){
      state.pollTimer = setTimeout(function(){ poll(url); }, 8000);
    }
  }
  function openStatus(job, sha){
    state.pollDelay = 4000;
    show($('result-step'), true);
    poll('/api/status/' + job + '/' + sha);
    $('result-step').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ---- upload with progress ----
  function send(){
    var donor = ($('donor-input').value || '').replace(/\\s+/g, ' ').trim();
    if (donor && (donor.length > 40 || BOARD_FORBIDDEN_RE.test(donor))){ alertBox($('form-alert'), 'error', 'Board name: plain words only, 40 characters at most, no links or @ names.'); return; }
    var fd = new FormData();
    fd.append('file', state.file, state.file.name);
    fd.append('job', state.job);
    fd.append('donor', donor);
    fd.append('ran_in_own_account', 'true');
    fd.append('license', 'CC-BY-4.0');
    state.sending = true; refresh();
    alertBox($('form-alert'), 'info', 'Sending...');
    show($('progress'), true); $('progress-bar').style.width = '0%';
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/submit');
    xhr.withCredentials = true;
    xhr.upload.onprogress = function(e){ if (e.lengthComputable){ var p = Math.round(e.loaded / e.total * 100); $('progress-bar').style.width = p + '%'; alertBox($('form-alert'), 'info', 'Sending... ' + p + '%'); } };
    xhr.onerror = function(){ state.sending = false; refresh(); show($('progress'), false); alertBox($('form-alert'), 'error', 'The connection dropped. Check your internet and press Send run again.'); };
    xhr.onload = function(){
      state.sending = false; show($('progress'), false);
      var d = null; try { d = JSON.parse(xhr.responseText); } catch (_){}
      if (xhr.status === 401){ state.authed = false; refresh(); alertBox($('form-alert'), 'error', 'Your sign-in expired. Sign in again (step 1), then send.'); return; }
      if (xhr.status < 200 || xhr.status >= 300 || !d || !d.ok){ refresh(); alertBox($('form-alert'), 'error', (d && d.error) ? d.error : ('Upload failed (HTTP ' + xhr.status + '). Please try again.')); return; }
      alertBox($('form-alert'), 'info', d.duplicate ? 'We already had this exact file, so here is its result.' : 'Sent. The checker has started.');
      recentSave({ job: d.job, sha: d.sha256, name: state.file.name, status: 'queued', at: Date.now() });
      history.replaceState(null, '', '#status/' + d.job + '/' + d.sha256);
      refresh();
      openStatus(d.job, d.sha256);
    };
    xhr.send(fd);
  }

  // ---- wiring ----
  $('file-input').addEventListener('change', function(){ pickFile(this.files && this.files[0]); });
  $('file-clear').addEventListener('click', clearFile);
  $('attest-check').addEventListener('change', refresh);
  $('upload-form').addEventListener('submit', function(e){ e.preventDefault(); if (!$('submit-btn').disabled) send(); });
  $('logout-btn').addEventListener('click', async function(){ try { await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin' }); } catch (_){} state.authed = false; clearFile(); refresh(); });
  $('another').addEventListener('click', function(){ stopPolling(); show($('result-step'), false); history.replaceState(null, '', location.pathname + location.search); alertBox($('form-alert'), '', ''); clearFile(); $('step-2').scrollIntoView({ behavior: 'smooth' }); });
  $('copy-link').addEventListener('click', async function(){ var b = this; try { await navigator.clipboard.writeText(location.href); b.textContent = 'Link copied'; } catch (_){ b.textContent = 'Copy the address bar'; } setTimeout(function(){ b.textContent = 'Copy link to this result'; }, 2500); });

  var dz = $('dropzone'), veil = $('drop-veil'), depth = 0;
  ['dragenter','dragover'].forEach(function(ev){ dz.addEventListener(ev, function(e){ e.preventDefault(); dz.classList.add('dragover'); }); });
  ['dragleave','drop'].forEach(function(ev){ dz.addEventListener(ev, function(){ dz.classList.remove('dragover'); }); });
  window.addEventListener('dragenter', function(e){ if (e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0){ depth++; veil.hidden = false; } });
  window.addEventListener('dragleave', function(){ depth = Math.max(0, depth - 1); if (!depth) veil.hidden = true; });
  window.addEventListener('dragover', function(e){ e.preventDefault(); });
  window.addEventListener('drop', function(e){ e.preventDefault(); depth = 0; veil.hidden = true; var f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (f){ if (state.file) clearFile(); pickFile(f); } });
  window.addEventListener('hashchange', route);

  function route(){
    var h = (location.hash || '').replace(/^#/, '').split('/');
    if (h[0] === 'status' && JOB_RE.test(h[1] || '') && SHA_RE.test(h[2] || '')) openStatus(h[1], h[2]);
  }

  async function loadMe(){ try { var r = await fetch('/api/me', { credentials: 'same-origin' }); if (r.ok){ var me = await r.json(); state.authed = !!(me && me.authenticated && me.login); if (state.authed) $('auth-login').textContent = '@' + me.login; refresh(); } } catch (_){} }
  // Point the "make one in Colab" guide at the preselected job, else a needed MgB2 job (shortest), else any.
  function guideJob(){
    var ids = Object.keys(state.jobs).sort();
    var needed = ids.filter(function(id){ var st = (state.jobs[id] || {}).state || ''; return st === 'open' || st === 'needs a second run'; });
    var pick = (state.preset && state.jobs[state.preset]) ? state.preset : (needed.filter(function(id){ return id.indexOf('mgb2-grid-') === 0 && id !== 'mgb2-grid-16'; })[0] || needed[0] || ids[0]);
    if (!pick) return;
    var q = jobQuestion(pick);
    $('guide-job').textContent = pick + (q ? ' (' + q + ')' : '');
    $('guide-open').href = colabUrl(pick);
    var gbox = $('guide-jobs');
    if (gbox){
      gbox.textContent = '';
      ids.forEach(function(id){
        var j = state.jobs[id] || {};
        var row = document.createElement('div'); row.className = 'job'; row.style.cursor = 'default';
        var txt = document.createElement('span'); txt.className = 'job-body';
        var qs = document.createElement('span'); qs.className = 'q'; qs.textContent = j.question || id;
        var meta = document.createElement('span'); meta.className = 'jid'; meta.textContent = id;
        if (j.state){ var p = document.createElement('span'); p.className = 'pill'; p.textContent = j.state; meta.appendChild(p); }
        txt.appendChild(qs); txt.appendChild(meta);
        row.appendChild(txt); row.appendChild(makeColabBtn(id)); gbox.appendChild(row);
      });
      show($('guide-all-wrap'), ids.length > 1);
    }
  }

  async function loadJobs(){
    try {
      var r = await fetch('/api/jobs'); if (!r.ok) throw new Error();
      var d = await r.json(); state.jobs = (d && d.jobs && typeof d.jobs === 'object') ? d.jobs : {};
    } catch (_){ state.jobs = {}; }
    var q = new URLSearchParams(location.search).get('job');
    if (q && JOB_RE.test(q)){ state.preset = q; state.job = q; }
    guideJob();
    if (state.file) pickFile(state.file);
    refresh();
  }

  recentRender();
  refresh();
  loadMe();
  loadJobs();
  route();
})();
</script>
</body>
</html>`;
}
