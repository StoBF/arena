from fastapi import APIRouter

from app.schemas.server_status import ServerStatusOut
from app.services.session_registry import active_session_registry
from app.services.combat_v2.authority_mode import resolve_combat_v2_authority_decision


router = APIRouter(prefix="/server", tags=["Server"])


@router.get("/status", response_model=ServerStatusOut, summary="Lightweight server status")
async def server_status() -> ServerStatusOut:
    decision = resolve_combat_v2_authority_decision()
    diagnostics = decision.as_dict()
    return ServerStatusOut(
        status="online",
        online_players=active_session_registry.online_players_count(),
        combat_v2={
            "requested_mode": diagnostics["requested_mode"],
            "effective_default_mode": diagnostics["effective_mode"],
            "environment": diagnostics["environment"],
            "allowlist_required": diagnostics["allowlist_required"],
            "allowlist_entry_count": diagnostics["allowlist_entry_count"],
            "legacy_fallback_allowed": diagnostics["fallback_allowed"],
            "replay_required": diagnostics["replay_required"],
            "configuration_valid": diagnostics["configuration_valid"],
            "configuration_reason": diagnostics["configuration_reason"],
            "configuration_source": diagnostics["configuration_source"],
        },
    )
