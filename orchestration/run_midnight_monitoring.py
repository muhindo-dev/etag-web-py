"""Nightly monitoring runner.

This job is intended to be executed once every midnight by cron or another
scheduler. It reuses the persistent monitoring runtime tables so every run
creates an independent historical record for every tracked farm.

Usage:
    python -m orchestration.run_midnight_monitoring
"""

from __future__ import annotations

import json

from controllers.farm_monitoring_controller import run_live_monitoring


def main() -> None:
    payload = run_live_monitoring(
        farm_ids=None,
        run_mode="scheduled",
        trigger_source="midnight_job",
    )
    print(json.dumps(payload["summary"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
