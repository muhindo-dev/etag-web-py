# Batch 2 Implementation Plan (Creative Vertical Slice)

Last Updated: 19 April 2026

## Overview
Batch 2 shifts from scaffolding to value production. Rather than strict sequential implementation, we organize into three parallel work streams that converge on a working analytics dashboard page.

## Batch 2 Goal
Deliver an end-to-end analytics vertical slice: profiling ✓ → quality score → insights dataset → first dashboard page.

## Database Context (From PHP .env)
- Host: `localhost`
- Port: `3306`
- Database: `etag`
- User: `root`
- Password: `root`
- Socket: `/Applications/MAMP/tmp/mysql/mysql.sock`
- Python fallback TCP: `127.0.0.1:8889`

## Three Parallel Work Streams

### Stream 1: Quality + Analytics Foundation
Goal: Establish data trustworthiness metrics and reusable calculation patterns.

**B2-02: Data Quality Scorecard (Days 1-2)**
- Input: profiling outputs (`outputs/profiling/*.json`)
- Output: `outputs/quality_scores/*.json` + `analytics_data_quality_scores` table persistence
- Metrics per table:
  - Completeness: % of non-null critical fields
  - Validity: % records passing domain rules (e.g., dob <= today)
  - Uniqueness: % of key fields with no duplicates
  - Consistency: % of referential integrity checks passing
- Metric per farm (aggregated from tables):
  - Farm-level scores using animals/events for that farm
- Implementation file: `analysis/data_quality.py`

**B2-03: Reusable Statistics Service (Day 2-3)**
- Consolidate all descriptive stats into one utility module
- Functions:
  - `compute_descriptive_stats(series)` → dict with mean, median, mode, std, min, max, percentiles
  - `compute_percentiles(series, percentiles=[10, 25, 50, 75, 90])` → dict
  - `compute_correlation_matrix(dataframe)` → correlation matrix
  - `detect_outliers_iqr(series, multiplier=1.5)` → boolean array
  - `detect_outliers_zscore(series, threshold=3.0)` → boolean array
- Implementation file: `analysis/statistics.py`

### Stream 2: Data Products for Dashboards
Goal: Build aggregated, chart-ready datasets decoupled from frontend.

**B2-04: Chart-Ready Dataset Builders (Day 3-4)**
- Input: extracted raw tables (animals, events, farms)
- Output: transformed, aggregated datasets ready for visualization
- Datasets to build:
  - Daily milk production by farm (from events where type='Milking')
  - Weekly herd composition by farm (cattle/sheep/goats counts from animals)
  - Event frequency by type and farm (roll-call, treatment, etc.)
  - Animal weight trend by farm (from events where type includes 'weight')
  - District-level aggregates (farms per district, animals per district, events per district)
  - Top anomalies by farm (from B2-07 output)
- Implementation files:
  - `features/daily_aggregates.py` (daily grain)
  - `features/farm_aggregates.py` (farm-level summaries)
  - `features/district_aggregates.py` (district-level summaries)

**B2-05: Dashboard API Contract Layer (Day 4)**
- Define JSON contracts for dashboard widgets to prevent UI/backend coupling
- Contracts:
  - `FarmSummaryCard`: id, name, animal_count, quality_score, freshness_days, top_risk_flag
  - `DailyTrendChart`: dates[], milk_values[], event_counts[], trend_line
  - `HerdCompositionChart`: farm_id, species, counts_by_type, time_period
  - `QualityScorecard`: table_names, scores, recommendations
  - `AnomalyAlert`: entity_id, entity_type, anomaly_type, severity, reason, recommended_action
  - `WeeklyInsight`: date_range, kpis, top_alerts, trend_notes, status_emoji
- Implementation file: `api/contracts.py` (dataclasses + validation)

### Stream 3: Intelligence Outputs
Goal: Build early-warning and reporting capabilities.

**B2-07: Baseline Anomaly Signals v0 (Days 3-5, in parallel)**
- Anomaly categories:
  - **Milk anomalies**: z-score on daily totals by farm (threshold=2.5)
  - **Data-entry anomalies**: impossible dates, missing key IDs, sudden bulk edits
  - **Animal health anomalies**: IQR on event frequency by farm
  - **Weight anomalies**: z-score on weight changes relative to breed/age
- Output: `outputs/anomalies/baseline_signals_{date}.json` with farm-level risk flags
- Implementation file: `anomaly/detector.py`

