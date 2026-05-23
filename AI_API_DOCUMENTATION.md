# U-LITS AI API Documentation

**Base URL (production):** `https://data.u-lits.com`  
**Base URL (local dev):** `http://localhost:5001`  
**Auth:** None (internal service — restrict at nginx level)  
**Response envelope:**
```json
{ "code": "1", "message": "Success", "data": { ... } }   // success
{ "code": "0", "message": "Error description",  "data": null }  // error
```

All endpoints under `/api/ai/`. All successful responses return HTTP 200 with `code=1`.

---

## Table of Contents

| # | Endpoint | Method | Purpose |
|---|----------|--------|---------|
| 1 | `/api/ai/drug-recommendation/<farm_id>` | GET | Fetch cached drug demand forecast |
| 2 | `/api/ai/drug-recommendation/<farm_id>/run` | POST | Train & return fresh drug forecast |
| 3 | `/api/ai/health-risk/<farm_id>` | GET | Fetch per-animal health risk scores |
| 4 | `/api/ai/health-risk/<farm_id>/run` | POST | Retrain disease-risk model |
| 5 | `/api/ai/drug-anomaly` | GET | Fetch drug usage anomaly signals |
| 6 | `/api/ai/drug-anomaly/run` | POST | Detect anomalies & save report |
| 7 | `/api/ai/survival/<farm_id>` | GET | Fetch survival analysis report |
| 8 | `/api/ai/survival/<farm_id>/run` | POST | Fit survival model & save report |
| 9 | `/api/ai/outbreak-risk` | GET | Fetch latest outbreak-risk report |
| 10 | `/api/ai/outbreak-risk/run` | POST | Run outbreak detection & save |
| 11 | `/api/ai/causal-effects/<farm_id>` | GET | Fetch causal treatment-effect estimates |
| 12 | `/api/ai/causal-effects/<farm_id>/run` | POST | Estimate causal effects & save |
| 13 | `/api/ai/drift-report` | GET | Fetch latest model drift report |
| 14 | `/api/ai/drift-report/run` | POST | Run drift monitoring & save |

---

## 1. Drug Demand Recommendation

### GET `/api/ai/drug-recommendation/<farm_id>`

Returns cached LightGBM demand forecasts per drug for a farm. Falls back to rolling-average when not enough data.

**Path params**
| Param | Type | Description |
|-------|------|-------------|
| `farm_id` | int | Numeric farm ID |

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `drug` | string | — | Filter to a single canonical drug name |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `farm_id` | int | Requested farm |
| `count` | int | Number of drugs returned |
| `generated_at` | ISO datetime | When the model was last trained |
| `model_version` | string | Identifier of the training run |
| `source` | string | `"cached"` or `"fresh_training"` |
| `recommendations` | array | Per-drug forecast objects (see below) |

**`recommendations[]` object**
| Field | Type | Description |
|-------|------|-------------|
| `drug_canonical` | string | Normalised drug name |
| `model_type` | string | `"lgbm"` or `"rolling_avg"` |
| `confidence_level` | string | `"high"` / `"medium"` / `"low"` |
| `months_of_history` | int | Training months available |
| `forecast_1m` / `_3m` / `_6m` | float | Event-count forecasts |
| `forecast_qty_1m` / `_3m` / `_6m` | float | Quantity (units) forecasts |
| `recommended_order_qty` | float | Point estimate for next order |
| `order_qty_lower` / `_upper` | float | 80% prediction interval |
| `mae_cv` | float | Mean absolute error (cross-validated) |
| `rmse_cv` | float | RMSE (cross-validated) |
| `last_use_month` | string | Last month drug was used (`YYYY-MM`) |
| `top_features` | array | `[{feature, importance}]` — top LightGBM features |

