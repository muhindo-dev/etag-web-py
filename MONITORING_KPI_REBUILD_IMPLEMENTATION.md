# Monitoring KPI Rebuild Implementation Guide

## Objective

Rebuild farm monitoring at `/monitoring` so each farm has its own KPI tracking configuration, per-KPI enable or disable controls, historical midnight KPI snapshots, and issue-resolution records that can temporarily suppress repeated alerts until tracking resumes.

## Current State

The previous implementation stored many unrelated thresholds in one flat `farm_monitoring_profiles` row. That model could not represent:

1. Per-KPI enable or disable state.
2. Per-KPI period and threshold settings in a uniform way.
3. Per-KPI good or bad polarity.
4. Resolution records for specific issues.
5. Clean documentation and extraction rules per KPI.

The runtime history tables already existed and were reusable:

1. `farm_monitoring_runs`
2. `farm_monitoring_snapshots`
3. `farm_monitoring_kpi_results`
4. `farm_monitoring_alerts`

## Rebuilt Design

### Configuration Tables

The rebuilt design keeps `farm_monitoring_profiles` for farm-level enrollment metadata, then adds normalized per-KPI configuration.

#### `farm_monitoring_profiles`

Farm-level container for:

1. `farm_id`
2. `is_active`
3. `enrolled_by`
4. `notes`
5. Existing legacy columns retained for backward compatibility during transition

#### `farm_monitoring_kpi_settings`

One row per farm and KPI.

Key fields:

1. `farm_id`
2. `kpi_code`
3. `kpi_group`
4. `kpi_label`
5. `description`
6. `is_enabled`
7. `indicator_name`
8. `period_days`
9. `minimum_count`
10. `is_good`
11. `event_types_csv`
12. `extraction_rule`
13. `notes`

#### `farm_monitoring_issue_resolutions`

Resolution register for specific KPI issues.

Key fields:

1. `farm_id`
2. `kpi_code`
3. `snapshot_id`
4. `alert_id`
5. `issue_title`
6. `issue_details`
7. `resolution_note`
8. `resolution_status`
9. `resolved_by`
10. `resolved_at`
11. `next_tracking_start_at`

### Runtime Snapshot Tables

The midnight job and manual run flow both persist history using existing runtime tables:

1. `farm_monitoring_runs` stores one execution batch.
2. `farm_monitoring_snapshots` stores one summary row per farm per run.
3. `farm_monitoring_kpi_results` stores one result row per farm per KPI per run.
4. `farm_monitoring_alerts` stores materialized warning or breach alerts.

This already satisfies the requirement for an independent nightly historical record.

## KPI Catalog

The system now exposes a KPI catalog from the backend so the UI, docs, and validation all use the same source of truth.

### Sanitary Events

#### `track_abortion_events`

Description:
Tracks abortion events to surface reproductive health issues and herd stress signals.

Indicators:
1. Rolling event count in `period_days`

Data source:
1. `events.type = 'Abortion'`

Threshold interpretation:
1. `minimum_count` is the configured threshold value.
2. `is_good = No` means higher counts are bad and the threshold is treated as a maximum.
3. `is_good = Yes` means higher counts are good and the threshold is treated as a minimum.
4. `is_good = Neutral` means informational only.

Notes:
1. Default polarity is `No` because more abortion events are usually undesirable.

#### `track_disease_events`

Description:
Tracks disease-related activity to quantify disease pressure and intervention need.

Indicators:
1. Rolling disease event count in `period_days`

Data source:
1. `events.type = 'Disease test'`
2. `events.disease_id`
3. `events.disease_text`

Threshold interpretation:
1. Usually `is_good = No`.

Notes:
1. Extractor should count explicit disease-test rows and disease-tagged rows.

#### `track_treatment_events`

Description:
Tracks treatment workload and health incident response activity.

Indicators:
1. Rolling treatment event count

Data source:
1. `events.type = 'Treatment'`
2. `events.type = 'Batch Treatment'`

Threshold interpretation:
1. Commonly `is_good = No` when the KPI is used as disease burden proxy.
2. Can be set to `Yes` if stakeholders want to measure response activity instead.

#### `track_mortality_events`

Description:
Tracks mortality-like terminal loss events.

Indicators:
1. Rolling event count

Data source:
1. `events.type = 'Slaughter'`
2. `events.type = 'Home slaughter'`
3. Future support for explicit `Mortality` and `Death`

Threshold interpretation:
1. Usually `is_good = No`.

Notes:
1. Current data does not show a strong explicit mortality event type, so the implementation uses configured proxy event names.

#### `track_vaccination_events`

Description:
Tracks preventive-health campaign throughput.

Indicators:
1. Rolling vaccination event count

Data source:
1. `events.type = 'Vaccination'`

Threshold interpretation:
1. Usually `is_good = Yes` because more vaccination activity is desirable.

#### `track_rollcall_events`

Description:
Tracks roll call discipline and herd-check regularity.

Indicators:
1. Rolling roll-call event count

Data source:
1. `events.type = 'Roll call'`

Threshold interpretation:
1. Usually `is_good = Yes`.

### Production Events

#### `track_milk_production_events`

Description:
Tracks milking activity as the core dairy production record.

Indicators:
1. Rolling milking event count

Data source:
1. `events.type = 'Milking'`

Threshold interpretation:
1. Usually `is_good = Yes`.

