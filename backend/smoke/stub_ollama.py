"""TEST DOUBLE — not a production substitute.

Minimal Ollama-shaped HTTP server that satisfies the application's startup
probes:

* ``GET  /api/version`` -> a version string
* ``POST /api/show``    -> model metadata (details/model_info)
* ``POST /api/embed``   -> one 768-dimensional vector per input
* ``GET  /api/tags``    -> the configured chat model is "installed"

It exists only so ``docker-compose.smoke.yml`` can boot the real application
with production settings. It is never used in a real deployment.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EMBEDDING_DIMENSIONS = 768
CHAT_MODEL = "qwen3.5:9b-heretic"


class Handler(BaseHTTPRequestHandler):
    def _json(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if self.path == "/api/version":
            self._json({"version": "stub-0.1.0"})
        elif self.path == "/api/tags":
            self._json({"models": [{"name": CHAT_MODEL}]})
        else:
            self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        if self.path == "/api/show":
            self._json({"details": {"family": "stub"}, "model_info": {}})
        elif self.path == "/api/embed":
            try:
                inputs = json.loads(body).get("input", [""])
            except ValueError:
                inputs = [""]
            if isinstance(inputs, str):
                inputs = [inputs]
            self._json({"embeddings": [[0.0] * EMBEDDING_DIMENSIONS for _ in inputs]})
        else:
            self.send_error(404)

    def log_message(self, *_args) -> None:
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 11434), Handler).serve_forever()
