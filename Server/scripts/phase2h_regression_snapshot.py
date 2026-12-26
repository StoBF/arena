"""Capture or compare a frozen Phase 2H workspace for complete regression."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from phase2h_workspace_contract import ROOT, SERVER, build_contract


SOURCE_ROOTS = (
    SERVER / "app",
    SERVER / "scripts",
    SERVER / "tests",
    SERVER / "migrations",
    ROOT / "client",
)
SOURCE_SUFFIXES = {".py", ".gd", ".tscn", ".json", ".yml", ".yaml", ".ini"}
SINGLE_FILES = (SERVER / "alembic.ini", SERVER / "docker-compose.yml", SERVER / "docker-compose.test.yml")
IGNORED_PARTS = {".venv", ".venv-baseline", "__pycache__", ".pytest_cache", ".godot", "test-results"}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relevant_files() -> list[Path]:
    files: set[Path] = set()
    for root in SOURCE_ROOTS:
        if root.is_dir():
            files.update(
                path
                for path in root.rglob("*")
                if path.is_file()
                and path.suffix.lower() in SOURCE_SUFFIXES
                and not any(part in IGNORED_PARTS for part in path.relative_to(root).parts)
            )
    files.update(path for path in SINGLE_FILES if path.is_file())
    files.update(ROOT / row["required_path"] for row in build_contract()["documents"] if (ROOT / row["required_path"]).is_file())
    return sorted(files, key=lambda path: path.relative_to(ROOT).as_posix())


def _collect_nodes() -> tuple[list[str], dict[str, Any]]:
    collector_program = """
import json
import pytest

class NodeCollector:
    nodes = []
    def pytest_collection_finish(self, session):
        self.nodes = [item.nodeid for item in session.items]

collector = NodeCollector()
return_code = pytest.main(["--collect-only", "-q"], plugins=[collector])
print("__PHASE2H_NODE_IDS__" + json.dumps(collector.nodes, sort_keys=True))
raise SystemExit(return_code)
"""
    completed = subprocess.run(
        [sys.executable, "-c", collector_program],
        cwd=SERVER,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    text = completed.stdout + completed.stderr
    marker = "__PHASE2H_NODE_IDS__"
    node_line = next((line for line in text.splitlines() if line.startswith(marker)), None)
    if node_line is None:
        nodes: list[str] = []
    else:
        nodes = json.loads(node_line[len(marker):])
    return nodes, {"returncode": completed.returncode, "tail": text[-4000:]}


def capture() -> dict[str, Any]:
    documents = build_contract()
    files = _relevant_files()
    nodes, collection = _collect_nodes()
    return {
        "schema_version": 1,
        "workspace_contract": documents,
        "source_hashes": {path.relative_to(ROOT).as_posix(): _digest(path) for path in files},
        "collection": {**collection, "node_count": len(nodes), "nodes": nodes},
        "passed": documents["passed"] and collection["returncode"] == 0,
    }


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    before_hashes = before["source_hashes"]
    after_hashes = after["source_hashes"]
    changed = sorted(path for path in set(before_hashes) | set(after_hashes) if before_hashes.get(path) != after_hashes.get(path))
    before_nodes = set(before["collection"]["nodes"])
    after_nodes = set(after["collection"]["nodes"])
    return {
        "source_hashes_identical": not changed,
        "changed_paths": changed,
        "missing_nodes": sorted(before_nodes - after_nodes),
        "extra_nodes": sorted(after_nodes - before_nodes),
        "node_sets_identical": before_nodes == after_nodes,
        "passed": not changed and before_nodes == after_nodes,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    args = parser.parse_args()
    if args.compare:
        before = json.loads(args.compare[0].read_text(encoding="utf-8"))
        after = json.loads(args.compare[1].read_text(encoding="utf-8"))
        payload = compare(before, after)
    else:
        payload = capture()
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
