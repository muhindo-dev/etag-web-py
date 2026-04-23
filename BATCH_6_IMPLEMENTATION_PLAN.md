# Batch 6 Implementation Plan: Financial & Reproduction Analytics + Dashboard Expansion

**Created**: 19 April 2026
**Target Completion**: 26 April 2026
**Status**: Planned

---

## 1. Strategic Overview

### 1.1 Batch 5 → Batch 6 Evolution
**Batch 5 delivered:**
- Risk models (disease, mortality)
- Advanced anomaly detection
- Alert escalation/cooldown policies
- Executive reporting (PDF/Excel/JSON/Markdown)
- Scheduled orchestration with retention

**Batch 6 adds:**
- **Financial Analytics**: Profit/loss trends, expense analysis, cashflow forecasting
- **Reproduction Intelligence**: Pregnancy tracking, fertility metrics, breeding efficiency
- **Interactive Dashboard**: 3 new React pages (Health, Finance, Reproduction)
- **User Engagement**: Plotly charts, filtering, export capabilities

### 1.2 Business Value
| Track | Value Proposition |
|---|---|
| Financial Analytics | Measure farm profitability; optimize spend; forecast cash needs |
| Reproduction Intelligence | Manage breeding pipeline; monitor pregnancy health; maximize calving efficiency |
| Dashboard Pages | Empower farm managers to make data-driven decisions |
| Export & Filtering | Enable scenario analysis and comparative farm performance |

---

## 2. Data Architecture

### 2.1 Existing Tables (to be consumed by B6 modules)
```
transactions
├── id
├── farm_id
├── category (income, expense, transfer, etc.)
├── amount (signed: income > 0, expense < 0)
├── description
├── date
└── created_at

animals
├── id
├── farm_id
├── v_id (visual ID)
├── sex (Male, Female)
├── dob (date of birth)
├── type (species)
├── breed
├── status (active, culled, sold, dead, etc.)
└── [other attributes]

animals_pregnancies
├── id
├── animal_id
├── farm_id
├── conception_date
├── expected_calving_date
├── actual_calving_date
├── status (active, aborted, successful, etc.)
└── [outcome fields]

events
├── id
├── animal_id
├── farm_id
├── type (Milking, Service, Parturition, Abortion, etc.)
├── date
├── notes
└── [other fields]
```

### 2.2 New Output Artifacts
```
outputs/financial/
├── financial_report_20260419T120000Z.json
│   ├── period (start_date, end_date)
│   ├── summary (total_income, total_expense, net_profit)
│   ├── by_category (income breakdown, expense breakdown)
│   ├── trends (daily/weekly/monthly aggregates)
│   ├── farm_metrics (cost_per_liter, cost_per_animal, profitability_rank)
│   └── forecast (30-day income/expense projection)
└── [multiple timestamped files]

outputs/reproduction/
├── reproduction_report_20260419T120000Z.json
│   ├── period (start_date, end_date)
│   ├── summary (active_pregnancies, avg_calving_interval, fertility_score)
│   ├── pregnancy_status (pregnant_count, lactating_count, open_count, culled_count)
│   ├── pregnancies (list of active pregnancies with stage/due date)
│   ├── analytics (success_rate, abort_rate, avg_gestation, fertility_trend)
│   └── animals_by_status (reproductive status distribution by farm)
└── [multiple timestamped files]
```

### 2.3 New API Endpoints
```
GET /api/financial/summary
  Response: Financial report summary (income, expense, profitability by farm)

GET /api/financial/trends?days=30
  Response: Income/expense trends over specified period

GET /api/financial/export?format=csv
  Response: CSV file download of financial data

GET /api/reproduction/summary
  Response: Reproduction report summary (pregnancies, fertility, calving metrics)

GET /api/reproduction/pregnancies
  Response: List of active pregnancies by farm with status

GET /api/reproduction/export?format=csv
  Response: CSV file download of reproduction data
```

---

## 3. Module Implementation Guide

### 3.1 B6-01: Financial Analytics Module