**Example**
```bash
curl https://data.u-lits.com/api/ai/drug-recommendation/186
curl https://data.u-lits.com/api/ai/drug-recommendation/186?drug=oxytetracycline
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No drug demand data found — run POST /run first |

---

### POST `/api/ai/drug-recommendation/<farm_id>/run`

Trains LightGBM models fresh (Optuna hyperparameter tuning, TimeSeriesSplit CV) and returns the result immediately. Takes 10–120 s depending on data volume.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `months_back` | int | 12 | Months of history to train on (6–60) |

**Response `data` fields** — same structure as GET, with `source: "fresh_training"`.

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/drug-recommendation/186/run \
  -H "Content-Type: application/json" \
  -d '{"months_back": 12}'
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 503 | 0 | Training module import failed |
| 500 | 0 | Training raised an exception |

---

## 2. Health Risk

### GET `/api/ai/health-risk/<farm_id>`

Returns per-animal disease-risk scores from the most recent trained model. Animals are filtered to the requested farm where `farm_id` is populated in the report.

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `min_risk` | float | 0.0 | Only return animals with risk ≥ this value (0–1) |
| `limit` | int | 100 | Max animals returned (ceiling 1000) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `farm_id` | int | Requested farm |
| `model_type` | string | e.g. `"RandomForest"` |
| `generated_at` | ISO datetime | Model training timestamp |
| `model_version` | string | Training run identifier |
| `cv_auc_mean` | float | Cross-validated AUC (0–1, higher is better) |
| `animals_scored` | int | Total animals scored globally |
| `high_risk_animals` | int | Animals with risk > 0.7 globally |
| `count` | int | Animals returned in this response |
| `per_animal_risk` | array | `[{animal_id, risk_score, risk_label, ...}]` |

**Example**
```bash
curl "https://data.u-lits.com/api/ai/health-risk/186?min_risk=0.6&limit=20"
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No health-risk model trained yet — run POST /run |
| 500 | 0 | Report file unreadable |

---

### POST `/api/ai/health-risk/<farm_id>/run`

Retrains the disease-risk model across all farms. This is a long-running operation (30–300 s). The `farm_id` path param is accepted but training is system-wide.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `days_back` | int | 365 | Days of event history to use (90–730) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `farm_id` | int | Echoed farm_id |
| `days_back` | int | Echoed days_back |
| `model_type` | string | Classifier used |
| `cv_auc_mean` | float | Validation AUC |
| `animals_scored` | int | Total scored |
| `high_risk_animals` | int | Animals risk > 0.7 |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/health-risk/186/run \
  -H "Content-Type: application/json" \
  -d '{"days_back": 365}'
```

---

## 3. Drug Anomaly Detection

### GET `/api/ai/drug-anomaly`

Returns the cached drug-usage anomaly report across all farms. Signals are sorted by severity and recency.

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `farm_id` | int | — | Filter signals to one farm |
| `severity` | string | — | Filter: `"high"` / `"medium"` / `"low"` |
| `limit` | int | 200 | Max signals returned |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `generated_at` | ISO datetime | Detection run timestamp |
| `months_analyzed` | int | Months of history scanned |
| `farms_processed` | int | Farms included |
| `total_signals` | int | Total anomalies detected |
| `high_severity` | int | High-severity signal count |
| `medium_severity` | int | Medium-severity count |
| `low_severity` | int | Low-severity count |
| `signals_returned` | int | Signals in this response |
| `signals` | array | Anomaly signal objects (see below) |

**`signals[]` object**
| Field | Type | Description |
|-------|------|-------------|
| `farm_id` | int | Farm where anomaly occurred |
| `drug_canonical` | string | Affected drug |
| `signal_type` | string | e.g. `"spike"`, `"sudden_stop"`, `"excess_use"` |
| `severity` | string | `"high"` / `"medium"` / `"low"` |
| `month` | string | Month of signal (`YYYY-MM`) |
| `z_score` | float | Deviation in standard deviations |
| `observed_qty` | float | Actual quantity used |
| `expected_qty` | float | Baseline expected quantity |
| `description` | string | Human-readable explanation |

**Example**
```bash
curl "https://data.u-lits.com/api/ai/drug-anomaly?severity=high"
curl "https://data.u-lits.com/api/ai/drug-anomaly?farm_id=186&limit=50"
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No anomaly data — run POST /run first |

---

### POST `/api/ai/drug-anomaly/run`

