"""The case page's one HTML document (see ``casepage.py``). No external
script, font or image; every value is put on the page as text, never as
markup, because a log line is data."""

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hider case</title>
<style>
:root {
  --bg: #f6f5f1; --panel: #ffffff; --ink: #1c1b18; --muted: #6b6860; --line: #dedbd2;
  --claude: #2f5d8a; --claude-bg: #eef3f8; --hider: #8a4b12; --hider-bg: #fbf1e3;
  --hid: #ffe2b0; --hid-ink: #5c3200; --lab: #dbe7f5; --lab-ink: #1d3f66;
  --ok: #2c6e49; --bad: #a12b2b; --warn-bg: #fff4d6; --mono: ui-monospace, SFMono-Regular, Menlo, monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #161614; --panel: #1f1f1c; --ink: #ecebe6; --muted: #a09d93; --line: #35342f;
    --claude: #8fb8e0; --claude-bg: #1d2731; --hider: #e0a565; --hider-bg: #2c2317;
    --hid: #5a3b10; --hid-ink: #ffdca8; --lab: #23364d; --lab-ink: #c5dcf5;
    --ok: #7cc49a; --bad: #f08a8a; --warn-bg: #3a3118;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
header { display: flex; gap: 12px; align-items: center; padding: 10px 16px;
  border-bottom: 1px solid var(--line); background: var(--panel); position: sticky; top: 0; z-index: 5; }
header h1 { font-size: 16px; margin: 0; font-weight: 650; }
.badge { font-size: 12px; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--line); color: var(--muted); }
.badge.demo { background: var(--warn-bg); color: var(--ink); }
.badge.real { background: var(--hider-bg); color: var(--hider); border-color: var(--hider); }
.grow { flex: 1; }
button { font: inherit; padding: 6px 12px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--panel); color: var(--ink); cursor: pointer; }
button.primary { background: var(--claude); border-color: var(--claude); color: #fff; }
@media (prefers-color-scheme: dark) { button.primary { color: #10161c; } }
button:disabled { opacity: .5; cursor: default; }
input, select, textarea { font: inherit; padding: 7px 9px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--panel); color: var(--ink); width: 100%; }
main { max-width: 1500px; margin: 0 auto; padding: 16px; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 16px; margin-bottom: 14px; }
.start { max-width: 640px; margin: 24px auto; }
.start h2 { margin: 0 0 4px; font-size: 18px; }
.start p.lead { margin: 0 0 14px; color: var(--muted); }
.field { margin: 12px 0; }
.field label { display: block; font-size: 13px; color: var(--muted); margin-bottom: 4px; }
.row { display: flex; gap: 8px; align-items: center; }
.row > * { flex: 1; } .row > button { flex: none; }
.modes { display: flex; gap: 8px; }
.modes label { flex: 1; border: 1px solid var(--line); border-radius: 8px; padding: 10px; cursor: pointer; color: var(--ink); font-size: 14px; }
.modes label.on { border-color: var(--claude); background: var(--claude-bg); }
.modes input { width: auto; margin-right: 6px; }
.modes small { display: block; color: var(--muted); }
.hint { font-size: 13px; color: var(--muted); margin-top: 4px; }
.ok { color: var(--ok); } .bad { color: var(--bad); }
.list { border: 1px solid var(--line); border-radius: 6px; margin-top: 4px; max-height: 220px; overflow: auto; }
.list div { padding: 6px 9px; cursor: pointer; font-family: var(--mono); font-size: 13px; }
.list div:hover { background: var(--claude-bg); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.chips span { font-size: 12px; padding: 2px 8px; border: 1px dashed var(--line); border-radius: 999px; cursor: pointer; }
.note { background: var(--warn-bg); border-radius: 8px; padding: 10px 12px; font-size: 13px; white-space: pre-wrap; margin: 10px 0; }

.heads, .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.heads { position: sticky; top: 49px; z-index: 4; background: var(--bg); padding: 8px 0; }
.heads div { font-weight: 650; padding: 6px 10px; border-radius: 8px; }
.heads .c { background: var(--claude-bg); color: var(--claude); }
.heads .h { background: var(--hider-bg); color: var(--hider); }
.heads small { font-weight: 400; color: var(--muted); margin-left: 6px; }
.step { margin-bottom: 10px; }
.step .what { font-size: 12px; color: var(--muted); margin: 0 0 3px 2px; display: flex; gap: 8px; }
.cell { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px;
  overflow: auto; max-height: 340px; }
.cell.c { border-left: 3px solid var(--claude); } .cell.h { border-left: 3px solid var(--hider); }
.cell.open { max-height: none; }
.cell pre { margin: 0; font: 12.5px/1.45 var(--mono); white-space: pre-wrap; word-break: break-word; }
.cell.text pre { font: 14px/1.5 inherit; }
.answer .cell { max-height: none; border-width: 1px 1px 1px 3px; }
.answer .cell pre { font: 14.5px/1.55 inherit; }
.lab { background: var(--lab); color: var(--lab-ink); border-radius: 4px; padding: 0 3px; }
.hid { background: var(--hid); color: var(--hid-ink); border-radius: 4px; padding: 0 3px; }
.lab.hot, .hid.hot { outline: 2px solid var(--claude); }
.wide { grid-column: 1 / -1; }
.msg { border-radius: 8px; padding: 8px 12px; font-size: 13.5px; background: var(--warn-bg); white-space: pre-wrap; }
.msg.bad { border: 1px solid var(--bad); }
.guide { background: #fff; border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; margin-bottom: 10px; font-size: 14px; }
.guide h3 { margin: 0 0 8px; font-size: 15px; }
.guide ol { margin: 0 0 10px; padding-left: 20px; }
.guide li { margin: 3px 0; }
.guide .ex { display: block; width: 100%; text-align: left; margin: 6px 0 0; padding: 8px 10px; font-size: 13.5px; white-space: normal; }
.more { font-size: 12px; color: var(--muted); cursor: pointer; margin: 2px 0 0 2px; }
.ask { position: sticky; bottom: 0; background: var(--bg); padding: 10px 0 14px; }
.ask .row textarea { min-height: 46px; resize: vertical; }
.working { font-size: 13px; color: var(--muted); margin: 4px 2px; }
#hidebtn { position: fixed; display: none; z-index: 9; background: var(--hider); color: #fff; border-color: var(--hider); box-shadow: 0 2px 8px rgba(0,0,0,.25); }
#held .step { border: 2px solid var(--hider); border-radius: 10px; padding: 10px; background: var(--hider-bg); }
#held .acts { display: flex; gap: 8px; margin-top: 8px; align-items: center; }
#held .acts span { font-size: 13px; color: var(--muted); }
.hide { display: none !important; }
</style>
</head>
<body>
<header>
  <h1>Hider</h1>
  <span id="mode" class="badge">not started</span>
  <span id="casename" class="badge hide"></span>
  <span class="grow"></span>
  <span id="cost" class="badge hide"></span>
  <button id="save" class="hide" title="Write both sides of this case, real values included, to a private file on this machine">Save this case</button>
  <button id="close" class="hide">Close case</button>
</header>

<main>
<section id="start" class="start">
  <div class="card">
    <h2>Start a case</h2>
    <p class="lead">Claude works on labels. This page shows you what stands behind each one.</p>

    <div class="field">
      <label>Where</label>
      <div class="modes">
        <label id="m-demo"><input type="radio" name="mode" value="demo">Demo
          <small>Invented customers, no sign-in. Safe to show to anyone.</small></label>
        <label id="m-real"><input type="radio" name="mode" value="real">Real cluster
          <small>Your site map and your Kibana sign-in. Real values on the right.</small></label>
      </div>
    </div>

    <div id="setup" class="hide">
      <div class="note" id="setupnote">This machine is not set up yet. Give the two files once; they are saved in hider.local.json.</div>
      <div class="field"><label>Site map file</label><input id="s-elastic" placeholder="/path/to/site-map.json"></div>
      <div class="field"><label>Site profile file (optional)</label><input id="s-profile" placeholder="/path/to/profile.json"></div>
      <button id="s-save">Save</button> <span id="s-msg" class="hint"></span>
    </div>

    <div id="real" class="hide">
      <div class="field">
        <label>Cluster</label>
        <div class="row"><select id="cluster"></select><button id="signin">Sign in</button></div>
        <div id="signmsg" class="hint"></div>
        <div class="hint"><a href="#" id="resetup">Change the site map or profile</a></div>
      </div>
    </div>

    <div id="ready" class="hide">
      <div id="vocab" class="hint"></div>
      <div class="field"><label>Case name</label><input id="c-name" placeholder="ticket number or a short name" maxlength="64"></div>
      <div class="field">
        <label>Customer</label>
        <input id="c-customer" placeholder="type part of the customer's name" autocomplete="off">
        <div id="found" class="list hide"></div>
        <div id="demo-tenants" class="chips"></div>
        <div class="hint">Searched in the names the bridge already read, on this machine. Claude gets a label, never the name.</div>
      </div>
      <div class="field"><label>Also hide (optional, one per line: a short name, a person)</label>
        <textarea id="c-extra" rows="2"></textarea></div>
      <div id="stops" class="note hide"></div>
      <button id="go" class="primary">Start case</button> <span id="c-msg" class="hint bad"></span>
    </div>
  </div>
</section>

<section id="case" class="hide">
  <div class="heads">
    <div class="c">What Claude sees and does<small>labels and aliases only</small></div>
    <div class="h">What Hider knows<small>the real value behind each one &middot; select text here to hide it</small></div>
  </div>
  <div id="feed"></div>
  <div id="held"></div>
  <div class="ask">
    <div class="working"><label title="With this on, every reply waits here until you release or refuse it. Claude sees nothing until you decide."><input type="checkbox" id="hold" style="width:auto"> Hold each reply until I release it</label>
      &middot; <label title="Claude Code stops a question when it has spent this much">limit per question $ <input type="number" id="budget" value="3" min="0.1" max="50" step="0.5" style="width:70px;padding:2px 6px"></label>
      <span id="working" class="hide"> &middot; Claude is working&hellip;</span></div>
    <div class="row">
      <textarea id="q" placeholder="Ask about this case. Say 'the seeded tenant' rather than the customer's name."></textarea>
      <button id="send" class="primary">Ask</button>
    </div>
  </div>
</section>
</main>
<button id="hidebtn">Hide this from now on</button>

<script>
"use strict";
const KEY = new URLSearchParams(location.search).get("k") || "";
const $ = id => document.getElementById(id);
let seen = 0, pairs = 0, inCase = false, demoShown = false, accept = false, picked = "";

async function api(path, body) {
  const opt = {headers: {"X-Hider-Key": KEY}};
  if (body !== undefined) {
    opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.message || j.error || "failed"), {code: j.error});
  return j;
}
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/* ---- both sides of one text ---- */
function sides(list) {
  const left = el("pre"), right = el("pre");
  let hidden = 0, renamed = 0;
  for (const s of list || []) {
    if ("t" in s) { left.append(s.t); right.append(s.t); continue; }
    const id = "p" + (++pairs);
    const a = el("span", "lab", s.l), b = el("span", "hid", s.v);
    a.dataset.pair = b.dataset.pair = id;
    a.title = "Hider knows this as: " + s.v;
    b.title = "Claude sees: " + s.l + "  (" + s.k + ")";
    left.append(a); right.append(b);
    if (s.k === "cluster" || s.k === "index" || s.k === "field") renamed++; else hidden++;
  }
  return {left, right, hidden, renamed};
}
function count(n, one, many) { return n + " " + (n === 1 ? one : many); }

function step(title, list, opts) {
  opts = opts || {};
  const s = sides(list);
  const wrap = el("div", "step" + (opts.cls ? " " + opts.cls : ""));
  const what = el("div", "what");
  what.append(el("span", "", title));
  if (opts.extra) what.append(el("span", "", opts.extra));
  wrap.append(what);
  const pair = el("div", "pair");
  const c = el("div", "cell c" + (opts.text ? " text" : "")), h = el("div", "cell h" + (opts.text ? " text" : ""));
  c.append(s.left); h.append(s.right);
  pair.append(c, h); wrap.append(pair);
  const bits = [];
  if (s.hidden) bits.push(count(s.hidden, "value hidden", "values hidden"));
  if (s.renamed) bits.push(count(s.renamed, "name replaced", "names replaced"));
  const foot = el("div", "more", bits.join(" · "));
  if ((s.left.textContent || "").length > 900) {
    const t = el("span", "", (bits.length ? " · " : "") + "show all");
    t.onclick = () => { const on = c.classList.toggle("open"); h.classList.toggle("open", on); t.textContent = (bits.length ? " · " : "") + (on ? "show less" : "show all"); };
    foot.append(t);
  }
  if (foot.textContent) wrap.append(foot);
  return wrap;
}
function notice(text, bad) {
  const wrap = el("div", "step"); wrap.append(el("div", "msg" + (bad ? " bad" : ""), text)); return wrap;
}

/* What to do with an open case, shown until the first question. An example
   fills the box and sends nothing. */
function guide(ev) {
  const g = el("div", "guide"); g.id = "guide";
  g.append(el("h3", "", "What to do now"));
  const ol = el("ol");
  for (const t of [
    "Type a question in the box below and press Ask, or click an example to fill the box.",
    "Each step Claude takes then appears here in two columns: on the left what Claude sees, on the right the same step with the real names put back, highlighted.",
    "A name on the right that Claude should not have seen? Select it there and press \"Hide this from now on\".",
    "Call the customer \"the seeded tenant\". Claude knows it only as " + ((ev.seeded[0] || {}).label || "a label") + ".",
  ]) ol.append(el("li", "", t));
  g.append(ol);
  const on = ev.mode === "real" && ev.where ? " Work on cluster " + ev.where + "." : "";
  for (const q of [
    "Find the main error kinds for the seeded tenant in the last 3 days, how many documents each has and when each started. Then give the most likely cause." + on,
    "Which jobs of the seeded tenant failed in the last 7 days, and with which errors?" + on,
    "Fetch the five newest error documents for the seeded tenant and quote the most informative message exactly as shown to you." + on,
  ]) {
    const b = el("button", "ex", q);
    b.onclick = () => { $("q").value = q; $("q").focus(); };
    g.append(b);
  }
  g.append(el("div", "hint", "One question takes one to eight minutes and costs about $0.30 to $1 of Claude usage."));
  return g;
}

function draw(ev) {
  const f = $("feed");
  if (ev.kind === "opened") {
    const lines = ev.seeded.map(s => s.value + "  →  Claude sees " + s.label);
    f.append(notice("Case opened. Hidden from the start:\n" + lines.join("\n")));
    f.append(guide(ev));
  } else if (ev.kind === "ask") {
    const g = $("guide"); if (g) g.remove();
    f.append(step("You asked", ev.sides, {text: true, extra: ev.hidden ? "names in your question were replaced before sending" : ""}));
  } else if (ev.kind === "say") {
    f.append(step("Claude says", ev.sides, {text: true}));
  } else if (ev.kind === "call") {
    f.append(step("Claude calls " + ev.tool, ev.sides));
  } else if (ev.kind === "result") {
    f.append(step(ev.error ? "Hider refused" : "Hider returned", ev.sides));
  } else if (ev.kind === "answer") {
    const cost = typeof ev.cost === "number" ? "$" + ev.cost.toFixed(2) : "";
    f.append(step("Answer", ev.sides, {text: true, cls: "answer",
      extra: [ev.seconds ? ev.seconds + " s" : "", cost, ev.blocked ? ev.blocked + " blocked tool calls" : ""].filter(Boolean).join(" · ")}));
  } else if (ev.kind === "refused") {
    f.append(notice("Not sent to Claude. " + ev.reasons.join("\n"), true));
  } else if (ev.kind === "failed") {
    f.append(notice("Claude Code stopped (" + ev.code + "). " + ev.message, true));
  } else if (ev.kind === "hold") {
    f.append(notice(ev.on ? "Hold is on: every reply now waits for you before Claude gets it."
                          : "Hold is off: replies go to Claude at once."));
  } else if (ev.kind === "withheld") {
    f.append(notice("You refused that reply. Claude was told it was not released.", true));
  } else if (ev.kind === "hidden") {
    f.append(notice("Hidden from now on: “" + ev.value + "” → " + ev.labels.join(", ") + ". " +
      (ev.seen_before ? "Claude already received it in " + count(ev.seen_before, "place", "places") + " above; that cannot be taken back."
                      : "Claude had not received it.")));
  }
}

/* hovering a label lights up its real value, and the other way round */
document.addEventListener("mouseover", e => {
  const p = e.target && e.target.dataset && e.target.dataset.pair;
  document.querySelectorAll(".hot").forEach(n => n.classList.remove("hot"));
  if (p) document.querySelectorAll('[data-pair="' + p + '"]').forEach(n => n.classList.add("hot"));
});

/* select text on Hider's side to hide it */
document.addEventListener("mouseup", () => {
  const b = $("hidebtn"), sel = window.getSelection();
  const text = sel ? sel.toString().trim() : "";
  const node = sel && sel.anchorNode ? (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement) : null;
  if (!inCase || !text || text.length > 128 || text.includes("\n") || !node || !node.closest(".cell.h")) { b.style.display = "none"; return; }
  const r = sel.getRangeAt(0).getBoundingClientRect();
  b.style.left = Math.max(8, r.left) + "px"; b.style.top = (r.bottom + 6) + "px"; b.style.display = "block";
  b.onclick = async () => {
    b.style.display = "none";
    try { await api("/api/hide", {text}); } catch (e) { $("feed").append(notice("Could not hide it: " + e.message, true)); }
    sel.removeAllRanges();
  };
});

/* ---- the start screen ---- */
function setMode(m) {
  for (const k of ["demo", "real"]) $("m-" + k).classList.toggle("on", k === m);
  document.querySelector('input[name=mode][value="' + m + '"]').checked = true;
}
document.querySelectorAll("input[name=mode]").forEach(r => r.onchange = async () => {
  setMode(r.value); accept = false; $("stops").classList.add("hide");
  if (r.value === "demo") { try { await api("/api/demo", {}); } catch (e) { $("c-msg").textContent = e.message; } }
  tick();
});
$("s-save").onclick = async () => {
  try { await api("/api/settings", {elastic: $("s-elastic").value, profile: $("s-profile").value}); $("s-msg").textContent = "saved"; forceSetup = false; tick(); }
  catch (e) { $("s-msg").textContent = e.message; }
};
let forceSetup = false;
$("resetup").onclick = e => { e.preventDefault(); forceSetup = true; tick(); };
$("signin").onclick = async () => {
  try { await api("/api/signin", {cluster: $("cluster").value}); } catch (e) { $("signmsg").textContent = e.message; }
  tick();
};
let searchTimer = null;
$("c-customer").oninput = () => {
  picked = "";
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const box = $("found"), q = $("c-customer").value;
    box.textContent = "";
    if (q.trim().length < 2) { box.classList.add("hide"); return; }
    let names = [];
    try { names = (await api("/api/tenants?q=" + encodeURIComponent(q))).names; } catch (e) {}
    for (const n of names) {
      const d = el("div", "", n);
      d.onclick = () => { $("c-customer").value = n; picked = n; box.classList.add("hide"); };
      box.append(d);
    }
    box.classList.toggle("hide", !names.length);
  }, 180);
};
$("go").onclick = async () => {
  $("c-msg").textContent = "";
  const extra = $("c-extra").value.split("\n").map(s => s.trim()).filter(Boolean);
  try {
    await api("/api/case", {name: $("c-name").value.trim(), customer: $("c-customer").value.trim(), extra, accept});
    tick();
  } catch (e) {
    if (e.code === "readable_findings") {
      $("stops").textContent = "Some names stay readable on this cluster:\n" + e.message + "\n\nPress Start case again to go on anyway.";
      $("stops").classList.remove("hide"); accept = true;
    } else $("c-msg").textContent = e.message;
  }
};

function enterCase() {
  inCase = true; seen = 0; $("feed").textContent = "";
  $("start").classList.add("hide"); $("case").classList.remove("hide");
  for (const id of ["save", "close", "cost", "casename"]) $(id).classList.remove("hide");
  poll();
}
function leaveCase() {
  inCase = false; accept = false;
  $("case").classList.add("hide"); $("start").classList.remove("hide");
  for (const id of ["save", "close", "cost", "casename"]) $(id).classList.add("hide");
  tick();
}
$("close").onclick = async () => { try { await api("/api/close", {}); } catch (e) {} leaveCase(); };
$("save").onclick = async () => {
  try { const r = await api("/api/save", {}); $("feed").append(notice("Saved, with real values, to " + r.path)); }
  catch (e) { $("feed").append(notice("Could not save: " + e.message, true)); }
};
async function send() {
  const text = $("q").value.trim();
  if (!text) return;
  $("send").disabled = true;
  try { await api("/api/ask", {text, budget: Number($("budget").value) || 3}); $("q").value = ""; }
  catch (e) { $("feed").append(notice(e.message, true)); $("send").disabled = false; }
}
$("send").onclick = send;
$("q").addEventListener("keydown", e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); } });

