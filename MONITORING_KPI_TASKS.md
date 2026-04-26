# Monitoring KPI Rebuild Task Tracker

## Status Legend

1. `Pending`
2. `In Progress`
3. `Completed`

## Tasks

| ID | Status | Task | Details |
| --- | --- | --- | --- |
| MK-01 | Completed | Audit current monitoring code | Reviewed frontend, backend controller, DB schema, runtime tables, and live event types from the database. |
| MK-02 | Completed | Define normalized KPI catalog | Added canonical KPI metadata for sanitary and production KPI groups. |
| MK-03 | Completed | Add normalized KPI settings table | Added `farm_monitoring_kpi_settings` with per-farm per-KPI thresholds and enable state. |
| MK-04 | Completed | Add issue resolution table | Added `farm_monitoring_issue_resolutions` to record resolution notes and tracking resume dates. |
| MK-05 | Completed | Add migration for new monitoring config tables | Added and applied migration `0003_create_monitoring_kpi_config_tables`. |
| MK-06 | Completed | Refactor monitoring API to return KPI settings | Monitoring profile endpoints now return merged catalog plus stored KPI rows. |
| MK-07 | Completed | Add KPI catalog endpoint | Added `GET /api/monitoring/kpis` for UI and documentation consumers. |
| MK-08 | Completed | Add issue resolution endpoints | Added `GET /api/monitoring/resolutions` and `POST /api/monitoring/resolutions`. |
| MK-09 | Completed | Refactor evaluation engine to use KPI rows | KPI evaluation now reads enabled per-farm settings instead of relying on fixed threshold columns. |
| MK-10 | Completed | Add alert suppression from issue resolutions | Existing monitoring run flow now suppresses fresh alerts until `next_tracking_start_at`. |
| MK-11 | Completed | Rebuild `/monitoring` frontend page | Added grouped KPI cards, per-KPI toggles, threshold inputs, and resolution capture. |
| MK-12 | Completed | Add nightly snapshot runner | Added `python -m orchestration.run_midnight_monitoring` for midnight persistence jobs. |
| MK-13 | Completed | Write KPI rebuild implementation guide | Added `MONITORING_KPI_REBUILD_IMPLEMENTATION.md`. |
| MK-14 | Completed | Validate local API save and fetch flows | Saved KPI settings and resolution records through the API and read them back successfully. |
| MK-15 | Completed | Validate frontend production build | Rebuilt the Vite frontend successfully after monitoring page changes. |
| MK-16 | Completed | Add automated unit tests for KPI extraction | Added `tests/test_monitoring_controller.py` covering KPI extractor branches, suppression lookup, and resolution persistence; passed with `/Applications/MAMP/htdocs/etag-web-py/.venv/bin/python -m unittest tests.test_monitoring_controller`. |
| MK-17 | Completed | Add integration tests for monitoring UI | Added `tests/test_monitoring_integration.py` (16 tests via Flask test client) covering KPI catalog, list/get/upsert/deactivate profile, and resolution create/list/validation flows; passed with `python -m unittest tests.test_monitoring_integration`. |
| MK-18 | Completed | Wire midnight job into deployment scheduler | Added `deploy/install_cron.sh` (idempotent cron installer) and `orchestration/jobs.run_monitoring_snapshot()` wrapper; 11 tests in `tests/test_midnight_scheduler.py` passed (`bash -n` shell syntax, runner invocation, manifest persistence, error capture). |
| MK-19 | Pending | Review threshold defaults with stakeholders | Confirm farm operations, veterinary, and production teams agree on defaults. Human review required — cannot be automated. |
| MK-20 | Completed | Expand catalog for additional KPI groups | Added 9 new KPIs across 4 new groups: Reproduction Detail (pregnancy check, insemination, drying-off), Financial (offtake, purchase/intake), Data Quality (untagged animals, animals without recent events), Sync & Offline Ops (offline sync, batch operations). Added 2 new extractor branches to `_compute_kpi_actual`. Catalog is now 20 KPIs across 6 groups. 12 new tests added to `tests/test_monitoring_controller.py`; all 16 tests passed. |
| MK-21 | Completed | Add dual-result KPI runtime schema | Added migration `0004_add_dual_result_columns_to_monitoring_kpi_results` and model columns for `data_quality_status`, `kpi_status`, `combined_status`, and their messages. |
| MK-22 | Completed | Compute dual KPI results in evaluation engine | Updated `KpiResult` flow so each KPI returns data-quality result, KPI-threshold result, and combined result with explicit status/message fields. |
| MK-23 | Completed | Persist and expose three-result KPI payload | Monitoring run persistence now writes all three result types to `farm_monitoring_kpi_results`, and snapshot API responses include the fields for UI consumption. |
| MK-24 | Completed | Render 3-result snapshot KPI cards | Snapshot detail KPI cards now show Data Quality, KPI Result, and Combined status badges plus dedicated explanations for each result. |
| MK-25 | Completed | Publish dual-result implementation guide | Added `MONITORING_KPI_DUAL_RESULTS_IMPLEMENTATION.md` with schema plan, extraction mapping, KPI documentation, implementation tasks, and review cycle. |
