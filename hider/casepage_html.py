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

/* ---- an open case: two panels above, the console below ---- */
body.incase { height: 100vh; overflow: hidden; display: flex; flex-direction: column; }
body.incase main { flex: 1; min-height: 0; max-width: none; width: 100%; padding: 10px 14px 12px; }
#case { height: 100%; display: flex; flex-direction: column; gap: 10px; }
.views { position: relative; flex: 0 0 38%; min-height: 150px; overflow-y: auto; display: grid; grid-template-columns: 1fr 1fr;
  column-gap: 12px; align-content: start; grid-auto-rows: max-content; border-radius: 10px; }
.vh { position: sticky; top: 0; z-index: 3; font-weight: 650; padding: 7px 12px; border-radius: 10px 10px 0 0; }
.vh.c { background: var(--claude-bg); color: var(--claude); border-bottom: 2px solid var(--claude); }
.vh.h { background: var(--hider-bg); color: var(--hider); border-bottom: 2px solid var(--hider); }
.vh small { font-weight: 400; color: var(--muted); margin-left: 6px; }
.vc { background: var(--panel); padding: 7px 12px 8px; border-bottom: 1px solid var(--line);
  max-height: 230px; overflow: hidden; min-width: 0; }
.vc.c { border-left: 3px solid var(--claude); } .vc.h { border-left: 3px solid var(--hider); }
.vc.open { max-height: none; }
.vc.flash { box-shadow: inset 0 0 0 2px var(--claude); }
.vc.held { background: var(--hider-bg); }
.vt { font-size: 11.5px; color: var(--muted); margin-bottom: 3px; text-transform: uppercase; letter-spacing: .03em; }
.vc pre { margin: 0; font: 12.5px/1.45 var(--mono); white-space: pre-wrap; word-break: break-word; }
.vc.text pre { font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
.vf { grid-column: 1 / -1; font-size: 12px; color: var(--muted); padding: 2px 4px 8px; }
.vf span { cursor: pointer; text-decoration: underline; }
.vempty { grid-column: 1 / -1; color: var(--muted); font-size: 13px; padding: 14px 12px; }
.lab { background: var(--lab); color: var(--lab-ink); border-radius: 4px; padding: 0 3px; }
.hid { background: var(--hid); color: var(--hid-ink); border-radius: 4px; padding: 0 3px; }
.lab.hot, .hid.hot { outline: 2px solid var(--claude); }

/* the console: the look of Claude Code in a terminal, in either colour scheme */
.term { flex: 1; min-height: 0; display: flex; flex-direction: column; background: #1b1b19; color: #e9e6dc;
  border-radius: 10px; border: 1px solid #34332e; font: 13.5px/1.55 var(--mono); overflow: hidden; }
.tbar { display: flex; align-items: center; gap: 8px; padding: 6px 12px; background: #262623; color: #9a968a;
  font-size: 12px; border-bottom: 1px solid #34332e; }
.tbar i { width: 10px; height: 10px; border-radius: 50%; display: inline-block; background: #4a4943; }
.tout { flex: 1; min-height: 0; overflow-y: auto; padding: 12px 16px 6px; }
.ln { white-space: pre-wrap; word-break: break-word; margin: 0 0 9px; }
.ln.go { cursor: pointer; } .ln.go:hover { background: #24241f; }
.ln .b { color: #6fbf73; } .ln.err .b, .ln.err { color: #e98080; }
.ln.you { color: #b9b5a8; } .ln.you .b { color: #9a968a; }
.ln.dim, .ln .dim { color: #8f8b80; }
.ln .tool { font-weight: 650; }
.ln .sub { display: block; color: #a8a498; padding-left: 2ch; }
.ln .tl { color: #9cc4ee; }
.welcome { border: 1px solid #d97757; border-radius: 6px; padding: 9px 14px; margin: 0 0 12px; max-width: 760px; }
.welcome b { color: #d97757; font-weight: 650; }
.welcome .dim { color: #8f8b80; }
.welcome .ex { color: #c9c5b8; cursor: pointer; display: block; padding-left: 2ch; }
.welcome .ex:hover { color: #fff; text-decoration: underline; }
#working { padding: 0 16px 6px; color: #d97757; }
#held { padding: 0 16px; }
.heldbox { border: 1px solid #d97757; border-radius: 6px; padding: 8px 12px; margin-bottom: 8px; }
.heldbox .acts { display: flex; gap: 8px; margin-top: 6px; align-items: center; flex-wrap: wrap; }
.heldbox .acts span { color: #a8a498; font-size: 12.5px; }
.term button { font: inherit; background: #2c2c28; color: #e9e6dc; border: 1px solid #4a4943; padding: 3px 10px; }
.term button.primary { background: #d97757; border-color: #d97757; color: #1b1b19; }
.tin { display: flex; gap: 8px; align-items: flex-start; margin: 2px 12px 0; padding: 8px 12px;
  border: 1px solid #5a5850; border-radius: 8px; }
.tin:focus-within { border-color: #d97757; }
.tin .pr { color: #9a968a; }
.tin textarea { flex: 1; background: transparent; color: #e9e6dc; border: 0; outline: 0; padding: 0; resize: none;
  font: inherit; min-height: 22px; max-height: 160px; border-radius: 0; }
.tfoot { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; padding: 5px 16px 8px; color: #8f8b80; font-size: 12px; }
.tfoot input[type=checkbox] { width: auto; margin: 0 4px 0 0; }
.tfoot input[type=number] { width: 58px; padding: 0 4px; background: #262623; color: #e9e6dc; border: 1px solid #4a4943; font: inherit; }
.tfoot label { cursor: pointer; }
.msg { border-radius: 8px; padding: 8px 12px; font-size: 13.5px; background: var(--warn-bg); white-space: pre-wrap; }
#hidebtn { position: fixed; display: none; z-index: 9; background: var(--hider); color: #fff; border-color: var(--hider); box-shadow: 0 2px 8px rgba(0,0,0,.25); }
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
  <div class="views" id="views">
    <div class="vh c">What Claude knows<small>labels and aliases only</small></div>
    <div class="vh h">What Hider knows<small>the real value behind each one &middot; select text here to hide it</small></div>
  </div>
  <div class="term">
    <div class="tbar"><i></i><i></i><i></i><span id="ttitle">claude</span></div>
    <div id="feed" class="tout"></div>
    <div id="held"></div>
    <div id="working" class="hide"></div>
    <div class="tin"><span class="pr">&gt;</span><textarea id="q" rows="1" placeholder="Ask about this case. Call the customer 'the seeded tenant'."></textarea></div>
    <div class="tfoot">
      <label title="With this on, every reply waits here until you release or refuse it. Claude sees nothing until you decide."><input type="checkbox" id="hold">hold each reply until I release it</label>
      <span>&middot;</span>
      <label title="Claude Code stops a question when it has spent this much">limit per question $ <input type="number" id="budget" value="3" min="0.1" max="50" step="0.5"></label>
      <span class="grow"></span>
      <span>Enter sends &middot; Shift+Enter starts a new line &middot; click a step to see both sides above</span>
    </div>
  </div>
</section>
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
function leftOf(list) { return (list || []).map(s => "t" in s ? s.t : s.l).join(""); }
function nearEnd(box) { return box.scrollHeight - box.scrollTop - box.clientHeight < 90; }

/* One step in the two panels above: Claude's side and Hider's side, in one
   row so they stay level. Returns the counts for the console line. */
function both(key, title, list, opts) {
  opts = opts || {};
  const v = $("views"), stick = nearEnd(v), s = sides(list);
  const e = $("vempty"); if (e) e.remove();
  const cls = (opts.text ? " text" : "") + (opts.cls ? " " + opts.cls : "");
  const c = el("div", "vc c" + cls), h = el("div", "vc h" + cls);
  c.id = "v" + key; h.id = "w" + key;
  c.append(el("div", "vt", title), s.left); h.append(el("div", "vt", title), s.right);
  const bits = [];
  if (s.hidden) bits.push(count(s.hidden, "value hidden", "values hidden"));
  if (s.renamed) bits.push(count(s.renamed, "name replaced", "names replaced"));
  const foot = el("div", "vf", bits.join(" · ")); foot.id = "f" + key;
  v.append(c, h, foot);
  if (c.scrollHeight > c.clientHeight + 4 || h.scrollHeight > h.clientHeight + 4) {
    if (bits.length) foot.append(" · ");
    const t = el("span", "", "show all");
    t.onclick = () => { const on = c.classList.toggle("open"); h.classList.toggle("open", on); t.textContent = on ? "show less" : "show all"; };
    foot.append(t);
  }
  if (stick) v.scrollTop = v.scrollHeight;
  return {hidden: s.hidden, renamed: s.renamed, note: bits.join(" · ")};
}
function jump(key) {
  const c = $("v" + key), h = $("w" + key), v = $("views");
  if (!c) return;
  v.scrollTop = Math.max(0, c.offsetTop - v.querySelector(".vh").offsetHeight - 4);
  for (const n of [c, h]) { n.classList.add("flash"); setTimeout(() => n.classList.remove("flash"), 1400); }
}

/* ---- the console: what Claude Code would print, Claude's side only ---- */
const LABEL = /<[A-Za-z][A-Za-z0-9_]*-\d+>/g;
function marked(text, cls) {
  const span = el("span", cls || "");
  let last = 0;
  for (const m of String(text).matchAll(LABEL)) {
    if (m.index > last) span.append(text.slice(last, m.index));
    span.append(el("span", "tl", m[0])); last = m.index + m[0].length;
  }
  if (last < text.length) span.append(text.slice(last));
  return span;
}
function line(cls, key) {
  const d = el("div", "ln" + (cls ? " " + cls : ""));
  if (key) { d.classList.add("go"); d.title = "show this step from both sides, above"; d.onclick = () => { if (!String(window.getSelection())) jump(key); }; }
  return d;
}
function put(node) {
  const f = $("feed"), stick = nearEnd(f);
  f.append(node);
  if (stick) f.scrollTop = f.scrollHeight;
  return node;
}
function notice(text, bad) { const d = line(bad ? "err" : "dim"); d.append(marked(text)); return d; }
function brief(jsonText, max) {
  let o;
  try { o = JSON.parse(jsonText); } catch (e) { o = null; }
  let s = o && typeof o === "object" && !Array.isArray(o)
    ? Object.entries(o).map(([k, v]) => k + ": " + JSON.stringify(v)).join(", ")
    : String(jsonText).replace(/\s+/g, " ");
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
function excerpt(text, lines, width) {
  const all = String(text).split("\n").filter(l => l.trim());
  const head = all.slice(0, lines).map(l => l.length > width ? l.slice(0, width - 1) + "…" : l);
  if (all.length > lines) head.push("… +" + (all.length - lines) + " lines");
  return head.join("\n");
}

function welcome(ev) {
  const w = el("div", "welcome");
  const head = el("div"); head.append(el("b", "", "✻ Hider case " + ev.case));
  w.append(head);
  const who = (ev.seeded || []).map(s => s.label).join(", ");
  w.append(el("div", "dim", (ev.where ? "cluster " + ev.where + " · " : "") + "Claude knows the customer as " + (who || "a label")));
  w.append(el("div", "dim", "Type a question below. Claude's steps print here; the panels above show each step from both sides."));
  if (ev.mode === "demo") {
    w.append(el("div", "dim", "Try:"));
    for (const q of [
      "Find the main error kinds for the seeded tenant in the last 3 days and how many documents each has.",
      "Which jobs of the seeded tenant failed in the last 7 days, and with which errors?",
    ]) { const x = el("span", "ex", "> " + q); x.onclick = () => { $("q").value = q; fit(); $("q").focus(); }; w.append(x); }
  }
  return w;
}

let askedAt = 0;
function draw(ev) {
  const key = ev.seq;
  if (ev.kind === "opened") {
    $("ttitle").textContent = "claude · case " + ev.case + (ev.where ? " · cluster " + ev.where : "");
    put(welcome(ev));
    const list = [];
    for (const s of ev.seeded || []) list.push({t: "the customer: "}, {l: s.label, v: s.value, k: s.type}, {t: "\n"});
    if (list.length) both(key, "Hidden from the start", list.slice(0, -1), {text: true});
  } else if (ev.kind === "ask") {
    askedAt = (ev.at || Date.now() / 1000) * 1000;
    both(key, "You asked", ev.sides, {text: true});
    const d = line("you", key); d.append(el("span", "b", "> "), marked(leftOf(ev.sides))); put(d);
  } else if (ev.kind === "say") {
    both(key, "Claude says", ev.sides, {text: true});
    const d = line("", key); d.append(el("span", "b", "⏺ "), marked(leftOf(ev.sides))); put(d);
  } else if (ev.kind === "call") {
    both(key, "Claude calls " + ev.tool, ev.sides);
    const d = line("", key);
    d.append(el("span", "b", "⏺ "), el("span", "tool", ev.tool), marked("(" + brief(leftOf(ev.sides), 220) + ")"));
    put(d);
  } else if (ev.kind === "result") {
    const r = both(key, ev.error ? "Hider refused" : "Hider returned", ev.sides);
    const d = line(ev.error ? "err" : "", key);
    const text = leftOf(ev.sides), rows = text.split("\n").length;
    const shown = ev.error ? excerpt(text, 6, 150).replace(/\n/g, "\n   ") : brief(text, 260);
    d.append(marked("⎿  " + shown, "sub"));
    const tail = [!ev.error && rows > 3 ? rows + " lines" : "", r.note].filter(Boolean).join(" · ");
    if (tail) d.append(el("span", "sub dim", "   " + tail));
    put(d);
  } else if (ev.kind === "answer") {
    both(key, "Answer", ev.sides, {text: true, cls: "open"});
    const d = line(ev.error ? "err" : "", key); d.append(el("span", "b", "⏺ "), marked(leftOf(ev.sides))); put(d);
    const cost = typeof ev.cost === "number" ? "$" + ev.cost.toFixed(2) : "";
    put(notice("✻ " + [ev.seconds ? ev.seconds + " s" : "", cost, ev.blocked ? ev.blocked + " blocked tool calls" : "",
      "the answer with real names is in the right panel above"].filter(Boolean).join(" · ")));
  } else if (ev.kind === "refused") {
    put(notice("Not sent to Claude. " + ev.reasons.join("\n"), true));
  } else if (ev.kind === "failed") {
    put(notice("Claude Code stopped (" + ev.code + "). " + ev.message, true));
  } else if (ev.kind === "hold") {
    put(notice(ev.on ? "Hold is on: every reply now waits for you before Claude gets it."
                     : "Hold is off: replies go to Claude at once."));
  } else if (ev.kind === "withheld") {
    put(notice("You refused that reply. Claude was told it was not released.", true));
  } else if (ev.kind === "hidden") {
    put(notice("Hidden from now on: “" + ev.value + "” → " + ev.labels.join(", ") + ". " +
      (ev.from_question ? "It is a part of the customer's name in your question; Claude gets the label."
        : ev.seen_before ? "Claude already received it in " + count(ev.seen_before, "place", "places") + " above; that cannot be taken back."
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
  if (!inCase || !text || text.length > 128 || text.includes("\n") || !node || !node.closest(".vc.h")) { b.style.display = "none"; return; }
  const r = sel.getRangeAt(0).getBoundingClientRect();
  b.style.left = Math.max(8, r.left) + "px"; b.style.top = (r.bottom + 6) + "px"; b.style.display = "block";
  b.onclick = async () => {
    b.style.display = "none";
    try { await api("/api/hide", {text}); } catch (e) { put(notice("Could not hide it: " + e.message, true)); }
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
  inCase = true; seen = 0; $("feed").textContent = ""; heldShown = ""; $("held").textContent = "";
  document.querySelectorAll("#views > :not(.vh)").forEach(n => n.remove());
  const empty = el("div", "vempty", "Nothing yet. Each step of the case appears here from both sides."); empty.id = "vempty";
  $("views").append(empty);
  document.body.classList.add("incase");
  $("start").classList.add("hide"); $("case").classList.remove("hide"); $("q").focus();
  for (const id of ["save", "close", "cost", "casename"]) $(id).classList.remove("hide");
  poll();
}
function leaveCase() {
  inCase = false; accept = false;
  document.body.classList.remove("incase");
  $("case").classList.add("hide"); $("start").classList.remove("hide");
  for (const id of ["save", "close", "cost", "casename"]) $(id).classList.add("hide");
  tick();
}
$("close").onclick = async () => { try { await api("/api/close", {}); } catch (e) {} leaveCase(); };
$("save").onclick = async () => {
  try { const r = await api("/api/save", {}); put(notice("Saved, with real values, to " + r.path)); }
  catch (e) { put(notice("Could not save: " + e.message, true)); }
};
let busy = false;
function fit() { const q = $("q"); q.style.height = "auto"; q.style.height = Math.min(160, q.scrollHeight) + "px"; }
async function send() {
  const text = $("q").value.trim();
  if (!text) return;
  if (busy) { put(notice("Claude is still working on the last question.")); return; }
  busy = true;
  try { await api("/api/ask", {text, budget: Number($("budget").value) || 3}); $("q").value = ""; fit(); }
  catch (e) { put(notice(e.message, true)); busy = false; }
}
$("q").addEventListener("input", fit);
$("q").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});

let heldShown = "";
function drawHeld(h) {
  const box = $("held");
  const sig = h ? h.id + ":" + JSON.stringify(h.sides).length : "";
  if (sig === heldShown) {
    if (h) { const t = box.querySelector(".acts span"); if (t) t.textContent = left(h); }
    return;
  }
  heldShown = sig; box.textContent = "";
  for (const id of ["vheld", "wheld", "fheld"]) { const n = $(id); if (n) n.remove(); }
  if (!h) return;
  both("held", "HELD · reply of " + h.tool + " · Claude has not received this", h.sides, {cls: "held"});
  jump("held");
  const wrap = el("div", "heldbox");
  wrap.append(el("div", "", "⏸ Reply of " + h.tool + " is held. Claude has not received it. Both sides are in the panels above."));
  const acts = el("div", "acts");
  const go = el("button", "primary", "Release to Claude"), no = el("button", "", "Refuse");
  go.onclick = () => decide(h.id, true); no.onclick = () => decide(h.id, false);
  acts.append(go, no, el("span", "", left(h)));
  wrap.append(acts); box.append(wrap);
}
function left(h) {
  const s = Math.max(0, Math.round(h.limit - h.waited));
  return "Select a name in the right panel to hide it first. Refused by itself in " + s + " s.";
}
async function decide(id, send) {
  try { await api("/api/release", {id, send}); } catch (e) { put(notice(e.message, true)); }
}
$("hold").onchange = async e => {
  try { await api("/api/hold", {on: e.target.checked}); } catch (err) { e.target.checked = !e.target.checked; put(notice(err.message, true)); }
};

async function poll() {
  if (!inCase) return;
  try {
    const r = await api("/api/events?since=" + seen);
    $("hold").checked = !!r.hold;
    drawHeld(r.held);
    for (const ev of r.events) { draw(ev); seen = Math.max(seen, ev.seq); }
    busy = !!r.busy;
    const w = $("working");
    w.classList.toggle("hide", !busy);
    if (busy) w.textContent = "✻ Working… (" + Math.max(0, Math.round((Date.now() - askedAt) / 1000)) + " s)";
    $("cost").textContent = "$" + Number(r.cost || 0).toFixed(2) + " this case";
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
