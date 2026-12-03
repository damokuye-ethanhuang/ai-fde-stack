#!/usr/bin/env python3
"""A tiny OpenAI-compatible stub, for testing the eval runner without a model.

    python 40-evals/tests/mock_openai_server.py &      # listens on :8100
    python 40-evals/run_evals.py 40-evals/cases/web-search.json \
        --endpoint http://127.0.0.1:8100

It always returns the same canned answer, which contains the substrings the
baseline suite asserts on. Its job is to prove the *runner* works (scoring,
latency, tokens, exit code) — not to measure a model.
"""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CANNED = (
    "HTTP is a stateless request/response protocol. "
    "The latest stable Kubernetes minor version is 1.31, "
    "see https://example.com/k8s for details."
)


class Handler(BaseHTTPRequestHandler):
    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - stdlib naming
        self._json({"status": "ok", "service": "mock-openai"})

    def do_POST(self):  # noqa: N802 - stdlib naming
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if not self.path.rstrip("/").endswith("/v1/chat/completions"):
            self._json({"error": "not found"}, status=404)
            return
        self._json({
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": "mock",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": CANNED},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 12, "completion_tokens": 24, "total_tokens": 36},
        })

    def log_message(self, fmt, *args):  # keep CI logs quiet
        pass


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8100
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"mock OpenAI endpoint on http://127.0.0.1:{port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
