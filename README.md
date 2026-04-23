# U-LITS Python Analytics

This project is the Python analytics and intelligence layer for U-LITS, connected to the same `etag` MySQL database used by the production backend.

## Goals
- Data cleaning and quality scoring
- Statistical analysis and visualization
- Predictive modeling
- Continuous ML retraining
- Early warning and anomaly detection
- Alerting and report generation

## Benchmark Reuse
We reuse dashboard UI shell patterns from:
- `/Applications/MAMP/htdocs/negoride-canada-api/negoride-canada-py-api`

Imported UI scaffold location in this project:
- `dashboard/ui/`

This lets us keep a consistent product experience and accelerate delivery.

## Required Reference Files
Always use these files as implementation references:
- `IMPLEMENTATION_TASKS.md`
- `PYTHON_ANALYTICS_PLATFORM_MASTER_PLAN.md`
- `README.md`
- `SYSTEM_CONTEXT_COMPREHENSIVE_DOCUMENTATION.md`

## Current Structure
```text
etag-web-py/
  .env.example
  requirements.txt
  config/
  data_access/
  cleaning/
  features/
  analysis/
  models/
  anomaly/
  alerts/
  reports/
  orchestration/
  PYTHON_ANALYTICS_PLATFORM_MASTER_PLAN.md
  IMPLEMENTATION_TASKS.md
  README.md
  dashboard/
    ui/
      src/
      package.json
      vite.config.js
```

## Environment Setup
1. Create a Python virtual environment.
2. Install Python dependencies:
   - `pip install -r requirements.txt`
3. Create `.env` from `.env.example`.
4. Align DB values with `/Applications/MAMP/htdocs/etag-web/.env`.
5. Validate DB connectivity:
   - `python -m orchestration.db_health_check`

## Current Implementation Status
- **Batch 1 (Foundation)**: Completed
  - package skeleton and module placeholders
  - centralized settings loader (`config/settings.py`)
  - socket-first DB connector with TCP fallback (`config/db.py`)
  - health check command (`orchestration/db_health_check.py`)
  - extractors for `animals`, `events`, `farms` (runtime validated)
  - profiling engine and CLI (`analysis/profiling.py`, `orchestration/profile_core_tables.py`)
  - quality scorecard generator (`analysis/data_quality.py`, `orchestration/score_data_quality.py`)

- **Batch 2 (Analytics Foundation)**: Completed
  - profiling, quality, statistics, datasets, API contracts, anomaly baseline, weekly report

- **Batch 3 (Prediction + API Foundation)**: Completed
  - cleaning rules engine and cleaning CLI
  - feature store foundation (`features/feature_store.py`)
  - milk forecast baseline (`models/train_milk_forecast.py`)
  - Flask analytics API (`api/app.py`)
  - first analytics dashboard page wired to Flask data

- **Batch 4 (Completed)**
  - B4-01: first React analytics page (completed and build-validated)
  - B4-02: disease risk baseline model (completed)
  - B4-03: early warning score engine (completed)
  - B4-04: alert delivery stub channels (completed)
  - B4-05: orchestration hardening with retries + step telemetry (completed)
  - B4-06: butchery/packaging analytics extension (completed)
  - B4-07: documentation and integration smoke tests (completed)

- **Batch 5 (Completed)**
  - B5-01: mortality/culling risk baseline (completed and API-validated)
  - B5-02: advanced anomaly detectors for reproduction, finance, and butchery (completed and API-validated)
  - B5-03: dashboard expansion with warning, mortality, and butchery widgets (completed and build-validated)
  - B5-04: alert escalation and cooldown policies (completed and runtime-validated)
  - B5-05: executive analytics pack in JSON, Markdown, XLSX, and PDF formats (completed and runtime-validated)
  - B5-06: scheduled Batch 5 runner and output retention policies (completed and runtime-validated)
  - B5-07: docs and regression expansion (completed)

- **Batch 6 (Completed)**
  - B6-01: financial analytics module with profitability, category breakdowns, farm ranking, and forecast output
  - B6-02: reproduction analytics module with pregnancy outcomes, calving intervals, fertility scoring, and active pregnancy tracking
  - B6-03: health and risk dashboard page with Plotly charts and CSV export
  - B6-04: financial performance dashboard page with Plotly charts and CSV export
  - B6-05: reproduction and breeding dashboard page with Plotly charts and CSV export
  - B6-06: interactive charting and export endpoints for health, finance, and reproduction datasets
  - B6-07: documentation and regression expansion for Batch 6 analytics and dashboards