#### File Structure
```
analysis/
  financial_analytics.py      [Main module]

orchestration/
  analyze_financial_metrics.py [CLI entrypoint]

outputs/
  financial/                   [Output artifacts storage]
```

#### Core Functions (financial_analytics.py)
```python
def get_transactions_data(farm_id=None, start_date=None, end_date=None):
    """Extract transaction data from DB, optionally filtered by farm/date range."""
    # Use _get_db_latest_date() for anchoring
    # Return: DataFrame with farm_id, date, category, amount, description

def compute_income_expense_breakdown(df):
    """Compute income and expense totals by category."""
    # Return: {income_by_category, expense_by_category, net_profit}

def compute_financial_trends(df, days=30):
    """Compute daily/weekly/monthly trends for income, expense, net profit."""
    # Return: {daily_trends, weekly_trends, monthly_trends}

def compute_farm_financial_metrics(df):
    """Compute per-farm profitability metrics: cost per liter, cost per animal, etc."""
    # Use dairy_production data (from features/daily_aggregates.py) to normalize
    # Return: {farm_metrics_dict, profitability_rank}

def forecast_cashflow(df, days_ahead=30):
    """Simple linear regression forecast of income/expense for next 30 days."""
    # Return: {forecasted_income, forecasted_expense, forecasted_net}

def generate_financial_report(days=90, include_forecast=True):
    """Orchestrator: assemble complete financial report."""
    # Returns: {period, summary, by_category, trends, farm_metrics, forecast}
    # Persists to outputs/financial/financial_report_*.json
```

#### CLI Entrypoint (analyze_financial_metrics.py)
```bash
# Generate financial report for last 90 days
python -m orchestration.analyze_financial_metrics --days 90

# Specific farm
python -m orchestration.analyze_financial_metrics --days 90 --farm_id 128
```

---

### 3.2 B6-02: Reproduction & Pregnancy Intelligence

#### File Structure
```
analysis/
  reproduction_analytics.py    [Main module]

orchestration/
  analyze_reproduction_metrics.py [CLI entrypoint]

outputs/
  reproduction/                [Output artifacts storage]
```

#### Core Functions (reproduction_analytics.py)
```python
def get_pregnancy_data(farm_id=None, start_date=None, end_date=None):
    """Extract pregnancy records from animals_pregnancies and animals tables."""
    # Return: DataFrame with animal_id, farm_id, conception_date, status, outcome

def compute_pregnancy_status_distribution(df):
    """Count animals by reproductive status: pregnant, lactating, open, culled."""
    # Use animals table status + pregnancy indicators from events
    # Return: {pregnant_count, lactating_count, open_count, culled_count}

def compute_pregnancy_analytics(df):
    """Compute success rate, abort rate, avg gestation time, etc."""
    # Return: {success_rate, abort_rate, complication_rate, avg_gestation_days}

def compute_calving_interval(df):
    """Compute average days between successive calvings per animal/farm/herd."""
    # Return: {avg_calving_interval, calving_interval_distribution}

def compute_fertility_score(df):
    """Score herd fertility: conception attempts per successful calving."""
    # Return: {herd_fertility_score, score_by_farm, fertility_trend}

def get_active_pregnancies(farm_id=None):
    """List current active pregnancies with stage and due date."""
    # Return: {pregnancy_list, stage_distribution}

def generate_reproduction_report(days=365, include_forecast=False):
    """Orchestrator: assemble complete reproduction report."""
    # Returns: {period, summary, pregnancy_status, pregnancies, analytics, animals_by_status}
    # Persists to outputs/reproduction/reproduction_report_*.json
```

#### CLI Entrypoint (analyze_reproduction_metrics.py)
```bash
# Generate reproduction report for last 365 days
python -m orchestration.analyze_reproduction_metrics --days 365

# Specific farm
python -m orchestration.analyze_reproduction_metrics --days 365 --farm_id 128
```

---

## 4. Dashboard Pages Implementation

### 4.1 B6-03: Health & Risk Overview Page

**File**: `dashboard/ui/src/components/DashboardHealth.jsx`

