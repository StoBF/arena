"""Read-only credential scan and final listener checks for public QA evidence.

Private directories, SQL backups, PGDATA, venv junctions and runtime bundles
are excluded. No matched value, credential fingerprint or private token is ever
printed or written to the public audit receipt.
"""
from __future__ import annotations

from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

import psutil

WORKSPACE = Path(__file__).resolve().parents[2]
ROOT = WORKSPACE / "Server/test-results/compatibility-overlay-20261213"
LAUNCHER = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER"
OWNED_PG_FIXTURE = WORKSPACE / "Server/test-results/control-startup-20261213-pg15"
OUTPUT = ROOT / "public-evidence-audit.json"
PUBLIC_ROOTS = [ROOT, LAUNCHER / "artifacts/server-control-center/runtime"]
PRIVATE_JSON = [OWNED_PG_FIXTURE / ".private/settings.json",
                LAUNCHER / "artifacts/server-control-center/runtime/.private/managed-api.json",
                ROOT / "previous-installation/ARENA_SERVER_ONE_LUNCHER/artifacts/server-control-center/runtime/.private/managed-api.json"]
PRUNE = {".private", ".git", ".venv", "venv", ".codex-venv", "__pycache__", "node_modules",
         "pgdata", "backups", "database-backups", "runtime-bundle"}
SENSITIVE = re.compile(r"(?i)^(?:password|passwd|pwd|jwt_secret|jwt_secret_key|secret|token|access_token|refresh_token|arena_control_token|api_key)$")
JWT = re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])")
URL_CREDENTIAL = re.compile(r"(?i)[a-z][a-z0-9+.-]*://([^\s/@]+)@")
ASSIGNMENT = re.compile(r'''(?ix)\b(password|passwd|pwd|jwt_secret|jwt_secret_key|secret|token|access_token|refresh_token|arena_control_token|api_key)\b["']?\s*[:=]\s*("[^"]*"|'[^']*'|[^\s,;}\]]+)''')


def is_redacted(value):
    value = str(value).strip().strip("\"'").strip()
    lowered = value.lower()
    return not value or lowered in {"null", "none", "true", "false", "unknown", "not configured"} or "redact" in lowered or value in {"***", "****", "********", "<hidden>", "<masked>"}


def private_values():
    values = set()
    loaded = 0
    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if SENSITIVE.fullmatch(str(key)) and isinstance(item, str) and item:
                    values.update((item, quote(item, safe=""), unquote(item)))
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    for path in PRIVATE_JSON:
        if path.is_file():
            visit(json.loads(path.read_text(encoding="utf-8")))
            loaded += 1
    return {value for value in values if value}, loaded


def public_files():
    found = set()
    for root in PUBLIC_ROOTS:
        if not root.is_dir():
            continue
        for directory, subdirectories, files in os.walk(root, followlinks=False):
            current = Path(directory)
            subdirectories[:] = [name for name in subdirectories if name not in PRUNE
                                  and not (current / name).is_symlink()
                                  and not getattr(current / name, "is_junction", lambda: False)()]
            for name in files:
                path = current / name
                if path == OUTPUT or path.suffix.lower() not in {".json", ".log", ".txt"} or path.is_symlink():
                    continue
                if any(part in PRUNE for part in path.relative_to(root).parts):
                    continue
                found.add(path.resolve())
    return sorted(found)