- **Batch 7 (Completed)**
  - B7-01: vaccination analytics module with campaign throughput, district/farm rollups, watchlist output, API endpoints, and CSV export
  - B7-02: offline sync reliability analytics with queue health metrics, failure signatures, API endpoints, and CSV export
  - B7-03: preventive-ops anomaly module for vaccination gaps and sync-risk detection
  - B7-04: preventive-health vaccination dashboard page with Plotly charts and CSV export
  - B7-05: offline operations and sync reliability dashboard page with Plotly charts and CSV export
  - B7-06: operational alert generation for campaign gaps and sync failure escalation
  - B7-07: Batch 7 docs and regression expansion

- **Batch 8 (In Progress)**
  - B8-01: intervention outcome intelligence module with pre/post farm scoring, system sync outcomes, API endpoints, and CSV export
  - B8-02: geo-risk and campaign hotspot layer with district/sub-county risk indices, API endpoints, and CSV export
  - B8-03: field reliability scorecards with per-operator sync quality, per-workflow event error rates, API endpoints, and CSV export
  - B8-04: cost-of-delay analytics quantifying financial impact of unresolved signals (91 signals, 37 farms, 36M UGX at risk)
  - B8-05: decision queue API fusing B8-01 through B8-04 into ranked next-best-actions per farm/district (100 actions, priority scored)
  - B8-06: `DashboardInterventions.jsx` — Intervention Intelligence dashboard page with Plotly hotspot bar, cost-at-risk donut, workflow error rates, farm cost rankings, and filterable decision queue table
  - B8-07: full Batch 8 regression — 6 smoke tests pass covering all B8 modules, API endpoints, and CSV exports

## Database Configuration Source Of Truth
Database connection details must be derived from the Laravel PHP project in:
- `/Applications/MAMP/htdocs/etag-web/.env`

Current local-development notes:
- Laravel `.env` includes MySQL socket configuration.
- Interactive terminal profiling also succeeded through MAMP TCP port `8889`.
- Python DB utilities should support both local socket and TCP fallback paths.

## UI Setup (Reused React Dashboard Shell)
Run from `dashboard/ui/`:
1. `npm install` (Batch 1 + B2-01, B2-02)
- Install dependencies:
  - `pip install -r requirements.txt`
- Health check:
  - `python -m orchestration.db_health_check`
- Extractors (read-only smoke checks):
  - `python -m data_access.extract_animals`
  - `python -m data_access.extract_events`
  - `python -m data_access.extract_farms`
- Profiling (core tables):
  - `python -m orchestration.profile_core_tables`
  - Outputs: `outputs/profiling/*.json` + `.md`
- Quality scorecard:
  - `python -m orchestration.score_data_quality`
  - Outputs: `outputs/quality_scores/*.json` + `.md`

## Active CLI Commands
- Core analytics outputs:
  - `python -m orchestration.profile_core_tables`
  - `python -m orchestration.score_data_quality`
  - `python -m orchestration.compute_statistics --describe animals --farm_id 128`
  - `python -m orchestration.build_datasets --days 90`
  - `python -m orchestration.detect_anomalies --days 90`
  - `python -m orchestration.generate_weekly_report --days 90`

- Batch 3 additions:
  - `python -m orchestration.run_cleaning --limit 2000`
  - `python -m orchestration.build_features --days 365`
  - `python -m models.train_milk_forecast`

- Batch 4 additions:
  - `python -m orchestration.train_disease_risk --days 180`
  - `python -m orchestration.generate_early_warnings --max-items 100`
  - `python -m orchestration.deliver_alerts --channels console json_outbox webhook_stub --min-level high`
  - `python -m orchestration.jobs --days 180 --channels console json_outbox --retries 1`
  - `python -m orchestration.build_butchery_analytics --days 365`

- Batch 5 additions:
  - `python -m orchestration.train_mortality_risk --days 180`
  - `python -m orchestration.detect_advanced_anomalies --days 180`
  - `python -m orchestration.deliver_alerts --channels console json_outbox webhook_stub --min-level high`
  - `python -m orchestration.generate_executive_pack --days 30`
  - `python -m orchestration.jobs --days 180 --channels console json_outbox --retries 1 --apply-retention --retention-dry-run`
  - `python -m orchestration.apply_retention --dry-run`