**Layout**:
```
┌─────────────────────────────────────────┐
│ HEALTH & RISK OVERVIEW                  │
├─────────────────────────────────────────┤
│ [Farm Filter] [District] [Date Range]   │
├─────────────────────────────────────────┤
│ [Disease Risk] [Mortality Risk] [Warnings] [Quality] │
├─────────────────────────────────────────┤
│ Risk Distribution (Chart)                │
├─────────────────────────────────────────┤
│ Top 10 Farms by Risk (Table)            │
├─────────────────────────────────────────┤
│ Early Warnings Timeline (Line Chart)     │
└─────────────────────────────────────────┘
```

**Data Sources**: Risk models (B5-01/B4-02), early warnings (B4-03), quality scorecard (B2-02)

**Endpoints Called**:
- GET /api/risk/disease
- GET /api/risk/mortality
- GET /api/warnings/early
- GET /api/quality

---

### 4.2 B6-04: Financial Performance Page

**File**: `dashboard/ui/src/components/DashboardFinance.jsx`

**Layout**:
```
┌─────────────────────────────────────────┐
│ FINANCIAL PERFORMANCE                   │
├─────────────────────────────────────────┤
│ [Farm Filter] [Month/Year] [Export CSV]  │
├─────────────────────────────────────────┤
│ [Revenue YTD] [Expense YTD] [Profit YTD] [Cost/L] │
├─────────────────────────────────────────┤
│ Revenue vs Expense Trend (Line Chart)   │
├─────────────────────────────────────────┤
│ Income Breakdown (Pie)  │ Expense Breakdown (Pie) │
├─────────────────────────────────────────┤
│ Top 10 Farms by Revenue (Bar Chart)     │
└─────────────────────────────────────────┘
```

**Data Sources**: B6-01 financial module

**Endpoints Called**:
- GET /api/financial/summary
- GET /api/financial/trends
- GET /api/financial/export

---

### 4.3 B6-05: Reproduction & Breeding Page

**File**: `dashboard/ui/src/components/DashboardReproduction.jsx`

**Layout**:
```
┌─────────────────────────────────────────┐
│ REPRODUCTION & BREEDING                 │
├─────────────────────────────────────────┤
│ [Farm Filter] [Species Filter] [Export CSV] │
├─────────────────────────────────────────┤
│ [Active Preg.] [Calv.Interval] [Fertility] [Efficiency] │
├─────────────────────────────────────────┤
│ Pregnancy Status (Donut)  │ Animals by Status (Bar) │
├─────────────────────────────────────────┤
│ Pregnancy Timeline (Line Chart)         │
├─────────────────────────────────────────┤
│ Calving Interval Distribution (Histogram) │
└─────────────────────────────────────────┘
```

**Data Sources**: B6-02 reproduction module

**Endpoints Called**:
- GET /api/reproduction/summary
- GET /api/reproduction/pregnancies
- GET /api/reproduction/export

---

## 5. Interactive Features Implementation (B6-06)

### 5.1 Charting Library Integration
- **Library Choice**: Plotly.js (or Chart.js as fallback)
- **Features**: Hover tooltips, zoom/pan, export as PNG
- **Implementation**: React wrapper components for each chart type

### 5.2 Filtering & Date Range Selection
- **Library**: React DatePicker
- **Features**: Start date, end date, preset ranges (Last 7 days, Last 30 days, YTD)
- **Sync**: All charts react to filter changes immediately

### 5.3 Export Functionality
- **Format**: CSV (also prepare for XLSX future)
- **Button Placement**: Top-right of each page
- **Endpoint**: GET /api/export/{type}?format=csv

### 5.4 Drill-Down Navigation
- **Pattern**: Click farm in top-10 table → Navigate to `/dashboard/farm/{farm_id}/detail`
- **Detail View**: Shows farm-specific health, finance, reproduction data

---

## 6. Testing Strategy (B6-07)

