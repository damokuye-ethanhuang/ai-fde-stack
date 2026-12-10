#!/usr/bin/env python3
"""Enforce the documentation rules in CONTRIBUTING.md.

    python scripts/check-docs.py

1. Every X.md has an X.zh-CN.md and vice versa.
2. Line 3 of each file is the language switch.
3. Relative links (and images) point at files that exist.
4. TOPICS.md and TOPICS.zh-CN.md list the same topic ids with the same status,
   and every ✅ topic links to documents that exist.

Exits non-zero with one line per problem. Standard library only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".github", "node_modules", "packages"}
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
TOPIC_ROW = re.compile(r"^\|\s*(L\d-\d\d)\s*\|.*\|\s*(✅|🚧|📝)\s*\|\s*$")


def markdown_files() -> list[Path]:
    return sorted(
        p for p in ROOT.rglob("*.md")
        if not any(part in SKIP_DIRS for part in p.relative_to(ROOT).parts)
    )


def strip_code(text: str) -> str:
    """Drop fenced blocks and inline code so example links are not checked."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def main() -> int:
    problems: list[str] = []
    files = markdown_files()
    names = {p.relative_to(ROOT).as_posix() for p in files}

    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        zh = rel.endswith(".zh-CN.md")
        pair = rel[: -len(".zh-CN.md")] + ".md" if zh else rel[: -len(".md")] + ".zh-CN.md"
        lines = p.read_text(encoding="utf-8").splitlines()
        # a Chinese doc that is intentionally Chinese-only says so on line 3
        zh_only = zh and len(lines) > 2 and "仅中文版" in lines[2]
        if pair not in names and not zh_only:
            problems.append(f"{rel}: missing language pair {pair}")

        # templates are copied into new files, so they carry no switch of their own
        line3_exempt = p.name.startswith("TEMPLATE")
        line3 = lines[2] if len(lines) > 2 else ""
        want = "**简体中文**" if zh else "**English**"
        if not line3_exempt and want not in line3:
            problems.append(f"{rel}:3: language switch missing ({want})")

        for target in LINK.findall(strip_code(p.read_text(encoding="utf-8"))):
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            if path and not (p.parent / path).exists():
                problems.append(f"{rel}: broken link {target}")

    topics = {}
    for name in ("TOPICS.md", "TOPICS.zh-CN.md"):
        rows = {}
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            m = TOPIC_ROW.match(line)
            if m:
                rows[m.group(1)] = (m.group(2), line)
        topics[name] = rows

    en, zh = topics["TOPICS.md"], topics["TOPICS.zh-CN.md"]
    for tid in sorted(set(en) | set(zh)):
        if tid not in en or tid not in zh:
            problems.append(f"TOPICS: {tid} is listed in only one language")
        elif en[tid][0] != zh[tid][0]:
            problems.append(f"TOPICS: {tid} status differs ({en[tid][0]} vs {zh[tid][0]})")
        for name, rows in topics.items():
            if tid in rows and rows[tid][0] == "✅" and not LINK.search(rows[tid][1]):
                problems.append(f"{name}: {tid} is ✅ but links no document")

    for line in problems:
        print(line)
    print(f"{len(files)} markdown files, {len(en)} topics, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