Detects drug-usage anomalies across all farms using statistical process control (z-score, CUSUM). Saves result and returns summary.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `months_back` | int | 12 | Months of history to scan (3–36) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `farms_processed` | int | Farms scanned |
| `total_signals` | int | Anomalies found |
| `high_severity` | int | High-severity count |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/drug-anomaly/run \
  -H "Content-Type: application/json" \
  -d '{"months_back": 12}'
```

---

## 4. Survival Analysis

### GET `/api/ai/survival/<farm_id>`

Returns survival analysis results for animals in a farm — Kaplan-Meier curves, Random Survival Forest concordance index, and covariate effects.

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `farm_id` | int | Requested farm |
| `generated_at` | ISO datetime | Model fit timestamp |
| `model_version` | string | Training run identifier |
| `n_animals_total` | int | Animals included in analysis |
| `n_deaths` | int | Confirmed deaths/exits |
| `n_censored` | int | Alive / censored animals |
| `median_follow_up_days` | float | Median observation period |
| `rsf_concordance_index` | float | Harrell's C-index (0.5–1.0) |
| `rsf_top_features` | array | `[{feature, importance}]` |
| `cox_covariates` | array | Cox model covariate estimates |
| `breed_curves` | object | KM survival curves per breed |
| `notes` | array | Warnings or fallback notices |

**Example**
```bash
curl https://data.u-lits.com/api/ai/survival/186
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No survival report for this farm — run POST /run |

---

### POST `/api/ai/survival/<farm_id>/run`

Fits Kaplan-Meier and Random Survival Forest models for the farm.

**Request body (JSON)** — empty body accepted, all params optional.
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `days_back` | int | 730 | Days of history to include (180–1095) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `farm_id` | int | Echoed farm |
| `n_animals` | int | Animals fitted |
| `n_deaths` | int | Events (deaths) |
| `rsf_concordance_index` | float | C-index |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/survival/186/run \
  -H "Content-Type: application/json" \
  -d '{}'
```

---

## 5. Outbreak Risk Detection

### GET `/api/ai/outbreak-risk`

Returns the latest outbreak-risk report covering district-level and farm-level alert scores.

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `district_id` | int | — | Filter district alerts to one district |
| `level` | string | — | Filter: `"critical"` / `"alert"` / `"warning"` / `"watch"` |
| `limit` | int | 50 | Max farm-level alerts returned |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `generated_at` | ISO datetime | Detection run timestamp |
| `overall_level` | string | Worst alert level: `critical` / `alert` / `warning` / `watch` / `none` |
| `total_district_alerts` | int | Districts with any alert |
| `total_farm_alerts` | int | Farms with any alert |
| `critical_count` | int | Critical-level alerts |
| `alert_count` | int | Alert-level count |
| `warning_count` | int | Warning-level count |
| `watch_count` | int | Watch-level count |
| `district_alerts` | array | District-level alert objects |
| `farm_alerts` | array | Farm-level alert objects (max `limit`) |
| `notes` | array | Processing notes / caveats |

**Alert object**
| Field | Type | Description |
|-------|------|-------------|
| `id` | int | District or farm ID |
| `name` | string | District or farm name |
| `level` | string | Alert severity |
| `score` | float | Risk score (0–1) |
| `disease` | string | Primary disease flagged |
| `case_count` | int | Recent case count |

**Example**
```bash
curl "https://data.u-lits.com/api/ai/outbreak-risk"
curl "https://data.u-lits.com/api/ai/outbreak-risk?level=critical"
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No outbreak report — run POST /run |

---

### POST `/api/ai/outbreak-risk/run`

Runs the outbreak detection algorithm across all districts and farms for a given time window.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `months_back` | int | 3 | Months of event history to scan (1–24) |
| `district_id` | int | — | Restrict to one district (optional) |
| `farm_id` | int | — | Restrict to one farm (optional) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `overall_level` | string | Worst level found |
| `total_district_alerts` | int | Districts flagged |
| `total_farm_alerts` | int | Farms flagged |
| `critical_count` | int | Critical alerts |
| `alert_count` | int | Alert-level count |
| `warning_count` | int | Warning count |
| `watch_count` | int | Watch count |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/outbreak-risk/run \
  -H "Content-Type: application/json" \
  -d '{"months_back": 3}'
