#!/usr/bin/env python3
"""Fail a dependency audit unless every finding is allowlisted and unexpired."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml

REQUIRED_FIELDS = ("id", "reason", "owner", "expires")


def _load_allowlist(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = data.get("vulnerabilities", [])
    if not isinstance(entries, list):
        raise ValueError("allowlist 'vulnerabilities' must be a list")
    return entries


def _audit_findings(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = []
    seen = set()
    for dep in data.get("dependencies", []):
        for vuln in dep.get("vulns", []):
            key = (dep.get("name"), vuln.get("id"))
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                {
                    "package": dep.get("name"),
                    "version": dep.get("version"),
                    "id": vuln.get("id"),
                    "aliases": vuln.get("aliases", []),
                }
            )
    return findings


def _validate_entries(entries: list[dict], today: dt.date) -> list[str]:
    errors = []
    for index, entry in enumerate(entries, start=1):
        missing = [field for field in REQUIRED_FIELDS if not entry.get(field)]
        if missing:
            errors.append(f"allowlist entry {index} missing: {', '.join(missing)}")
            continue
        try:
            expires = dt.date.fromisoformat(str(entry["expires"]))
        except ValueError:
            errors.append(f"allowlist entry {index} has invalid expiry: {entry['expires']}")
            continue
        if expires < today:
            errors.append(
                f"allowlist entry {entry['id']} expired on {expires.isoformat()}"
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--allowlist", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    today = dt.date.today()
    try:
        entries = _load_allowlist(args.allowlist)
        findings = _audit_findings(args.audit)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"audit-allowlist: cannot read inputs: {exc}", file=sys.stderr)
        return 2

    errors = _validate_entries(entries, today)
    allowed_ids = {entry.get("id") for entry in entries if entry.get("id")}
    for entry in entries:
        allowed_ids.update(entry.get("aliases", []))

    lines = []
    for finding in findings:
        ids = {finding["id"], *finding["aliases"]}
        matched = bool(ids & allowed_ids)
        state = "allowlisted" if matched else "NOT ALLOWLISTED"
        line = (
            f"{finding['package']}=={finding['version']}: "
            f"{finding['id']} ({state})"
        )
        print(line)
        lines.append(line)
        if not matched:
            errors.append(f"unallowlisted advisory {finding['id']} in {finding['package']}")

    print(f"audit-allowlist: {len(findings)} finding(s), {len(entries)} allowlist entry(ies)")

    if args.summary:
        summary = "\n".join(lines) or "No known vulnerabilities found."
        args.summary.write_text(f"## Dependency audit\n\n{summary}\n", encoding="utf-8")

    if errors:
        for error in errors:
            print(f"audit-allowlist: FAIL: {error}", file=sys.stderr)
        return 1
    print("audit-allowlist: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
