"""Prometheus metrics for the U-LITS ML API.

Auto-instruments all Flask routes (latency + request counts) via
prometheus-flask-exporter.  Also defines custom business-level metrics.

Usage
-----
    from api.metrics import init_metrics, PREDICTIONS_TOTAL, CONFIDENCE_HISTOGRAM

    init_metrics(app)           # call once after app is created

    PREDICTIONS_TOTAL.labels(farm_id="42", confidence_level="high").inc()
    CONFIDENCE_HISTOGRAM.observe(0.87)

Gracefully no-ops when prometheus_flask_exporter or prometheus_client
are not installed (optional dependency).
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

try:
    from prometheus_flask_exporter import PrometheusMetrics
    from prometheus_client import Counter, Gauge, Histogram
    _AVAILABLE = True
except ImportError:
    PrometheusMetrics = None  # type: ignore[misc,assignment]
    Counter = Gauge = Histogram = None  # type: ignore[misc,assignment]
    _AVAILABLE = False


# ── Custom metric objects (None when library is unavailable) ──────────────────

PREDICTIONS_TOTAL: "Counter | None" = None
CONFIDENCE_HISTOGRAM: "Histogram | None" = None
RETRAIN_DURATION: "Gauge | None" = None
FEATURE_STORE_BUILD_DURATION: "Gauge | None" = None

_metrics_instance = None


def init_metrics(app) -> bool:
    """Attach PrometheusMetrics to Flask app and register custom metrics.

    Returns True if Prometheus is available and metrics are registered,
    False if the optional dependency is missing (no error raised).
    """
    global PREDICTIONS_TOTAL, CONFIDENCE_HISTOGRAM
    global RETRAIN_DURATION, FEATURE_STORE_BUILD_DURATION
    global _metrics_instance

    if not _AVAILABLE:
        logger.info("prometheus-flask-exporter not installed — /metrics endpoint disabled")
        return False

    try:
        metrics = PrometheusMetrics(
            app,
            default_labels={"service": "ulits_ml_api"},
            group_by="endpoint",
            export_defaults=True,
        )
        _metrics_instance = metrics

        # ── Custom counters / histograms / gauges ─────────────────────────────
        PREDICTIONS_TOTAL = Counter(
            "animal_face_predictions_total",
            "Total animal-face detection requests",
            labelnames=["farm_id", "confidence_level"],
        )
        CONFIDENCE_HISTOGRAM = Histogram(
            "animal_face_confidence_score",
            "Distribution of top-1 similarity scores from the face model",
            buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
        )
        RETRAIN_DURATION = Gauge(
            "retrain_duration_seconds",
            "Wall-clock time of the most recent completed retrain job",
        )
        FEATURE_STORE_BUILD_DURATION = Gauge(
            "feature_store_build_duration_seconds",
            "Wall-clock time of the most recent feature-store build",
        )

        logger.info("Prometheus metrics registered; /metrics endpoint active")
        return True

    except Exception as exc:
        logger.warning("Prometheus metrics init failed (non-fatal): %s", exc)
        return False


def record_prediction(farm_id: str, confidence_level: str, score: float) -> None:
    """Increment predictions counter and record confidence score histogram.

    Safe to call regardless of whether Prometheus is available.
    """
    if PREDICTIONS_TOTAL is not None:
        try:
            PREDICTIONS_TOTAL.labels(
                farm_id=str(farm_id) if farm_id else "unknown",
                confidence_level=confidence_level or "unknown",
            ).inc()
        except Exception:
            pass
    if CONFIDENCE_HISTOGRAM is not None:
        try:
            CONFIDENCE_HISTOGRAM.observe(float(score))
        except Exception:
            pass


def set_retrain_duration(seconds: float) -> None:
    """Update the retrain duration gauge. Safe to call unconditionally."""
    if RETRAIN_DURATION is not None:
        try:
            RETRAIN_DURATION.set(float(seconds))
        except Exception:
            pass


def set_feature_store_build_duration(seconds: float) -> None:
    """Update the feature-store build duration gauge."""
    if FEATURE_STORE_BUILD_DURATION is not None:
        try:
            FEATURE_STORE_BUILD_DURATION.set(float(seconds))
        except Exception:
            pass
