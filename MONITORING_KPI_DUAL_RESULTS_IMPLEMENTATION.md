# Monitoring KPI Dual-Results Implementation Guide

## Goal

Implement KPI tracking so each farm snapshot stores three explicit outcomes per KPI:

1. Data Quality Result: verifies whether the expected event volume was actually captured in the configured period.
2. KPI Result: evaluates performance using KPI polarity (`is_good`: Yes/No/Neutral) and threshold semantics.
3. Combined Result: final decision signal derived from both Data Quality and KPI Result.

This ensures KPI interpretation is never detached from source-data reliability.

## Core Design

## 1. Result Model Per KPI

For every evaluated KPI row in `farm_monitoring_kpi_results`:

1. `data_quality_status`: `pass`, `warning`, `breach`, `skipped`
2. `data_quality_message`: explanation for data-quality check
3. `kpi_status`: `pass`, `warning`, `breach`, `skipped`
4. `kpi_message`: explanation for KPI threshold interpretation
5. `combined_status`: final merged status
6. `status`: backward-compatible alias of combined status
7. `message`: combined explanation

## 2. Evaluation Semantics

### Data Quality Result

Data quality check answers: did we capture the expected count in the configured period?

Rule:

1. `actual >= minimum_count` -> `pass`
2. Slight shortfall within grace -> `warning`
3. Significant shortfall -> `breach`
4. Missing configuration or disabled KPI -> `skipped`

### KPI Result

KPI check applies polarity:

1. `is_good = Yes`: higher values are better, evaluated as minimum threshold.
2. `is_good = No`: higher values are worse, evaluated as maximum threshold.
3. `is_good = Neutral`: informational KPI, marked `pass` with explanatory message.

### Combined Result

Combined status takes the worst meaningful state between data-quality and KPI statuses.

Behavior:

1. If one side is `skipped`, the other side drives combined status.
2. If both are meaningful, higher severity wins (`breach > warning > pass`).
3. If data quality degrades, combined status degrades even if KPI result is pass.

## 3. Snapshot Card UX

Each KPI card in Snapshot Details now presents:

1. Data Quality badge + message
2. KPI Result badge + message
3. Combined badge + message

This makes trustworthiness and performance visible at the same time.

## Database Changes

## Runtime Table Alteration

Table: `farm_monitoring_kpi_results`

Added columns:

1. `combined_status` (`VARCHAR(20)`, indexed)
2. `data_quality_status` (`VARCHAR(20)`, indexed)
3. `data_quality_message` (`TEXT`)
4. `kpi_status` (`VARCHAR(20)`, indexed)
5. `kpi_message` (`TEXT`)

Migration:

1. `db/migrations/0004_add_dual_result_columns_to_monitoring_kpi_results.py`

## API and Controller Changes

Updated components:

1. `controllers/farm_monitoring_controller.py`
2. `db/models.py`
3. `dashboard/ui/src/components/DashboardMonitoringSnapshots.jsx`
4. `dashboard/ui/src/styles/DashboardMonitoring.css`

Behavior updates:

1. Evaluation now computes dual-result + combined-result fields per KPI.
2. Runtime persistence writes all fields to DB.
3. Snapshot run detail endpoint returns all fields transparently via model `to_dict()`.

## KPI Documentation (Current Catalog)

All KPIs below are configurable per farm with:

1. `is_enabled`
2. `period_days`
3. `minimum_count`
4. `is_good`

| KPI Code | Group | Indicator | Default Period | Default Threshold | Default Polarity | Data Source / Extraction |
| --- | --- | --- | --- | --- | --- | --- |
| `track_abortion_events` | Sanitary Events | event_count | 30 days | 1 | No | Count `events.type='Abortion'` |
| `track_disease_events` | Sanitary Events | event_count | 30 days | 1 | No | Count disease test rows and disease-tagged rows |
| `track_treatment_events` | Sanitary Events | event_count | 30 days | 1 | No | Count `Treatment` and `Batch Treatment` events |
| `track_mortality_events` | Sanitary Events | event_count | 30 days | 1 | No | Count `Slaughter`, `Mortality`, `Death` events |
| `track_vaccination_events` | Sanitary Events | event_count | 30 days | 1 | Yes | Count `Vaccination` events |
| `track_rollcall_events` | Sanitary Events | event_count | 30 days | 1 | Yes | Count `Roll call` events |
| `track_milk_production_events` | Production Events | event_count | 1 day | 5 | Yes | Count `Milking` events |
| `track_weighing_events` | Production Events | event_count | 30 days | 1 | Yes | Count `Weight check` events |
| `track_calving_events` | Production Events | event_count | 30 days | 1 | Yes | Count `Calving` events |
| `track_new_animal_events` | Production Events | registration_count | 30 days | 1 | Yes | Count animals created in period (`animals.created_at`) |
| `track_minimum_event_of_animal_in_period` | Production Events | avg_events_per_active_animal | 30 days | 1 | Yes | Total events in period / active animals |
| `track_pregnancy_check_events` | Reproduction Detail | event_count | 30 days | 1 | Yes | Count `Pregnancy check` events |
| `track_insemination_events` | Reproduction Detail | event_count | 30 days | 1 | Yes | Count `Service` events |
| `track_drying_off_events` | Reproduction Detail | event_count | 30 days | 0 | Neutral | No source event type yet (currently 0) |
| `track_offtake_events` | Financial | event_count | 30 days | 1 | Neutral | Count `Slaughter` events |
| `track_purchase_intake_events` | Financial | animal_count | 30 days | 1 | Neutral | Count purchased animals via `was_purchases` + `purchase_date` |
| `track_untagged_animals_count` | Data Quality | animal_count | N/A | 0 | No | Count active animals missing both `e_id` and `v_id` |
| `track_animals_without_recent_events` | Data Quality | animal_count | 30 days | 0 | No | Count active animals with no events in period |
| `track_offline_sync_events` | Sync & Offline Ops | event_count | 7 days | 0 | Neutral | No source event type yet (currently 0) |
| `track_batch_operations` | Sync & Offline Ops | event_count | 30 days | 1 | Yes | Count `Batch Treatment` events |

## Implementation Tasks and Status

| Task ID | Task | Status |
| --- | --- | --- |
| DR-01 | Add DB columns for dual and combined results | Completed |
| DR-02 | Extend KPI result dataclass and serializer | Completed |
| DR-03 | Implement data quality evaluation path | Completed |
| DR-04 | Implement KPI polarity evaluation path | Completed |
| DR-05 | Implement combined-result policy | Completed |
| DR-06 | Persist three-result payload in snapshots | Completed |
| DR-07 | Update snapshot KPI cards for three-result display | Completed |
| DR-08 | Validate migration + build | Completed |
| DR-09 | Stakeholder review of KPI thresholds and message wording | Pending |

## Review and Update Cycle

To keep KPI settings effective over time:

1. Run a monthly monitoring review with operations, veterinary, and management teams.
2. Review trendline of combined status and data-quality status separately.
3. Flag KPIs with repeated data-quality breaches; fix data capture before changing KPI thresholds.
4. Update `period_days`, `minimum_count`, and `is_good` only after reviewing at least one full cycle window.
5. Record approved changes in release notes and monitoring task tracker.

## Deployment and Validation Steps

1. Run migrations:
   1. `python -m db.runner migrate`
2. Rebuild frontend:
   1. `cd dashboard/ui && npm run build`
3. Execute a manual run:
   1. `POST /api/monitoring/live/run`
4. Open Snapshot History and confirm each KPI card shows all three outcomes.
5. Confirm DB rows include new dual-result columns for persisted KPI records.
