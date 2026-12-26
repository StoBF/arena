"""Best-effort export of Combat V2 decision traces to disk (real-room debugging)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.services.combat_v2.decision_trace import CombatV2DecisionTrace


def _server_root() -> Path:
    # Server/app/services/combat_v2/trace_file_export.py -> Server/
    return Path(__file__).resolve().parents[3]


def write_combat_v2_decision_trace_artifacts(
    *,
    battle_uuid: str,
    trace: CombatV2DecisionTrace,
    max_markdown_rows: int = 8000,
) -> dict[str, str]:
    """
    Write CSV, JSON, and Markdown under ``Server/data/debug/combat_v2_traces/``.

    Markdown is capped for very large traces; CSV/JSON include full row data.
    """

    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    reject_experimental_result(trace)
    base = _server_root() / "data" / "debug" / "combat_v2_traces"
    base.mkdir(parents=True, exist_ok=True)
    safe_uuid = str(battle_uuid).replace("/", "_").replace("\\", "_")
    paths: dict[str, str] = {}

    csv_path = base / f"{safe_uuid}.csv"
    csv_path.write_text(trace.to_csv_text(), encoding="utf-8")
    paths["csv"] = str(csv_path.resolve())

    json_path = base / f"{safe_uuid}.json"
    payload: dict[str, Any] = trace.to_dict()
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    paths["json"] = str(json_path.resolve())

    md_path = base / f"{safe_uuid}.md"
    cap = max(1, int(max_markdown_rows))
    md_path.write_text(trace.to_markdown_table(max_rows=cap), encoding="utf-8")
    paths["md"] = str(md_path.resolve())

    return paths


__all__ = ["write_combat_v2_decision_trace_artifacts"]