**B2-08: Weekly Insight Report Skeleton (Day 5-6)**
- Generate markdown + JSON insight pack
- Sections:
  - KPI summary (milk, animals, events count, quality score)
  - Trend arrows (↑/→/↓ for key metrics)
  - Top 3 anomalies this week
  - Farm risk ranking
  - Recommended actions
- Output: `outputs/reports/weekly_insight_{week_date}.json` + `.md`
- Implementation file: `reports/weekly_generator.py`

---

## Convergence Point: B2-06 (First Analytics UI Replacement)

Once all three streams are complete, we have:
- Quality scores to show data trustworthiness
- Chart datasets ready for visualization
- Anomalies and insights for alerts/actions
- API contracts to keep frontend decoupled

**B2-06: First Analytics UI Replacement (Day 6-7)**
- Replace one benchmark page in `dashboard/ui` (suggest: overview/summary page)
- Show:
  - Farm summary cards (from API contract)
  - Daily milk trend (chart dataset)
  - Quality scorecard (from B2-02)
  - Top anomalies this week (from B2-07)
  - Weekly insights (from B2-08)
- Connect to Python backend via REST endpoints
- Implementation files:
  - `orchestration/analytics_api.py` (Flask/FastAPI stub for endpoints)
  - `dashboard/ui/src/pages/AnalyticsSummary.jsx` (new page)

---

## Final Documentation Pass: B2-09 (Day 7)
- Update `README.md` with new CLI commands and output examples
- Update `IMPLEMENTATION_TASKS.md` with all completions and Batch 3 planning
- Update `PYTHON_ANALYTICS_PLATFORM_MASTER_PLAN.md` with realized architecture notes
- Add docstrings to all new modules

---

## Implementation Order and Dependencies

### Phase 1 (Parallel Starts)
- **B2-02** starts immediately: consumes profiling JSON, generates quality scores
- **B2-03** starts immediately: pure utility, no dependencies outside numpy/scipy
- **B2-07** starts immediately: implements anomaly detectors using extractors from Batch 1

### Phase 2 (After Phase 1)
- **B2-04** starts after B2-03: depends on statistics service for calculations
- **B2-05** starts after B2-04: depends on datasets to define contracts around
- **B2-08** starts after B2-07: depends on anomalies to include in insights

### Phase 3 (Final)
- **B2-06** starts after B2-05: consolidates all products into one dashboard page
- **B2-09** runs during/after everything: document what we built

---

## Risk Mitigation + Creative Choices

### Creative Choice 1: Quality Scorecard First
Instead of jumping to complex models, establish **data trustworthiness** as a prerequisite. Every output gets tagged with its quality score.

### Creative Choice 2: API Contract Layer
Rather than tight coupling frontend to backend, define **JSON contracts first**. This decouples teams and makes frontend mockable.

### Creative Choice 3: Anomaly Detector on Day 1
We don't wait for full modeling pipeline. **Day 3 already produces alerts**. This is fast feedback on data quality and operational signals.

### Creative Choice 4: Weekly Insight as Earliest Report
Instead of building PDF infrastructure, start with **markdown + JSON**. Easy to iterate and deploy as API endpoint.

---

## CLI Commands by End of Batch 2

```bash
# Quality scoring
python -m orchestration.score_data_quality

# Statistics insights
python -m analysis.statistics --describe animals --farm_id 1

# Build chart datasets
python -m features.build_daily_aggregates
python -m features.build_farm_aggregates
python -m features.build_district_aggregates

# Detect anomalies
python -m anomaly.detector --baseline --week

# Generate weekly report
python -m reports.weekly_generator

# Start analytics API server (serves all above as endpoints)
python -m orchestration.analytics_api --port 5000
```

---

## Success Criteria for Batch 2

- [ ] Quality scorecard runs on profiling outputs and produces JSON artifacts
- [ ] Statistics service has ≥8 reusable functions with docstrings
- [ ] Chart datasets are aggregated and queryable for farm/district/daily grain
- [ ] API contracts are defined and tested with sample payloads
- [ ] Anomaly detector produces flagged entities with reasoning
- [ ] Weekly insight includes KPIs + alerts + recommendations
- [ ] First dashboard page loads analytics and displays real data
- [ ] All code has no linting errors and passes static diagnostics
- [ ] Documentation updated with CLI examples and architecture notes

---

## Next Steps After Batch 2

Batch 3 would focus on:
- B3-01: Predictive models (milk forecast, disease risk)
- B3-02: Continuous ML orchestration (retraining, drift detection)
- B3-03: Alert delivery (email/webhook integration)
- B3-04: Butchery/packaging analytics extension
