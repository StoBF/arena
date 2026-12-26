"""Materialize A1.8 with exact unchanged A1.3-A1.7 dependencies and rigs.

Only an unused directory outside client/ may receive source copies and imports.
Every collision preserves the previous bytes under a17_baseline/ in that copy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent
CLIENT = SOURCE.parents[1]
ROOT = CLIENT.parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() or output.is_relative_to(CLIENT) or SOURCE.is_relative_to(output):
        parser.error("output must be a new directory outside the client source tree")
    subprocess.run([sys.executable, "-B", str(CLIENT / "experiments/hp_link_pose_blend/prepare_project.py"),
                    "--output", str(output)], check=True)
    manifest_path = output.parent / (output.name + "-manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for path in sorted(SOURCE.rglob("*")):
        if not path.is_file() or ".godot" in path.parts or "__pycache__" in path.parts or path.suffix in (".uid", ".pyc"):
            continue
        relative = path.relative_to(SOURCE).as_posix()
        target = output / relative
        if target.exists():
            preserved = output / "a17_baseline" / relative
            preserved.parent.mkdir(parents=True, exist_ok=True)
            preserved.write_bytes(target.read_bytes())
            manifest["files"]["a17_baseline/" + relative] = manifest["files"][relative]
        data = path.read_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest["files"][relative] = {"source": path.relative_to(ROOT).as_posix(),
            "category": "a1_8_isolated_experiment", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest["note"] = "A1.8 isolated calibrated foot contact; old source bytes preserved; import only this evidence copy."
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"project": str(output), "files": len(manifest["files"])}))


if __name__ == "__main__":
    main()