```

---

## 6. Causal Effects

### GET `/api/ai/causal-effects/<farm_id>`

Returns AIPW (Augmented Inverse Probability Weighting) doubly-robust causal estimates of each drug's effect on animal health outcomes.

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `drug` | string | — | Filter to one canonical drug name |
| `min_ate` | float | — | Only return drugs where |ATE| ≥ this value |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `generated_at` | ISO datetime | Estimation run timestamp |
| `farm_id` | int | Requested farm |
| `months_back` | int | History window used |
| `n_drugs_analyzed` | int | Drugs with enough data for estimation |
| `n_drugs_skipped` | int | Drugs skipped (insufficient data) |
| `drug_effects` | array | Per-drug causal estimate objects |
| `notes` | array | Processing notes |

**`drug_effects[]` object**
| Field | Type | Description |
|-------|------|-------------|
| `drug_canonical` | string | Drug name |
| `ate` | float | Average Treatment Effect (AIPW doubly-robust) |
| `ate_lower` | float | 95% bootstrap CI lower bound |
| `ate_upper` | float | 95% bootstrap CI upper bound |
| `n_treated` | int | Animals that received the drug |
| `n_control` | int | Control group size |
| `propensity_mean` | float | Mean propensity score (clipped 0.05–0.95) |
| `outcome_metric` | string | Outcome measured (e.g. `"recovery_within_14d"`) |
| `significant` | bool | Whether 95% CI excludes zero |

**Example**
```bash
curl "https://data.u-lits.com/api/ai/causal-effects/186"
curl "https://data.u-lits.com/api/ai/causal-effects/186?drug=oxytetracycline"
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No causal effects report for this farm — run POST /run |

---

### POST `/api/ai/causal-effects/<farm_id>/run`

Estimates causal treatment effects using AIPW with a Random Forest propensity model and Ridge outcome model.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `months_back` | int | 12 | Months of history (1–36) |
| `drug` | string | — | Restrict estimation to one drug (optional) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `farm_id` | int | Echoed farm |
| `n_drugs_analyzed` | int | Drugs for which ATE was estimated |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/causal-effects/186/run \
  -H "Content-Type: application/json" \
  -d '{"months_back": 12}'
```

---

## 7. Model Drift Monitoring

### GET `/api/ai/drift-report`

Returns the most recent weekly model drift report — PSI (Population Stability Index) and KS test results comparing current feature distributions against a reference baseline.

**Query params**
| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `dataset` | string | — | Filter to one dataset: `drug_demand` / `cattle_health` / `spatial` |
| `level` | string | — | Filter by drift level: `significant` / `moderate` / `none` |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `generated_at` | ISO datetime | Report generation timestamp |
| `farm_id` | int or null | Farm scope (null = all farms) |
| `reference_window_start` | date | Start of reference baseline |
| `current_window_start` | date | Start of current comparison window |
| `reference_weeks` | int | Reference window width (default 8 weeks) |
| `current_days` | int | Current window width (default 7 days) |
| `overall_drift_level` | string | `"significant"` / `"moderate"` / `"none"` |
| `features_analyzed` | int | Total feature-level comparisons made |
| `significant_drifts` | int | Features with significant drift |
| `moderate_drifts` | int | Features with moderate drift |
| `evidently_used` | bool | Whether Evidently HTML report was generated |
| `notes` | array | Processing notes / warnings |
| `feature_drift` | array | Per-feature drift records |
| `top_drifting_features` | array | Top 10 drifting features sorted by PSI |

**`feature_drift[]` object**
| Field | Type | Description |
|-------|------|-------------|
| `dataset` | string | Source dataset |
| `feature` | string | Feature name |
| `psi` | float | Population Stability Index |
| `ks_stat` | float | KS statistic |
| `ks_pval` | float | KS p-value |
| `drift_level` | string | `"significant"` / `"moderate"` / `"none"` |
| `ref_mean` | float | Mean in reference window |
| `cur_mean` | float | Mean in current window |
| `ref_n` | int | Reference window sample size |
| `cur_n` | int | Current window sample size |

**PSI thresholds:** < 0.10 = none, 0.10–0.20 = moderate, > 0.20 = significant  
**KS p-value threshold:** < 0.05 = drift flagged

**Example**
```bash
curl "https://data.u-lits.com/api/ai/drift-report"
curl "https://data.u-lits.com/api/ai/drift-report?level=significant"
curl "https://data.u-lits.com/api/ai/drift-report?dataset=cattle_health"
```

**Errors**
| HTTP | `code` | Cause |
|------|--------|-------|
| 404 | 0 | No drift report — run POST /run first |

---

### POST `/api/ai/drift-report/run`

Runs the weekly drift monitoring job across all ML feature sets (drug demand, cattle health, spatial). Saves JSON report to `outputs/drift/`.

**Request body (JSON)**
| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `farm_id` | int | — | Restrict to one farm (optional) |

**Response `data` fields**
| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `"ok"` |
| `overall_drift_level` | string | Worst drift level found |
| `features_analyzed` | int | Features compared |
| `significant_drifts` | int | Significantly drifted features |
| `moderate_drifts` | int | Moderately drifted features |
| `evidently_used` | bool | Evidently HTML generated |
| `notes` | array | Processing notes |
| `saved_to` | string | Output filename |

**Example**
```bash
curl -X POST https://data.u-lits.com/api/ai/drift-report/run \
  -H "Content-Type: application/json" \
  -d '{}'

