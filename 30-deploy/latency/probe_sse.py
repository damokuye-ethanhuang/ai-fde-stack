#!/usr/bin/env python3
"""Measure where the latency actually goes in a streaming chat completion.

Standard library only — no SDK, no dependencies — so it runs on an air-gapped bastion.

It records five timestamps per request:

    sent           request written to the socket
    first_byte     first bytes off the wire          <- catches proxy buffering
    first_event    first complete SSE event          <- catches framing delays
    first_reasoning first reasoning delta            <- reasoning models
    first_content  first real content delta          <- TTFT-Visible
    done           [DONE] or connection close

Usage:
    python probe_sse.py --url http://localhost:8000/v1/chat/completions \
        --key "$KEY" --model web-search --runs 5

Exit code: 0 if every run got content, 1 otherwise.
"""
from __future__ import annotations

import argparse
import http.client
import json
import statistics
import sys
import time
import urllib.parse


class Run:
    def __init__(self) -> None:
        self.sent = 0.0
        self.first_byte: float | None = None
        self.first_event: float | None = None
        self.first_reasoning: float | None = None
        self.first_content: float | None = None
        self.done: float | None = None
        self.bytes = 0
        self.events = 0
        self.error: str | None = None
        self.snippet = ""


def _now() -> float:
    return time.perf_counter()


def _read1(fp, size: int) -> bytes:
    """Read whatever is available, without waiting to fill the buffer."""
    reader = getattr(fp, "read1", None)
    if reader is not None:
        return reader(size)
    import os

    return os.read(fp.fileno(), size)


def probe(url: str, key: str, model: str, prompt: str, timeout: float, max_tokens: int) -> Run:
    run = Run()
    parts = urllib.parse.urlsplit(url)
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parts.hostname, parts.port, timeout=timeout)

    body = json.dumps({
        "model": model,
        "stream": True,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    try:
        run.sent = _now()
        conn.request("POST", parts.path or "/", body=body, headers=headers)
        resp = conn.getresponse()

        if not str(resp.getheader("content-type", "")).startswith("text/event-stream"):
            raw = resp.read()
            run.snippet = raw[:400].decode("utf-8", "replace")
            run.error = f"not an SSE response (HTTP {resp.status})"
            run.done = _now()
            return run

        buf = b""
        while True:
            chunk = _read1(resp.fp, 65536)
            t = _now()
            if not chunk:
                break
            run.bytes += len(chunk)
            if run.first_byte is None:
                run.first_byte = t
            buf += chunk

            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    run.done = t
                    return run
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                run.events += 1
                if run.first_event is None:
                    run.first_event = t
                delta = (event.get("choices") or [{}])[0].get("delta") or {}
                if run.first_reasoning is None and delta.get("reasoning_content"):
                    run.first_reasoning = t
                if run.first_content is None and delta.get("content"):
                    run.first_content = t
        run.done = _now()
    except Exception as exc:  # noqa: BLE001 - report, do not crash a measurement
        run.error = f"{type(exc).__name__}: {exc}"
        run.done = _now()
    finally:
        conn.close()
    return run


def ms(a: float | None, b: float | None) -> str:
    if a is None or b is None:
        return "   -  "
    return f"{(a - b) * 1000:7.0f}"


def report(runs: list[Run]) -> int:
    print(f"{'run':>4} {'ttfb':>7} {'event':>7} {'reason':>7} {'content':>8} {'total':>8} "
          f"{'events':>7} {'bytes':>8}")
    ok = True
    for i, r in enumerate(runs, 1):
        if r.error:
            print(f"{i:>4}  ERROR: {r.error}")
            if r.snippet:
                print(f"      {r.snippet}")
            ok = False
            continue
        if r.first_content is None:
            ok = False
        print(
            f"{i:>4} {ms(r.first_byte, r.sent):>7} {ms(r.first_event, r.sent):>7} "
            f"{ms(r.first_reasoning, r.sent):>7} {ms(r.first_content, r.sent):>8} "
            f"{ms(r.done, r.sent):>8} {r.events:>7} {r.bytes:>8}"
        )

    def med(getter) -> str:
        vals = [getter(r) for r in runs if not r.error]
        vals = [v for v in vals if v is not None]
        if not vals:
            return "-"
        return f"{statistics.median(vals) * 1000:.0f}"

    print(f"{'median':>4} {med(lambda r: _gap(r.first_byte, r.sent)):>7} "
          f"{med(lambda r: _gap(r.first_event, r.sent)):>7} "
          f"{med(lambda r: _gap(r.first_reasoning, r.sent)):>7} "
          f"{med(lambda r: _gap(r.first_content, r.sent)):>8} "
          f"{med(lambda r: _gap(r.done, r.sent)):>8}")
    print("\nAll values in ms from request start.")
    print("ttfb    -> first bytes on the wire (proxy buffering shows up as a late ttfb)")
    print("content -> TTFT-Visible: first real content, not reasoning")
    print("total   -> end of stream")
    return 0 if ok else 1


def _gap(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else a - b


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="full chat completions URL")
    ap.add_argument("--key", default="", help="bearer token (or $LITELLM_API_KEY)")
    ap.add_argument("--model", required=True)
    ap.add_argument("--prompt", default="Say hello in one short sentence.")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--json", action="store_true", help="also print raw timings as JSON")
    args = ap.parse_args()

    import os

    key = args.key or os.environ.get("LITELLM_API_KEY", "")
    runs = [probe(args.url, key, args.model, args.prompt, args.timeout, args.max_tokens)
            for _ in range(max(1, args.runs))]

    if args.json:
        print(json.dumps([{
            "ttfb_ms": None if r.first_byte is None else round((r.first_byte - r.sent) * 1000),
            "event_ms": None if r.first_event is None else round((r.first_event - r.sent) * 1000),
            "reasoning_ms": None if r.first_reasoning is None else round((r.first_reasoning - r.sent) * 1000),
            "content_ms": None if r.first_content is None else round((r.first_content - r.sent) * 1000),
            "total_ms": None if r.done is None else round((r.done - r.sent) * 1000),
            "events": r.events,
            "bytes": r.bytes,
            "error": r.error,
        } for r in runs], indent=2))

    return report(runs)


if __name__ == "__main__":
    sys.exit(main())
