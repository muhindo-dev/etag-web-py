# U-LITS Python Data Analysis Platform Master Plan

## 1. Objective
Build a production-grade Python analytics platform that connects to the same `etag` MySQL database used by the main system, performs advanced analysis, generates actionable insights, predicts key farm outcomes, detects anomalies early, and sends alerts for intervention.

This document is a development reference for the Python project in `etag-web-py`.

## 2. Real Database Findings (Live Profiling Snapshot)
The following was profiled directly from the live database configuration in `.env`:
- Database: `etag`
- Host: `localhost`
- Port: `8889` (active)
- User: `root`

### 2.1 Database scale
- Total tables: `98`

### 2.2 High-volume operational tables
- `events`: ~63k rows
- `farms`: ~24k rows
- `animals`: ~20k rows
- `farm_vaccination_records`: ~9.5k rows
- `images`: ~10k rows
- `groups`: ~5k rows

### 2.3 Data quality quick checks
- `animals`:
  - missing `v_id`: 1
  - missing `e_id`: 1
  - missing `dob`: 6
- `events`:
  - near-complete key IDs in sampled checks
- `farms`:
  - location/ownership largely complete

### 2.4 Event distribution reality
Top event types include:
- `Milking` (dominant)
- `Roll call`
- `Batch Treatment`
- `Weight check`
- `Ownership Transfer`

Low-frequency but important classes:
- `Vaccination` (very low as direct event type)
- `Disease test` / `Pregnancy check` / `Service` (low counts)

### 2.5 Domain maturity differences
- Strong data depth: animal/farm/event/milk workflows
- Moderate depth: vaccination and pregnancy records
- Emerging/new modules (low counts now, but strategically important):
  - `slaughter_records`
  - `slaughter_distribution_records`
  - `butcher_records`
  - `packaging_records`
  - `label_printing_tasks`
  - `animal_offline_changes`

Implication: start with robust dairy and herd analytics first, while enabling expansion to butchery and packaging as data grows.

## 3. Product Vision For Python Analytics
Create one unified analytics system with these integrated components:
1. Data ingestion and cleaning layer.
2. Metric and statistical analysis engine.
3. Visualization and interactive dashboards.
4. Predictive modeling suite.
5. Anomaly and early warning engine.
6. Alerting and notification service.
7. Automated report generation.
8. Continuous ML retraining pipeline.

## 4. Recommended Python Architecture

## 4.1 Suggested folder structure
```text
etag-web-py/
  config/
    settings.py
    db.py
  data_access/
    extract_animals.py
    extract_events.py
    extract_farms.py
    extract_health.py
    extract_finance.py
  cleaning/
    rules_animals.py
    rules_events.py
    rules_finance.py
    quality_checks.py
  features/
    feature_store.py
    dairy_features.py
    health_features.py
    reproduction_features.py
  analysis/
    descriptive_stats.py
    correlations.py
    cohort_analysis.py
  models/
    train_milk_forecast.py
    train_disease_risk.py
    train_mortality_risk.py
    train_finance_anomaly.py
  anomaly/
    animal_health.py
    drug_usage.py
    data_entry.py
    environmental.py
    milk.py
    finance.py
  alerts/
    rules.py
    notifier.py
    escalation.py
  reports/
    generate_pdf.py
    generate_excel.py
    narrative.py
  orchestration/
    jobs.py
    retrain.py
    monitor.py
  dashboard/
    app_streamlit.py
```

## 4.2 Core stack
- Data: `pandas`, `numpy`, `sqlalchemy`, `pymysql`
- Stats: `scipy`, `statsmodels`
- ML: `scikit-learn`, `xgboost` (optional), `lightgbm` (optional), `tensorflow/keras` or `pytorch` for deep models
- Time series: `prophet` (optional), `statsmodels` ARIMA/SARIMAX
- Visualization: `matplotlib`, `seaborn`, `plotly`
- Dashboards: `streamlit` or `dash`
- Reporting: `jinja2`, `weasyprint` or `reportlab`, `xlsxwriter`
- Scheduling: `APScheduler` or `cron` + Python entrypoints
- Experiment tracking: `mlflow` (recommended)

