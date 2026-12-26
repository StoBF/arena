from pydantic import BaseModel, Field


class CombatV2AuthorityStatusOut(BaseModel):
    """Safe authority control-plane diagnostics (never includes room IDs)."""

    requested_mode: str
    effective_default_mode: str
    environment: str
    allowlist_required: bool
    allowlist_entry_count: int = Field(ge=0)
    legacy_fallback_allowed: bool
    replay_required: bool
    configuration_valid: bool
    configuration_reason: str
    configuration_source: str


class ServerStatusOut(BaseModel):
    status: str
    online_players: int
    combat_v2: CombatV2AuthorityStatusOut