# Farm-scoped drift check
curl -X POST https://data.u-lits.com/api/ai/drift-report/run \
  -H "Content-Type: application/json" \
  -d '{"farm_id": 186}'
```

---

## Data Seeding (First-time setup)

GET endpoints return 404 until data has been generated at least once. Seed all outputs in order:

```bash
BASE=https://data.u-lits.com
FID=186

# 1. Drug demand
curl -X POST $BASE/api/ai/drug-recommendation/$FID/run -H "Content-Type: application/json" -d '{"months_back":12}'

# 2. Health risk (system-wide retrain, slow ~2 min)
curl -X POST $BASE/api/ai/health-risk/$FID/run -H "Content-Type: application/json" -d '{"days_back":365}'

# 3. Drug anomalies
curl -X POST $BASE/api/ai/drug-anomaly/run -H "Content-Type: application/json" -d '{"months_back":12}'

# 4. Survival analysis
curl -X POST $BASE/api/ai/survival/$FID/run -H "Content-Type: application/json" -d '{}'

# 5. Outbreak detection
curl -X POST $BASE/api/ai/outbreak-risk/run -H "Content-Type: application/json" -d '{"months_back":3}'

# 6. Causal effects
curl -X POST $BASE/api/ai/causal-effects/$FID/run -H "Content-Type: application/json" -d '{"months_back":12}'

# 7. Drift monitoring
curl -X POST $BASE/api/ai/drift-report/run -H "Content-Type: application/json" -d '{}'
```

---

## Recommended Scheduling

| Job | Frequency | Command |
|-----|-----------|---------|
| Drug demand retrain | Weekly (Mon 01:00) | `POST /api/ai/drug-recommendation/<farm_id>/run` |
| Health risk retrain | Weekly (Mon 02:00) | `POST /api/ai/health-risk/<farm_id>/run` |
| Drug anomaly scan | Daily (03:00) | `POST /api/ai/drug-anomaly/run` |
| Survival model | Monthly | `POST /api/ai/survival/<farm_id>/run` |
| Outbreak detection | Daily (04:00) | `POST /api/ai/outbreak-risk/run` |
| Causal effects | Monthly | `POST /api/ai/causal-effects/<farm_id>/run` |
| Drift monitoring | Weekly (Sun 23:00) | `POST /api/ai/drift-report/run` |

---

## Flutter Integration

The Flutter app uses `AppConfig.PYTHON_API_URL = "https://data.u-lits.com"`.

```dart
// Drug recommendations card in DrugRestockRequestScreen
final resp = await Dio().get(
  '${AppConfig.PYTHON_API_URL}/api/ai/drug-recommendation/$farmId',
  options: Options(receiveTimeout: const Duration(seconds: 15)),
);
final recs = (resp.data['data']['recommendations'] as List)
    .cast<Map<String, dynamic>>();