#### `track_weighing_events`

Description:
Tracks animal weighing activity for growth and production monitoring.

Indicators:
1. Rolling weight-check event count

Data source:
1. `events.type = 'Weight check'`

Threshold interpretation:
1. Usually `is_good = Yes`.

#### `track_calving_events`

Description:
Tracks calving output in the monitoring period.

Indicators:
1. Rolling calving event count

Data source:
1. `events.type = 'Calving'`

Threshold interpretation:
1. Usually `is_good = Yes`.

#### `track_new_animal_events`

Description:
Tracks herd growth through animal registration rather than event rows.

Indicators:
1. New animal registrations in `period_days`

Data source:
1. `animals.created_at`

Threshold interpretation:
1. Usually `is_good = Yes`.

Notes:
1. This KPI is sourced from the animal register, not the events table.

#### `track_minimum_event_of_animal_in_period`

Description:
Tracks average event activity per active animal to identify dormant operational records.

Indicators:
1. `total_events_in_period / active_animals`

Data source:
1. `events.created_at`
2. `animals.status`

Threshold interpretation:
1. Usually `is_good = Yes`.

Notes:
1. This KPI is currently implemented as average events per active animal in the selected rolling window.

## Midnight Snapshot Design

### Required behavior

Every midnight, all active farms should be evaluated and the results persisted for historical analysis.

### Implemented approach

1. `orchestration.run_midnight_monitoring` calls `run_live_monitoring(run_mode='scheduled', trigger_source='midnight_job')`.
2. Each run creates a row in `farm_monitoring_runs`.
3. Each farm gets a row in `farm_monitoring_snapshots`.
4. Each KPI gets a row in `farm_monitoring_kpi_results`.
5. Each warning or breach can create a row in `farm_monitoring_alerts` unless a resolution suppresses it.

### Scheduler recommendation

Use cron on the deployment host:

```bash
0 0 * * * cd /path/to/etag-web-py && /path/to/.venv/bin/python -m orchestration.run_midnight_monitoring >> logs/monitoring_midnight.log 2>&1
```

## Issue Resolution Design

### Purpose

Provide a dedicated record that explains:

1. What issue was resolved
2. How it was resolved
3. When normal monitoring should resume for that KPI on that farm

### Suppression behavior

When a KPI has a resolution with `next_tracking_start_at` in the future:

1. KPI results are still stored in the snapshot history.
2. New alerts for that KPI are suppressed until the configured date.
3. The KPI result message records the suppression context.

## Source-Code and Database Alignment

### Verified event types from the live database

1. `Milking`
2. `Roll call`
3. `Batch Treatment`
4. `Treatment`
5. `Weight check`
6. `Vaccination`
7. `Slaughter`
8. `Calving`
9. `Abortion`
10. `Disease test`
11. `Pregnancy check`

### Verified event fields used by KPI extraction

1. `events.type`
2. `events.created_at`
3. `events.animal_id`
4. `events.vaccine_id`
5. `events.disease_id`
6. `events.disease_text`
7. `events.milk`
8. `events.weight`

### Verified animal fields used by KPI extraction

1. `animals.id`
2. `animals.status`
3. `animals.created_at`
4. `animals.e_id`
5. `animals.v_id`

## API Changes

### Existing endpoints retained

1. `GET /api/monitoring/farms`
2. `GET /api/monitoring/farms/<farm_id>`
3. `POST /api/monitoring/farms`
4. `DELETE /api/monitoring/farms/<farm_id>`
5. Monitoring live-run and history endpoints

### New endpoints

1. `GET /api/monitoring/kpis`
2. `GET /api/monitoring/resolutions`
3. `POST /api/monitoring/resolutions`

## Frontend Changes

The monitoring page is rebuilt to:

1. Load the KPI catalog from the backend.
2. Group KPIs by business section.
3. Show a per-KPI enable checkbox.
4. Show `period_days`, `minimum_count`, and `is_good` controls for each enabled KPI.
5. Show extraction source information for each KPI.
6. Support issue-resolution capture.
7. Show recent resolution history.

## Implementation Steps

1. Add normalized ORM models for KPI settings and issue resolutions.
2. Add migration `0003_create_monitoring_kpi_config_tables`.
3. Add a canonical KPI catalog in backend code.
4. Refactor monitoring controller to merge catalog metadata with stored farm settings.
5. Refactor evaluation engine to use enabled KPI rows instead of legacy flat columns.
6. Add issue-resolution persistence and suppression logic.
7. Add monitoring KPI catalog and resolution endpoints.
8. Rebuild the `/monitoring` UI around grouped KPI settings.
9. Add nightly monitoring entrypoint.
10. Validate save, fetch, build, and runtime behavior locally.

## Review and Governance

The KPI settings must be reviewed regularly.

Recommended cadence:

1. Weekly operations review for farms with active alerts.
2. Monthly KPI-threshold review with operations and veterinary stakeholders.
3. Quarterly catalog review to add or retire KPIs.
4. Periodic analysis of historical snapshots to tune thresholds using real farm behavior.

## Remaining Follow-Up

1. Add more KPI extractors if stakeholders expand the catalog.
2. Add explicit mortality event mapping if production data begins using a dedicated death event type.
3. Add richer resolution workflows such as ownership, attachments, and closure codes.
4. Add automated tests around KPI extraction and suppression behavior.