## 5. Feature Plan (Detailed)

## 5.1 Data Cleaning Module (Required)

### 5.1.1 Cleaning objectives
- Handle missing values safely.
- Remove duplicate records.
- Correct inconsistent coding and formats.
- Create auditable cleaning logs.

### 5.1.2 Table-specific cleaning rules

#### Animals (`animals`)
- Enforce uniqueness checks:
  - `e_id`
  - `v_id`
- Validate constraints:
  - `dob <= today`
  - `sex in {Male, Female}`
  - `type in expected species list`
- Fill missing optional attributes using fallback strategies.
- Flag impossible combinations:
  - male with pregnancy indicators
  - newborn with unrealistic weight values

#### Events (`events`)
- Standardize `type` values (case, spelling, synonyms).
- Normalize timestamps and ensure temporal consistency:
  - event date should not be before animal birth date.
- Validate numeric columns:
  - milk >= 0
  - weight > 0 where required
- Resolve null/invalid event statuses.

#### Farms (`farms`)
- Validate geo fields (latitude/longitude range).
- Standardize district/sub-county joins.
- Verify ownership links (`administrator_id`).

#### Transactions (`transactions`)
- Ensure amount sign conventions (income/expense).
- Normalize category labels.
- Validate timestamp continuity.

#### Drug/health tables
- Ensure dosage fields are numeric and within sensible ranges.
- Validate references to animals/farms/users.

### 5.1.3 Duplicate detection strategy
- Exact duplicates: same key fields + same timestamp.
- Fuzzy duplicates:
  - same farm, animal, event type, close timestamps.
- Output `suspected_duplicates` table for manual review.

### 5.1.4 Data quality scoring
Create a quality score per table and farm:
- Completeness score
- Validity score
- Uniqueness score
- Consistency score

Store in `analytics_data_quality_scores`.

## 5.2 Data Visualization Module (Required)

### 5.2.1 Must-have charts

#### Herd and operations
- Bar charts:
  - animals by species/breed/sex
  - events by type
  - treatments by disease/drug
- Line charts:
  - daily/weekly milk totals
  - active herd size over time
  - mortality and culling trend
- Scatter plots:
  - milk vs weight
  - milk vs age
  - treatment frequency vs disease outcomes

#### Health and risk
- Heatmaps:
  - disease incidence by district and month
- Box plots:
  - milk distribution by farm
  - drug usage by farm

#### Financial
- Income vs expense trend
- category-wise financial bar charts
- outlier transaction plots

#### Butchery/packaging (emerging)
- carcass to cuts yield trend
- packaging throughput over time
- label task completion trend

### 5.2.2 Dashboard pages
1. Executive farm summary.
2. Dairy production performance.
3. Animal health and intervention.
4. Data quality and anomalies.
5. Financial performance and risks.
6. Butchery/packaging operations (as data grows).

## 5.3 Statistical Analysis Module (Required)

### 5.3.1 Descriptive statistics
Compute per farm, district, and global levels:
- Mean, median, mode, std dev for:
  - milk production
  - animal weight
  - treatment counts
  - transaction values
- Percentiles (P10, P25, P50, P75, P90)

### 5.3.2 Correlation analysis
- Pearson/Spearman correlation matrices between:
  - milk, weight, age, event frequency
  - treatment patterns and productivity
  - financial spend and output indicators

### 5.3.3 Cohort and lifecycle analysis
- Animal cohorts by birth quarter/year.
- Survival and productivity by cohort.
- Reproduction interval and fertility-related cohort metrics.

### 5.3.4 Time-series seasonality checks
- Monthly and weekly seasonality in milk output.
- Trend decomposition for key metrics.

## 5.4 Predictive Modeling Module (Required)

## 5.4.1 Priority prediction problems
1. Milk production forecast (farm and animal level).
2. Disease risk prediction.
3. Mortality/culling risk prediction.
4. Pregnancy/reproduction success probability.
5. Financial cashflow and expense spike prediction.
6. Drug demand forecasting.

## 5.4.2 Algorithms and application to your data

### Linear Regression
Use for:
- Baseline milk prediction with interpretable coefficients.