def run(phase="before-native-check", run_id="20261213"):
    global ROOT, OUTPUT, PUBLIC_ROOTS, PRIVATE_JSON
    if run_id not in {"20261213", "20261214"}:
        raise RuntimeError("Unknown owned acceptance run")
    ROOT = WORKSPACE / ("Server/test-results/compatibility-overlay-" + run_id)
    OUTPUT = ROOT / "public-evidence-audit.json"
    PUBLIC_ROOTS = [ROOT, LAUNCHER / "artifacts/server-control-center/runtime",
                    WORKSPACE / "Server/test-results/control-startup-20261214-readonly"]
    PRIVATE_JSON = [OWNED_PG_FIXTURE / ".private/settings.json",
                    LAUNCHER / "artifacts/server-control-center/runtime/.private/managed-api.json",
                    ROOT / "previous-installation/ARENA_SERVER_ONE_LUNCHER/artifacts/server-control-center/runtime/.private/managed-api.json"]
    secrets, loaded = private_values()
    totals = {"exact_secret_occurrences": 0, "jwt_candidates": 0, "unredacted_url_credentials": 0,
              "unredacted_secret_assignments": 0, "unredacted_sensitive_json_fields": 0}
    findings, errors = [], []
    scanned_bytes = 0
    paths = public_files()
    for path in paths:
        try:
            data = path.read_bytes()
            scanned_bytes += len(data)
            text = data.decode("utf-8", errors="replace")
            count = dict.fromkeys(totals, 0)
            count["exact_secret_occurrences"] = sum(text.count(value) for value in secrets)
            count["jwt_candidates"] = len(JWT.findall(text))
            count["unredacted_url_credentials"] = sum(not is_redacted(value) for value in URL_CREDENTIAL.findall(text))
            count["unredacted_secret_assignments"] = sum(not is_redacted(value) for _, value in ASSIGNMENT.findall(text))
            if path.suffix.lower() == ".json":
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = None
                def visit(value):
                    if isinstance(value, dict):
                        for key, item in value.items():
                            if SENSITIVE.fullmatch(str(key)) and isinstance(item, str) and not is_redacted(item):
                                count["unredacted_sensitive_json_fields"] += 1
                            else:
                                visit(item)
                    elif isinstance(value, list):
                        for item in value:
                            visit(item)
                visit(parsed)
            for key, value in count.items():
                totals[key] += value
            if any(count.values()):
                findings.append({"path": str(path), "counts": count})
        except OSError as exc:
            errors.append({"path": str(path), "error_type": type(exc).__name__})
    connections = [value for value in psutil.net_connections(kind="inet") if value.status == psutil.CONN_LISTEN]
    service_checks = {
        "fixture_database_52783_off": not any(value.laddr.port == 52783 for value in connections),
        "overlay_api_52786_off": not any(value.laddr.port == 52786 for value in connections),
        "overlay_api_52787_off": not any(value.laddr.port == 52787 for value in connections),
        "retained_database_55432_pid_5224_unchanged": any(value.laddr.port == 55432 and value.pid == 5224 for value in connections),
    }
    if psutil.pid_exists(5224):
        retained = psutil.Process(5224)
        retained_evidence = {"pid": 5224, "name": retained.name(), "created": retained.create_time(),
                             "executable": retained.exe()}
    else:
        retained_evidence = {"pid": 5224, "exists": False}
    result = {"captured_utc": datetime.now(timezone.utc).isoformat(), "phase": phase, "read_only_scan": True,
              "public_roots": [str(path) for path in PUBLIC_ROOTS], "extensions": [".json", ".log", ".txt"],
              "excluded": [".private", "all SQL backup files", "PGDATA", "venv/runtime junctions and bundles"],
              "private_sources_loaded_count": loaded, "known_private_value_count": len(secrets),
              "scanned_file_count": len(paths), "scanned_bytes": scanned_bytes, "counts": totals,
              "findings": findings, "read_errors": errors, "service_checks": service_checks,
              "retained_service_evidence": retained_evidence,
              "ok": not any(totals.values()) and not errors and all(service_checks.values())}
    OUTPUT.write_text(json.dumps(result, ensure_ascii=True, indent=2), encoding="utf-8")
    print(json.dumps({"scanned_files": len(paths), "finding_count": len(findings), "read_error_count": len(errors),
                      "failed_service_check_count": sum(not value for value in service_checks.values()),
                      "audit_path": str(OUTPUT)}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("before-native-check", "after-native-check", "final"), default="before-native-check")
    parser.add_argument("--run-id", choices=("20261213", "20261214"), default="20261213")
    args = parser.parse_args()
    run(args.phase, args.run_id)
