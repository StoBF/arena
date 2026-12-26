"""Explicit W opt-in; evidence encoding and existing qualification stay unchanged."""
CAPABILITY = "efficient_causal_verification_v1"


def active(initial):
    capabilities = initial.get("required_capabilities", []) if isinstance(initial, dict) else initial.required_capabilities
    return CAPABILITY in capabilities
