"""Runtime tests against a scripted OpenAI-compatible upstream.

    pip install -r 20-runtime/agent-platform/requirements.txt
    python -m unittest discover -s 20-runtime/tests -v

No real model, no Tavily, no Postgres: the upstream is a local stub that
answers the planning call with a tool call (or not) and streams the answer;
the search tool is replaced in-process. What these tests pin down is the
runtime's own behaviour — the parts ADR-001 and ADR-002 promise.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(HERE, "..", "agent-platform")


class Upstream(BaseHTTPRequestHandler):
    """Records every request; plans a search when the question says "latest"."""

    requests: list[dict] = []
    fail_answer = False

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Upstream.requests.append(body)
        last = body["messages"][-1]["content"]

        if not body.get("stream"):
            msg = {"role": "assistant", "content": "no search"}
            if body.get("tools") and "latest" in last:
                # two calls on purpose: ADR-002 says only the first one runs
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"c{i}", "type": "function", "function": {
                        "name": "tavily_search",
                        "arguments": json.dumps({"query": f"q{i}"})}}
                    for i in (1, 2)
                ]}
            return self._send(200, "application/json", json.dumps({
                "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            }))

        if Upstream.fail_answer:
            return self._send(500, "application/json", '{"error":"boom"}')

        chunks = [
            {"choices": [{"index": 0, "delta": {"content": "Hello "}}]},
            {"choices": [{"index": 0, "delta": {"content": "world"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 5}},
        ]
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        self._send(200, "text/event-stream", sse)

    def _send(self, status, ctype, text):
        data = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class RuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

        os.environ["LITELLM_API_BASE"] = f"http://127.0.0.1:{cls.server.server_port}"
        os.environ["AGENT_CONFIG_PATH"] = os.path.join(APP_DIR, "templates", "agents.yaml")
        os.environ.pop("DATABASE_URL", None)  # in-memory session store
        sys.path.insert(0, APP_DIR)

        from fastapi.testclient import TestClient

        import core.agent
        import main

        cls.searches: list[dict] = []

        async def fake_tool(name, args, tavily_key=""):
            cls.searches.append({"name": name, **args})
            return "1. result\n   source: https://example.com"

        core.agent.execute_tool = fake_tool
        cls.client = TestClient(main.app)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Upstream.requests.clear()
        Upstream.fail_answer = False
        self.searches.clear()

    def chat(self, messages, session=None, stream=False):
        headers = {"X-Session-Id": session} if session else {}
        return self.client.post(
            "/v1/chat/completions",
            json={"model": "web-search", "messages": messages, "stream": stream},
            headers=headers,
        )

    def test_planning_call_offers_tools_and_search_runs_once(self):
        r = self.chat([{"role": "user", "content": "latest k8s version?"}])
        self.assertEqual(r.status_code, 200)
        plan = Upstream.requests[0]
        self.assertFalse(plan.get("stream"))
        self.assertEqual(plan["tools"][0]["function"]["name"], "tavily_search")
        # two tool calls offered by the model, one search executed
        self.assertEqual([s["query"] for s in self.searches], ["q1"])
        self.assertIn("result", Upstream.requests[1]["messages"][-1]["content"])

    def test_no_search_when_model_declines(self):
        r = self.chat([{"role": "user", "content": "what is HTTP?"}])
        self.assertEqual(r.json()["choices"][0]["message"]["content"], "Hello world")
        self.assertEqual(self.searches, [])

    def test_usage_adds_planning_and_streamed_answer(self):
        usage = self.chat([{"role": "user", "content": "hi"}]).json()["usage"]
        self.assertEqual((usage["prompt_tokens"], usage["completion_tokens"]), (40, 7))
        self.assertTrue(Upstream.requests[1]["stream_options"]["include_usage"])

    def test_client_history_is_used_without_session_header(self):
        self.chat([
            {"role": "user", "content": "my name is Ada"},
            {"role": "assistant", "content": "hi Ada"},
            {"role": "user", "content": "what is my name?"},
        ])
        sent = Upstream.requests[-1]["messages"]
        self.assertEqual(sent[0]["role"], "system")
        self.assertIn({"role": "user", "content": "my name is Ada"}, sent)

    def test_session_header_restores_server_side_history(self):
        r1 = self.chat([{"role": "user", "content": "first"}], session="s-1")
        self.assertEqual(r1.headers["x-session-id"], "s-1")
        self.chat([{"role": "user", "content": "second"}], session="s-1")
        sent = [m["content"] for m in Upstream.requests[-1]["messages"]]
        self.assertIn("first", sent)
        self.assertIn("Hello world", sent)

    def test_search_results_are_not_stored_in_session(self):
        self.chat([{"role": "user", "content": "latest news"}], session="s-2")
        self.chat([{"role": "user", "content": "thanks"}], session="s-2")
        sent = [m["content"] for m in Upstream.requests[-1]["messages"]]
        self.assertFalse(any("result" in c for c in sent))

    def test_upstream_error_is_shown_and_not_saved(self):
        Upstream.fail_answer = True
        r = self.chat([{"role": "user", "content": "hi"}], session="s-3", stream=True)
        self.assertIn("服务异常", r.text)
        self.assertTrue(r.text.rstrip().endswith("data: [DONE]"))
        Upstream.fail_answer = False
        self.chat([{"role": "user", "content": "again"}], session="s-3")
        roles = [m["role"] for m in Upstream.requests[-1]["messages"]]
        self.assertEqual(roles.count("assistant"), 0)

    def test_last_message_must_be_user(self):
        r = self.chat([{"role": "assistant", "content": "x"}])
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
