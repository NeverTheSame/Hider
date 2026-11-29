"""The case page, against the synthetic Kibana and a stand-in for Claude
Code that makes real tool calls to the bridge. No cluster, no model."""

from __future__ import annotations

import http.client
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from hider import casepage, esbridge

FAKE_CLAUDE = r'''#!__PY__
"""Claude Code as the case page drives it: reads the MCP config, makes two
tool calls, prints its steps as stream-json lines."""
import json, sys, urllib.request
argv = sys.argv[1:]
open(__LOG__, "a").write(json.dumps(argv) + "\n")
cfg = json.load(open(argv[argv.index("--mcp-config") + 1]))["mcpServers"]["hider-es"]
prompt = argv[argv.index("-p") + 1]

def call(name, args, n):
    body = json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                       "params": {"name": name, "arguments": args}}).encode()
    req = urllib.request.Request(cfg["url"], data=body, headers={
        **cfg["headers"], "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"})
    res = json.load(urllib.request.urlopen(req, timeout=60))["result"]
    return res["content"][0]["text"], res["isError"]

def emit(obj):
    print(json.dumps(obj), flush=True)

emit({"type": "system", "subtype": "init", "session_id": "x"})
if "--resume" in argv:
    emit({"type": "result", "subtype": "success", "result": "As before: " + prompt,
          "total_cost_usd": 0.01, "permission_denials": []})
    sys.exit(0)
emit({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "I will read the site map first."},
    {"type": "tool_use", "id": "t1", "name": "mcp__hider-es__es_schema", "input": {}}]}})
text, err = call("es_schema", {}, 1)
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t1", "is_error": err, "content": text}]}})
schema = json.loads(text)
label = schema["case"]["seeded"][0]
args = {"cluster": schema["clusters"][0], "index": schema["indices"][0], "size": 3,
        "filters": [{"field": "tenant", "op": "eq", "value": label}]}
emit({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t2", "name": "mcp__hider-es__es_search", "input": args}]}})
text, err = call("es_search", args, 2)
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t2", "is_error": err,
     "content": [{"type": "text", "text": text}]}]}})
hits = json.loads(text)["hits_total"]["value"]
emit({"type": "result", "subtype": "success",
      "result": f"{label} has {hits} documents on {schema['clusters'][0]}.",
      "total_cost_usd": 0.25, "permission_denials": []})
'''


@pytest.fixture
def app(tmp_path, monkeypatch):
    log = tmp_path / "argv.jsonl"
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE.replace("__PY__", sys.executable).replace("__LOG__", repr(str(log))))
    fake.chmod(0o700)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setattr(casepage, "SAVED", tmp_path / "saved")
    a = casepage.App(claude=str(fake), demo_docs=150)
    a.argv_log = log
    a.start_demo()
    for _ in range(600):
        if a.vocabulary().get("serving"):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the demo vocabulary never served")
    yield a
    a.stop()
    esbridge.clock = time.time


