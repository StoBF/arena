"""Start/stop only the already-existing, identified disposable demo cluster.

This adapter never calls the old run/start_cluster functions: those can create
databases or apply migrations. It only reuses the existing-cluster primitive.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start-existing", "stop-owned"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--identity")
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "scripts"))
    from server_control.runtime import sanitize
    try:
        import demo_owned as owned
        if owned.ROOT.resolve() != args.root.resolve():
            raise RuntimeError("Demo belongs to a different repository")
        owner = owned.cluster_owner()
        if not (owned.DATA / "PG_VERSION").is_file():
            raise RuntimeError("Existing demo cluster is missing; creation is not permitted")
        if args.action == "start-existing":
            try:
                identity = owned.verify_process()
                result = dict(ok=True, started=False, identity=identity)
            except (OSError, AssertionError, ValueError):
                from playable_demo import _start_postgres, new_receipt
                identity = _start_postgres(new_receipt("control-existing-cluster"), initial=False)
                result = dict(ok=True, started=True, identity=identity)
        else:
            expected = json.loads(args.identity or "null")
            if not isinstance(expected, dict) or expected != owner:
                raise RuntimeError("Refused to stop PostgreSQL: exact ownership receipt differs")
            try:
                actual = owned.verify_process()
            except OSError:
                # A vanished process is safe only after confirming its retained
                # process identity is not a reused/live PostgreSQL instance.
                try:
                    with owned.NativeProcess(owner["process"]["pid"]) as process:
                        if process.wait() is None:
                            raise RuntimeError("Cannot prove prior PostgreSQL exited")
                except OSError:
                    pass
                result = dict(ok=True, already_stopped=True)
            else:
                if actual != expected:
                    raise RuntimeError("Refused to stop PostgreSQL: identity mismatch")
                command = subprocess.run([str(owned.BIN / "pg_ctl.exe"), "-D", str(owned.DATA), "stop", "-m", "fast", "-w", "-t", "30"],
                    capture_output=True, timeout=36, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if command.returncode:
                    raise RuntimeError("Owned PostgreSQL did not complete graceful shutdown")
                result = dict(ok=True, stopped=True)
    except Exception as exc:
        result = dict(ok=False, error=sanitize(exc))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