// Animal AI Health tab in AnimalScreen
await Future.wait([
  dio.get('/api/ai/health-risk/$farmId'),
  dio.get('/api/ai/survival/$farmId'),
  dio.get('/api/ai/drug-anomaly'),
]);
```

---

## Common Error Codes

| HTTP | `code` | Meaning |
|------|--------|---------|
| 200 | 1 | Success |
| 200 | 0 | Success response but data not available |
| 400 | 0 | Bad request (invalid JSON or params) |
| 404 | 0 | No data found — POST /run first |
| 500 | 0 | Internal error — check server logs |
| 503 | 0 | ML module import failed (missing package) |

---

## Output File Locations (VPS)

| Endpoint | Directory | File pattern |
|----------|-----------|--------------|
| drug-recommendation | `outputs/drug_demand/` | `drug_demand_<farm>_<ts>.json` |
| health-risk | `outputs/models/` | `disease_risk_v2_<ts>.json` |
| drug-anomaly | `outputs/anomaly/` | `drug_anomaly_<ts>.json` |
| survival | `outputs/survival/` | `survival_<farm>_<ts>.json` |
| outbreak-risk | `outputs/outbreak/` | `outbreak_report_<ts>.json` |
| causal-effects | `outputs/causal/` | `causal_effects_<farm>_<ts>.json` |
| drift-report | `outputs/drift/` | `drift_report_<ts>.json` |

All paths relative to `/var/www/etag-web-py/` on the VPS.

---

## Test All Endpoints

```bash
#!/usr/bin/env bash
# Quick smoke test — all 14 endpoints
FID=186
BASE=https://data.u-lits.com
pass=0; fail=0

run_test() {
  local label="$1" method="$2" url="$3" body="$4"
  if [ "$method" = "POST" ] && [ -n "$body" ]; then
    http_code=$(curl -s -o /tmp/ai_resp.json -w "%{http_code}" -X POST \
      -H "Content-Type: application/json" -d "$body" "$url")
  else
    http_code=$(curl -s -o /tmp/ai_resp.json -w "%{http_code}" "$url")
  fi
  code=$(python3 -c "import json; print(json.load(open('/tmp/ai_resp.json')).get('code','?'))" 2>/dev/null)
  [ "$http_code" = "200" ] && [ "$code" = "1" ] && { echo "PASS [$label]"; ((pass++)); } \
    || { echo "FAIL [$label] HTTP=$http_code code=$code"; ((fail++)); }
}

run_test "drug-recommendation GET"      GET  "$BASE/api/ai/drug-recommendation/$FID"
run_test "drug-recommendation/run POST" POST "$BASE/api/ai/drug-recommendation/$FID/run" '{"months_back":6}'
run_test "health-risk GET"              GET  "$BASE/api/ai/health-risk/$FID"
run_test "health-risk/run POST"         POST "$BASE/api/ai/health-risk/$FID/run"          '{"days_back":365}'
run_test "drug-anomaly GET"             GET  "$BASE/api/ai/drug-anomaly"
run_test "drug-anomaly/run POST"        POST "$BASE/api/ai/drug-anomaly/run"              '{}'
run_test "survival GET"                 GET  "$BASE/api/ai/survival/$FID"
run_test "survival/run POST"            POST "$BASE/api/ai/survival/$FID/run"             '{}'
run_test "outbreak-risk GET"            GET  "$BASE/api/ai/outbreak-risk"
run_test "outbreak-risk/run POST"       POST "$BASE/api/ai/outbreak-risk/run"             '{"months_back":3}'
run_test "causal-effects GET"           GET  "$BASE/api/ai/causal-effects/$FID"
run_test "causal-effects/run POST"      POST "$BASE/api/ai/causal-effects/$FID/run"       '{"months_back":12}'
run_test "drift-report GET"             GET  "$BASE/api/ai/drift-report"
run_test "drift-report/run POST"        POST "$BASE/api/ai/drift-report/run"              '{}'

echo "=== $pass PASS / $((pass+fail)) TOTAL ==="
```