def _wait(app, kind="answer", timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not app.case.busy and any(e["kind"] in (kind, "failed", "refused")
                                     for e in app.case.events[-2:]):
            return
        time.sleep(0.05)
    raise AssertionError(f"no {kind}: {[e['kind'] for e in app.case.events]}")


def _left(ev):
    return "".join(s.get("t", s.get("l", "")) for s in ev.get("sides", []))


def _right(ev):
    return "".join(s.get("t", s.get("v", "")) for s in ev.get("sides", []))


def test_a_case_is_shown_from_both_sides_and_the_session_sees_only_one(app, tmp_path):
    tenant = app.demo.fixture.tenants[0].name
    # the customer is found by typing a part of the name, on this machine
    assert tenant in app.tenants(tenant[:4].lower())
    assert app.tenants("x") == []
    app.open_case("case-1", tenant, [], accept=True)
    assert app.case.events[0]["seeded"][0]["value"] == tenant
    # the opened case names the cluster as the session knows it, so the page
    # can offer ready questions that never spell a real name
    assert app.case.events[0]["where"] == "c1" != app.cluster

    app.ask(f"How many documents does {tenant} have?")
    _wait(app)
    kinds = [e["kind"] for e in app.case.events]
    assert kinds == ["opened", "ask", "say", "call", "result", "call", "result", "answer"]
    ask, say, call1, res1, call2, res2, answer = app.case.events[1:]

    # the question went out with the label; the page shows the name beside it
    label = app.case.seeded[0][0]
    assert tenant not in ask["text"] and label in ask["text"] and tenant in _right(ask)
    # the session's side never holds the real name, the cluster or a real field path
    for ev in app.case.events[1:]:
        left = _left(ev)
        assert tenant not in left and '"stub"' not in left and "labels.tenant_name" not in left
    # Hider's side holds what stands behind each label and alias, in place
    assert call1["tool"] == "es_schema" and call2["tool"] == "es_search"
    assert '"tenant"' in _left(call2) and '"labels.tenant_name"' in _right(call2)
    assert '"c1"' in _left(call2) and '"stub"' in _right(call2)
    assert tenant in _right(res2) and label in _left(res2)
    kinds_shown = {s["k"] for s in res2["sides"] if "l" in s}
    assert "Org" in kinds_shown and {"cluster", "index", "field"} & kinds_shown
    assert _left(answer).startswith(label) and _right(answer).startswith(tenant)
    assert answer["cost"] == 0.25 and answer["case_cost"] == 0.25 and not answer["error"]

    # a follow-up continues the one conversation of the case
    app.ask("And the day before?")
    _wait(app)
    first, second = [json.loads(line) for line in app.argv_log.read_text().splitlines()]
    assert "--session-id" in first and first[first.index("--session-id") + 1] == app.case.conversation
    assert "--resume" in second and second[second.index("--resume") + 1] == app.case.conversation
    assert "stream-json" in first and "--no-session-persistence" not in first
    assert "--restricted" in first and first[first.index("--tools") + 1] == ""
    assert app.case.cost == pytest.approx(0.26)


def test_a_question_that_names_a_real_cluster_is_refused_and_not_sent(app):
    app.open_case("case-2", app.demo.fixture.tenants[1].name, [], accept=True)
    app.ask("What fails on stub?")
    _wait(app, "refused")
    last = app.case.events[-1]
    assert last["kind"] == "refused" and "alias" in last["reasons"][0]
    assert not app.argv_log.exists()      # Claude Code was never started


def test_hide_save_and_close(app, tmp_path):
    tenant = app.demo.fixture.tenants[0].name
    app.open_case("case-3", tenant, [], accept=True)
    app.ask("How many?")
    _wait(app)
    out = app.hide("Quarterly Review Board")
    assert out["labels"] and out["labels"][0].startswith("<")
    assert app.case.events[-1]["kind"] == "hidden"

    saved = Path(app.save_case())
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600 and tenant in saved.read_text()

    # Claude Code's own conversation file is deleted with the case
    conv = app.case.conversation
    kept = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "-tmp-ws"
    kept.mkdir(parents=True)
    (kept / f"{conv}.jsonl").write_text("{}\n")
    workspace = app.case.launch.workspace
    app.close_case()
    assert app.case is None and not workspace.exists() and not kept.exists()
    # and the same name can be opened again
    app.open_case("case-3", tenant, [], accept=True)


def _held(app, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        h = app.held()
        if h:
            return h
        time.sleep(0.05)
    raise AssertionError(f"nothing was held: {[e['kind'] for e in app.case.events]}")


def test_with_hold_on_a_reply_waits_and_a_name_hidden_meanwhile_is_hidden_in_it(app):
    tenant = app.demo.fixture.tenants[0].name
    app.open_case("case-4", tenant, [], accept=True)
    assert app.set_hold(True) is True
    app.ask("How many documents?")

    # the site map is not held: it carries the case's labels and aliases, no log data
    page = _held(app)
    assert page["tool"] == "es_search"
    assert sum(e["kind"] == "result" for e in app.case.events) == 1   # only the site map so far
    assert tenant in _right(page) and tenant not in _left(page)
    # a word of a message that Hider left readable: the engineer hides it while it waits
    readable = next(w for s in page["sides"] if "t" in s
                    for w in s["t"].replace('"', " ").split() if w.isalpha() and len(w) > 6
                    and w.casefold() not in ("cluster", "message", "default", "unknown"))
    out = app.hide(readable)
    again = _held(app)
    assert again["id"] == page["id"]
    assert readable not in _left(again) and out["labels"][0] in _left(again)
    app.release(again["id"], True)
    _wait(app)
    result = [e for e in app.case.events if e["kind"] == "result"][-1]
    assert readable not in _left(result)    # what Claude received has it hidden

    # a refused reply reaches the session as a refusal, never as data
    app.ask("And again?")
    _wait(app)                              # the stand-in resumes without a tool call
    app.case.asked = 0                      # a fresh conversation makes the two calls again
    app.ask("Once more?")
    held = _held(app)
    app.release(held["id"], False)
    _wait(app)
    refused = [e for e in app.case.events if e["kind"] == "result"][-1]
    assert refused["error"] and "withheld" in _left(refused) and tenant not in _right(refused)
    assert app.set_hold(False) is False and app.held() is None


def test_the_page_answers_only_with_its_key_on_loopback(app):
    server = casepage.make_server(app, 0)
    port = server.server_address[1]
    import threading
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def get(path, headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", path, headers=headers or {})
            r = c.getresponse()
            body = r.read()
            c.close()
            return r.status, body, dict(r.getheaders())

        assert get("/")[0] == 403 and get("/?k=wrong")[0] == 403
        status, body, headers = get(f"/?k={app.key}")
        assert status == 200 and b"<html" in body.lower()
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert b"http://" not in body.replace(b"http://127.0.0.1", b"") and b"https://" not in body
        assert get("/api/state")[0] == 403
        assert get("/api/state", {"X-Hider-Key": app.key})[0] == 200
        # a page on another site, or a rebinding host name, gets nothing
        assert get("/api/state", {"X-Hider-Key": app.key, "Host": "evil.example"})[0] == 403
        assert get("/api/state", {"X-Hider-Key": app.key, "Origin": "http://evil.example"})[0] == 403
        state = json.loads(get("/api/state", {"X-Hider-Key": app.key})[1])
        assert state["mode"] == "demo" and state["signin"]["state"] == "signed_in"
    finally:
        server.shutdown()
        server.server_close()


def test_an_alias_is_revealed_only_where_a_name_stands(app):
    from hider import esalias
    names = esalias.Translator.of(app.config)
    def right(text, **kw):
        return "".join(s.get("t", s.get("v", "")) for s in casepage.reveal(text, {}, names, **kw))
    # in a tool call or a reply: a whole quoted string, never a part of data
    assert right('{"field": "job", "index": "logs1"}') == '{"field": "job.name", "index": "logs-app-*"}'
    assert right('{"event.action": "job-step", "note": "the job failed"}') == \
        '{"event.action": "job-step", "note": "the job failed"}'
    # in a question or an answer: clusters and indices as words, a field only when quoted
    assert right("The job failed on c1 in logs1; see `job`.", prose=True) == \
        "The job failed on stub in logs-app-*; see `job.name`."


def test_a_line_of_the_stream_that_is_not_a_step_is_nothing():
    assert casepage.stream_events("not json") == []
    assert casepage.stream_events('{"type": "system", "subtype": "init"}') == []
    assert casepage.stream_events('[1, 2]') == []
    assert casepage.reveal("", {}) == [] and casepage.reveal("plain", {}) == [{"t": "plain"}]
    # a label inside a longer token is not that label
    sides = casepage.reveal("node-01 and node-011", {"node-01": "ctr-amer-042"})
    assert sides == [{"l": "node-01", "v": "ctr-amer-042", "k": "name"}, {"t": " and node-011"}]


def test_the_settings_form_never_replaces_a_site_map_written_into_the_local_file(tmp_path, monkeypatch):
    from hider import elastic, localcfg, profiles
    example = Path(__file__).resolve().parent.parent / "templates" / "elastic.example.json"
    local = tmp_path / "hider.local.json"
    monkeypatch.setenv(localcfg.ENV, str(local))
    monkeypatch.delenv(elastic.ENV, raising=False)
    monkeypatch.delenv("HIDER_PROFILE", raising=False)
    page = casepage.App()
    try:
        # an inline site map is somebody's work: the form refuses, the file is untouched
        inline = {"elastic": json.loads(example.read_text(encoding="utf-8")), "other": 1}
        local.write_text(json.dumps(inline), encoding="utf-8")
        before = local.read_bytes()
        with pytest.raises(elastic.Refused) as refused:
            page.save_settings(str(example), "")
        assert "already holds a site map" in refused.value.message
        assert local.read_bytes() == before

        # with no site map there, the path is saved and everything else kept
        local.write_text(json.dumps({"other": 1}), encoding="utf-8")
        page.save_settings(str(example), "")
        saved = json.loads(local.read_text(encoding="utf-8"))
        assert saved == {"other": 1, "elastic": str(example)}
        assert stat.S_IMODE(local.stat().st_mode) == 0o600
    finally:
        localcfg.settings.cache_clear()
        profiles.active.cache_clear()
        getattr(elastic.active, "cache_clear", lambda: None)()


def test_a_question_never_carries_a_label_the_bridge_did_not_issue(app):
    """A word that stood inside a held value used to become a label of the
    page's own (<Term-01>), which the bridge refused as unknown. Now only
    labels of the case's own table go out, a part of the customer's name is
    seeded first, and the session is told which cluster the case runs on."""
    held = {"<Org-01>": "harborridge.onsite.example", "<Job_Name-07>": "Harbor Nightly"}
    # a whole held value becomes its label; a word inside one stays as written
    assert casepage.mask_question("why did Harbor Nightly fail", held, held) == (
        "why did <Job_Name-07> fail", 1)
    masked, hidden = casepage.mask_question("which Nightly jobs failed", held, held)
    assert masked == "which Nightly jobs failed" and hidden == 0 and "<Term-" not in masked
    # one word of a seeded name, typed alone, is found so the bridge can label it
    seeded = [held["<Org-01>"]]
    assert casepage.name_parts("errors for harborridge today", held, seeded) == ["harborridge"]
    assert casepage.name_parts("errors for the seeded tenant today", held, seeded) == []
    assert casepage.name_parts("errors for Nightly jobs", held, seeded) == []

    app.start_demo()
    tenant = next(t.name for t in app.demo.fixture.tenants if " " in t.name)
    part = tenant.split()[0]
    app.open_case("case-part", tenant, [], accept=True)
    app.case.many_clusters = True       # as on a site map with several clusters
    app.ask(f"Which errors does {part} have?")
    _wait(app)
    ask = next(e for e in app.case.events if e["kind"] == "ask")
    assert part not in ask["text"] and "<Term-" not in ask["text"] and part in _right(ask)
    labels = set(app.case.mapping())
    import re
    assert set(re.findall(r"<[A-Za-z_]+-\d+>", ask["text"])) <= labels
    assert ask["text"].startswith("(This case runs on cluster c1. Use cluster c1 in every tool call.)")
    sent = json.loads(app.argv_log.read_text().splitlines()[0])
    assert part not in sent[sent.index("-p") + 1]
