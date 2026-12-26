"""Compare two frozen Phase 2H pytest JUnit reports without changing source.

The result is an evidence artifact below ``test-results``.  It distinguishes
testcase identity/status drift from wall-clock duration, which is expected to
vary between two otherwise identical PostgreSQL suite runs.
"""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


def _status(case: ET.Element) -> str:
    if case.find("failure") is not None:
        return "failed"
    if case.find("error") is not None:
        return "error"
    skipped = case.find("skipped")
    if skipped is not None:
        detail = (skipped.get("type") or "") + " " + (skipped.get("message") or "")
        return "xfailed" if "xfail" in detail.lower() else "skipped"
    return "passed"


def _read(path: Path) -> dict[str, object]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    # pytest may nest suite rows; only suites that own test cases contribute
    # to aggregates, otherwise parent totals would be counted twice.
    leaves = [suite for suite in suites if list(suite.findall("testcase"))]
    cases: dict[str, str] = {}
    duration = 0.0
    for suite in leaves:
        try:
            duration += float(suite.get("time") or 0)
        except ValueError:
            pass
        for case in suite.findall("testcase"):
            node = f"{case.get('classname', '')}::{case.get('name', '')}"
            cases[node] = _status(case)
    totals = {name: sum(value == name for value in cases.values()) for name in ("passed", "failed", "error", "skipped", "xfailed")}
    totals["total"] = len(cases)
    totals["duration_seconds"] = duration
    return {"path": str(path), "totals": totals, "nodes": cases}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_1", type=Path)
    parser.add_argument("run_2", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    first, second = _read(args.run_1), _read(args.run_2)
    first_nodes = first["nodes"]
    second_nodes = second["nodes"]
    assert isinstance(first_nodes, dict) and isinstance(second_nodes, dict)
    missing = sorted(set(first_nodes) - set(second_nodes))
    extra = sorted(set(second_nodes) - set(first_nodes))
    differing = [
        {"node": node, "run_1": first_nodes[node], "run_2": second_nodes[node]}
        for node in sorted(set(first_nodes) & set(second_nodes))
        if first_nodes[node] != second_nodes[node]
    ]
    first_totals, second_totals = first["totals"], second["totals"]
    assert isinstance(first_totals, dict) and isinstance(second_totals, dict)
    green = all(int(totals[name]) == 0 for totals in (first_totals, second_totals) for name in ("failed", "error", "skipped", "xfailed"))
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "run_1": {key: value for key, value in first.items() if key != "nodes"},
        "run_2": {key: value for key, value in second.items() if key != "nodes"},
        "missing_nodes": missing,
        "extra_nodes": extra,
        "node_status_differences": differing,
        "green_and_node_identical": green and not missing and not extra and not differing,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["green_and_node_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
