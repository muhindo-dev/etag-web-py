"""MK-18 — Tests for the midnight monitoring scheduler integration.

Covers:
    • deploy/install_cron.sh   — bash -n syntax check
    • orchestration/run_midnight_monitoring.main()  — mocked run_live_monitoring
    • orchestration/jobs.run_monitoring_snapshot()  — mocked run_live_monitoring,
      verifies step wrapper, summary extraction, and manifest persistence
"""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from orchestration import run_midnight_monitoring
from orchestration.jobs import run_monitoring_snapshot


_SCRIPT = Path(__file__).parent.parent / "deploy" / "install_cron.sh"

_MOCK_RUN_RESULT = {
    "run_id": 99,
    "run_uuid": "test-uuid",
    "summary": {
        "total_farms": 2,
        "evaluated": 2,
        "healthy": 1,
        "warning": 1,
        "critical": 0,
        "average_score": 75.0,
    },
}


class InstallCronShellScriptTests(unittest.TestCase):
    def test_shell_script_exists(self) -> None:
        self.assertTrue(_SCRIPT.exists(), f"Expected {_SCRIPT} to exist")

    def test_shell_script_is_executable_bash_syntax(self) -> None:
        result = subprocess.run(
            ["bash", "-n", str(_SCRIPT)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"bash -n failed:\n{result.stderr}",
        )

    def test_shell_script_contains_cron_marker(self) -> None:
        text = _SCRIPT.read_text()
        self.assertIn("ulits-midnight-monitoring", text)

    def test_shell_script_contains_monitoring_module(self) -> None:
        text = _SCRIPT.read_text()
        self.assertIn("orchestration.run_midnight_monitoring", text)

    def test_shell_script_is_idempotent_by_marker(self) -> None:
        """The script must remove old entries by marker before adding the new one."""
        text = _SCRIPT.read_text()
        self.assertIn("grep -v", text, "Expected grep -v for idempotent removal")


class MidnightRunnerModuleTests(unittest.TestCase):
    def test_main_calls_run_live_monitoring_with_scheduled_mode(self) -> None:
        with mock.patch(
            "orchestration.run_midnight_monitoring.run_live_monitoring",
            return_value=_MOCK_RUN_RESULT,
        ) as m:
            run_midnight_monitoring.main()
            m.assert_called_once_with(
                farm_ids=None,
                run_mode="scheduled",
                trigger_source="midnight_job",
            )

    def test_main_prints_summary_json(self) -> None:
        with mock.patch(
            "orchestration.run_midnight_monitoring.run_live_monitoring",
            return_value=_MOCK_RUN_RESULT,
        ):
            import io, sys
            captured = io.StringIO()
            sys.stdout = captured
            try:
                run_midnight_monitoring.main()
            finally:
                sys.stdout = sys.__stdout__
            output = captured.getvalue()
        parsed = json.loads(output)
        self.assertEqual(parsed["total_farms"], 2)
        self.assertEqual(parsed["average_score"], 75.0)


class RunMonitoringSnapshotTests(unittest.TestCase):
    def test_snapshot_ok_returns_summary(self) -> None:
        with mock.patch(
            "orchestration.jobs.run_live_monitoring",
            return_value=_MOCK_RUN_RESULT,
        ):
            result = run_monitoring_snapshot(persist_manifest=False)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["summary"]["total_farms"], 2)
        self.assertIn("started_at", result)
        self.assertIn("finished_at", result)

    def test_snapshot_passes_farm_ids_and_trigger_source(self) -> None:
        with mock.patch(
            "orchestration.jobs.run_live_monitoring",
            return_value=_MOCK_RUN_RESULT,
        ) as m:
            run_monitoring_snapshot(farm_ids=[1, 2], trigger_source="test_runner", persist_manifest=False)
            m.assert_called_once_with(
                farm_ids=[1, 2],
                run_mode="scheduled",
                trigger_source="test_runner",
            )

    def test_snapshot_error_captured_in_result(self) -> None:
        with mock.patch(
            "orchestration.jobs.run_live_monitoring",
            side_effect=RuntimeError("DB down"),
        ):
            result = run_monitoring_snapshot(persist_manifest=False)
        self.assertEqual(result["status"], "failed")
        self.assertIn("error", result)
        self.assertIn("DB down", result["error"])

    def test_snapshot_persists_manifest_file(self) -> None:
        with mock.patch(
            "orchestration.jobs.run_live_monitoring",
            return_value=_MOCK_RUN_RESULT,
        ):
            result = run_monitoring_snapshot(persist_manifest=True)
        self.assertIn("manifest_path", result)
        path = Path(result["manifest_path"])
        self.assertTrue(path.exists(), f"Manifest not found: {path}")
        manifest = json.loads(path.read_text())
        self.assertEqual(manifest["status"], "ok")
        path.unlink()


if __name__ == "__main__":
    unittest.main()
