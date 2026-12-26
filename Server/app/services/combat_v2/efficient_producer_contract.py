"""Explicit X opt-in for exact producer representation reuse; no new authority."""
CAPABILITY = "efficient_combat_producer_v1"


def active(initial):
    capabilities = initial.get("required_capabilities", []) if isinstance(initial, dict) else initial.required_capabilities
    return CAPABILITY in capabilities
