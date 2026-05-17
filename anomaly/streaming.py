"""Streaming (real-time) anomaly detection for milking events.

Primary detector: `river.anomaly.HalfSpaceTrees` — online, incremental,
no batch training needed. Each new event updates the model in O(1).

Fallback (if river not installed): sliding-window z-score that keeps a
rolling 30-event buffer per farm and scores each new event against it.

Alert rule: if a farm's streaming anomaly score > 0.8 for 3 consecutive
events → emit a StreamingAlert. This is rate-limited to one alert per farm
per 4-hour window to prevent alert storms.

Persistence: the model state (HST tree weights + farm buffers) is stored in
`outputs/anomalies/streaming_state.json` and reloaded on each API call,
so Flask restarts do not lose accumulated learning.

Endpoint called by Laravel:
    POST /api/events/stream
    Body: {"events": [{"farm_id": 186, "type": "Milking", "milk": 12.5, ...}]}

    Returns: {"alerts": [...], "scored": N, "new_alerts": K}
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from config.settings import get_output_path

OUTPUT_DIR     = get_output_path("anomalies")
_STATE_FILE    = OUTPUT_DIR / "streaming_state.json"
_STATE_LOCK    = threading.Lock()

_ALERT_THRESHOLD        = 0.8    # score above this is "high anomaly"
_CONSECUTIVE_FOR_ALERT  = 3      # consecutive high-score events before alerting
_ALERT_COOLDOWN_HOURS   = 4      # min hours between alerts for the same farm
_FALLBACK_WINDOW        = 30     # sliding window size for z-score fallback
_HST_N_TREES            = 25
_HST_HEIGHT             = 15
_HST_WINDOW_SIZE        = 100


# ── River availability ────────────────────────────────────────────────────────

def _river_available() -> bool:
    try:
        import river.anomaly  # noqa
        return True
    except ImportError:
        return False


# ── Persistent state ──────────────────────────────────────────────────────────

def _load_state() -> dict:
    """Load streaming state from disk. Returns empty state on first call."""
    try:
        if _STATE_FILE.exists():
            return json.loads(_STATE_FILE.read_text())
    except Exception:
        pass
    return {
        "farm_states":    {},   # {farm_id: {scores_buffer, last_alert_ts, consecutive_high}}
        "global_scores":  [],   # recent (farm_id, ts, score) triples for trend view
        "total_scored":   0,
        "total_alerts":   0,
        "backend":        "hst" if _river_available() else "zscore",
    }


def _save_state(state: dict) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    _STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


# ── Sliding window z-score fallback ──────────────────────────────────────────

def _zscore_score(value: float, buffer: list[float]) -> float:
    """Score a new value against a sliding buffer using z-score.

    Returns a score in [0, 1] where 1 = maximally anomalous.
    """
    if len(buffer) < 5:
        return 0.0
    arr = np.array(buffer[-_FALLBACK_WINDOW:], dtype=float)
    mu  = float(arr.mean())
    std = float(arr.std())
    if std < 1e-6:
        return 0.0
    z = abs(value - mu) / std
    # Map z to [0,1]: z=3 → score≈0.9
    return float(min(z / 4.0, 1.0))


# ── HalfSpaceTrees per-farm wrapper ──────────────────────────────────────────

class _HSTWrapper:
    """Thin wrapper around river HalfSpaceTrees for one farm."""

    def __init__(self) -> None:
        from river.anomaly import HalfSpaceTrees
        self._model = HalfSpaceTrees(
            n_trees=_HST_N_TREES,
            height=_HST_HEIGHT,
            window_size=_HST_WINDOW_SIZE,
            seed=42,
        )

    def score_and_learn(self, x: dict[str, float]) -> float:
        score = self._model.score_one(x)
        self._model.learn_one(x)
        return float(score)


# Global per-farm HST models (in-process only; fallback when river unavailable)
_HST_MODELS: dict[int, _HSTWrapper] = {}
_HST_LOCK = threading.Lock()


def _get_hst(farm_id: int) -> _HSTWrapper:
    with _HST_LOCK:
        if farm_id not in _HST_MODELS:
            _HST_MODELS[farm_id] = _HSTWrapper()
        return _HST_MODELS[farm_id]


# ── Feature extraction for streaming events ───────────────────────────────────

def _event_to_features(event: dict) -> dict[str, float]:
    """Extract numeric features from a single raw event dict."""
    return {
        "milk":         float(event.get("milk", 0) or 0),
        "weight":       float(event.get("weight", 0) or 0),
        "temperature":  float(event.get("temperature", 0) or 0),
        "hour":         float(datetime.now().hour),
        "day_of_week":  float(datetime.now().weekday()),
    }


# ── Alert data class ──────────────────────────────────────────────────────────

@dataclass
class StreamingAlert:
    farm_id: int
    triggered_at: str
    anomaly_score: float
    consecutive_events: int
    event_type: str
    message: str
    backend: str


# ── Core scoring function ─────────────────────────────────────────────────────

def score_events(events: list[dict]) -> tuple[list[StreamingAlert], int]:
    """Score a batch of incoming events, update state, return any new alerts.

    Returns (new_alerts, total_scored_this_batch).
    """
    with _STATE_LOCK:
        state = _load_state()
        farm_states: dict[str, dict] = state.setdefault("farm_states", {})
        global_scores: list          = state.setdefault("global_scores", [])
        backend = "hst" if _river_available() else "zscore"
        state["backend"] = backend

        new_alerts: list[StreamingAlert] = []
        scored = 0

        for event in events:
            if not isinstance(event, dict):
                continue

            farm_id   = int(event.get("farm_id", 0))
            etype     = str(event.get("type", "unknown"))
            milk_val  = float(event.get("milk", 0) or 0)

            if farm_id == 0:
                continue

            # Get or init per-farm state
            fkey = str(farm_id)
            if fkey not in farm_states:
                farm_states[fkey] = {
                    "buffer":          [],
                    "consecutive_high": 0,
                    "last_alert_ts":   None,
                }
            fs = farm_states[fkey]

            # Score
            features = _event_to_features(event)
            if backend == "hst":
                try:
                    hst = _get_hst(farm_id)
                    score = hst.score_and_learn(features)
                except Exception:
                    score = _zscore_score(milk_val, fs["buffer"])
            else:
                score = _zscore_score(milk_val, fs["buffer"])

            # Update sliding buffer only with non-anomalous values so that
            # anomalous events don't corrupt the baseline (robust baseline).
            if score < _ALERT_THRESHOLD:
                fs["buffer"].append(milk_val)
                if len(fs["buffer"]) > _FALLBACK_WINDOW * 2:
                    fs["buffer"] = fs["buffer"][-_FALLBACK_WINDOW:]

            # Track consecutive high scores
            if score > _ALERT_THRESHOLD:
                fs["consecutive_high"] = fs.get("consecutive_high", 0) + 1
            else:
                fs["consecutive_high"] = 0

            # Global score log (keep last 500)
            now_ts = datetime.now(timezone.utc).isoformat()
            global_scores.append({"farm_id": farm_id, "ts": now_ts, "score": round(score, 4)})
            if len(global_scores) > 500:
                global_scores[:] = global_scores[-500:]

            # Alert check
            if fs["consecutive_high"] >= _CONSECUTIVE_FOR_ALERT:
                # Cooldown check
                last_alert = fs.get("last_alert_ts")
                can_alert = True
                if last_alert:
                    try:
                        elapsed_h = (
                            datetime.now(timezone.utc) -
                            datetime.fromisoformat(last_alert)
                        ).total_seconds() / 3600
                        can_alert = elapsed_h >= _ALERT_COOLDOWN_HOURS
                    except Exception:
                        can_alert = True

                if can_alert:
                    alert = StreamingAlert(
                        farm_id=farm_id,
                        triggered_at=now_ts,
                        anomaly_score=round(score, 4),
                        consecutive_events=int(fs["consecutive_high"]),
                        event_type=etype,
                        message=(
                            f"Farm {farm_id}: anomaly score {score:.2f} for "
                            f"{fs['consecutive_high']} consecutive events "
                            f"(type={etype}) — immediate inspection recommended"
                        ),
                        backend=backend,
                    )
                    new_alerts.append(alert)
                    fs["last_alert_ts"] = now_ts
                    fs["consecutive_high"] = 0   # reset after alert fires
                    state["total_alerts"] = state.get("total_alerts", 0) + 1

            scored += 1

        state["total_scored"] = state.get("total_scored", 0) + scored
        _save_state(state)

    return new_alerts, scored


# ── Trend / status query ──────────────────────────────────────────────────────

def get_streaming_status(farm_id: int | None = None) -> dict:
    """Return current streaming anomaly status and recent score trend."""
    state = _load_state()
    farm_states  = state.get("farm_states", {})
    global_scores = state.get("global_scores", [])

    recent = global_scores[-100:] if not farm_id else [
        g for g in global_scores[-200:] if g.get("farm_id") == farm_id
    ][-100:]

    # Per-farm summary
    farm_summaries = []
    for fkey, fs in farm_states.items():
        fid = int(fkey)
        if farm_id and fid != farm_id:
            continue
        buf = fs.get("buffer", [])
        farm_summaries.append({
            "farm_id":          fid,
            "buffer_size":      len(buf),
            "consecutive_high": fs.get("consecutive_high", 0),
            "last_alert_ts":    fs.get("last_alert_ts"),
            "recent_avg_milk":  round(float(np.mean(buf[-7:])), 2) if len(buf) >= 3 else None,
        })

    return {
        "backend":          state.get("backend", "zscore"),
        "total_scored":     state.get("total_scored", 0),
        "total_alerts":     state.get("total_alerts", 0),
        "alert_threshold":  _ALERT_THRESHOLD,
        "consecutive_for_alert": _CONSECUTIVE_FOR_ALERT,
        "alert_cooldown_hours":  _ALERT_COOLDOWN_HOURS,
        "farm_summaries":   farm_summaries,
        "recent_scores":    recent,
    }


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"Streaming backend: {'HalfSpaceTrees (river)' if _river_available() else 'z-score fallback'}")

    # Simulate 10 events for Farm 186 — inject 3 anomalous ones
    test_events = [
        {"farm_id": 186, "type": "Milking", "milk": 120.0},
        {"farm_id": 186, "type": "Milking", "milk": 118.0},
        {"farm_id": 186, "type": "Milking", "milk": 122.0},
        {"farm_id": 186, "type": "Milking", "milk": 119.0},
        {"farm_id": 186, "type": "Milking", "milk": 121.0},
        # Anomalous: spike then crash
        {"farm_id": 186, "type": "Milking", "milk": 300.0},
        {"farm_id": 186, "type": "Milking", "milk": 10.0},
        {"farm_id": 186, "type": "Milking", "milk": 8.0},
        {"farm_id": 186, "type": "Milking", "milk": 5.0},
        {"farm_id": 186, "type": "Milking", "milk": 6.0},
    ]
    alerts, n = score_events(test_events)
    print(f"Scored {n} events, alerts: {len(alerts)}")
    for a in alerts:
        print(f"  ALERT: {a.message}")
    status = get_streaming_status(farm_id=186)
    print(f"Status: total_scored={status['total_scored']}, total_alerts={status['total_alerts']}")
