"""JSON API contract dataclasses for dashboard widgets."""

from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Any
import json


# ============================================================================
# Core Widget Contracts
# ============================================================================

@dataclass
class FarmSummaryCard:
    """Summary card for a single farm in the dashboard list/map view."""
    farm_id: int
    farm_name: str
    district_id: int | None
    farm_type: str | None
    total_animals: int
    cattle_count: int
    goats_count: int
    sheep_count: int
    pigs_count: int
    total_events_30d: int
    total_milk_litres_30d: float
    avg_daily_milk: float
    last_event_date: str | None
    quality_score: float | None        # From B2-02 scorecard
    top_risk_flag: str | None          # 'high' | 'medium' | 'low' | None
    anomaly_signal_count: int = 0


@dataclass
class DailyTrendPoint:
    """One data point on a daily trend chart."""
    date: str
    value: float


@dataclass
class DailyTrendChart:
    """Chart data for a daily time-series trend."""
    farm_id: int | None               # None = system-wide aggregate
    metric: str                       # 'milk_litres' | 'event_count' | 'avg_weight_kg'
    period_days: int
    data_points: list[DailyTrendPoint]
    trend_direction: str              # 'up' | 'down' | 'flat'
    peak_value: float
    avg_value: float


@dataclass
class HerdCompositionSlice:
    """One species slice in a herd composition chart."""
    species: str
    count: int
    percentage: float


@dataclass
class HerdCompositionChart:
    """Herd composition pie/donut chart for a farm or district."""
    entity_id: int
    entity_type: str                  # 'farm' | 'district'
    total_animals: int
    slices: list[HerdCompositionSlice]


@dataclass
class QualityScorecardWidget:
    """Quality metrics display widget."""
    table_name: str
    completeness_score: float
    validity_score: float
    uniqueness_score: float
    consistency_score: float
    overall_score: float
    quality_level: str                # 'Excellent' | 'Good' | 'Fair' | 'Poor'
    top_recommendation: str | None


@dataclass
class AnomalyAlert:
    """Anomaly alert card for the alerts feed."""
    farm_id: int
    anomaly_type: str                 # 'milk' | 'weight' | 'activity' | 'data_entry'
    severity: str                     # 'high' | 'medium' | 'low'
    reason: str
    recommended_action: str
    metric_value: float | None
    detected_on: str


@dataclass
class WeeklyInsightKPI:
    """One KPI line item in the weekly report."""
    label: str
    value: float | str
    unit: str
    trend: str                        # 'up' | 'down' | 'flat'
    trend_emoji: str                  # '↑' | '↓' | '→'


@dataclass
class WeeklyInsight:
    """Weekly analytics insight pack for the summary page."""
    week_start: str
    week_end: str
    generated_at: str
    kpis: list[WeeklyInsightKPI]
    top_alerts: list[AnomalyAlert]
    farm_risk_ranking: list[dict[str, Any]]
    quality_snapshot: list[QualityScorecardWidget]
    narrative_summary: str
    status_level: str                 # 'healthy' | 'attention' | 'critical'


# ============================================================================
# Serialization Helpers
# ============================================================================

def to_dict(dataclass_obj) -> dict:
    """Convert any contract dataclass to dict."""
    return asdict(dataclass_obj)


def to_json(dataclass_obj, indent: int = 2) -> str:
    """Serialize contract dataclass to JSON string."""
    return json.dumps(to_dict(dataclass_obj), default=str, indent=indent)


# ============================================================================
# Contract Builders (from raw aggregated data)
# ============================================================================