let heldShown = "";
function drawHeld(h) {
  const box = $("held");
  const sig = h ? h.id + ":" + JSON.stringify(h.sides).length : "";
  if (sig === heldShown) {
    if (h) { const t = box.querySelector(".acts span"); if (t) t.textContent = left(h); }
    return;
  }
  heldShown = sig; box.textContent = "";
  if (!h) return;
  const s = step("HELD · reply of " + h.tool + " · Claude has not received this", h.sides);
  const acts = el("div", "acts");
  const go = el("button", "primary", "Release to Claude"), no = el("button", "", "Refuse");
  go.onclick = () => decide(h.id, true); no.onclick = () => decide(h.id, false);
  acts.append(go, no, el("span", "", left(h)));
  s.append(acts); box.append(s);
  window.scrollTo(0, document.body.scrollHeight);
}
function left(h) {
  const s = Math.max(0, Math.round(h.limit - h.waited));
  return "Select a name on the right to hide it first. Refused by itself in " + s + " s.";
}
async function decide(id, send) {
  try { await api("/api/release", {id, send}); } catch (e) { $("feed").append(notice(e.message, true)); }
}
$("hold").onchange = async e => {
  try { await api("/api/hold", {on: e.target.checked}); } catch (err) { e.target.checked = !e.target.checked; $("feed").append(notice(err.message, true)); }
};

