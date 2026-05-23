"""Orchestration job: train drug demand models for all enrolled farms.

Follows the same pattern as other orchestration jobs in this directory.
Intended to be called by the nightly scheduler or triggered manually.

Usage
-----
    python -m orchestration.train_drug_demand
    python -m orchestration.train_drug_demand --farm 186
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def run(farm_id: int | None = None, months_back: int = 30) -> dict:
    """Run drug demand training job.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one farm, or None for all enrolled.
    months_back : int
        Training window in months.

    Returns
    -------
    dict — summary suitable for logging / monitoring dashboard.
    """
    started_at = datetime.now(timezone.utc).isoformat()
    logger.info("Drug demand training job started (farm_id=%s)", farm_id)

    try:
        from models.train_drug_demand import train_drug_demand
        report = train_drug_demand(farm_id=farm_id, months_back=months_back)

        return {
            "status": "ok",
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "model_version": report.model_version,
            "farms_processed": report.farms_processed,
            "pairs_trained": report.pairs_trained,
            "pairs_fallback": report.pairs_fallback,
            "pairs_skipped": report.pairs_skipped_sparse,
        }
    except Exception as exc:
        logger.exception("Drug demand training job failed: %s", exc)
        return {
            "status": "error",
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "error": str(exc),
        }


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Orchestrate drug demand model training")
    parser.add_argument("--farm", type=int, default=None)
    parser.add_argument("--months", type=int, default=30)
    args = parser.parse_args()

    result = run(farm_id=args.farm, months_back=args.months)
    print(f"\nJob result: {result['status']}")
    for k, v in result.items():
        if k != "status":
            print(f"  {k}: {v}")
