"""Opt-in private producer tracing. No life settlement or default writer selection."""
CAPABILITY = "producer_attested_causal_v1"
VERSION = "causal_execution_certificate_v2"
GRAPH_VERSION = "causal_execution_graph_v1"


def active(initial):
    return CAPABILITY in (initial.get("required_capabilities", []) if isinstance(initial, dict)
                          else initial.required_capabilities)