- Batch 6 additions:
  - `python -m orchestration.analyze_financial_metrics --days 90`
  - `python -m orchestration.analyze_financial_metrics --days 90 --farm_id 128`
  - `python -m orchestration.analyze_reproduction_metrics --days 365`
  - `python -m orchestration.analyze_reproduction_metrics --days 365 --farm_id 128`

- Batch 7 additions:
  - `python -m orchestration.analyze_vaccination_metrics --days 365`
  - `python -m orchestration.analyze_vaccination_metrics --days 365 --district_id 82`
  - `python -m orchestration.analyze_offline_sync --days 365`
  - `python -m orchestration.analyze_offline_sync --days 365 --status failed`
  - `python -m orchestration.detect_preventive_ops_anomalies --days 365`
  - `python -m orchestration.generate_operational_alerts --max-items 100 --min-level medium`

- Batch 8 additions:
  - `python -m orchestration.analyze_intervention_outcomes --days 60`
  - `python -m orchestration.analyze_geo_hotspots --days 90`
  - `python -m orchestration.analyze_field_reliability --days 365`
  - `python -m orchestration.analyze_cost_of_delay --days 90`
  - `python -m orchestration.generate_decision_queue`

- Validation and serving:
  - `python -m unittest tests.test_pipeline_smoke`
  - `python api/app.py` (Flask analytics API, default port `5001`)

## Analytics API Endpoints
- `GET /api/health`
- `GET /api/farms/summary`
- `GET /api/daily-milk`
- `GET /api/anomalies`
- `GET /api/anomalies/advanced`
- `GET /api/anomalies/preventive-ops`
- `GET /api/quality`
- `GET /api/weekly-report`
- `GET /api/forecast/milk`
- `GET /api/risk/disease`
- `GET /api/risk/mortality`
- `GET /api/warnings/early`
- `GET /api/alerts/outbox`
- `GET /api/alerts/operational`
- `GET /api/butchery/summary`
- `GET /api/districts/summary`
- `GET /api/financial/summary`
- `GET /api/financial/trends`
- `GET /api/reproduction/summary`
- `GET /api/reproduction/pregnancies`
- `GET /api/vaccination/summary`
- `GET /api/vaccination/trends`
- `GET /api/offline-sync/summary`
- `GET /api/offline-sync/failures`
- `GET /api/interventions/outcomes`
- `GET /api/interventions/system`
- `GET /api/hotspots/districts`
- `GET /api/hotspots/subcounties`
- `GET /api/reliability/operators`
- `GET /api/reliability/workflows`
- `GET /api/export/health`
- `GET /api/export/finance`
- `GET /api/export/reproduction`
- `GET /api/export/vaccination`
- `GET /api/export/offline-sync`
- `GET /api/export/interventions`
- `GET /api/export/hotspots`
- `GET /api/export/reliability`

