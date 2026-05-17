"""Early warning and alert delivery rules for U-LITS analytics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
import json


from config.settings import get_output_path

OUTPUTS = get_output_path()                          # …/outputs/
WARNINGS_DIR = get_output_path("warnings")
ALERTS_DIR = get_output_path("alerts")
ALERT_STATE_PATH = ALERTS_DIR / "alert_state_latest.json"

LEVEL_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
COOLDOWN_HOURS = {"low": 72, "medium": 48, "high": 24, "critical": 6}


@dataclass
class EarlyWarningSignal:
	"""Farm-level fused warning signal from risk + anomaly + quality components."""

	farm_id: int
	warning_score: float
	warning_level: str
	disease_risk_probability: float
	anomaly_signal_count: int
	top_anomaly_severity: str
	quality_penalty: float
	inactivity_days: int
	trigger_reasons: list[str]
	recommended_action: str


@dataclass
class EarlyWarningReport:
	generated_at: str
	total_warnings: int
	critical_count: int
	high_count: int
	medium_count: int
	low_count: int
	inputs: dict[str, str]
	warnings: list[EarlyWarningSignal]


def _latest_file(directory: Path, prefix: str) -> Path | None:
	if not directory.exists():
		return None
	files = sorted(directory.glob(f"{prefix}_*.json"), reverse=True)
	return files[0] if files else None


def _load_json(path: Path | None) -> dict | list:
	if not path:
		return {}
	try:
		return json.loads(path.read_text())
	except Exception:
		return {}


def _warning_level(score: float) -> str:
	if score >= 80:
		return "critical"
	if score >= 60:
		return "high"
	if score >= 35:
		return "medium"
	return "low"


def _recommended_action(level: str, reasons: list[str]) -> str:
	if level == "critical":
		return "Immediate field verification and veterinarian escalation within 24h"
	if level == "high":
		return "Schedule inspection and targeted intervention this week"
	if "data quality" in " ".join(reasons).lower():
		return "Prioritize data cleanup and validate recent farm event submissions"
	return "Monitor in weekly review and refresh signals after next data cycle"


def _parse_timestamp(value: str | None) -> datetime | None:
	if not value:
		return None
	try:
		return datetime.fromisoformat(value.replace("Z", "+00:00"))
	except Exception:
		return None


def _load_alert_state() -> dict[str, dict[str, object]]:
	data = _load_json(ALERT_STATE_PATH)
	return data if isinstance(data, dict) else {}


def _save_alert_state(state: dict[str, dict[str, object]]) -> None:
	ALERTS_DIR.mkdir(parents=True, exist_ok=True)
	ALERT_STATE_PATH.write_text(json.dumps(state, indent=2, default=str))


def _severity_passes(level: str, min_level: str) -> bool:
	return LEVEL_ORDER.get(level, 0) >= LEVEL_ORDER.get(min_level, 0)


def _cooldown_hours(level: str) -> int:
	return COOLDOWN_HOURS.get(level, 24)


def _escalation_stage(item: EarlyWarningSignal, consecutive_hits: int, level_increased: bool) -> str:
	if item.warning_level == "critical":
		return "immediate"
	if level_increased and LEVEL_ORDER.get(item.warning_level, 0) >= LEVEL_ORDER["high"]:
		return "escalated"
	if consecutive_hits >= 3 and LEVEL_ORDER.get(item.warning_level, 0) >= LEVEL_ORDER["medium"]:
		return "escalated"
	if item.warning_level == "high" or item.anomaly_signal_count >= 3:
		return "priority"
	return "standard"


def generate_early_warning_report(max_items: int = 100) -> EarlyWarningReport:
	"""Fuse anomaly, disease risk, and quality artifacts into warning signals."""
	anomaly_file = _latest_file(OUTPUTS / "anomalies", "anomaly_report")
	disease_file = _latest_file(OUTPUTS / "models", "disease_risk")
	quality_file = _latest_file(OUTPUTS / "quality_scores", "quality_scorecard")

	anomaly = _load_json(anomaly_file)
	disease = _load_json(disease_file)
	quality = _load_json(quality_file)

	anomaly_signals = anomaly.get("signals", []) if isinstance(anomaly, dict) else []
	disease_rows = disease.get("top_risks", []) if isinstance(disease, dict) else []
	quality_rows = quality.get("table_scores", []) if isinstance(quality, dict) else []

	severity_weight = {"high": 3.0, "medium": 1.8, "low": 1.0}
	anomaly_by_farm: dict[int, dict[str, object]] = {}
	for sig in anomaly_signals:
		if str(sig.get("entity_type", "")).lower() != "farm":
			continue
		farm_id = int(sig.get("entity_id", 0) or 0)
		if farm_id <= 0:
			continue
		entry = anomaly_by_farm.setdefault(
			farm_id,
			{
				"count": 0,
				"weighted": 0.0,
				"top_severity": "low",
				"reasons": [],
			},
		)
		sev = str(sig.get("severity", "low")).lower()
		entry["count"] = int(entry["count"]) + 1
		entry["weighted"] = float(entry["weighted"]) + severity_weight.get(sev, 1.0)
		if sev == "high" or (sev == "medium" and entry["top_severity"] == "low"):
			entry["top_severity"] = sev
		reason = str(sig.get("reason", "")).strip()
		if reason:
			entry["reasons"].append(reason)

	table_penalty = 0.0
	for row in quality_rows:
		score = float(row.get("overall_score", 100.0) or 100.0)
		if score < 70:
			table_penalty += min(20.0, (70.0 - score) * 0.8)
	table_penalty = min(35.0, table_penalty)

	warnings: list[EarlyWarningSignal] = []
	for row in disease_rows:
		farm_id = int(row.get("farm_id", 0) or 0)
		if farm_id <= 0:
			continue

		disease_prob = float(row.get("risk_probability", 0.0) or 0.0)
		inactivity = int(row.get("inactivity_days", 0) or 0)

		anomaly_info = anomaly_by_farm.get(
			farm_id,
			{"count": 0, "weighted": 0.0, "top_severity": "low", "reasons": []},
		)
		anomaly_component = min(100.0, float(anomaly_info["weighted"]) * 15.0)
		disease_component = disease_prob * 100.0
		inactivity_component = min(20.0, (inactivity / 180.0) * 20.0)

		warning_score = (
			0.45 * anomaly_component
			+ 0.35 * disease_component
			+ 0.15 * table_penalty
			+ 0.05 * inactivity_component
		)

		reasons: list[str] = []
		if anomaly_info["count"]:
			reasons.append(f"{anomaly_info['count']} anomaly signal(s)")
		if disease_prob >= 0.5:
			reasons.append("elevated disease baseline risk")
		if table_penalty >= 8:
			reasons.append("data quality pressure from core tables")
		if inactivity >= 90:
			reasons.append("extended inactivity window")
		if not reasons:
			reasons.append("routine monitoring")

		top_reason = ""
		anomaly_reasons = anomaly_info.get("reasons", [])
		if anomaly_reasons:
			top_reason = str(anomaly_reasons[0])
			reasons.append(top_reason)

		level = _warning_level(warning_score)
		warnings.append(
			EarlyWarningSignal(
				farm_id=farm_id,
				warning_score=round(float(warning_score), 2),
				warning_level=level,
				disease_risk_probability=round(disease_prob, 4),
				anomaly_signal_count=int(anomaly_info["count"]),
				top_anomaly_severity=str(anomaly_info["top_severity"]),
				quality_penalty=round(table_penalty, 2),
				inactivity_days=inactivity,
				trigger_reasons=reasons[:5],
				recommended_action=_recommended_action(level, reasons),
			)
		)

	warnings = sorted(
		warnings,
		key=lambda w: (w.warning_score, w.anomaly_signal_count, w.disease_risk_probability),
		reverse=True,
	)[:max_items]

	return EarlyWarningReport(
		generated_at=datetime.now(timezone.utc).isoformat(),
		total_warnings=len(warnings),
		critical_count=sum(1 for w in warnings if w.warning_level == "critical"),
		high_count=sum(1 for w in warnings if w.warning_level == "high"),
		medium_count=sum(1 for w in warnings if w.warning_level == "medium"),
		low_count=sum(1 for w in warnings if w.warning_level == "low"),
		inputs={
			"anomaly_report": anomaly_file.name if anomaly_file else "missing",
			"disease_risk": disease_file.name if disease_file else "missing",
			"quality_scorecard": quality_file.name if quality_file else "missing",
		},
		warnings=warnings,
	)


def save_early_warning_report(report: EarlyWarningReport) -> Path:
	WARNINGS_DIR.mkdir(parents=True, exist_ok=True)
	run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
	path = WARNINGS_DIR / f"early_warning_{run_ts}.json"
	path.write_text(json.dumps(asdict(report), indent=2, default=str))
	return path


def deliver_alerts(
	report: EarlyWarningReport,
	channels: list[str] | None = None,
	min_level: str = "high",
	current_time: datetime | None = None,
) -> dict[str, object]:
	"""Deliver alerts to stub channels with cooldown and escalation policies."""
	channels = channels or ["console", "json_outbox"]
	ALERTS_DIR.mkdir(parents=True, exist_ok=True)

	now = current_time or datetime.now(timezone.utc)
	threshold = LEVEL_ORDER.get(min_level, 2)
	state = _load_alert_state()

	candidates = [
		w for w in report.warnings
		if LEVEL_ORDER.get(w.warning_level, 0) >= threshold
	]

	selected: list[dict[str, object]] = []
	suppressed: list[dict[str, object]] = []
	updated_state = dict(state)
	for item in candidates:
		state_key = str(item.farm_id)
		previous = state.get(state_key, {})
		previous_level = str(previous.get("last_level", "low"))
		previous_rank = LEVEL_ORDER.get(previous_level, 0)
		current_rank = LEVEL_ORDER.get(item.warning_level, 0)
		last_sent_at = _parse_timestamp(str(previous.get("last_sent_at", "")))
		consecutive_hits = int(previous.get("consecutive_hits", 0) or 0) + 1
		level_increased = current_rank > previous_rank
		score_delta = float(item.warning_score) - float(previous.get("last_score", 0.0) or 0.0)
		cooldown_window = _cooldown_hours(item.warning_level)
		in_cooldown = False
		if last_sent_at is not None:
			hours_since = (now - last_sent_at).total_seconds() / 3600.0
			in_cooldown = hours_since < cooldown_window

		if in_cooldown and not level_increased and score_delta < 10.0:
			suppressed.append(
				{
					"farm_id": item.farm_id,
					"warning_level": item.warning_level,
					"reason": f"cooldown_active_{cooldown_window}h",
				}
			)
			updated_state[state_key] = {
				"last_level": previous_level,
				"last_score": previous.get("last_score", 0.0),
				"last_sent_at": previous.get("last_sent_at", ""),
				"consecutive_hits": consecutive_hits,
				"last_status": "suppressed",
			}
			continue

		escalation_stage = _escalation_stage(item, consecutive_hits, level_increased)
		selected.append(
			{
				**asdict(item),
				"escalation_stage": escalation_stage,
				"cooldown_hours": cooldown_window,
				"consecutive_hits": consecutive_hits,
				"level_increased": level_increased,
			}
		)
		updated_state[state_key] = {
			"last_level": item.warning_level,
			"last_score": item.warning_score,
			"last_sent_at": now.isoformat(),
			"consecutive_hits": consecutive_hits,
			"last_status": "delivered",
		}

	_save_alert_state(updated_state)

	run_ts = now.strftime("%Y%m%dT%H%M%SZ")
	outbox_path = ALERTS_DIR / f"alert_outbox_{run_ts}.json"
	webhook_stub_path = ALERTS_DIR / f"webhook_stub_{run_ts}.json"

	delivered = {}
	if "console" in channels:
		for item in selected[:10]:
			print(
				f"[ALERT][{str(item['warning_level']).upper()}] farm={item['farm_id']} "
				f"score={item['warning_score']} escalation={item['escalation_stage']} "
				f"reasons={'; '.join(item['trigger_reasons'][:2])}"
			)
		delivered["console"] = len(selected)

	if "json_outbox" in channels:
		payload = {
			"generated_at": report.generated_at,
			"min_level": min_level,
			"count": len(selected),
			"suppressed_count": len(suppressed),
			"alerts": selected,
			"suppressed": suppressed[:25],
		}
		outbox_path.write_text(json.dumps(payload, indent=2, default=str))
		delivered["json_outbox"] = str(outbox_path)

	if "webhook_stub" in channels:
		payload = {
			"generated_at": report.generated_at,
			"target": "https://example.invalid/ulits/alerts",
			"count": len(selected),
			"suppressed_count": len(suppressed),
			"alerts": [
				{
					"farm_id": w["farm_id"],
					"level": w["warning_level"],
					"score": w["warning_score"],
					"action": w["recommended_action"],
					"escalation_stage": w["escalation_stage"],
				}
				for w in selected
			],
		}
		webhook_stub_path.write_text(json.dumps(payload, indent=2, default=str))
		delivered["webhook_stub"] = str(webhook_stub_path)

	return {
		"generated_at": now.isoformat(),
		"alerts_selected": len(selected),
		"alerts_suppressed": len(suppressed),
		"channels": channels,
		"suppressed": suppressed[:10],
		"state_path": str(ALERT_STATE_PATH),
		"delivered": delivered,
	}


def generate_operational_alerts(max_items: int = 100, min_level: str = "medium") -> dict[str, object]:
	"""Build operational alerts from preventive-ops anomalies and B7 reliability outputs."""
	anomaly_path = _latest_file(OUTPUTS / "anomalies", "preventive_ops")
	offline_path = _latest_file(OUTPUTS / "offline_sync", "offline_sync_report")
	vaccination_path = _latest_file(OUTPUTS / "vaccination", "vaccination_report")

	anomaly_data = _load_json(anomaly_path)
	offline_data = _load_json(offline_path)
	vaccination_data = _load_json(vaccination_path)

	alerts: list[dict[str, object]] = []

	for signal in anomaly_data.get("signals", []) if isinstance(anomaly_data, dict) else []:
		severity = str(signal.get("severity", "low"))
		if not _severity_passes(severity, min_level):
			continue
		alerts.append(
			{
				"source": "preventive_ops_anomaly",
				"severity": severity,
				"entity_type": signal.get("entity_type"),
				"entity_id": signal.get("entity_id"),
				"reason": signal.get("reason"),
				"recommended_action": signal.get("recommended_action"),
				"anomaly_type": signal.get("anomaly_type"),
				"metric_value": signal.get("metric_value"),
			}
		)

	summary = offline_data.get("summary", {}) if isinstance(offline_data, dict) else {}
	stale_queue = int(summary.get("stale_queue_count", 0) or 0)
	failed_changes = int(summary.get("failed_changes", 0) or 0)
	if stale_queue > 0 and _severity_passes("high" if stale_queue >= 5 else "medium", min_level):
		alerts.append(
			{
				"source": "offline_sync_summary",
				"severity": "high" if stale_queue >= 5 else "medium",
				"entity_type": "operation",
				"entity_id": 0,
				"reason": f"Stale offline queue backlog detected ({stale_queue} unsynced records older than 24h)",
				"recommended_action": "Run offline sync recovery workflow and inspect recurrent failing change types",
				"anomaly_type": "offline_sync",
				"metric_value": stale_queue,
			}
		)

	if failed_changes >= 3 and _severity_passes("medium", min_level):
		alerts.append(
			{
				"source": "offline_sync_summary",
				"severity": "medium",
				"entity_type": "operation",
				"entity_id": 0,
				"reason": f"Elevated offline sync failures observed ({failed_changes} failed changes)",
				"recommended_action": "Inspect failure signatures and prioritize retry for blocked workflows",
				"anomaly_type": "offline_sync",
				"metric_value": failed_changes,
			}
		)

	watchlist = ((vaccination_data.get("farm_analysis") or {}).get("watchlist") or []) if isinstance(vaccination_data, dict) else []
	for item in watchlist[:10]:
		ratio = float(item.get("dose_to_animal_ratio", 0) or 0)
		severity = "high" if ratio < 0.7 or ratio > 1.3 else "medium"
		if not _severity_passes(severity, min_level):
			continue
		alerts.append(
			{
				"source": "vaccination_watchlist",
				"severity": severity,
				"entity_type": "farm",
				"entity_id": item.get("farm_id"),
				"reason": (
					f"Vaccination watchlist hit (animals={item.get('total_animals_vaccinated')}, "
					f"ratio={ratio:.2f})"
				),
				"recommended_action": "Validate farm campaign records and follow up with district veterinary team",
				"anomaly_type": "preventive_health",
				"metric_value": ratio,
			}
		)

	severity_order = {"critical": 3, "high": 2, "medium": 1, "low": 0}
	alerts = sorted(
		alerts,
		key=lambda item: (
			severity_order.get(str(item.get("severity", "low")), 0),
			float(item.get("metric_value", 0) or 0),
		),
		reverse=True,
	)[:max_items]

	ALERTS_DIR.mkdir(parents=True, exist_ok=True)
	run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
	output_path = ALERTS_DIR / f"operational_alerts_{run_ts}.json"
	payload = {
		"generated_at": datetime.now(timezone.utc).isoformat(),
		"min_level": min_level,
		"alert_count": len(alerts),
		"inputs": {
			"preventive_ops": anomaly_path.name if anomaly_path else "missing",
			"offline_sync": offline_path.name if offline_path else "missing",
			"vaccination": vaccination_path.name if vaccination_path else "missing",
		},
		"alerts": alerts,
	}
	output_path.write_text(json.dumps(payload, indent=2, default=str))
	return {
		"alert_count": len(alerts),
		"output_file": str(output_path),
		"inputs": payload["inputs"],
	}