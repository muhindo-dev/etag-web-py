# Batch 7 Implementation Plan

Date: 19 April 2026
Status: Planned

## Theme
Preventive Health Intelligence and Offline Operations Observability

## Why This Batch
Batch 6 completed the core farm-performance expansion across health risk, finance, and reproduction. The strongest next opportunity in the live database is to move from outcome analytics into operational execution analytics.

This plan is driven by live database evidence:
- `farm_vaccination_records`: 9,564 rows
- `animal_offline_changes`: 23 rows with both `synced` and `failed` statuses
- `slaughter_records`: 37 rows
- `packaging_records`: 15 rows
- `label_printing_tasks`: 12 rows

Vaccination and offline sync analytics have the best combination of business value and real data volume for the next batch.

## Strategic Objective
Deliver analytics that answer two operational questions:
1. Are preventive-health campaigns reaching farms effectively?
2. Are offline-first mobile workflows syncing reliably enough for field operations?

## Execution Tracks

### Track A: Preventive Health Intelligence
Focus on vaccination analytics and campaign performance.

### Track B: Offline Operations Reliability
Focus on sync quality, queue failures, and stale field operations.

### Track C: Actionability and Delivery
Expose the new signals through dashboards, alerting, exports, and tests.

## Planned Tasks

| Batch ID | Focus | Deliverable |
|---|---|---|
| B7-01 | Vaccination analytics | Coverage, dose efficiency, campaign throughput module |
| B7-02 | Offline sync analytics | Reliability, queue age, failure pattern module |
| B7-03 | Operational anomaly signals | Preventive-health and sync-risk anomaly engine |
| B7-04 | Dashboard page | Preventive Health and Vaccination Coverage |
| B7-05 | Dashboard page | Offline Operations and Sync Reliability |
| B7-06 | Alerts | Campaign gap and sync failure escalation |
| B7-07 | Docs and tests | Regression expansion and handover |

## Proposed Deliverables

### B7-01
Files:
- `analysis/vaccination_analytics.py`
- `orchestration/analyze_vaccination_metrics.py`

Outputs:
- `outputs/vaccination/vaccination_report_*.json`
- `/api/vaccination/summary`
- `/api/vaccination/trends`
- `/api/export/vaccination`

Key metrics:
- doses administered
- animals vaccinated
- dose-to-animal ratio
- activity by farm and district
- campaign batch throughput
- low-coverage farm detection

### B7-02
Files:
- `analysis/offline_sync_analytics.py`
- `orchestration/analyze_offline_sync.py`

Outputs:
- `outputs/offline_sync/offline_sync_report_*.json`
- `/api/offline-sync/summary`
- `/api/offline-sync/failures`
- `/api/export/offline-sync`

Key metrics:
- synced vs failed vs pending counts
- queue aging
- failures by change type
- recurring error signatures
- stale queue detection

### B7-03
Files:
- `anomaly/preventive_ops.py`
- `orchestration/detect_preventive_ops_anomalies.py`

Outputs:
- `outputs/anomalies/preventive_ops_*.json`
- `/api/anomalies/preventive-ops`

Signals:
- low vaccination activity
- abnormal dose/animal ratios
- repeated sync failures
- stale pending offline changes

### B7-04
Frontend file:
- `dashboard/ui/src/components/DashboardVaccination.jsx`

Charts and widgets:
- vaccination trend line
- district/farm ranking bars
- campaign batch donut or pie chart
- low-coverage watchlist

### B7-05
Frontend file:
- `dashboard/ui/src/components/DashboardOfflineOps.jsx`

Charts and widgets:
- sync success vs failure trend
- queue age histogram
- failure-by-change-type bars
- latest failures table

### B7-06
Alerting additions:
- low-coverage warning
- repeated sync failure warning
- stale queue escalation

### B7-07
Test additions:
- vaccination module generation
- offline sync module generation
- vaccination API coverage
- offline sync API coverage
- preventive-ops anomaly coverage
- export endpoint coverage
- dashboard routing/source checks
- alert generation coverage

## Suggested Execution Order
1. B7-01 vaccination analytics module
2. B7-02 offline sync analytics module
3. B7-03 preventive-ops anomaly signals
4. B7-04 vaccination dashboard page
5. B7-05 offline operations dashboard page
6. B7-06 alerts and export polish
7. B7-07 docs and regression suite

## Design Notes
- Continue using `/Applications/MAMP/htdocs/etag-web/.env` as the DB connection source of truth.
- Keep all date windows anchored to the latest DB date where applicable.
- Prefer JSON artifacts and thin Flask endpoints, consistent with prior batches.
- Reuse the Plotly integration pattern introduced in Batch 6.
- Keep the batch narrow and operationally actionable; do not expand into low-volume traceability modeling until the operational signals above are in place.

## Success Criteria
- Vaccination and offline-sync modules generate valid reports from the live schema.
- New APIs and exports return usable dashboard data.
- Dashboard pages build and render through the reused React shell.
- Alerts identify real operational exceptions, not just descriptive summaries.
- Regression coverage expands without breaking existing Batch 4 through Batch 6 behavior.