Features:
- lagged milk values
- animal age
- breed
- event counts (treatment, roll call)
- farm-level historical averages

Benefits:
- Highly interpretable
- Good baseline for comparison

### Decision Trees
Use for:
- Rule-based risk segmentation (disease/mortality).

Features:
- recent event history
- treatment frequency
- weight trend
- pregnancy flags
- farm and location attributes

Benefits:
- Handles non-linear splits
- Easy to explain to domain teams

### Random Forests
Use for:
- Robust predictive performance for risk classification.

Use cases:
- disease risk class (low/medium/high)
- data entry error risk
- anomaly likelihood scoring

Benefits:
- Strong with mixed data types
- Less overfitting than single tree

### Support Vector Machines (SVM)
Use for:
- high-dimensional anomaly boundary detection
- smaller, well-preprocessed classification tasks

Use cases:
- detect unusual animal behavior vectors
- detect abnormal transaction patterns

Benefits:
- Effective for complex boundaries
- useful when classes overlap

### Neural Networks
Use for:
- richer temporal prediction and multi-feature interactions.

Use cases:
- milk forecasting with sequence models (LSTM/GRU)
- multi-task risk modeling combining health + production + finance signals

Benefits:
- captures complex relationships
- scalable as data volume increases

### Additional practical models (recommended)
- Gradient Boosting / XGBoost / LightGBM:
  - Usually best performance on tabular agricultural/operational data.
- Prophet/SARIMAX:
  - Time-series forecasting for farm-level milk and cashflow trends.

## 5.4.3 Model evaluation framework
- Regression metrics:
  - MAE, RMSE, MAPE, R²
- Classification metrics:
  - precision, recall, F1, ROC-AUC, PR-AUC
- Time-aware validation:
  - rolling-window backtests
- Fairness and stability checks:
  - performance by farm size/species/district

## 5.4.4 Model registry
Store model metadata:
- model type/version
- feature list
- train window
- evaluation metrics
- deployment status

## 5.5 Continuous Machine Learning Component (Required)

## 5.5.1 Continuous learning loop
1. Ingest new records incrementally.
2. Recompute features daily/weekly.
3. Monitor model drift and performance.
4. Retrain when trigger thresholds are hit.
5. Validate and promote best candidate model.

## 5.5.2 Retraining triggers
- data drift in key feature distributions
- performance degradation (e.g., RMSE increase > threshold)
- minimum new data volume reached
- scheduled cadence (e.g., weekly)

## 5.5.3 Safe deployment strategy
- Champion/challenger models
- shadow scoring before full activation
- rollback to previous model if quality drops

## 5.6 Early Warning System (Required)

## 5.6.1 Core warning categories
1. Production warnings:
  - predicted milk decline in next 7/14/30 days
2. Health warnings:
  - elevated disease/mortality risk
3. Reproduction warnings:
  - delayed pregnancy or poor reproduction indicators
4. Finance warnings:
  - abnormal expense spike or margin compression
5. Drug/vaccine warnings:
  - unusual usage trends or stock-out risk

## 5.6.2 Warning score design
For each entity (animal/farm), compute:
- risk probability from model
- trend severity score
- confidence score
- composite warning level: `Info`, `Warning`, `Critical`

## 5.6.3 Lead time targets
- milk drop warning: 7-14 days ahead
- disease risk warning: 3-10 days ahead
- finance stress warning: monthly horizon

## 5.7 Anomaly Detection Module (Required)

Use hybrid approach:
- statistical thresholds (z-score/IQR)
- model-based detectors (Isolation Forest, One-Class SVM, Autoencoder)
- domain rules from veterinary/farm operations

### 5.7.1 Animal health anomalies
Data sources:
- `events`, `animals`, `pregnant_animals`, `farm_vaccination_records`

Examples:
- sudden weight drop beyond threshold
- abnormal treatment frequency bursts
- repeated health-related events in short windows

### 5.7.2 Data entry anomalies
Examples:
- impossible dates (future DOB, event before birth)
- duplicate IDs and conflicting tag assignments
- conflicting biological attributes
- sudden bulk edits inconsistent with historical profile

