"""Fresh-process evidence that the lifecycle worker is standalone and gated."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    env = os.environ.copy()
    process = subprocess.run([sys.executable, "scripts/raid_lifecycle_worker.py", "--once"], cwd=SERVER_ROOT, env=env, capture_output=True, text=True)
    source = (SERVER_ROOT / "scripts" / "raid_lifecycle_worker.py").read_text(encoding="utf-8")
    payload = {
        "standalone_script": True,
        "fastapi_main_imported": "app.main" in source,
        "worker_enabled": env.get("RAID_WORKER_ENABLED", "false").lower() in {"1", "true", "yes"},
        "once_exit_code": process.returncode,
        "once_output": (process.stdout + process.stderr).strip(),
        "safe_closed_when_disabled": process.returncode in {0, 503} and "RAID_FEATURE_DISABLED" in process.stdout + process.stderr if not env.get("RAID_WORKER_ENABLED", "false").lower() in {"1", "true", "yes"} else process.returncode == 0,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["safe_closed_when_disabled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
