"""Shared log redaction for the server and its desktop control console.

The JWT/query patterns extend the existing playable-demo log filter. Apply to
the final formatted record so exception text is sanitized as well as messages.
"""
from __future__ import annotations

import logging
import re


_JWT = re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])")
_QUERY = re.compile(r"([?&](?:token|access_token|refresh_token|password|secret|api_key)=)[^&\s\"'<>\\#]+", re.I)
_URL = re.compile(r"([a-z][a-z0-9+.-]*://)[^\s/@]+(?::[^\s/@]*)?@", re.I)
_HEADERS = re.compile(r"((?:['\"])?\b(?:authorization|cookie|set-cookie)\b(?:['\"])?\s*[:=]\s*)(?:'[^']*'|\"[^\"]*\"|[^\r\n,}]+)", re.I)
_KEYS = r"password|passwd|pwd|token|access_token|refresh_token|secret|jwt|jwt_secret|jwt_secret_key|arena_control_token|secret_hash|api_key"
_KEY_VALUE = re.compile(r"((?:['\"])?\b(?:" + _KEYS + r")\b(?:['\"])?\s*[:=]\s*)(?:'[^']*'|\"[^\"]*\"|[^\s,}\]]+)", re.I)
_PRIVATE = re.compile(r"(\b(?:private_worker_input|worker_config|private_input|payload|prefix_json|parameters)\b['\"]?\s*[:=]\s*)[^\r\n]+", re.I)


def sanitize_log_text(value: str) -> str:
    text = str(value)
    text = _JWT.sub("[REDACTED_JWT]", text)
    text = _QUERY.sub(r"\1[REDACTED]", text)
    text = _URL.sub(r"\1[REDACTED]@", text)
    text = _HEADERS.sub(r"\1[REDACTED]", text)
    text = _KEY_VALUE.sub(r"\1[REDACTED]", text)
    return _PRIVATE.sub(r"\1[REDACTED_PRIVATE_INPUT]", text)


class SecretRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = sanitize_log_text(record.getMessage())
        record.args = ()
        return True


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return sanitize_log_text(super().format(record))
