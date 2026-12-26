"""Operator logs reveal failure codes without leaking private worker material."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.battle_execution import diagnostics


class ExecutionDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.lease = SimpleNamespace(job_id="room-80-job", generation=3,
                                     secret="private-attempt-credential")

    def test_failed_worker_acknowledgement_surfaces_code_and_type_only(self):
        acknowledgement = {"state": "attempt_failed", "committed": False,
                           "error_code": "EXECUTION_WORKER_FAILURE", "error_type": "ValidationError",
                           "payload": {"database_url": "postgres://private-database-password"},
                           "secret": self.lease.secret}
        with self.assertLogs(diagnostics.logger, "WARNING") as observed:
            diagnostics.report_worker_exit(self.lease, 2, json.dumps(acknowledgement).encode())
        message = " ".join(observed.output)
        self.assertIn("job_id=room-80-job generation=3 return_code=2", message)
        self.assertIn("code=EXECUTION_WORKER_FAILURE error_type=ValidationError", message)
        self.assertNotIn("private", message)
        self.assertNotIn("payload", message)

    def test_malformed_or_untrusted_acknowledgement_cannot_inject_logs(self):
        for stdout in (b"private-database-password", b"", b"[]", json.dumps({
                "error_code": "EXECUTION_BAD\nprivate-password", "error_type": "private-password"}).encode()):
            with self.subTest(stdout=stdout), self.assertLogs(diagnostics.logger, "WARNING") as observed:
                diagnostics.report_worker_exit(self.lease, 1, stdout)
            self.assertIn("code=WORKER_PROCESS_EXIT error_type=unavailable", observed.output[0])
            self.assertNotIn("private", observed.output[0])

    def test_successful_committed_worker_does_not_emit_failure(self):
        with patch.object(diagnostics.logger, "warning") as warning:
            diagnostics.report_worker_exit(self.lease, 0, b'{"committed":true}')
        warning.assert_not_called()

    def test_native_termination_reason_takes_precedence(self):
        with self.assertLogs(diagnostics.logger, "WARNING") as observed:
            diagnostics.report_worker_exit(self.lease, 1, b'{"error_code":"EXECUTION_WORKER_FAILURE"}',
                                           termination_reason="WORKER_MEMORY_BUDGET")
        self.assertIn("code=WORKER_MEMORY_BUDGET", observed.output[0])

    def test_committed_technical_cancel_reports_durable_error_with_room_identity(self):
        envelope = {"state": "TECHNICAL_CANCELLED", "job_id": "room-80-job",
                    "battle_uuid": "106a6a23-ea27-50f8-9b44-38a314792ae5", "room_id": 80,
                    "error_code": "WORKER_START_FAILED", "payload": "private-roster"}
        with self.assertLogs(diagnostics.logger, "ERROR") as observed:
            diagnostics.report_terminal_status(envelope)
        self.assertIn("room_id=80 code=WORKER_START_FAILED", observed.output[0])
        self.assertNotIn("private", observed.output[0])
        self.assertNotIn("payload", observed.output[0])

    def test_nonterminal_retry_is_not_reported_as_cancelled(self):
        with patch.object(diagnostics.logger, "error") as error:
            diagnostics.report_terminal_status({"state": "RETRY_PENDING"})
        error.assert_not_called()

    def test_unsupported_loop_launch_failure_is_visible_without_exception_text(self):
        with self.assertLogs(diagnostics.logger, "WARNING") as observed:
            diagnostics.report_launch_failure(self.lease, NotImplementedError("private-config-url"))
        self.assertIn("code=WORKER_START_FAILED error_type=NotImplementedError", observed.output[0])
        self.assertNotIn("private", observed.output[0])


if __name__ == "__main__":
    unittest.main()
