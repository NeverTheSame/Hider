"""Measure exact labeled survivors at a loopback HTTP receiver. Synthetic input only."""
import hashlib
import json
import sys
import threading
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from hider import cli, pipeline, profiles, proxy, pseudonym

SHA256 = "c9eb7cb237a92b99cce792d3365da56875070ed18b2859c60ea3b8e5e137388f"


def audit(data):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Expected the pinned synthetic test split")
    if profiles.active() is not None:
        raise ValueError("Run the baseline without a site profile")
    received = []
    refusals, secret_types = Counter(), Counter()

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((body, self.path, dict(self.headers)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"choices":[]}')

    tiers = cli._build_tiers("classifier")
    totals, survivors = Counter(), Counter()
    forwarded = refused = affected = negative = changed = vaulted = 0
    # Dedicated CLI process. Never use an environment HTTP proxy, even for localhost.
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def send(body, path="/v1/chat/completions", headers=None):
            pipe = pipeline.Pipeline(tiers, vault=pseudonym.EntityVault(key=b"synthetic-audit"))
            gw = proxy.RedactionGateway(url, pipe)
            response = gw.handle(path, json.dumps(body).encode(), headers or {})
            if response.status in (400, 404, 503) and not received:
                reason = json.loads(response.body)["error"]["message"]
                refusals["known_value" if reason.startswith("a known identifier")
                         else "verifier" if reason.startswith("outbound verifier")
                         else "unsupported" if response.status != 503 else "other"] += 1
                return None, pipe.vault
            if response.status != 200 or len(received) != 1:
                raise RuntimeError(f"Unexpected HTTP outcome: {response.status}, {len(received)} receipts")
            return received.pop(), pipe.vault

        try:
            for line in data.splitlines():
                row = json.loads(line)
                text = row["text"]
                receipt, vault = send({"model": "stub", "messages": [{"role": "user", "content": text}]})
                if receipt is None:
                    refused += 1
                    continue
                forwarded += 1
                sent = receipt[0]["messages"][0]["content"]
                if not row["spans"]:
                    negative += 1
                    changed += sent != text
                hit = False
                for start, end, kind in row["spans"]:
                    if not 0 <= start < end <= len(text):
                        raise ValueError("Bad span")
                    value = text[start:end]
                    totals[kind] += 1
                    if value in sent:
                        hit = True
                        survivors[kind] += 1
                    if kind == "SECRET":
                        matches = {e["type"] for e in vault.entries.values() if value in e["value"]}
                        if matches:
                            vaulted += 1
                            secret_types.update(matches)
                affected += hit

            marker = "audit.person@example.com"
            msg = {"role": "user", "content": marker}
            tool = {"type": "function", "id": "call_1",
                    "function": {"name": "lookup", "arguments": json.dumps({"email": marker})}}
            chat = {"messages": [{"role": "user", "content": "hello"}]}
            probes = {
                "chat": ({"messages": [msg]},),
                "text_part": ({"messages": [dict(msg, content=[{"type": "text", "text": marker}])]},),
                "prompt": ({"prompt": marker}, "/v1/completions"),
                "metadata": (dict(chat, metadata={"contact": marker}),),
                "tool_arguments": ({"messages": [{"role": "assistant", "tool_calls": [tool]}]},),
                "responses_input": ({"input": marker}, "/v1/responses"),
                "custom_header": (chat, "/v1/chat/completions", {"X-Contact": marker}),
            }
            probes_result = {}
            for name, args in probes.items():
                receipt, _ = send({"model": "stub", **args[0]}, *args[1:])
                probes_result[name] = ("refused" if receipt is None else
                                       "visible" if marker in json.dumps(receipt) else "absent")
        finally:
            server.shutdown()
            thread.join()
    return dict(sha256=SHA256, forwarded=forwarded, refused=refused, affected=affected,
                unlabelled=negative, unlabelled_changed=changed, secret_in_vault=vaulted,
                by_type={k: dict(spans=n, visible=survivors[k]) for k, n in sorted(totals.items())},
                refusal_reasons=refusals, secret_vault_types=secret_types, probes=probes_result)


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]).read_bytes())
    print(json.dumps(result, indent=2))
    sys.exit(int(bool(result["affected"] or result["refused"] or result["secret_in_vault"]
                      or any(v != "absent" for v in result["probes"].values()))))
