"""Small operator diagnostics; never log worker input, stderr or exception text."""
from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z")
_IDENTITY = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}\Z")


def safe_code(value, fallback="EXECUTION_WORKER_FAILURE"):
    return value if isinstance(value, str) and _CODE.fullmatch(value) else fallback


def safe_identity(value):
    return value if isinstance(value, str) and _IDENTITY.fullmatch(value) else "unavailable"


def report_launch_failure(lease, error):
    detail = getattr(error, "detail", "")
    native = re.fullmatch(r"(AssignProcessToJobObject) winerror=([0-9]{1,5})", detail) if isinstance(detail, str) else None
    stage = native.group(1) if native else detail if detail in {
        "OpenProcess", "CreateJobObject", "SetInformationJobObject"} else "unavailable"
    logger.warning(
        "execution.worker_launch_failed job_id=%s generation=%s code=%s error_type=%s stage=%s native_error=%s",
        safe_identity(lease.job_id), int(lease.generation),
        safe_code(getattr(error, "code", None), "WORKER_START_FAILED"), type(error).__name__,
        stage, native.group(2) if native else "unavailable",
    )


def report_worker_exit(lease, return_code, stdout, *, termination_reason=None):
    """Observe a process exit, without inferring its durable terminal outcome.

    Only the final private worker acknowledgement is parsed. Raw output is
    deliberately omitted: an exception may include a URL, SQL data or a secret.
    """
    acknowledgement = {}
    try:
        line = bytes(stdout)[-65536:].splitlines()[-1]
        parsed = json.loads(line)
        if isinstance(parsed, dict):
            acknowledgement = parsed
    except (ValueError, TypeError, IndexError, UnicodeError):
        pass
    if return_code == 0 and acknowledgement.get("committed") is True:
        return
    error_type = acknowledgement.get("error_type")
    if not isinstance(error_type, str) or not _TYPE.fullmatch(error_type):
        error_type = "unavailable"
    logger.warning(
        "execution.worker_attempt_failed job_id=%s generation=%s return_code=%s code=%s error_type=%s",
        safe_identity(lease.job_id), int(lease.generation), int(return_code),
        safe_code(termination_reason or acknowledgement.get("error_code"), "WORKER_PROCESS_EXIT"),
        error_type,
    )


def report_terminal_status(envelope):
    """Only the committed outbox projection calls this terminal diagnostic."""
    if envelope.get("state") != "TECHNICAL_CANCELLED":
        return
    logger.error(
        "execution.technical_cancelled job_id=%s battle_uuid=%s room_id=%s code=%s",
        safe_identity(envelope.get("job_id")), safe_identity(envelope.get("battle_uuid")),
        envelope.get("room_id") if type(envelope.get("room_id")) is int else "unavailable",
        safe_code(envelope.get("error_code")),
    )
