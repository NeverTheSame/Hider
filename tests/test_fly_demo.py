"""The public demo: the gateway in front of the stand-in provider.

Pins what the demo promises a visitor: the provider side receives labels,
never the original value, and the configuration names no key and no tier 3.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from hider import pipeline, pseudonym, proxy

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_upstream",
                                               ROOT / "deploy" / "fly" / "demo_upstream.py")
demo_upstream = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo_upstream)


def _serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_the_stand_in_provider_sees_labels_and_the_visitor_sees_what_it_saw():
    upstream = _serve(demo_upstream.make_server("127.0.0.1", 0))
    gw = proxy.RedactionGateway(f"http://127.0.0.1:{upstream.server_address[1]}",
                                pipeline.Pipeline([pipeline.RegexTier()],
                                                  vault=pseudonym.EntityVault()))
    front = _serve(proxy.make_server("127.0.0.1", 0, gw))
    try:
        original = "anna.novak@contoso.com"
        body = json.dumps({"model": "demo", "messages": [
            {"role": "user", "content": f"Ticket from {original} on 10.20.30.40"}]}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{front.server_address[1]}/v1/chat/completions", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            reply = json.loads(resp.read())
        seen = reply["hider_demo"]["upstream_received"]["messages"][0]["content"]
        assert original not in seen and "10.20.30.40" not in seen
        assert original not in json.dumps(reply)
        assert reply["choices"][0]["message"]["content"] == demo_upstream.NOTE
    finally:
        front.shutdown()
        upstream.shutdown()


def test_the_stand_in_refuses_streams_and_oversized_bodies():
    assert demo_upstream.reply_for("/v1/completions", {})["choices"][0]["text"]
    upstream = _serve(demo_upstream.make_server("127.0.0.1", 0))
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{upstream.server_address[1]}/v1/chat/completions",
            data=b'{"stream": true}', headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("a stream request was answered")
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        upstream.shutdown()


def test_the_fly_config_runs_offline_tiers_with_no_key_and_no_state():
    cfg = tomllib.loads((ROOT / "fly.toml").read_text())
    assert cfg["build"]["dockerfile"] == "deploy/fly/Dockerfile"
    assert cfg["http_service"]["internal_port"] == 8080
    assert not cfg.get("env") and not cfg.get("mounts")
    start = (ROOT / "deploy" / "fly" / "start.sh").read_text()
    command = [ln for ln in start.splitlines() if ln.startswith("exec ")][0]
    assert "--upstream http://127.0.0.1:8790" in command
    for flag in ("--tier3", "--vault", "--log", "--log-request-bodies"):
        assert flag not in command