### 5.7.3 Drug usage anomalies
Data sources:
- event treatment patterns, drug report tables, stock tables

Examples:
- abrupt per-animal or per-farm dose spikes
- unusual drug-to-disease mismatches
- suspiciously high wastage or rapid depletion

### 5.7.4 Environmental anomalies
Current limitation:
- no strong dedicated sensor table found in current profiling.

Practical proxy approach:
- use `temperature`-related event fields where available
- infer stress signals from rapid production changes + treatment spikes

Future extension:
- add dedicated sensor/weather integration table for stronger detection.

### 5.7.5 Milk production anomalies
Data sources:
- `events` where `type='Milking'`

Examples:
- abrupt daily drop from moving baseline
- persistent low output relative to herd characteristics
- unusual volatility increase per farm

### 5.7.6 Financial anomalies
Data sources:
- `transactions`, `finance_categories`

Examples:
- outlier transaction sizes
- sudden category-level expense inflation
- unusual transaction timing clusters

### 5.7.7 Operational anomalies (recommended extras)
- slaughter yield anomalies
- packaging weight inconsistencies
- label task failure/outlier durations
- offline change failure rate spikes

## 5.8 Alert System (Required)

## 5.8.1 Alert architecture
1. anomaly/warning engine creates events in analytics tables.
2. rule engine evaluates severity and routing.
3. notifier sends alerts through configured channels.

### Channels
- Email
- WhatsApp/SMS gateway
- In-app/API callback endpoint
- dashboard alert center

## 5.8.2 Alert payload
- entity ID (farm/animal)
- alert type/category
- severity
- reason and supporting metrics
- recommended action
- timestamp and model version

## 5.8.3 Escalation policy
- Critical unresolved alerts escalate after X hours.
- Repeated alerts aggregate into incident tickets.

## 5.9 Report Generation Module (Required)

## 5.9.1 Report types
1. Daily operational report
2. Weekly farm performance report
3. Monthly executive decision report
4. Anomaly and alert audit report
5. Model performance and drift report

## 5.9.2 Report sections
- data quality summary
- key KPIs and trend charts
- risk and anomaly highlights
- predictive outlook (next 7/30 days)
- actionable recommendations

## 5.9.3 Output formats
- PDF narrative report
- Excel detail workbook
- machine-readable JSON summary for API integrations

## 6. Feature Engineering Strategy (Critical)

## 6.1 Example feature sets

### Animal-level
- age in months
- rolling milk mean/std (7, 14, 30 days)
- recent event counts by type
- treatment recency
- pregnancy status trajectory

### Farm-level
- herd composition ratios
- milk trend slope
- treatment intensity index
- vaccination coverage ratio
- financial stress ratio (expense/income)

### Time features
- day-of-week, month, seasonality indicators
- lagged signals
- moving averages and change rates

## 6.2 Label definitions
- Milk forecast target:
  - next-day or next-week milk total
- Disease risk label:
  - occurrence of disease/treatment event in future window
- Anomaly labels:
  - rule-confirmed outlier classes

## 7. Data Products and New Analytics Tables
Create dedicated analytics schema/tables (or prefixed tables in same DB):
- `analytics_feature_store`
- `analytics_model_registry`
- `analytics_predictions`
- `analytics_anomalies`
- `analytics_alerts`
- `analytics_reports`
- `analytics_data_quality_scores`
- `analytics_retraining_runs`

## 8. Implementation Roadmap

### Delivery status snapshot (19 April 2026)
- Batch 1: completed
- Batch 2: completed
- Batch 3: completed
- Batch 4: completed
- Batch 5: completed
- Batch 6: completed
  - financial analytics and cashflow forecasting delivered
  - reproduction and pregnancy analytics delivered
  - health, finance, and reproduction dashboard pages delivered
  - Plotly charting and CSV export endpoints delivered
  - regression coverage expanded for Batch 6 API and dashboard integration
- Batch 7: completed
  - vaccination analytics, API endpoints, and CSV export delivered
  - offline sync reliability analytics, API endpoints, and CSV export delivered
  - preventive-ops anomaly detection delivered
  - operational alerts for preventive-health and sync-risk escalation delivered
  - preventive-health and offline-operations dashboard pages delivered
  - regression suite expanded for Batch 7 coverage