async function poll() {
  if (!inCase) return;
  try {
    const r = await api("/api/events?since=" + seen);
    $("hold").checked = !!r.hold;
    drawHeld(r.held);
    const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 120;
    for (const ev of r.events) { draw(ev); seen = Math.max(seen, ev.seq); }
    $("working").classList.toggle("hide", !r.busy);
    $("send").disabled = r.busy;
    $("cost").textContent = "$" + Number(r.cost || 0).toFixed(2) + " this case";
    if (r.events.length && atEnd) window.scrollTo(0, document.body.scrollHeight);
  } catch (e) {}
  setTimeout(poll, 700);
}

async function tick() {
  if (inCase) return;
  let s;
  try { s = await api("/api/state"); } catch (e) { setTimeout(tick, 2000); return; }
  if (s.case) { $("casename").textContent = s.case.name; $("mode").textContent = s.mode === "demo" ? "DEMO · synthetic data" : "REAL · " + s.cluster; $("mode").className = "badge " + s.mode; enterCase(); return; }
  const mode = s.mode || (document.querySelector("input[name=mode]:checked") || {}).value || null;
  if (mode) setMode(mode);
  $("mode").textContent = !s.mode ? "not started" : (s.mode === "demo" ? "DEMO · synthetic data" : "REAL · " + s.cluster);
  $("mode").className = "badge " + (s.mode || "");
  const set = s.settings || {}, hasMap = (set.clusters || []).length > 0;
  const real = mode === "real";
  $("setup").classList.toggle("hide", !(real && (!hasMap || forceSetup)));
  if (set.error) $("setupnote").textContent = "The settings on this machine do not load: " + set.error;
  $("real").classList.toggle("hide", !(real && hasMap && !forceSetup));
  if (real && hasMap) {
    const sel = $("cluster");
    if (!sel.options.length) for (const c of set.clusters) {
      const o = el("option", "", c.name + (c.alias !== c.name ? "   (Claude sees " + c.alias + ")" : "")); o.value = c.name; sel.append(o);
    }
    const st = s.signin || {};
    $("signmsg").textContent = st.message || "";
    $("signmsg").className = "hint " + (st.state === "signed_in" ? "ok" : st.state === "failed" ? "bad" : "");
    $("signin").disabled = st.state === "starting" || st.state === "waiting";
  }
  const signed = s.signin && s.signin.state === "signed_in" && s.mode === mode;
  $("ready").classList.toggle("hide", !signed);
  if (signed) {
    const v = s.vocabulary || {};
    $("vocab").textContent = v.serving ? "The bridge has read this cluster's names; cases can start."
      : "The bridge is reading this cluster's names (" + (v.state || "starting") + "). A case can start when it is done.";
    $("vocab").className = "hint " + (v.serving ? "ok" : "");
    $("go").disabled = !v.serving;
    const chips = $("demo-tenants");
    if (s.mode === "demo" && !demoShown) {
      demoShown = true;
      for (const n of s.demo_tenants || []) { const c = el("span", "", n); c.onclick = () => { $("c-customer").value = n; picked = n; }; chips.append(c); }
      if (!$("c-name").value) $("c-name").value = "demo-1";
    }
    chips.classList.toggle("hide", s.mode !== "demo");
  }
  setTimeout(tick, 1500);
}
if (!KEY) document.body.textContent = "This page needs the address printed in the terminal.";
else tick();
</script>
</body>
</html>
"""