### 6.1 Unit Tests
```python
# test_financial_analytics.py
- test_transactions_extraction_valid_data()
- test_income_expense_breakdown_calculation()
- test_financial_trends_aggregation()
- test_farm_profitability_ranking()
- test_cashflow_forecast_bounds()

# test_reproduction_analytics.py
- test_pregnancy_data_extraction()
- test_pregnancy_status_distribution()
- test_calving_interval_calculation()
- test_fertility_score_computation()
- test_active_pregnancy_retrieval()
```

### 6.2 Integration Tests (test_pipeline_smoke.py expansions)
```python
- test_financial_module_generates_artifact()
- test_reproduction_module_generates_artifact()
- test_financial_api_endpoints()
- test_reproduction_api_endpoints()
- test_dashboard_health_page_renders()
- test_dashboard_finance_page_renders()
- test_dashboard_reproduction_page_renders()
- test_plotly_charts_render_without_error()
- test_export_csv_generation()
- test_dashboard_filtering_functionality()
- test_full_batch6_cycle_orchestration()
```

### 6.3 CLI Validation
```bash
# Functional testing
python -m orchestration.analyze_financial_metrics --days 90
python -m orchestration.analyze_reproduction_metrics --days 365

# Dashboard build validation
cd dashboard/ui && npm run build

# Regression suite
python -m unittest tests.test_pipeline_smoke
```

---

## 7. Execution Roadmap

### Phase 1: Domain Modules (Days 1-2)
- [ ] B6-01: Financial Analytics module (data extraction → report generation)
- [ ] B6-02: Reproduction Analytics module (pregnancy tracking → fertility scoring)
- [ ] Create API endpoints for both modules in `api/app.py`
- [ ] Validate CLI entrypoints: `analyze_financial_metrics` and `analyze_reproduction_metrics`

### Phase 2: Dashboard Pages (Days 2-3)
- [ ] B6-03: Health & Risk page (integrate existing risk/warning endpoints)
- [ ] B6-04: Financial Performance page (connect to B6-01 financial endpoints)
- [ ] B6-05: Reproduction & Breeding page (connect to B6-02 reproduction endpoints)
- [ ] Validate React build: `npm run build`

### Phase 3: Interactive Features (Day 4)
- [ ] B6-06: Add Plotly charts to all pages
- [ ] Add date range pickers and farm filters
- [ ] Implement export-to-CSV functionality
- [ ] Add drill-down navigation to farm detail views

### Phase 4: Testing & Documentation (Day 5)
- [ ] B6-07: Add 15+ new regression tests
- [ ] Update README.md with Batch 6 status
- [ ] Create BATCH_6_IMPLEMENTATION_SUMMARY.md
- [ ] Validate full orchestration cycle with B6 modules
- [ ] CLI command documentation

### Phase 5: Validation & Handoff (Day 6-7)
- [ ] End-to-end runtime validation
- [ ] Performance profiling (dashboard load times, API response times)
- [ ] Documentation review and final updates
- [ ] Mark Batch 6 as complete in IMPLEMENTATION_TASKS.md

---

## 8. Success Criteria

✅ B6-01 (Financial) and B6-02 (Reproduction) modules created and CLI-tested
✅ 3 new dashboard pages render correctly (`npm run build` passes)
✅ Plotly charts integrated and interactive
✅ Export-to-CSV working on all pages
✅ 19 regression tests passing (up from current 10)
✅ Batch 6 report generation, API delivery, export delivery, and dashboard build validation complete successfully
✅ All documentation updated (README, IMPLEMENTATION_TASKS, BATCH_6_IMPLEMENTATION_SUMMARY)

---

## 9. Database Consistency Note

**All B6 modules use**:
- `config/db.py` for connection (socket-first with TCP fallback)
- `_get_db_latest_date()` for date anchoring (NOT date.today())
- Database connection details from `/Applications/MAMP/htdocs/etag-web/.env` (as source of truth)

**Aligned values**:
- DB_HOST=localhost, DB_PORT=3306, DB_DATABASE=etag, DB_USERNAME=root, DB_PASSWORD=root
- DB_SOCKET=/Applications/MAMP/tmp/mysql/mysql.sock (primary), TCP fallback to 127.0.0.1:8889
