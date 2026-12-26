"""Compare JUnit testcase statuses and totals for two complete runs."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def summary(path: Path) -> tuple[dict[str, object], dict[str, str]]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall(".//testsuite"))
    tests = failures = errors = skipped = xfailed = 0
    duration = 0.0
    nodes: dict[str, str] = {}
    for suite in suites:
        tests += int(suite.attrib.get("tests", 0))
        failures += int(suite.attrib.get("failures", 0))
        errors += int(suite.attrib.get("errors", 0))
        skipped += int(suite.attrib.get("skipped", 0))
        duration += float(suite.attrib.get("time", 0.0))
        for case in suite.findall("testcase"):
            key = f"{case.attrib.get('classname','')}::{case.attrib.get('name','')}"
            if case.find("failure") is not None:
                status = "failed"
            elif case.find("error") is not None:
                status = "error"
            elif case.find("skipped") is not None:
                status = "skipped"
            else:
                status = "passed"
            # pytest's JUnit writer does not emit xfail as a distinct node;
            # retain an explicit zero for the gate summary.
            nodes[key] = status
    return {"tests": tests, "passed": tests - failures - errors - skipped, "failed": failures, "errors": errors, "skipped": skipped, "xfailed": xfailed, "duration_seconds": duration}, nodes


def main() -> None:
    first = Path(sys.argv[1])
    second = Path(sys.argv[2])
    out = Path(sys.argv[3])
    first_summary, first_nodes = summary(first)
    second_summary, second_nodes = summary(second)
    keys = sorted(set(first_nodes) | set(second_nodes))
    differing = [{"node": key, "run1": first_nodes.get(key, "missing"), "run2": second_nodes.get(key, "missing")} for key in keys if first_nodes.get(key) != second_nodes.get(key)]
    result = {"run1": first_summary, "run2": second_summary, "run1_nodes": len(first_nodes), "run2_nodes": len(second_nodes), "differing_nodes": len(differing), "differences": differing, "nondeterminism_detected": bool(differing)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    print(out)


if __name__ == "__main__":
    main()
