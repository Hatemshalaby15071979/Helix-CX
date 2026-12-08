#!/usr/bin/env python3
"""Check relative Markdown links and the canonical root document set.

Run from the repository root:

    python3 scripts/check_docs_links.py

Exit 0 when every relative link under the root documents and docs/ resolves and
the root Markdown set is exactly AGENTS.md, CONSTITUTION.md, GOVERNANCE.md,
README.md and PLAN.md. Exit 1 otherwise.

This is a documentation-hygiene gate, not a general-purpose link crawler. It
skips external URLs, anchors, mail links and images, and it ignores fenced code
blocks so command examples do not create false positives.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
CANONICAL_ROOT = {
    "AGENTS.md",
    "CONSTITUTION.md",
    "GOVERNANCE.md",
    "README.md",
    "PLAN.md",
}
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def strip_fences(text: str) -> str:
    return FENCE_RE.sub("", text)


def check_file(path: Path) -> list[str]:
    problems: list[str] = []
    text = strip_fences(path.read_text(encoding="utf-8"))
    for raw in LINK_RE.findall(text):
        target = raw.strip()
        if target.startswith(("<", "http://", "https://", "mailto:", "#", "tel:")):
            continue
        target = target.split("#", 1)[0].split("?", 1)[0].strip()
        if not target or target.startswith("/"):
            continue
        resolved = (path.parent / unquote(target)).resolve()
        try:
            resolved.relative_to(ROOT)
        except ValueError:
            problems.append(f"{path.relative_to(ROOT)}: link escapes repo: {raw}")
            continue
        if not resolved.exists():
            problems.append(f"{path.relative_to(ROOT)}: missing target: {raw}")
    return problems


def main() -> int:
    problems: list[str] = []

    root_md = sorted(p.name for p in ROOT.glob("*.md") if p.is_file())
    unexpected = sorted(set(root_md) - CANONICAL_ROOT)
    missing = sorted(CANONICAL_ROOT - set(root_md))
    if unexpected:
        problems.append(
            "root Markdown set: unexpected file(s): " + ", ".join(unexpected)
        )
    if missing:
        problems.append("root Markdown set: missing file(s): " + ", ".join(missing))

    files = [ROOT / name for name in sorted(CANONICAL_ROOT)]
    files += sorted((ROOT / "docs").rglob("*.md"))
    for path in files:
        if path.is_file():
            problems.extend(check_file(path))

    if problems:
        print("documentation links: FAIL")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print(f"documentation links: PASS ({len(files)} files checked)")
    print(
        "root Markdown set: PASS "
        "(AGENTS.md, CONSTITUTION.md, GOVERNANCE.md, README.md, PLAN.md)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