- Batch 8: delivered
  - intervention outcome intelligence module delivered
  - intervention outcomes API and CSV export delivered
  - geo hotspot intelligence module delivered
  - hotspot API and CSV export delivered
  - field reliability scorecard module delivered
  - reliability API and CSV export delivered
  - cost-of-delay analytics module delivered (91 signals, 36M UGX at risk)
  - cost-of-delay API and CSV export delivered
  - decision queue module delivered (100 ranked actions fusing B8-01 through B8-04)
  - decision queue API and CSV export delivered
  - `DashboardInterventions.jsx` dashboard page delivered (hotspot chart, cost donut, workflow reliability, farm cost rankings, filterable decision queue table)
  - Batch 8 regression: 6 smoke tests pass in 0.402s

## Phase 1 (Weeks 1-2): Foundation
- DB connector and extraction layer
- Data cleaning framework
- Basic dashboard and descriptive statistics
- Initial report templates

## Phase 2 (Weeks 3-5): Predictive Core
- Baseline models:
  - milk forecast
  - disease risk
- Model evaluation and registry
- Scheduled scoring jobs

## Phase 3 (Weeks 6-8): Anomaly + Alerts
- Implement anomaly detectors by category
- Build alert rules and notification channels
- Add early warning UI and escalation

## Phase 4 (Weeks 9-10): Continuous ML
- Drift detection
- auto-retraining orchestration
- champion/challenger deployment

## Phase 5 (Weeks 11+): Expansion
- Butchery/packaging advanced analytics
- richer environmental integration
- scenario simulation and optimization

## 9. KPI Catalogue For Decision-Making

### Dairy and herd KPIs
- daily milk per farm
- milk per lactating animal
- milk volatility index
- herd growth rate
- mortality risk index

### Health KPIs
- treatment rate per 100 animals
- disease signal index
- vaccination completeness

### Financial KPIs
- expense/income ratio
- category spend variance
- anomaly-adjusted cost risk score

### Data quality KPIs
- duplicate rate
- missing critical fields rate
- inconsistency rate

### Alerting KPIs
- alerts per farm/week
- mean time to acknowledge
- mean time to resolve

## 10. Governance, Security, and Reliability
- Use read-only analytics DB user where possible.
- Log all pipeline runs and failures.
- Version all cleaning and model logic.
- Keep reproducible training datasets snapshots.
- Add unit tests for cleaning and feature logic.

## 11. Known Constraints And Design Responses

### Constraint 1
Some important event categories (e.g., explicit vaccination events) have low counts in `events`.

Response:
- Use `farm_vaccination_records` as a stronger source for vaccination analytics.

### Constraint 2
Environmental data is limited in dedicated sensor tables.

Response:
- Build proxy anomaly signals now.
- Add sensor/weather integration pipeline as enhancement.

### Constraint 3
New modules (butchery/packaging) currently have low row counts.

Response:
- build schemas and dashboards now,
- use adaptive model activation (switch to rule-based until sample size is sufficient).

## 12. Immediate Build Checklist
1. Create DB connector in Python and test extraction for top 10 tables.
2. Implement data profiling and quality reports first.
3. Build milk forecasting baseline model (linear regression + random forest).
4. Build anomaly engine v1 (milk + data entry + financial).
5. Implement alert pipeline with severity levels.
6. Generate weekly PDF + Excel report prototype.
7. Add retraining scheduler and model registry.

## 13. Final Recommendation
Start with a practical, high-impact v1 centered on:
- milk forecasting,
- health and data quality anomalies,
- financial anomaly checks,
- automated alerts and weekly management reports.

Then scale into a full continuous ML platform with richer risk models and operational analytics as new butchery/packaging/environmental data volume grows.

This strategy is directly aligned with your real current data distribution and will produce actionable results quickly while remaining scalable.

## 14. Benchmark And Reuse Strategy

## 14.1 Benchmark source project
Primary benchmark and reusable UI source:
- `/Applications/MAMP/htdocs/negoride-canada-api/negoride-canada-py-api`

