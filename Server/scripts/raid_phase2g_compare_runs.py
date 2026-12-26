"""Compare Phase 2G JUnit runs by node result, without rerunning pytest."""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as element_tree
from collections import Counter
from pathlib import Path


def _status(case: element_tree.Element) -> str:
    if case.find("error") is not None:
        return "error"
    if case.find("failure") is not None:
        return "failed"
    skipped = case.find("skipped")
    if skipped is not None:
        # pytest encodes xfail in JUnit as a skipped testcase with type="pytest.xfail".
        return "xfailed" if skipped.attrib.get("type") == "pytest.xfail" else "skipped"
    return "passed"


def _read(path: Path) -> tuple[dict[str, str], Counter[str]]:
    root = element_tree.parse(path).getroot()
    cases: dict[str, str] = {}
    for case in root.iter("testcase"):
        node = f"{case.attrib.get('classname', '')}::{case.attrib.get('name', '')}"
        cases[node] = _status(case)
    return cases, Counter(cases.values())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_1", type=Path)
    parser.add_argument("run_2", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    first, first_counts = _read(args.run_1)
    second, second_counts = _read(args.run_2)
    all_nodes = sorted(set(first) | set(second))
    differences = [
        {"node": node, "run_1": first.get(node, "missing"), "run_2": second.get(node, "missing")}
        for node in all_nodes
        if first.get(node, "missing") != second.get(node, "missing")
    ]
    result = {
        "run_1": {"path": str(args.run_1), "total": len(first), **{key: first_counts.get(key, 0) for key in ("passed", "failed", "error", "skipped", "xfailed")}},
        "run_2": {"path": str(args.run_2), "total": len(second), **{key: second_counts.get(key, 0) for key in ("passed", "failed", "error", "skipped", "xfailed")}},
        "same_node_set": set(first) == set(second),
        "status_differences": differences,
        "identical_statuses": not differences,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if not differences and set(first) == set(second) else 1


if __name__ == "__main__":
    raise SystemExit(main())