## Recent Validations
- `python -m orchestration.train_mortality_risk --days 180` generated a mortality risk report for 24,044 farms using the DB anchor date `2025-10-29`.
- `python -m orchestration.detect_advanced_anomalies --days 180` generated 12 advanced signals across reproduction and butchery checks.
- Flask test-client smoke checks returned HTTP 200 for `/api/risk/mortality`, `/api/anomalies/advanced`, `/api/risk/disease`, and `/api/health`.
- `python -m orchestration.deliver_alerts --channels console json_outbox webhook_stub --min-level high` now persists alert delivery state, suppresses duplicate sends during cooldown windows, and records suppression reasons in the outbox artifact.
- `python -m orchestration.generate_executive_pack --days 30` generates `outputs/reports/executive/executive_pack_*.json`, `.md`, `.xlsx`, and `.pdf` using the latest validated analytics artifacts.
- `python -m orchestration.jobs --days 180 --channels console json_outbox --retries 1 --apply-retention --retention-dry-run` runs the full Batch 5 cycle, emits `outputs/orchestration/batch5_cycle_*.json`, and produces a retention preview manifest without deleting files.
- `python -m orchestration.apply_retention --dry-run` previews artifact cleanup independently using the same retention rules that the scheduler uses.
- `python -m orchestration.analyze_financial_metrics --days 1000` generates a financial report covering 74 transactions with profitability and 30-day forecast metrics.
- `python -m orchestration.analyze_reproduction_metrics --days 365` generates a reproduction report with active pregnancies, fertility metrics, and calving interval output.
- `python -m orchestration.analyze_vaccination_metrics --days 365` generates a vaccination report covering 6,172 records, 168,376 doses, and 163,559 animals vaccinated.
- `python -m orchestration.analyze_offline_sync --days 365` generates an offline sync reliability report covering 23 queue changes with 82.61% success rate.
- `python -m orchestration.detect_preventive_ops_anomalies --days 365` generates 219 preventive-ops anomaly signals (15 high, 26 medium, 178 low).
- `python -m orchestration.generate_operational_alerts --max-items 100 --min-level medium` generates 53 operational alerts.
- `python -m orchestration.analyze_intervention_outcomes --days 60` generates intervention outcomes for 46 farms with pre/post comparisons and system sync outcome metrics.
- `python -m orchestration.analyze_geo_hotspots --days 90` generates district and sub-county hotspot indices for preventive-health and operational risk.
- `curl /api/export/health`, `curl /api/export/finance`, and `curl /api/export/reproduction` all return downloadable CSV output with valid headers.
- Flask test-client checks return HTTP 200 for `/api/vaccination/summary`, `/api/vaccination/trends`, `/api/offline-sync/summary`, `/api/offline-sync/failures`, `/api/export/vaccination`, and `/api/export/offline-sync`.
- Flask test-client checks return HTTP 200 for `/api/anomalies/preventive-ops` and `/api/alerts/operational`.
- Flask test-client checks return HTTP 200 for `/api/interventions/outcomes`, `/api/interventions/system`, and `/api/export/interventions`.
- Flask test-client checks return HTTP 200 for `/api/hotspots/districts`, `/api/hotspots/subcounties`, and `/api/export/hotspots`.
- `python -m orchestration.analyze_field_reliability --days 365` generated scorecards for 2 operators (82.61% sync rate) and 16 workflow types.
- Flask test-client checks return HTTP 200 for `/api/reliability/operators`, `/api/reliability/workflows`, and `/api/export/reliability`.
- `python -m orchestration.analyze_cost_of_delay --days 90` generated 91 signals, 37 farms impacted, 36,044,344 UGX total cost at risk (preventive_health: 33.6M, offline_sync: 2.4M).
- Flask test-client checks return HTTP 200 for `/api/cost-of-delay/summary`, `/api/cost-of-delay/signals`, and `/api/export/cost-of-delay`.
- `python -m orchestration.generate_decision_queue` produced 100 ranked actions (immediate: 4, this-week: 37) fusing B8-01 through B8-04 signals.
- Flask test-client checks return HTTP 200 for `/api/decision-queue`, `/api/decision-queue/farm/<farm_id>`, and `/api/export/decisions`.
- `DashboardInterventions.jsx` built and routed at `/interventions`; `npm run build` succeeds — 10.44 kB gzip chunk.
- Full Batch 8 regression: 6 smoke tests pass in 0.402s (test_decision_queue_generation, test_cost_of_delay_generation, test_field_reliability_generation, test_geo_hotspot_generation, test_batch8_api_endpoints, test_batch8_export_endpoints).
- `python -m unittest tests.test_pipeline_smoke` includes Batch 8 tests, but one full-suite run in this session hit transient MySQL `1040 Too many connections` saturation.
- `npm run build` in `dashboard/ui` passes after adding Batch 7 `DashboardVaccination` and `DashboardOfflineOps` pages.
- `npm run build` in `dashboard/ui` passes after adding the early warning watchlist, mortality risk table, and butchery operations pulse widgets.
- `npm run build` in `dashboard/ui` also passes after adding the Batch 6 Plotly-powered health, finance, and reproduction dashboard pages.

Profiling artifacts are written to:
- `outputs/profiling/*.json`
- `outputs/profiling/*.md`

## Development Workflow
1. Pick next task from `IMPLEMENTATION_TASKS.md`.
2. Implement code for that task only.
3. Validate outputs/tests.
4. Update task status.
5. Update documentation if behavior changed.
6. If DB access is needed, re-check the PHP `.env` before hardcoding any assumptions.

## Documentation Requirements
Every implemented module should include:
- Clear inline comments for non-trivial logic
- Short module-level purpose description
- Input/output contract notes
- Assumptions and edge-case handling

Keep these docs updated:
- `PYTHON_ANALYTICS_PLATFORM_MASTER_PLAN.md`
- `IMPLEMENTATION_TASKS.md`
- `README.md`

## Architecture Notes
- UI shell is reused, but analytics features are U-LITS-specific and should be built in this repository.
- Do not copy benchmark business logic blindly.
- Prefer reusable components and clear separation between:
  - data access
  - cleaning/feature logic
  - model inference
  - anomaly/alert rules
  - presentation layer