## 14.2 Reuse principle
- Do not rebuild the entire frontend shell from scratch.
- Reuse proven navigation, layout, and page shell patterns from the benchmark project.
- Keep product-level UI consistency across internal systems.
- Extend with new U-LITS analytics-specific components where benchmark code is not sufficient.

## 14.3 What has already been copied
The benchmark React UI shell has been copied into:
- `dashboard/ui/`

Copied structure includes:
- `dashboard/ui/package.json`
- `dashboard/ui/vite.config.js`
- `dashboard/ui/index.html`
- `dashboard/ui/src/` (components, pages, contexts, services, styles)

This copied shell is now the baseline for system navigation and dashboard layout.

## 14.5 Database configuration alignment
All analytics services must use the Laravel PHP application as the configuration source of truth for database connectivity.

Reference location:
- `/Applications/MAMP/htdocs/etag-web/.env`

Implementation requirement:
- the Python settings layer must support both:
  - local MySQL socket configuration from Laravel
  - TCP fallback for local MAMP-based execution where required

This avoids divergence between the analytics layer and the production application database configuration.

## 14.4 Adaptation rules for reused UI
When adapting benchmark UI to U-LITS analytics:
1. Keep shell components stable:
  - routing structure
  - sidebar/top navigation
  - auth/context wrappers
2. Replace domain pages incrementally with U-LITS analytics pages.
3. Preserve design tokens and spacing patterns for visual consistency.
4. Avoid direct coupling to benchmark business APIs; route through U-LITS analytics services.
5. Document every reused module with:
  - source path
  - modified areas
  - reason for customization

## 15. Developer Documentation Process

To keep onboarding clear and sustainable:
- Maintain clear docstrings/comments in data pipelines, model code, and alert rules.
- Update README whenever setup, commands, or architecture changes.
- Keep an implementation task board in markdown with dependencies and status.
- Record design decisions (why chosen, alternatives considered, tradeoffs).
- Add runbooks for local setup, scheduled jobs, and model retraining operations.

Required documentation files for this project:
1. `PYTHON_ANALYTICS_PLATFORM_MASTER_PLAN.md`
2. `IMPLEMENTATION_TASKS.md`
3. `README.md`

## 16. Execution Mode

Roadmap implementation will be executed one feature set at a time.
Each iteration should include:
1. Scope definition.
2. Task status update.
3. Code implementation.
4. Validation/testing.
5. Documentation update.

## 17. Verified Implementation Evidence (19 April 2026)

### 17.1 Runtime validations completed
- `python -m orchestration.db_health_check`
  - verified successful connection to `etag`.
- `python -m data_access.extract_animals`
- `python -m data_access.extract_events`
- `python -m data_access.extract_farms`
  - all three read-only extractors executed successfully against live DB.
- `python -m orchestration.analyze_financial_metrics --days 1000`
  - generated financial analytics output with profitability and forecast metrics.
- `python -m orchestration.analyze_reproduction_metrics --days 365`
  - generated reproduction analytics output with active pregnancies and fertility metrics.
- `python -m orchestration.analyze_vaccination_metrics --days 365`
  - generated vaccination analytics output with campaign, district, and farm rollups.
- `python -m orchestration.analyze_offline_sync --days 365`
  - generated offline sync reliability output with status, change-type, and failure breakdowns.
- `python -m orchestration.detect_preventive_ops_anomalies --days 365`
  - generated preventive-ops anomaly output with vaccination and offline sync risk signals.
- `python -m orchestration.generate_operational_alerts --max-items 100 --min-level medium`
  - generated operational alerts for campaign coverage and sync reliability escalation.
- `python api/app.py` with Batch 6 endpoint checks
  - validated `/api/financial/summary`, `/api/financial/trends`, `/api/reproduction/summary`, `/api/reproduction/pregnancies`.
- Flask test-client checks for Batch 7 endpoints
  - validated `/api/vaccination/summary`, `/api/vaccination/trends`, `/api/offline-sync/summary`, `/api/offline-sync/failures`, `/api/export/vaccination`, and `/api/export/offline-sync`.
