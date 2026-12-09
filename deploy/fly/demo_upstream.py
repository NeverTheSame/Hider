"""A stand-in LLM provider for the public demo gateway. Standard library only.

The demo runs ``hider proxy --upstream http://127.0.0.1:8790`` against this
process, so no provider key exists anywhere and nothing a visitor sends ever
leaves the machine. It answers ``/v1/chat/completions`` and ``/v1/completions``
with an OpenAI-shaped reply and puts what it received, the already-redacted
request, under the top-level key ``hider_demo.upstream_received``. The gateway
de-tokenises only ``choices``, so that field reaches the visitor exactly as the
provider would have seen it: labels, not values.

It keeps nothing: no log, no file, no state between requests.
"""

from __future__ import annotations

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATHS = ("/v1/chat/completions", "/v1/completions")
MAX_BODY = 1_000_000

NOTE = ("Hider demo: no model was called. The provider would have received the request "
        "shown under hider_demo.upstream_received; every label in it is something the "
        "gateway redacted before forwarding. This reply text went back through the vault.")


def reply_for(path: str, request: dict) -> dict:
    """The OpenAI-shaped answer to one redacted request."""
    base = {"id": "hider-demo", "created": int(time.time()), "model": "hider-demo-echo",
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "hider_demo": {"upstream_received": request}}
    if path == "/v1/completions":
        return {**base, "object": "text_completion",
                "choices": [{"index": 0, "text": NOTE, "finish_reason": "stop"}]}
    return {**base, "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": NOTE}}]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep nothing, print nothing
        return

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path not in PATHS:
            self._send(404, {"error": {"message": "not found"}})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length > MAX_BODY:
            self._send(413, {"error": {"message": "request too large for the demo"}})
            return
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send(400, {"error": {"message": "not JSON"}})
            return
        if request.get("stream"):
            self._send(400, {"error": {"message": "the demo does not stream; drop \"stream\""}})
            return
        self._send(200, reply_for(self.path, request))


def make_server(host: str = "127.0.0.1", port: int = 8790) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8790
    make_server("127.0.0.1", port).serve_forever()
