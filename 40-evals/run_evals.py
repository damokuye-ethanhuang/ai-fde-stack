#!/usr/bin/env python3
"""Zero-dependency eval runner for the AI FDE Stack runtime.

Sends each case to an OpenAI-compatible /v1/chat/completions endpoint, scores it
with plain substring assertions, and prints a table plus a JSON result file.

    python 40-evals/run_evals.py 40-evals/cases/web-search.json \
        --endpoint http://localhost:8000 --out results/run.json

Why no framework: an eval suite that needs a Python environment will not be run
on the machine where the problem happens. Only stdlib is imported.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def call(endpoint: str, model: str, query: str, timeout: float, api_key: str) -> dict:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": query}],
        "stream": False,
    }).encode()
    req = urllib.request.Request(
        f"{endpoint.rstrip('/')}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def score(case: dict, payload: dict) -> tuple[bool, str]:
    try:
        text = payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return False, "malformed response (no choices[0].message.content)"

    for needle in case.get("must_include", []):
        if needle.lower() not in text.lower():
            return False, f"missing: {needle!r}"
    for needle in case.get("must_not_include", []):
        if needle.lower() in text.lower():
            return False, f"forbidden text present: {needle!r}"
    if case.get("min_length") and len(text) < case["min_length"]:
        return False, f"answer too short ({len(text)} < {case['min_length']})"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", help="path to a JSON suite")
    ap.add_argument("--endpoint", default="http://localhost:8000")
    ap.add_argument("--api-key", default="not-needed")
    ap.add_argument("--model", default=None, help="override the suite's model")
    ap.add_argument("--repeat", type=int, default=1, help="runs per case (variance)")
    ap.add_argument("--out", default=None, help="write JSON results here")
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args()

    suite = json.loads(Path(args.suite).read_text(encoding="utf-8"))
    model = args.model or suite.get("model", "web-search")
    cases = suite["cases"]

    rows, latencies = [], []
    for case in cases:
        for run in range(args.repeat):
            started = time.time()
            try:
                payload = call(args.endpoint, model, case["query"], args.timeout, args.api_key)
                elapsed = time.time() - started
                ok, reason = score(case, payload)
                usage = payload.get("usage") or {}
            except urllib.error.HTTPError as e:
                elapsed = time.time() - started
                ok, reason = False, f"HTTP {e.code}: {e.read()[:160].decode(errors='replace')}"
                usage = {}
            except Exception as e:  # noqa: BLE001 - a runner must never die mid-suite
                elapsed = time.time() - started
                ok, reason = False, f"{type(e).__name__}: {e}"
                usage = {}

            latencies.append(elapsed)
            rows.append({
                "id": case["id"], "run": run + 1, "ok": ok, "reason": reason,
                "latency_s": round(elapsed, 2),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
            })
            mark = "PASS" if ok else "FAIL"
            print(f"[{mark}] {case['id']:<32} {elapsed:6.2f}s  {reason}")

    total = len(rows)
    passed = sum(1 for r in rows if r["ok"])
    tokens = sum((r["completion_tokens"] or 0) + (r["prompt_tokens"] or 0) for r in rows)

    def pct(p: float) -> float:
        if not latencies:
            return 0.0
        ordered = sorted(latencies)
        idx = min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))
        return round(ordered[idx], 2)

    summary = {
        "suite": suite.get("name", Path(args.suite).stem),
        "model": model,
        "cases": total,
        "passed": passed,
        "pass_rate": round(passed / total, 3) if total else 0.0,
        "latency_p50_s": pct(0.50),
        "latency_p95_s": pct(0.95),
        "total_tokens": tokens,
        "rows": rows,
    }

    print()
    print(f"pass {passed}/{total} ({summary['pass_rate']:.0%})  "
          f"p50 {summary['latency_p50_s']}s  p95 {summary['latency_p95_s']}s  tokens {tokens}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"results → {out}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