- Flask test-client checks for Batch 7 anomaly and alert endpoints
  - validated `/api/anomalies/preventive-ops` and `/api/alerts/operational`.
- `python -m orchestration.analyze_intervention_outcomes --days 60`
  - generated intervention outcomes report with pre/post windows for 46 farms.
- `python -m orchestration.analyze_geo_hotspots --days 90`
  - generated geo hotspot report with ranked district and sub-county risk indices.
- `python -m orchestration.analyze_field_reliability --days 365`
  - generated field reliability report: 2 operators scored (82.61% sync rate), 16 workflow types scored, riskiest workflow: Pregnancy check.
- `python -m orchestration.analyze_cost_of_delay --days 90`
  - generated cost-of-delay report: 91 signals, 37 farms, 36,044,344 UGX total at risk (preventive_health: 33,606,384 UGX; offline_sync: 2,437,960 UGX). Immediate signals: 4. This-week signals: 35.
- `python -m orchestration.generate_decision_queue`
  - generated decision queue: 100 ranked actions (immediate: 4, this-week: 37). Types: vaccination 94, sync_recovery 4, operator_review 1, workflow_review 1. Scope: district 63, system 26, farm 11.
- Flask test-client checks for Batch 8 endpoints
  - validated `/api/interventions/outcomes`, `/api/interventions/system`, `/api/hotspots/districts`, `/api/hotspots/subcounties`, `/api/reliability/operators`, `/api/reliability/workflows`, `/api/cost-of-delay/summary`, `/api/cost-of-delay/signals`, `/api/decision-queue`, `/api/export/interventions`, `/api/export/hotspots`, `/api/export/reliability`, `/api/export/cost-of-delay`, and `/api/export/decisions`.
- `DashboardInterventions.jsx` routed at `/interventions` — Plotly hotspot bar, cost-at-risk donut, workflow error rates, farm cost rankings, and filterable decision queue table. `npm run build` passed (10.44 kB gzip chunk).
- Full Batch 8 regression — 6 smoke tests pass in 0.402s: `test_decision_queue_generation`, `test_cost_of_delay_generation`, `test_field_reliability_generation`, `test_geo_hotspot_generation`, `test_batch8_api_endpoints`, `test_batch8_export_endpoints`.
- `python -m unittest tests.test_pipeline_smoke`
  - passed with 25 tests, including Batch 7 anomaly, alert, API, export, and dashboard integration checks.
- Focused Batch 8 smoke tests
  - `test_batch8_api_endpoints` and `test_batch8_export_endpoints` passed.
- Full-suite caveat for this run
  - one full-suite execution encountered transient MySQL `1040 Too many connections`; rerun is recommended once DB connection pressure drops.
- `npm run build` in `dashboard/ui`
  - production build passed after adding `DashboardVaccination` and `DashboardOfflineOps`.
- `curl /api/export/health`, `curl /api/export/finance`, `curl /api/export/reproduction`
  - all export endpoints returned valid CSV payloads with headers.
- `npm run build` in `dashboard/ui`
  - production build passed after adding Plotly-backed Batch 6 dashboards.

### 17.2 Schema alignment correction captured
- `data_access/extract_farms.py` was aligned to the live `farms` schema.
- Resolved mismatch: expected `parish_id` and `farm_name` were not present in the current DB structure.
- Current query now maps `name AS farm_name` and uses verified existing fields.

### 17.3 Profiling baseline now implemented
- New reusable profiling module: `analysis/profiling.py`
- New CLI entrypoint: `orchestration/profile_core_tables.py`
- Output includes for each core table (`animals`, `events`, `farms`):
  - row counts
  - null counts and null rates
  - duplicate check by id
  - uniqueness metrics for key fields
  - freshness window (`min`, `max`, and `staleness_days`)

### 17.4 Profiling artifacts generated
- JSON: `outputs/profiling/core_table_profile_20260418T233858Z.json`
- Markdown: `outputs/profiling/core_table_profile_20260418T233858Z.md`

These artifacts are now the baseline evidence for `B1-09` and `B2-01` completion and should be used as reference input for `B2-02` quality scorecard implementation.