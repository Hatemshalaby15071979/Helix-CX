#!/usr/bin/env python3
"""Fail if an IMPLEMENTED compliance row loses its test (R12-B).

Reads docs/compliance/OBLIGATIONS_MATRIX.md, extracts every
`tests/file.py::test_name` reference, and checks that the file exists and the
function is still defined. Also fails when a row marked IMPLEMENTED names no
test at all.

Deliberately simple: no YAML side-file, no schema. The Markdown table is the
single source so a human and CI read the same thing.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATRIX = ROOT / "docs" / "compliance" / "OBLIGATIONS_MATRIX.md"
TESTS = ROOT / "backend" / "tests"

REF_RE = re.compile(r"`(tests/[A-Za-z0-9_./-]+\.py)::([A-Za-z0-9_]+)`")
STATUSES = {"IMPLEMENTED", "PARTIAL", "MISSING", "DOC_ONLY"}


def _row_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def main() -> int:
    if not MATRIX.is_file():
        print(f"compliance matrix: FAIL — {MATRIX} is missing", file=sys.stderr)
        return 1

    problems: list[str] = []
    checked = 0
    implemented = 0

    for line in MATRIX.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = _row_cells(line)
        # Data rows start with a row number and have the status last.
        if len(cells) < 8 or not cells[0].isdigit():
            continue
        row_id, status, test_cell = cells[0], cells[-1].strip("` "), cells[-2]
        if status not in STATUSES:
            problems.append(f"row {row_id}: unknown status {status!r}")
            continue
        if status == "IMPLEMENTED":
            implemented += 1
            if not REF_RE.search(test_cell):
                problems.append(f"row {row_id}: IMPLEMENTED but names no test")

        for match in REF_RE.finditer(test_cell):
            checked += 1
            rel, func = match.group(1), match.group(2)
            path = ROOT / "backend" / rel
            if not path.is_file():
                problems.append(f"row {row_id}: {rel} does not exist")
                continue
            body = path.read_text(encoding="utf-8")
            if not re.search(rf"^\s*(?:async )?def {re.escape(func)}\(", body, re.MULTILINE):
                problems.append(f"row {row_id}: {rel} has no def {func}")

    if problems:
        print("compliance matrix: FAIL", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print(
        f"compliance matrix: PASS ({implemented} IMPLEMENTED rows, "
        f"{checked} test references resolved)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