def build_farm_summary_cards(
    farm_summary_df,
    quality_scores: dict[str, float] | None = None,
    risk_flags: dict[int, str] | None = None,
    anomaly_counts: dict[int, int] | None = None,
) -> list[FarmSummaryCard]:
    """
    Build FarmSummaryCard list from farm_aggregates DataFrame.

    Args:
        farm_summary_df: Output from features.farm_aggregates.build_farm_combined_summary()
        quality_scores: Optional dict mapping table name to quality score
        risk_flags: Optional dict mapping farm_id to top risk severity
        anomaly_counts: Optional dict mapping farm_id to number of anomaly signals
    """
    cards = []
    for _, row in farm_summary_df.iterrows():
        farm_id = int(row["farm_id"])
        cards.append(FarmSummaryCard(
            farm_id=farm_id,
            farm_name=str(row.get("farm_name", "")),
            district_id=int(row["district_id"]) if row.get("district_id") is not None else None,
            farm_type=str(row.get("farm_type", "")) if row.get("farm_type") else None,
            total_animals=int(row.get("total_animals", 0)),
            cattle_count=int(row.get("cattle_count", 0)),
            goats_count=int(row.get("goats_count", 0)),
            sheep_count=int(row.get("sheep_count", 0)),
            pigs_count=int(row.get("pigs_count", 0)),
            total_events_30d=int(row.get("total_events", 0)),
            total_milk_litres_30d=float(row.get("total_milk_litres", 0) or 0),
            avg_daily_milk=float(row.get("avg_daily_milk", 0) or 0),
            last_event_date=str(row["last_event_date"]) if row.get("last_event_date") else None,
            quality_score=quality_scores.get("animals") if quality_scores else None,
            top_risk_flag=(risk_flags or {}).get(farm_id),
            anomaly_signal_count=(anomaly_counts or {}).get(farm_id, 0),
        ))
    return cards


def build_daily_trend_chart(daily_df, farm_id: int | None, metric: str, period_days: int) -> DailyTrendChart:
    """
    Build DailyTrendChart from daily_aggregates DataFrame.

    Args:
        daily_df: Output from features.daily_aggregates (daily_milk or daily_events)
        farm_id: Filter to specific farm; None for system-wide
        metric: Metric name for labeling
        period_days: Time window in days
    """
    if farm_id is not None:
        df = daily_df[daily_df["farm_id"] == farm_id].copy()
    else:
        df = daily_df.copy()

    if df.empty:
        return DailyTrendChart(
            farm_id=farm_id, metric=metric, period_days=period_days,
            data_points=[], trend_direction="flat", peak_value=0.0, avg_value=0.0,
        )

    # Pick value column based on metric
    value_col = "total_milk_litres" if "milk" in metric else "count"
    if value_col not in df.columns:
        # Fall back to first numeric column
        numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
        value_col = numeric_cols[0] if numeric_cols else None

    if not value_col:
        return DailyTrendChart(farm_id=farm_id, metric=metric, period_days=period_days,
                               data_points=[], trend_direction="flat", peak_value=0.0, avg_value=0.0)

    date_col = "event_date" if "event_date" in df.columns else df.columns[0]
    agg = df.groupby(date_col, as_index=False)[value_col].sum() if farm_id is None else df

    points = [
        DailyTrendPoint(date=str(row[date_col]), value=round(float(row[value_col]), 2))
        for _, row in agg.iterrows()
    ]

    values = [p.value for p in points]
    if len(values) >= 2:
        trend = "up" if values[-1] > values[0] else ("down" if values[-1] < values[0] else "flat")
    else:
        trend = "flat"

    return DailyTrendChart(
        farm_id=farm_id, metric=metric, period_days=period_days,
        data_points=points, trend_direction=trend,
        peak_value=round(max(values), 2) if values else 0.0,
        avg_value=round(sum(values) / len(values), 2) if values else 0.0,
    )


def build_herd_composition_chart(farm_row: dict, entity_type: str = "farm") -> HerdCompositionChart:
    """Build HerdCompositionChart from a farm summary row dict."""
    species_map = {
        "cattle_count": "Cattle",
        "goats_count": "Goats",
        "sheep_count": "Sheep",
        "pigs_count": "Pigs",
    }
    total = sum(int(farm_row.get(k, 0) or 0) for k in species_map)
    slices = []
    for key, label in species_map.items():
        count = int(farm_row.get(key, 0) or 0)
        pct = round(100.0 * count / total, 1) if total > 0 else 0.0
        slices.append(HerdCompositionSlice(species=label, count=count, percentage=pct))

    slices = [s for s in slices if s.count > 0]

    return HerdCompositionChart(
        entity_id=int(farm_row.get("farm_id") or farm_row.get("district_id", 0)),
        entity_type=entity_type,
        total_animals=total,
        slices=slices,
    )
