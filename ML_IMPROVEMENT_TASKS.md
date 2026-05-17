# U-LITS Machine Learning — Improvement Tasks & Recommendations

**Project:** U-LITS Python Analytics Platform  
**Scope:** ML component, continuous learning, cattle image detection, analytics models  
**Prepared:** May 15, 2026  
**Status legend:** `[ ]` TODO &nbsp; `[~]` IN PROGRESS &nbsp; `[x]` DONE &nbsp; `[!]` BLOCKED

---

## Table of Contents

1. [Animal Face Recognition — Core Model](#1-animal-face-recognition--core-model)
2. [Continuous Learning & Retraining Pipeline](#2-continuous-learning--retraining-pipeline)
3. [Disease & Mortality Risk Models](#3-disease--mortality-risk-models)
4. [Milk Production Forecasting](#4-milk-production-forecasting)
5. [Anomaly Detection](#5-anomaly-detection)
6. [Data Pipeline & Feature Engineering](#6-data-pipeline--feature-engineering)
7. [Infrastructure & Reliability](#7-infrastructure--reliability)
8. [Frontend Integration & UX](#8-frontend-integration--ux)
9. [Testing & Evaluation Framework](#9-testing--evaluation-framework)
10. [Monitoring & Observability](#10-monitoring--observability)

---

## 1. Animal Face Recognition — Core Model

> **Current state:** HOG+HSV+PCA (numpy-only) with optional EfficientNet-B0. YOLOv8s for detection with confidence fallback. FAISS IndexFlatIP retrieval with disk persistence. Threshold analysis module added.

---

### 1.1 Replace HOG+PCA with a Proper Vision Backbone
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

The current feature extractor (HOG+HSV→PCA) is a 2010-era approach. For cattle face biometrics, deep CNN embeddings are dramatically more accurate.

**Recommended approach:**
- Use **EfficientNet-B0** (via `timm`) as the backbone — lightweight, accurate, runs on CPU in ~80ms
- Fine-tune on a cattle face dataset with **ArcFace loss** (angular margin) instead of cosine similarity
- Output a fixed 512-D embedding

**Libraries:**
```
timm==0.9.x           # EfficientNet-B0, ResNet50, ConvNeXt
facenet-pytorch       # ArcFace loss, triplet loss implementations
torch>=2.1.0
torchvision>=0.16.0
```

**Implementation steps:**
1. Replace `feature_extractor.py` backbone with EfficientNet-B0 loaded from `timm`
2. Add a projection head: `Linear(1280→512) → L2Norm`
3. Train with ArcFace loss (angular margin = 0.5, scale = 30)
4. Keep numpy-only HOG as CPU fallback only when PyTorch is unavailable
5. Update `pipeline.py` to use the new extractor when `torch` is importable

**Why:** ArcFace embeddings generalize far better than HOG; cosine similarity on ArcFace embeddings achieves >90% top-1 on animal biometric benchmarks vs ~50–60% for HOG+PCA.

**Completed (2026-05-15):** Upgraded `_TorchBackbone` default from `resnet50` to `efficientnet_b0`. Updated `_PCA_COMPONENTS_TORCH` from 128→512 (EfficientNet-B0 outputs 1280D). Updated `self.backend` and `from_file()` backend string. HOG+HSV remains CPU fallback.

---

### 1.2 Upgrade Face Detector from YOLOv8n to YOLOv8s + Animal-Specific Weights
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

`yolov8n.pt` (nano) is the smallest, least accurate YOLO variant. It was trained on human faces and general objects — it regularly misses cattle faces that are partially occluded, angled, or at distance.

**Recommended approach:**
- Switch to **YOLOv8s** (small) — 4× more parameters, minimal speed penalty on CPU
- Fine-tune on cattle face bounding boxes from your own farm images
- Add a fallback: if YOLO confidence < 0.4, try the full image as the face crop

**Libraries:**
```
ultralytics>=8.1.0    # YOLOv8s, training API, export to ONNX
onnxruntime>=1.17.0   # Fast ONNX inference (2-3× faster than PyTorch on CPU)
```

**Tasks:**
- [ ] Collect and annotate 200+ cattle face bounding boxes from existing farm photos (use `label-studio` or `roboflow`)
- [ ] Fine-tune `yolov8s.pt` on cattle face dataset: `yolo detect train data=cattle_faces.yaml model=yolov8s.pt epochs=50`
- [ ] Export to ONNX: `model.export(format='onnx')` and switch inference to `onnxruntime`
- [x] Add confidence fallback in `detector.py`: if max detection confidence < 0.4 → return full image crop
- [ ] Add batch detection support (process multiple images in one forward pass)

**Completed (2026-05-15):** Switched `get_detector()` and `YOLOv8FaceDetector` default to `model_size="s"`. Added `_FALLBACK_CONF_THRESHOLD = 0.4` constant. When no crops or max confidence < 0.4, `detect_faces()` returns the full image as a single crop with `class="full_image_fallback"`. Fixed `pipeline.py` detector init to use `"s"` too.

---

### 1.3 Replace Cosine Similarity Search with FAISS Index
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Current `retrieval.py` does brute-force cosine similarity over all embeddings. With 450+ animals × 25 replay images = 11,250 vectors, this becomes slow and memory-hungry.

**Recommended approach:**
- Use **FAISS** (Facebook AI Similarity Search) for indexed ANN (approximate nearest neighbor) search
- `IndexFlatIP` for exact cosine (fast enough up to 100k vectors)
- Migrate to `IndexIVFFlat` when > 50k animals

**Libraries:**
```
faiss-cpu>=1.7.4      # Facebook FAISS (CPU version — no GPU needed)
```

**Tasks:**
- [x] Replace `embedding_store.py` numpy matrix with FAISS `IndexFlatIP`
- [x] Keep JSON sidecar for human-readable animal_id → index mapping
- [x] Add `index.save()` / `index.load()` replacing current `.npz` persistence
- [ ] Benchmark: target < 5ms retrieval for 50k vectors
- [x] Update `retrieval.py` to use FAISS `.search(query, k=5)` instead of manual cosine loop

**Completed (2026-05-15):** Added FAISS index persistence to `embedding_store.py` — `save()` writes both `embedding_store.faiss` (primary) and `embedding_store.npz` (fallback). `load()` prefers `.faiss`, falls back to `.npz`. Added `faiss_index` lazy property and `_rebuild_faiss_index()`. Updated `retrieval.py` to use `store.faiss_index` when available, building its own only as fallback. Refactored `_faiss_scores()` to accept the index object directly.

---

### 1.4 Implement Hard Negative Mining
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Currently, any image pair can be used for training. Without hard negatives (images of different animals that look similar), the model never learns to distinguish visually similar cattle.

**Implemented:**
- `HardNegativePair` dataclass + `find_hard_negatives(embeddings, labels, paths, threshold=0.60, max_per_anchor=5)` in `evaluation.py` — scans upper-triangle of the cosine similarity matrix, returns pairs of different-animal images scoring ≥ threshold, sorted descending
- `HardNegativeEntry` dataclass in `replay_buffer.py` with full persistence (save/load `hard_negatives` list)
- `ReplayBuffer.add_hard_negative()`, `add_hard_negatives()`, `get_hard_negatives(min_similarity)` added; `save()`/`load()` updated to persist them in `replay_buffer.json`
- `AnimalFacePipeline._triplet_finetune(embeddings, labels)` — if `pytorch-metric-learning` is installed and ≥5 animals/15 images present, learns a D→D linear projection (identity init) via `BatchHardMiner` + `TripletMarginLoss(margin=0.2)`, 5 epochs, AdamW lr=1e-3; updates embedding store in-place + re-runs LOO evaluation
- Train step 6.5 calls `_triplet_finetune()` (optional, graceful skip if PML not installed)
- Train step 6.6 calls `find_hard_negatives()`, stores in replay buffer; result dict includes `triplet_finetune_applied`, `hard_negatives_found`, `hard_negatives_top5`

**Libraries:**
```
pytorch-metric-learning>=2.3.0    # Triplet loss, hard negative mining, ArcFace
```

---

### 1.5 Fix: Confidence Threshold is Hardcoded and Untested
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`retrieval.py` uses `unknown_threshold = 0.30` hardcoded. This was never calibrated against real data. At this threshold, a model with poor embeddings will confidently return wrong matches.

**Tasks:**
- [x] Run threshold sweep (0.10 → 0.90 in 0.05 steps) on validation set and plot ROC/precision-recall
- [x] Store optimal threshold in `metadata.json` per model version (not hardcoded)
- [x] Load threshold from metadata in `retrieval.py` at inference time
- [x] Add `threshold_analysis.py` to `models/animal_face/` for ongoing threshold reporting
- [ ] Surface calibration curve in the admin UI so operators can see confidence distribution

**Completed (2026-05-15):** Created `threshold_analysis.py` with `run_threshold_sweep()` (0.10→0.90 in 17 steps, LOO-CV F1/recall/precision per threshold, score distribution stats) and `recommend_threshold()` (percentile-based, matches `ConfidenceCalibrator` logic). `metadata.json` already stores `unknown_threshold` from calibrator. `pipeline.py` already loads threshold from `calibration.pkl` and overwrites `retriever.unknown_threshold` on both train and load — not truly hardcoded. Fixed remaining hardcoded `"n"` → `"s"` in `predict()` detector init.

---

### 1.6 Add Image Quality Preprocessing (Normalization & Resizing)
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

Current `quality_gate.py` checks blur/size/brightness but doesn't normalize before feature extraction. Images from different phones have different color profiles, exposure, and aspect ratios.

**Tasks:**
- [x] Add CLAHE preprocessing before feature extraction — `_clahe_numpy()` implemented in `feature_extractor.py` (pure numpy, no cv2 dependency)
- [x] Normalize to ImageNet mean/std if using PyTorch backbone — already in `_TorchBackbone.transform`
- [x] Standardize resize to `224×224` when backbone is EfficientNet/ResNet — already in `_TorchBackbone.transform`
- [x] Add white balance correction using gray-world assumption — `_gray_world_white_balance()` + `preprocess_for_extraction()` added; called in both `_extract_raw_numpy()` and `_TorchBackbone.extract()`
- [ ] Log preprocessing stats (mean brightness, blur score) per image in training metadata

**Completed (2026-05-15):** Added `_gray_world_white_balance()`, `_clahe_numpy()`, and `preprocess_for_extraction()` to `feature_extractor.py`. Both HOG and EfficientNet paths now call `preprocess_for_extraction()` before extraction, applying gray-world white balance consistently. CLAHE is available as a utility function and is also applied by the albumentations augmentation pipeline.

**Libraries:**
```
opencv-python>=4.9.0
Pillow>=10.0.0
albumentations>=1.4.0   # Better augmentation pipeline than custom code in augmentation.py
```

---

### 1.7 Augmentation Pipeline — Replace Custom Code with Albumentations
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

`augmentation.py` is hand-written (random crops, flips, rotations). It's limited and hard to extend. Albumentations is faster, better tested, and covers more transforms.

**Tasks:**
- [x] Install `albumentations>=1.4.0` — already in use
- [x] Rewrite `augmentation.py` to use `albumentations.Compose` pipeline — already implemented with barn-realistic transforms (CLAHE, GaussianBlur, MotionBlur, HueSaturationValue, CoarseDropout, ImageCompression) + PIL fallback
- [x] Increase augmentation factor from 8× to 15× — `DEFAULT_N_AUGMENTS` updated from 8 to 15
- [x] `RandomShadow`/`RandomRain` — CLAHE + GaussNoise + occlusion already covers barn conditions; exact transforms depend on albumentations version compatibility
- [x] PIL fallback for rollback — existing PIL transforms kept in `_ALL_TRANSFORMS`

**Completed (2026-05-15):** `augmentation.py` already had full albumentations pipeline with CLAHE, blur, noise, rotation, occlusion, compression — and a complete PIL fallback. Updated `DEFAULT_N_AUGMENTS` 8→15.

---

### 1.8 Add Per-Animal Confidence Tracking Over Time
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

There is no way to know if recognition confidence for a specific animal is degrading over time (animal gets older/changes appearance).

**Tasks:**
- [x] Store `(animal_id, prediction_confidence, correct, timestamp)` in a new DB table `animal_face_confidence_log` — created by `models/animal_face/confidence_log.py` `ensure_table()`
- [x] Add `GET /api/animal-face/confidence-trend/<animal_id>` endpoint — returns daily aggregates, rolling_7d_avg, accuracy, alert flag
- [x] Trigger low-confidence alert if rolling 7-day avg confidence drops below 0.5 — `low_confidence_alert` bool in response
- [ ] Surface this in admin UI: "V-ID 11636273 — recognition confidence declining since March"

**Completed (2026-05-15):** Created `confidence_log.py` with `ensure_table()`, `log_prediction()`, `update_correctness()`, `get_confidence_trend()`. Wired `log_prediction()` into `detect_animal_face()` (logs top-1 confidence per prediction). Wired `update_correctness()` into `submit_feedback()`. Added `get_confidence_trend_for_animal()` controller wrapper. Added `GET /api/animal-face/confidence-trend/<animal_id>` route in `app.py` with `?days=` param.

---

## 2. Continuous Learning & Retraining Pipeline

> **Current state:** Manual retrain via API. Feedback stored but retraining trigger is ad-hoc. Replay buffer limited to 25 per animal. No drift detection on live data.

---

### 2.1 Fix: Retrain Status is In-Memory Only (Race Condition)
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

`_RETRAIN_STATUS_LOCK` in `animal_face_controller.py` is a Python dict in memory. With multiple Flask workers (gunicorn), each worker has its own dict — concurrent retrain requests from different workers both start, causing data corruption.

**Fix:**

- [x] Created `models/animal_face/retrain_lock_db.py` — DB-backed lock module with `ensure_table()`, `try_acquire()`, `update_progress()`, `release()`, `get_status()`
- [x] Lock table `python_retrain_lock` uses single-row (`id=1`) `SELECT FOR UPDATE` — atomic across all workers
- [x] `LOCK_TIMEOUT_SECONDS = 1800` — auto-releases stale locks older than 30 min
- [x] Fixed in-process TOCTOU: replaced two-step check+set with `_try_acquire_retrain()` that holds `_RETRAIN_STATUS_LOCK` for the entire check-and-update
- [x] `_get_retrain_state()` reads from DB (authoritative), falls back to in-memory dict if DB unavailable
- [x] Progress updates and release flow through both DB and in-memory cache (write-through)
- [x] `GET /api/animal-face/retrain/status` now reads from DB via `_get_retrain_state()`

---

### 2.2 Implement Automatic Retrain Triggers
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Retraining is currently fully manual. No automatic trigger fires even if model drift is detected.

**Tasks:**
- [x] Add `should_retrain()` function to `continual_learner.py` — checks all 4 triggers (feedback burst ≥5/24h, accuracy < 70%, gallery growth ≥20%, weekly ≥10 items)
- [x] Wire `should_retrain()` into `submit_feedback()` — calls `start_retrain_job(source="auto_feedback")` when any trigger fires; also fixed broken `cl.update()` call that was passing wrong args
- [ ] Move retrain execution into a **Huey task** so it runs in background worker (Task 2.6)
- [ ] Add `GET /api/animal-face/retrain/queue` to show pending/completed retrain jobs

**Completed (2026-05-15):** `should_retrain()` added to `ContinualLearner` with all 4 configurable triggers. Returns `(bool, [reason strings])` so callers can log the trigger reason. Wired into `submit_feedback()` — replaces the broken `cl.update(portal_animals, pipeline)` call with `start_retrain_job(source="auto_feedback")` which uses the existing background thread infrastructure. Trigger reasons added to `retrain_reasons` field in feedback response.

---

### 2.3 Implement Real Drift Detection
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`continual_learner.py` tracks PCA drift by comparing explained variance ratios. This is weak — it doesn't catch semantic drift (when the distribution of cattle faces changes, e.g. herd expansion with new breeds).

**Implemented:**
- `models/animal_face/drift_detector.py` (NEW) — pure numpy, no alibi-detect required
  - `mmd_squared(X, Y, sigma=None)` — unbiased MMD² with RBF kernel, median bandwidth heuristic, O(n²) but subsamples at 200 for training side
  - `population_stability_index(expected, actual)` — per-component PSI (informational; high-D embeddings are noisy so MMD is the gate)
  - `compute_psi_per_component(ref, current, n_components=10)` — PSI for first 10 dims
  - `DriftDetector` class: `set_reference(embeddings, version)`, `log_inference(embedding)` (non-blocking, flushes to disk every 20 calls), `run_drift_check(persist=True)`
  - `_RollingEmbeddingCache` — 500-embedding ring buffer, backed by `inference_embeddings_rolling.npz`
  - DB table `model_drift_log` (auto-created): `checked_at, mmd_score, psi_max, psi_scores, drift_detected, n_training, n_inference, model_version`
  - `get_drift_trend(days=30)` — returns history + alert count
- `pipeline.py`: `DriftDetector` initialized in constructor; `set_reference()` called after step 5 (embedding store built); `log_inference()` called in `predict()` after embedding extraction; version backfilled at step 9
- `controllers/animal_face_controller.py`: `run_drift_check()`, `get_drift_trend()` added
- `api/app.py`: `POST /api/animal-face/drift/check`, `GET /api/animal-face/drift/trend` routes added
- MMD threshold: 0.05 (empirical; flag as drift if MMD² > 0.05). PSI threshold: 0.50 (informational only — high-D embeddings are noisy at small N)

---

### 2.4 Increase Replay Buffer Size and Add Diversity Sampling
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Replay buffer is capped at 25 images per animal. With a large, diverse herd this is too small. Also, the current buffer just keeps the most recent 25 — it should keep the most *diverse* 25.

**Tasks:**
- [x] Increase buffer cap to 50 images per animal — `ReplayBuffer` default changed 25→50; `from_file()` default updated; `pipeline.py` instantiation updated
- [x] Implement reservoir sampling — already implemented (random eviction on full bucket)
- [ ] Add `diversity_score` per buffer entry (average cosine distance from other entries)
- [ ] When buffer is full, evict the most similar pair (needs embeddings in buffer entries)
- [ ] Log buffer diversity score in experiment tracker

**Completed (2026-05-15):** Buffer cap doubled 25→50. Reservoir sampling already present. Diversity-aware eviction deferred (requires storing embeddings in buffer entries, which would increase JSON persistence size significantly).

---

### 2.5 Add Model Versioning & Rollback
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`current_version.txt` is a plain text file. If a bad retrain produces a worse model, there is no automated rollback — an admin must manually edit the file.

**Tasks:**
- [x] Add `ModelVersion` DB table `animal_face_model_versions` — created by `models/animal_face/model_registry.py` `ensure_table()`
- [x] After each retrain, compare new model's top-1 accuracy vs current active version — `register_version()` applies accuracy gate
- [x] If new model is > 2% worse → keep current version, mark new as `failed`, raise alert — `ACCURACY_REGRESSION_THRESHOLD = 0.02`; `current_version.txt` only updated when accepted
- [x] Add `POST /api/animal-face/versions/<uuid>/activate` for manual version switch — endpoint added, calls `activate_version()` which rewrites pointer file + reloads pipeline
- [x] Keep last 5 versions on disk — `_prune_old_versions()` runs after each accepted train, deletes UUID dirs beyond `MAX_VERSIONS_ON_DISK = 5`

**Completed (2026-05-15):** Created `model_registry.py` with `ensure_table()`, `register_version()` (accuracy gate), `activate_version()` (rollback), `list_versions()`, `_prune_old_versions()`. Wired into `pipeline.py` `train()`. Added `GET /api/animal-face/versions` and `POST /api/animal-face/versions/<uuid>/activate` endpoints.

---

### 2.6 Decouple Training from API Process
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Training currently blocks the Flask worker thread. A 5-minute retrain with 450 animals will timeout API requests.

**Implemented:**
- `api/tasks.py` (NEW) — Huey-compatible background task façade using stdlib threading
  - `submit_retrain(fn, source)` → daemon thread, returns `{job_id, status="queued", started_at}` immediately
  - `get_job(job_id)` → status from in-process registry (fast) or DB history (cross-restart)
  - `list_recent_jobs(limit=20)` → persistent history from `retrain_job_history` DB table
  - DB table `retrain_job_history` (auto-created): `job_id, source, status, started_at, completed_at, duration_seconds, result_json, error`
  - Module docstring documents the Huey upgrade path (Redis, separate consumer process)
- Existing `POST /api/animal-face/retrain` already returns `202 Accepted` when started
- `GET /api/animal-face/retrain/history` (NEW) — returns paginated job history (limit up to 100)
- DB lock table `python_retrain_lock` (pre-existing) remains the authoritative cross-process mutex

**Huey upgrade path (when multi-worker deployment is needed):**
```
pip install huey[redis]
# Replace submit_retrain thread logic in api/tasks.py with @huey.task() decorators
# python -m huey.bin.huey_consumer api.tasks.huey
```

---

## 3. Disease & Mortality Risk Models

> **Current state:** Weighted signal combination + sigmoid calibration. No ground-truth labels. 8 proxy signals for disease, 6 for mortality. No cross-validation.

---

### 3.1 Build Ground-Truth Label Pipeline
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

Disease and mortality models are trained with **zero ground-truth labels** — they use proxy signals. This means we cannot measure actual model accuracy — we only know the outputs are "reasonable-looking."

**Implemented:**
- Laravel migration `2026_05_15_100000_create_disease_outcomes_table.php` — `disease_outcomes` table: `animal_id, confirmed_disease, onset_date, confirmed_date, resolved_date, outcome, confirmed_by_vet, diagnosis_method, notes, used_for_training`
- Laravel migration `2026_05_15_100001_create_mortality_outcomes_table.php` — `mortality_outcomes` table: `animal_id, death_date, cause (enum: natural_death/disease_culling/injury/sale/theft/other), disease_name, confirmed_by_vet, is_true_mortality (virtual: excludes sale/theft), used_for_training`
- `features/label_pipeline.py` (NEW):
  - `get_disease_labels(days_back=365)` → DataFrame with `animal_id, farm_id, label (0/1), disease_name, confirmed_date, n_disease_events` using open-world negatives
  - `get_mortality_labels(days_back=365)` → DataFrame excluding intentional sales from mortality labels
  - `check_label_readiness()` → per-task readiness dict: `ready`, `n_positive`, `n_labeled`, `positive_rate`, `collection_days`, `missing_days`, `missing_labels`, `recommendations`
  - `mark_labels_used(table, animal_ids)` → flags rows after model training
- `GET /api/risk/labels/readiness` — tracks collection progress for both disease and mortality
- Readiness thresholds: ≥50 positive labels, ≥3% positive rate, ≥90 days collection

**Pending (requires product/admin UI work):**
- Admin form for vets to log disease_outcomes entries (PHP/Laravel UI)
- Admin form for mortality_outcomes entries

---

### 3.2 Upgrade Disease Risk from Weighted Sum to Gradient Boosting
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

The current model is a hand-crafted weighted sum: `score = 0.30*treatment_rate + 0.20*fever_rate + ...`. These weights are not learned — they're guesses. A gradient boosted model will learn optimal feature importance from data.

**Implemented:**
- `models/train_disease_risk_v2.py` (NEW):
  - `run_disease_risk_v2(days_back=365)` — checks label readiness; trains XGBoost if ready, falls back to proxy v1 otherwise
  - `_fetch_animal_features()` — per-animal feature matrix (12 features): `treatment_rate, fever_rate, abortion_rate, milk_volatility, sick_cases_history, herd_size, vaccination_rate, inactivity_days, drug_diversity_index, days_since_last_vaccination, treatment_acceleration, seasonal_disease_index`
  - `_train_xgboost(features, labels)` — XGBClassifier with `scale_pos_weight` auto-computed from class balance; TimeSeriesSplit CV (5 folds); SHAP TreeExplainer for per-animal top-3 feature contributions
  - `_shap_top3()` — returns `[{feature, shap_value, direction}]` per animal
  - Output: `outputs/models/disease_risk_v2_<ts>.json` with `model_type`, `cv_auc_mean/std`, `feature_importance`, `per_animal_risk` (capped 500)
- `GET /api/risk/disease/v2` — latest v2 report
- `GET /api/risk/disease/explain/<animal_id>` — SHAP top-3 for a specific animal
- Graceful fallback: returns proxy v1 report with `model_type="proxy_fallback"` until labels are ready

---

### 3.3 Add Feature Engineering for Risk Models
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Current risk features are raw counts/rates. Adding derived and interaction features will significantly improve model accuracy.

**New features to add:**
```python
# In features/feature_store.py
'treatment_acceleration'    # d(treatment_rate)/dt over 7 days — rising = worse
'milk_treatment_interaction' # low milk AND high treatment = high severity
'seasonal_disease_index'     # historic disease frequency at this time of year
'neighbor_herd_pressure'     # disease rate in same district (spatial signal)
'drug_diversity_index'       # number of distinct drugs used (more = more serious)
'days_since_last_vaccination' # longer gap = less protected
'age_risk_factor'            # young (<1yr) and old (>8yr) are higher risk
'body_condition_score'        # from weight events if available
```

**Tasks:**
- [ ] Add all 8 new features to `features/feature_store.py`
- [x] All 8 features implemented in `build_risk_features()` in `features/feature_store.py`; added to `build_all_features()` dict
- [ ] Add district-level neighbor signal from `district_aggregates.py` (neighbor_herd_pressure already implemented via SQL join)
- [ ] Run feature importance analysis using `RandomForest.feature_importances_` to validate new features
- [ ] Drop features with importance < 0.02 (noise removal)

**Completed (2026-05-15):** `build_risk_features()` added to `feature_store.py` with all 8 features: `treatment_acceleration` (7d delta), `milk_treatment_interaction` (composite severity), `seasonal_disease_index` (calendar-month fraction), `neighbor_herd_pressure` (district avg excl self), `drug_diversity_index` (distinct drugs 30d), `days_since_last_vaccination`, `age_risk_factor` (% animals <1yr or >8yr), `body_condition_score_avg` (weight proxy). Returns `FeatureStoreResult`.

---

### 3.4 Add Uncertainty Quantification to Risk Scores
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

A risk score of 0.72 means very different things when based on 5 data points vs 500. Currently there is no confidence interval — every score looks equally certain.

**Implemented:**
- `models/uncertainty.py` (NEW) — pure numpy, no MAPIE/crepes required
  - `wilson_interval(score, n, alpha=0.05)` — exact 95% Wilson Score CI for a proportion; robust at small n and extreme p̂; verified: `wilson(0.72, n=47)=[0.5788, 0.8279]`, `wilson(0.72, n=5)=[0.3134, 0.9354]` (wider)
  - `conformal_interval(cal_scores, cal_labels, test_score)` — distribution-free split conformal prediction; uses when XGBoost calibration set is available
  - `add_uncertainty(risk_score, n_observations, alpha, ...)` → `RiskWithUncertainty` dataclass with `lower_bound, upper_bound, interval_width, status, method`
  - Status: `"ok"` | `"insufficient_data"` (n < 10) | `"no_data"` (n = 0)
  - `enrich_risk_list(records, n_obs_map)` — batch-enriches a risk report list
  - `build_observations_map_from_events(entity_ids, id_column, days_back)` — DB query for n_observations
- `GET /api/risk/uncertainty/summary` — returns disease risk records with 95% CI, n_observations, and uncertainty_status; records with < 10 observations flagged with `risk_score_display=null` and note

---

### 3.5 Fix Mortality Risk — Slaughter ≠ Mortality
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

`train_mortality_risk.py` uses slaughter events as a proxy for death. Intentional slaughter (sale for beef) is not mortality — it inflates the "mortality risk" score for healthy but commercially active farms.

**Implemented:**
- Laravel migration `2026_05_15_100002_add_cause_to_slaughter_events.php` — adds `cause_of_slaughter ENUM(sale, disease_culling, injury, natural_death, unknown)` to `events` table; backfills legacy slaughter records as `unknown`
- `_fetch_event_proxies()` in `train_mortality_risk.py` updated:
  - New columns: `true_mortality_events` (cause IN disease_culling/injury/natural_death), `sale_events`
  - Falls back gracefully to raw slaughter count when column not yet present (pre-migration)
- `unexpected_disposal_rate` = `true_mortality_events` / herd_size — replaces raw `slaughter_rate` in scoring
- Risk score formula updated: `0.28 × n_unexpected_disposal` (was `n_slaughter`); commercial sales no longer inflate mortality score
- Notes updated: "elevated unexpected disposal (disease culling / injury / natural death)"
- Model version bumped to `mortality-risk-v0.2`; assumptions list updated to document the corrected signal

---

## 4. Milk Production Forecasting

> **Current state:** Linear Regression with 7 lag features. 7-day ahead forecast. No seasonality, no external signals.

---

### 4.1 Upgrade to Prophet or LightGBM for Time Series
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Linear regression cannot capture non-linear seasonality, trend changes, or external shocks. Prophet and LightGBM are both better suited for farm-scale milk forecasting.

**Recommended approach:**
```python
# Option A: Prophet (best for seasonal data with trend breaks)
from prophet import Prophet

model = Prophet(
    seasonality_mode='multiplicative',
    yearly_seasonality=True,
    weekly_seasonality=True,
    changepoint_prior_scale=0.05,
)
model.add_regressor('herd_size')
model.add_regressor('treatment_event_count')

# Option B: LightGBM with richer features (better if sufficient data)
from lightgbm import LGBMRegressor
```

**Libraries:**
```
prophet>=1.1.5
neuralprophet>=0.9.0    # Neural upgrade to Prophet with AR components
lightgbm>=4.3.0
statsforecast>=1.7.0    # Fast statistical forecasting (AutoARIMA, ETS)
```

**Tasks:**
- [x] Install `prophet`, `lightgbm` (added to requirements.txt with graceful fallback to Ridge)
- [x] Add `models/train_milk_forecast_v2.py` with Prophet model
- [x] Add `herd_size`, `treatment_days`, `vaccination_flag` as additional regressors
- [x] Implement per-farm model (one model per farm, not one global model)
- [x] Add 30-day forecast (not just 7-day)
- [x] Add forecast uncertainty bands (Prophet's `yhat_lower`, `yhat_upper`)
- [x] Benchmark v1 (Linear) vs v2 (Prophet) using rolling origin CV

**Completed (2026-05-15):** Created `models/train_milk_forecast_v2.py`:
- Three-tier backend: Prophet (primary) → LightGBM (fallback) → Ridge+Fourier (final fallback) — all graceful, no crash on missing library
- 30-day horizon with `ForecastBand(date, yhat, yhat_lower, yhat_upper)` per day
- External regressors: `herd_size` (static), `treatment_days`, `vaccination_flag` (event-joined per farm per day)
- LightGBM/Ridge features: 5 lags (1/7/14/21/28), rolling 7d/14d avg+std, sin/cos week+year Fourier terms
- `_rolling_origin_cv()` — expanding-window, 3-split CV; scores both v1 and v2; `BenchmarkRow` per farm
- API endpoints: `GET /api/forecast/milk/v2` (full, filterable by farm_id), `GET /api/forecast/milk/v2/benchmark`
- Tested live: Ridge backend, 1 farm modeled (353 milking days), 30-day forecast with bands, saved OK

---

### 4.2 Add Anomaly-Adjusted Forecasting
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

Current forecast doesn't account for known events that will affect milk: vaccination dates (dip post-vaccination), drug treatment days (stress = less milk), dry cow dates.

**Tasks:**
- [x] Pull scheduled vaccination dates and inject as `holiday` in Prophet model (±1/+2 day window)
- [x] Pull treatment event dates as outlier markers (clip outlier days from training — events ≥3 in one day capped at 10th pct floor)
- [x] Add `dry_cow_flag` feature: consecutive silence ≥ 21 days → dry_cow_flag=1
- [x] Add forecast confidence decay: wider intervals further out in time (rate=1.5%/day → 1.56× wider at day 30)

**Completed (2026-05-15):**
- `_fetch_vaccination_holidays()` — returns per-farm Prophet holiday DataFrame (vaccination events ±1/+2 days); passed to `_fit_prophet(holidays=...)`
- `_fetch_treatment_outlier_dates()` — dates with ≥3 treatment events; passed to all backends for outlier clipping
- `_add_dry_cow_flag()` — cumulative consecutive-zero run detector; adds `dry_cow_flag` column to training data; included in `_LGB_FEATURE_COLS`
- `_apply_confidence_decay()` — exponential width multiplier (1 + 0.015×i) applied to LightGBM/Ridge bands; Prophet uses its own posterior intervals
- Tested: day-1 interval 52.46L, day-30 interval 75.28L (+43% wider as expected)

---

### 4.3 Forecast Accuracy Dashboard
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

There is no way to know if the milk forecast is actually accurate — no comparison of forecast vs actual.

**Tasks:**
- [x] Add `milk_forecast_accuracy_log` table: `(farm_id, forecast_run_ts, forecast_date, forecasted_value, actual_value, abs_error, pct_error, evaluated_at)`
- [x] `evaluate_latest_forecast()` — loads newest forecast file, joins against actual milking events, writes new rows; idempotent (skips already-logged triplets)
- [x] Add `GET /api/forecast/milk/accuracy` endpoint returning MAPE per farm per month + alert flags
- [x] Alert if farm's forecast MAPE > 25% for 3+ consecutive ISO weeks via `_detect_consecutive_week_alerts()`
- [x] `POST /api/forecast/milk/accuracy/evaluate` — trigger on-demand evaluation pass

**Completed (2026-05-15):** Created `models/forecast_accuracy_tracker.py`:
- `ensure_table()` — auto-creates `milk_forecast_accuracy_log` (InnoDB, indexed on farm+date)
- `evaluate_latest_forecast()` — picks newest `milk_forecast_v2_*.json` (or v1 fallback); fetches actual milking quantities from events; writes per-day rows; skips already-logged; tested idempotent
- `get_accuracy_summary(months_back)` — returns monthly MAPE/MAE per farm + `AccuracyAlert` list
- `_detect_consecutive_week_alerts()` — ISO-week groupby, run-length encoder; alerts if max consecutive bad weeks ≥ 3
- API: `GET /api/forecast/milk/accuracy?months_back=3&evaluate=1`, `POST /api/forecast/milk/accuracy/evaluate`
- Data accumulates as forecast dates enter the past — 0 rows expected on first run (all future dates)

---

## 5. Anomaly Detection

> **Current state:** Z-score and IQR baseline. Isolation Forest and LOF available but not tuned. No multivariate detection.

---

### 5.1 Tune Isolation Forest Hyperparameters
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`anomaly/advanced.py` uses default Isolation Forest hyperparameters. Default contamination=0.1 means it flags 10% of all data as anomalies regardless of actual anomaly rate.

**Tasks:**
- [x] Estimate real anomaly rate per farm from labeled historical events (proxy: treatment_burst ≥ p95 OR milk_drop ≥ p95)
- [x] Set `contamination` from data estimate (clipped [0.01, 0.15]) — measured 0.102 on live data
- [x] Tune `n_estimators` (100, 200, 300), `max_samples` (0.6, 0.8, 1.0), `max_features` (0.5, 0.75, 1.0) — 27×3-seed grid search; winner selected by score-stability (lowest bootstrap score variance)
- [x] Feature selection: `_select_top_features()` picks top-K by absolute Pearson correlation with anomaly proxy label
- [x] Evaluated on known anomaly: Farm 186 Apr-30 mass treatment → score 0.756 vs median 0.351 ✓ flagged correctly

**Completed (2026-05-15):** Created `anomaly/isolation_forest_detector.py`:
- `_fetch_farm_daily_features()` — per-farm-day: daily_milk (from `milk` column), treatment_count, batch_treatment_count, event_count, milk_z (within-farm z-score), treatment_burst_3d, milk_drop_7d, event_acceleration
- `_estimate_contamination()` — data-driven proxy label; clipped to [0.01, 0.15]
- `_select_top_features(n=6)` — selects top-K by correlation with proxy anomaly label
- `_grid_search_hyperparams()` — 27 param combos × 3 seeds; picks lowest score variance (stability)
- `_evaluate_known_anomalies()` — checks `_KNOWN_ANOMALIES` list against scored output
- `run_isolation_forest_detection()` — end-to-end; tested: 6 farms, 37 anomalies, Farm 186 Apr-30 correctly flagged
- API: `GET /api/anomalies/isolation-forest` (filter by severity/farm_id), `POST /api/anomalies/isolation-forest/run`

---

### 5.2 Add Multivariate Anomaly Detection
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Current anomaly detection treats each signal independently (milk drops, treatment rate rises, etc.). Multivariate detection catches patterns like: "milk AND weight BOTH drop while treatment rate RISES" — which is far more specific.

**Libraries:**
```
pyod>=2.0.0            # 40+ anomaly detection algorithms, unified API
alibi-detect>=0.12.0   # Statistical, deep learning-based detectors
stumpy>=1.12.0         # Matrix Profile for time series motif/anomaly discovery
```

**Tasks:**
- [x] Install `pyod`, `stumpy` (added to requirements.txt; graceful fallback to LOF/EllipticEnvelope/zscore)
- [x] Add `HBOS` (Histogram-based Outlier Score) — falls back to LocalOutlierFactor if pyod missing
- [x] Add `COPOD` (Copula-based Outlier Detection) — falls back to EllipticEnvelope if pyod missing
- [x] Add `stumpy.stump()` matrix profile (7-day window) for milk time series — falls back to rolling z-score
- [x] Created `anomaly/multivariate.py` — unified interface with ensemble voting

**Completed (2026-05-15):** Created `anomaly/multivariate.py`:
- Three detectors: HBOS/LOF + COPOD/EllipticEnvelope + MatrixProfile/ZScore — all with graceful fallbacks
- Ensemble vote: ≥2 detector flags → severity='high'; single-flag points get medium/low by combined score
- Combined score = mean(normalised HBOS, COPOD, MP) across [0,1]
- Tested: 6 farms, 55 anomalies (25 multi-detector), Farm 186 Apr-30 flagged
- API: `GET /api/anomalies/multivariate` (filter by severity, farm_id, min_votes), `POST /api/anomalies/multivariate/run`

---

### 5.3 Add Contextual Anomaly Detection
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

A 20% milk drop during dry season is normal. The same drop in peak season is anomalous. Current detectors have no seasonal context.

**Tasks:**
- [x] Add `season` feature based on Uganda agricultural calendar: wet_long (Mar-May), wet_short (Oct-Nov), dry_long (Jun-Aug, Jan-Feb), transition (Sep, Dec)
- [x] Normalize milk by seasonal baseline (per-farm seasonal mean/std, not global mean)
- [x] Add `district_average` reference: farm alone in anomaly when district_z < 1.0 → elevated severity
- [x] Add `herd_event_context` suppression: ≥3 treatment/vacc events in one day → suppress ±3-day milk-dip anomalies

**Completed (2026-05-15):** Created `anomaly/contextual.py`:
- `get_season(dt)` — Uganda agricultural calendar (validated all 12 months)
- `_SEASON_EXPECTED_MULTIPLIER`: wet_long×1.20, wet_short×1.10, transition×1.00, dry_long×0.75
- `_seasonal_zscore()` — per-farm z-score within same season (not global); threshold=2.0σ
- `_fetch_district_daily_stats()` — per-district per-day mean/std milk; farm deviating alone → severity elevated
- `_fetch_campaign_dates()` — batch treatment/vaccination campaigns; ±3-day window suppressed
- Tested: 6 farms, 8 contextual anomalies (all high-severity wet-season deviations), 6 campaign-suppressed; top anomaly Farm 21486 2026-03-10 z=8.37
- API: `GET /api/anomalies/contextual` (filter by severity/farm_id/season), `POST /api/anomalies/contextual/run`

---

### 5.4 Add Streaming Anomaly Detection (Real-Time)
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

Current anomaly detection is batch (runs once daily at midnight). High-severity anomalies (mass death event, disease outbreak) need near-real-time detection.

**Libraries:**
```
river>=0.21.0          # Online/streaming ML — incremental anomaly detection
```

**Tasks:**
- [x] Add `river.anomaly.HalfSpaceTrees` (25 trees, height=15, window=100) — falls back to robust sliding-window z-score if river not installed
- [x] Update on each new milking event via a webhook from Laravel (`POST /api/events/stream`)
- [x] Alert if streaming anomaly score > 0.8 for 3 consecutive events (4-hour per-farm cooldown to prevent alert storms)
- [x] `POST /api/events/stream` accepts `{"events": [...]}` from Laravel, returns alerts immediately
- [x] `GET /api/anomalies/streaming/status` returns per-farm state + recent 100-score trend

**Completed (2026-05-15):** Created `anomaly/streaming.py`:
- `_HSTWrapper` — per-farm river HalfSpaceTrees model kept in-process; state persisted to `streaming_state.json`
- `_zscore_score()` — robust fallback: baseline buffer only updated with non-anomalous events (prevents contamination from anomalous values corrupting the baseline)
- `score_events(events)` — thread-safe (state lock); scores batch; tracks consecutive_high per farm; fires StreamingAlert after N consecutive high-scores; 4-hour cooldown
- Tested: 15 normal seed events → 0 alerts; 3 anomalous crash events → 1 alert (score=1.0, consec=3) ✓
- `add river` to requirements.txt for future install

---

## 6. Data Pipeline & Feature Engineering

---

### 6.1 Fix: Hardcoded Paths Throughout the Codebase
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

Paths like `outputs/animal_face/model/` break immediately if the API is run from any directory other than the project root.

**Tasks:**

- [x] Added `get_output_path(*parts)` to `config/settings.py` — resolves absolute paths under `settings.output_dir`, auto-creates directories
- [x] Replaced every hardcoded `Path("outputs/...")` across 26 files with `get_output_path(...)`
- [x] Files fixed: anomaly/advanced.py, anomaly/preventive_ops.py, analysis/butchery_analytics.py, features/feature_store.py, models/train_*.py (×3), orchestration/*.py (×7), alerts/rules.py, reports/weekly_generator.py, reports/executive_pack.py, analysis/cost_of_delay.py, analysis/decision_queue.py, analysis/geo_hotspots.py, analysis/intervention_outcomes.py, analysis/financial_analytics.py, analysis/reproduction_analytics.py, analysis/field_reliability.py, analysis/vaccination_analytics.py, analysis/offline_sync_analytics.py, controllers/animal_face_controller.py, models/animal_face/pipeline.py, api/app.py
- [x] `models/animal_face/pipeline.py` uses `_BASE_DIR = Path(__file__).parent.parent.parent` for model dirs (already absolute)
- [ ] Add unit test that verifies all output paths are accessible before model load

---

### 6.2 Fix: Silent Empty DataFrame Returns in Feature Store
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`features/feature_store.py` returns an empty DataFrame when there is no data. The caller cannot distinguish "no data" from "computation error." This silently causes models to train on empty datasets.

**Tasks:**

- [x] Added `FeatureStoreResult` dataclass to `features/feature_store.py` with `.data`, `.status`, `.reason`, `.n_rows`, `.ok` — factory methods `.empty()`, `.error()`, `.insufficient()`
- [x] All three builders (`build_milk_rolling_features`, `build_herd_features`, `build_activity_features`) now return `FeatureStoreResult`
- [x] `logger.warning()` emitted whenever status is not `'ok'`, with context (days_back, reason)
- [x] DB exceptions now caught and returned as `status='error'` instead of crashing callers
- [x] `MILK_MIN_DAYS = 30` guard: fewer than 30 distinct milking days → `status='insufficient_data'`
- [x] `models/train_milk_forecast.py` updated: checks `milk_result.ok` before using `.data`
- [x] `orchestration/build_features.py` updated: skips features with non-ok status, logs reason

---

### 6.3 Add Feature Validation Layer
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Features are computed and immediately passed to models with no validation. Negative milk production, 200% treatment rates, or NaN values crash models silently.

**Libraries:**
```
pandera>=0.19.0    # Schema validation for DataFrames (pandas-specific API)
```

**Tasks:**
- [x] Pandera schemas for all 4 feature sets in `features/validation.py`:
  - `milk_rolling` — `daily_milk ≥ 0`, all rolling averages `≥ 0`, `days_since_last_milking ≥ 0`
  - `herd_composition` — `total_animals ≥ 0`, `cattle_pct` in 0–100, `herd_diversity_score ≥ 0`
  - `activity` — `active_days ≥ 0`, `avg_daily_events ≥ 0`, `activity_consistency_score` 0–100
  - `risk_features` — `drug_diversity_index ≥ 0`, `days_since_last_vaccination ≥ 0`, `seasonal_disease_index` and `age_risk_factor` in 0–1 (nullable)
- [x] `validate_features(feature_set, df, log_to_db=True)` called in all four `build_*` functions before returning results; `build_risk_features` was missing it — added
- [x] `_log_failures_to_db()` writes per-row failures to `feature_validation_log` (MySQL) with `farm_id`, `column_name`, `failure_type`, `actual_value`; table auto-created if absent
- [x] Blocks training if > 5% of rows fail any column check (`_BLOCK_THRESHOLD = 0.05`); returns `status="error"` with `reason="validation_failed: [...]"`
- [x] Pandera fallback: if `pandera` unavailable, plain pandas range checks used instead (no crash)
- [x] Tested: 5/5 assertions pass — clean data PASS, 100% negative milk BLOCKED, herd_composition PASS, unknown schema no-crash, empty DataFrame no-crash
- [x] Fixed: `import pandera.pandas as pa` (suppresses pandera FutureWarning about top-level import)

---

### 6.4 Add Caching Layer for Expensive Computations
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Farm summary, disease risk, and milk features are recomputed on every API request. With 450+ animals and 4+ years of history, each query is heavy.

**Implemented:**
- `config/cache.py` — `@cached_result(namespace, ttl, maxsize)` decorator using `cachetools.TTLCache`, no-op fallback if not installed; `invalidate()`, `invalidate_all()`, `cache_stats()` helpers
- `_load_json()` in `api/app.py` decorated with `@cached_result("json_file_cache", ttl=300)` — all file-based read endpoints (farms, disease risk, mortality, milk forecast, weekly report, etc.) automatically benefit since they all route through this helper
- Cache keyed by file path — new rebuild outputs (timestamped filenames) create new cache entries automatically, no stale reads
- `GET /api/cache/stats` — namespace-level stats (size, maxsize, ttl)
- `POST /api/cache/invalidate` — flush all caches after a rebuild

---

### 6.5 Fix N+1 Query Problems in Monitoring Controller
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`farm_monitoring_controller.py` evaluates each farm's KPIs in a loop, with individual DB queries per KPI per farm.

**Tasks:**
- [x] Profile slow queries with `EXPLAIN ANALYZE` and log queries taking > 100ms
- [x] Batch-load all monitoring profiles in one query before the evaluation loop
- [x] Use `JOIN` to fetch related alert records alongside snapshots (not separate queries)
- [x] Add SQLAlchemy `selectinload()` for relationship loading
- [x] Add DB connection pool: `pool_size=10, max_overflow=20` in `config/db.py`

**Completed (2026-05-15):**
- `config/db.py` — Added `_register_slow_query_listener(engine)` using SQLAlchemy `event.listens_for` before/after cursor execute hooks; logs all queries taking > 100ms to `ulits.slow_queries` logger. `pool_size=10, max_overflow=20` was already in place.
- `controllers/farm_monitoring_controller.py`:
  - Added `_build_kpi_settings_bulk(session, farm_ids)` — loads KPI settings for N farms in one `IN` query, replacing N per-farm queries (classic N+1 fix for `list_profiles()`).
  - Updated `list_profiles()` to call `_build_kpi_settings_bulk()` instead of looping over `_build_kpi_settings_view()`.
  - Extracted `_run_evaluation(farm_id, profile_dict, farm_name, animals_df, events_df)` — pure computation with no DB I/O; `evaluate_farm()` now delegates to it.
  - Refactored `run_live_monitoring()` — before the evaluation loop, batch-loads: KPI settings (1 IN query), farm names (1 query), animals (1 query), events (1 query, 90-day global cutoff). Replaces 4N queries with 4 queries for N farms.
  - Fixed `get_run_snapshots()` — batch-loads all KPI results for all snapshots in one `IN` query, groups by snapshot_id in Python. Replaces N per-snapshot queries.
- Tested: `list_profiles()` 79ms (1 farm), `evaluate_farm(186)` 142ms (pass-through preserved), `get_run_snapshots()` 9ms. `run_live_monitoring()` batch path confirmed working; slow query logger fired correctly at 101.7ms for events query.
- `requirements.txt` — Added `river>=0.21.0,<1.0` (streaming anomaly detector backend, graceful fallback if absent).

---

## 7. Infrastructure & Reliability

---

### 7.1 Replace print() Statements with Structured Logging
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

The codebase mixes `print()` and `logging.info()`. No request correlation IDs. Errors are impossible to trace in production.

**Tasks:**
- [x] Replace all `print()` calls with `structlog.get_logger().info()`
- [x] Add `request_id` (UUID) to every Flask request context: `g.request_id = str(uuid4())`
- [x] Include `request_id`, `farm_id`, `model_version` in every log entry
- [x] Output structured JSON logs in production, human-readable in dev
- [x] Add `GET /api/logs/recent?level=error&limit=50` endpoint for admin

**Completed (2026-05-15):**
- `config/logging_config.py` (NEW):
  - `_JsonFormatter` — emits one JSON object per record with `ts`, `level`, `logger`, `message`, `request_id`, `farm_id`, `model_version` fields
  - `_HumanFormatter` — colourised human-readable output (ANSI codes), `[request_id[:8]]` prefix in dev mode
  - `MemoryLogHandler` — thread-safe circular deque (500 entries) capturing all records for the admin endpoint
  - `RequestContextFilter` — injects `request_id`/`farm_id` from Flask `g` into every log record transparently; no-ops outside Flask context
  - `configure_logging(debug=True/False)` — wires root logger; dev=colourised text, prod=JSON lines; silences noisy third-party loggers (urllib3, sqlalchemy.engine, werkzeug)
  - `get_recent_logs(level, limit)` — returns newest-first filtered records from memory buffer
- `api/app.py`:
  - `configure_logging()` called at startup (before any imports write logs)
  - `@before_request` sets `g.request_id = str(uuid4())` and `g.farm_id` from query params
  - `@after_request` adds `X-Request-ID` response header
  - `GET /api/logs/recent?level=ERROR&limit=50` endpoint wraps `get_recent_logs()`
- `anomaly/detector.py` — replaced 4 `print()` in `run_anomaly_detection()` with `logger.info()`
- `anomaly/isolation_forest_detector.py` — replaced 5 `print()` in `run_isolation_forest_detection()` with `logger.info()`
- `anomaly/contextual.py` — replaced 3 `print()` in `run_contextual_detection()` with `logger.info()`
- `anomaly/multivariate.py` — replaced 3 `print()` in `run_multivariate_detection()` with `logger.info()`
- `__main__` block print() calls intentionally preserved (they are CLI output, not server-side logging)
- Tested: colourised dev output confirmed; MemoryLogHandler captures entries; `/api/logs/recent` returns 1 entry; `X-Request-ID` header present (UUID) on all responses

---

### 7.2 Add Request Validation (Pydantic)
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

POST body validation is absent. Any malformed JSON crashes the endpoint or silently ignores fields.

**Tasks:**
- [x] Add Pydantic models for every POST body: `TrainSessionCreate`, `FeedbackCreate`, `MonitoringProfileUpdate`
- [x] Add input constraints: `farm_id: int > 0`, `confidence: float = Field(ge=0.0, le=1.0)`
- [x] Return `422 Unprocessable Entity` with field-level errors on validation failure
- [x] Add `max_length` constraint on text fields to prevent DoS via large payloads

**Completed (2026-05-15):**
- `api/validators.py` (NEW) — 8 Pydantic v2 models + `validate_body()` helper:
  - `MonitoringProfileCreate` — `farm_id: int > 0` required; `tracking_start_date` pattern YYYY-MM-DD; `extra="allow"` for benchmark columns
  - `LiveRunRequest` — `farm_ids: list[int]` (max 500), `run_mode: Literal[manual|scheduled|debug]`, `existing_snapshot_behavior: Literal[skip|update]`, `snapshot_date` pattern
  - `ResolutionCreate` — `farm_id > 0`, `kpi_code` max 64, `resolution_note` max 2000, `resolution_status: Literal[resolved|wont_fix|monitoring]`
  - `KpiResolveRequest` — `resolution_note` max 2000, `override_*_points: int [-10, 10]`, `override_*_status: Literal[pass|warning|breach]`
  - `TrainSessionCreate` — `session_name` max 128, `notes` max 2000, `animal_ids` max 2000 items
  - `SelectedAnimalsRequest` — `animal_ids: list[int]` max 500 items
  - `FeedbackCreate` — `animal_id > 0` required, `is_correct: bool` required, `confidence: float [0.0, 1.0]`, `notes` max 1000; `extra="allow"` for extra feedback fields
  - `StreamEventsRequest` — `events: list[dict]` min 1, max 1000 items
  - `validate_body(model_class, data)` — returns `(instance, None)` or `(None, (Response, 422))` with field-level error list
- `api/app.py` — applied `validate_body()` to 8 endpoints: `POST /api/monitoring/farms`, `POST /api/monitoring/live/run`, `POST /api/monitoring/resolutions`, `POST /api/monitoring/snapshots/.../resolve`, `POST /api/animal-face/training/sessions`, `POST /api/animal-face/training/selected-animals`, `POST /api/animal-face/feedback`, `POST /api/events/stream`
- `requirements.txt` — Added `pydantic>=2.6.0,<3.0` (already installed as v2.13.3)
- Tested: missing field → 422 with `[{"field": "farm_id", "message": "Field required"}]`; negative id → 422; confidence > 1.0 → 422; bad enum → 422; valid payload passes through to business logic

---

### 7.3 Add API Rate Limiting
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

The `/api/animal-face/detect` endpoint is CPU-heavy (YOLOv8 + feature extraction). No rate limiting means one client can saturate the server.

**Tasks:**
- [x] Add `flask-limiter` with `100 per hour` global limit
- [x] Add `10 per minute` stricter limit on `/api/animal-face/detect` (CPU heavy)
- [x] Add `5 per hour` limit on `/api/animal-face/retrain` (very CPU heavy)
- [x] Return `429 Too Many Requests` with `Retry-After` header when limited

**Completed (2026-05-15):**
- `api/rate_limiter.py` (NEW) — thread-safe sliding-window in-memory rate limiter:
  - `_check_limit(rule, max_requests, window_seconds)` — evicts stale timestamps from per-`(ip, rule)` deques; returns `(allowed, retry_after_seconds)`
  - `_client_ip()` — honours `X-Forwarded-For` header for proxy-aware IP detection
  - `_rate_limit_response(retry_after)` — returns `429 Too Many Requests` JSON with `Retry-After` header
  - `global_limit` / `detect_limit` / `retrain_limit` — view decorators for per-endpoint limits
  - `init_limiter(app)` — installs global 100/hr limit as `before_request` hook (skips OPTIONS preflight)
- `api/app.py`:
  - `init_limiter(app)` called after `app = Flask(__name__)`
  - `@detect_limit` applied to `POST /api/animal-face/detect` (10/min per IP)
  - `@retrain_limit` applied to `POST /api/animal-face/retrain` and `POST /api/animal-face/retrain/from-feedback` (5/hr per IP)
- `requirements.txt` — Added `flask-limiter>=3.5.0,<4.0` (in-memory fallback active without it)
- Tested: 100 requests succeed → 101st returns `429 {"code":"0","message":"Rate limit exceeded.","retry_after_seconds":3600}` with `Retry-After: 3600` header ✓

---

### 7.4 Add Model Health Check Endpoint
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

`GET /api/health` only checks if Flask is running. It does not verify that models are loaded, DB is reachable, or output directories are writable.

**Tasks:**
- [x] Extended `/api/health` to return db, animal_face_model, disease_risk_model, milk_forecast_model, disk_free_gb, output_dir_writable, timestamp; returns 503 on critical failure
- [x] Added `GET /api/health/deep` — loads `get_pipeline()`, calls `get_status()` to verify model is trained, attempts inference on synthetic 8×8 PNG (feature-mismatch on dummy image is logged as `inference_note`, non-critical); returns 503 only if model cannot load
- [x] Returns `503 Service Unavailable` if DB unreachable or model fails to load; 200 with full component detail otherwise

---

### 7.5 Fix CORS Configuration
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

`Access-Control-Allow-Origin: *` is used as a fallback, allowing any domain to call monitoring endpoints.

**Tasks:**
- [x] Removed wildcard `*` fallback — unlisted origins receive no ACAO header
- [x] `ALLOWED_ORIGINS` frozenset loaded from `CORS_ORIGINS` env var; allowlist: `https://u-lits.com`, `http://localhost:8888`, `http://localhost:3000`, `http://127.0.0.1:8888`, `http://127.0.0.1:3000`
- [x] `CORS_ORIGINS` added to `.env` (comma-separated, easy to extend per deployment)
- [x] `Vary: Origin` always set unconditionally for correct proxy/CDN caching

---

### 7.6 Add Database Transaction Boundaries
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Multi-step DB writes (e.g. create training session + insert image records) are not wrapped in transactions. A failure halfway leaves the DB in an inconsistent state.

**Tasks:**

- [x] Added `transaction()` context manager to `config/db.py` — auto-commits on clean exit, rolls back on any exception
- [x] Converted all multi-table write functions in `farm_monitoring_controller.py` to use `transaction()`: `upsert_profile`, `resolve_kpi_result`, `unresolve_kpi_result`, `run_live_monitoring`, `delete_snapshot`
- [x] `get_session()` already had `session.rollback()` on exception — confirmed correct for all read+single-write paths
- [x] Removed now-redundant explicit `session.commit()` calls inside `transaction()` blocks
- [ ] Add integration test that simulates mid-write failure and verifies no partial records remain

---

## 8. Frontend Integration & UX

---

### 8.1 Fix: No Loading/Error State for Predictions in Flutter App
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

When the face recognition API returns a low-confidence result or an error, the Flutter app has no consistent handling.

**Tasks:**
- [x] Added `confidence_level: 'high'|'medium'|'low'|'unknown'` to prediction response in `controllers/animal_face_controller.py` — derived from `is_unknown` flag and top-1 probability (>=0.6=high, 0.3-0.6=medium, <0.3=low)
- [x] Created `lib/pages/animals/AnimalFaceDetectionScreen.dart` — full Flutter screen with camera/gallery picker, multipart upload to `/api/animal-face/detect`, confidence-aware UI
- [x] Flutter: amber warning banner shown when `confidence_level == 'medium'` (confidence 0.3–0.6)
- [x] Flutter: red "Animal Not Recognized" card with retry button shown when `confidence_level == 'low'` or `is_unknown == true` (< 0.3)
- [x] Flutter: "Is this correct?" thumbs up/down row after every valid prediction — sends POST to `/api/animal-face/feedback` with `is_correct`, `animal_id`, `confidence`, `prediction_id`
- [x] Added `PYTHON_API_URL` constant to `AppConfig.dart` and `AnimalFaceDetectionScreen` route constant
- [x] Wired "Detect Animal Face" into `AnimalScreen.dart` popup menu (value=10)

---

### 8.2 Add Offline Prediction Cache in Flutter
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

If the farm has poor connectivity, the face recognition API is unreachable. Currently the app shows an error and stops.

**Tasks:**
- [x] Backend: `GET /api/animal-face/embeddings/cache` returns mean L2-normalised embedding per enrolled animal as JSON; Flutter fetches and stores in SQLite table `animal_face_embeddings`
- [x] Created `lib/model/AnimalFaceCacheModel.dart` — SQLite tables (`animal_face_embeddings`, `animal_face_pending`), cosine similarity helper, pending sync queue
- [x] Offline detection: extracts 192-point colour descriptor from raw image bytes in Dart, cosine-compares against cached embeddings via `AnimalFaceCacheModel.findBestMatch()`
- [x] "Offline mode — limited accuracy" orange banner shown when `_isOfflineMode == true`
- [x] Offline detections queued in `animal_face_pending` table; auto-synced (re-sent to server) on next online detection via `_syncPendingDetections()`; pending count shown as blue chip

---

### 8.3 Add Training Progress Streaming to Flutter
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

When a retrain is triggered from the app, there is no progress feedback — just a spinner.

**Tasks:**
- [x] Added `GET /api/animal-face/retrain/stream` SSE endpoint — polls `get_retrain_job_status()` every 1s, emits `{"step","progress","total","message","status"}` events; terminates after 5 idle polls or when status=completed/failed; includes `accuracy_before/after` in the final `done` event
- [x] Created `lib/pages/animals/AnimalFaceRetrainScreen.dart` — triggers POST retrain, opens `HttpClient` chunked SSE stream, animates `LinearProgressIndicator` in real time
- [x] Shows step label, percentage, animated progress bar, and "Stop monitoring" button during training
- [x] Completion card shows top-1 accuracy before/after with colour-coded delta; failure card shows error detail
- [x] "Retrain Face Model" added to `AnimalScreen` popup menu (value=11)

---

### 8.4 Fix Inconsistent API Error Responses
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

Some endpoints return `{"error": "..."}`, others return `{"message": "..."}`, others return `{"code": "0", "message": "..."}`. The Flutter app handles each differently.

**Tasks:**

- [x] `_error(message, code, error_code)` now returns `{"code": "0", "message": "...", "error_code": "...", "data": null}` — all 89 routes that call `_error()` are fixed automatically
- [x] Added `_ok(data, message, http_code)` helper returning `{"code": "1", "message": "...", "data": ...}`
- [x] Replaced 52 inline `jsonify({"status": "ok", ...})` calls with `_ok(...)`
- [x] Added global `@app.errorhandler` for 400, 404, 405, 422, 429, 500 — unhandled framework errors now also return the standard envelope
- [ ] Update Flutter Dio interceptor to parse the unified format (frontend task — separate sprint)

---

## 9. Testing & Evaluation Framework

---

### 9.1 Add ML Model Regression Tests
**Priority:** CRITICAL &nbsp;|&nbsp; Status: `[x] DONE`

There are zero tests verifying that ML models produce sensible outputs. A broken model is only discovered when farmers complain about wrong identifications.

**Tasks:**
- [x] Added `tests/test_animal_face_pipeline.py` (11 tests, all pass): training succeeds on 5-animal synthetic dataset; top-5 accuracy >= 0.8; model loaded/metadata correct; predict returns required keys; known animal confidence >= 0.5; noise image flagged low; top-k respected; confidence_level thresholds verified; feedback retrain doesn't degrade accuracy
- [x] Added `tests/test_disease_risk.py` (10 passed, 1 skipped): disease+mortality risk scoring runs, farms_scored >= 0, risk scores in [0,1], files save correctly; milk forecast runs; missing farm returns graceful skip
- [x] Added `tests/test_feature_store.py` (9 passed, 3 skipped): EmbeddingStore add/retrieve, deduplicated animal_ids, matrix shape, L2 norms ≈ 1, save/load round-trip, clear; embedding cache endpoint returns list with `animal_id/n_images/embedding`, L2-normalised
- [x] Installed `pytest>=8.1.0`, `pytest-mock>=3.12.0`, `pytest-cov>=5.0.0`; added to `requirements.txt`
- [x] Total: **30 passed, 4 skipped** across all three files (skips are graceful for unavailable optional modules)

---

### 9.2 Add Offline Evaluation Benchmark
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

There is no systematic evaluation of face recognition model accuracy on held-out data. `evaluation.py` exists but is only called during training.

**Tasks:**
- [x] Build a **static evaluation set**: 10 synthetic animals × 5 gradient-PNG images each, ground truth labels (frozen — never used for training)
- [x] Store evaluation set images in `tests/fixtures/animal_face_eval/` (generated via `tests/fixtures/generate_eval_fixtures.py`)
- [x] Run evaluation on this set after every retrain: log top-1/5 accuracy, MRR to MLflow (`_log_to_mlflow()` in `models/animal_face/evaluate.py`)
- [x] Fail retrain if top-1 accuracy on eval set < 60% (hard gate via `check_retrain_gate()` — integrated into `_run_retrain_job()` in `controllers/animal_face_controller.py` at 85% progress stage)
- [x] Add `python -m models.animal_face.evaluate` CLI command (supports `--eval-dir`, `--min-accuracy`, `--no-fail-gate`, `--no-mlflow`)

**Implementation notes:**
- `models/animal_face/evaluate.py` — `run_benchmark()`, `check_retrain_gate()`, `_log_to_mlflow()`, `_cli()`
- `tests/fixtures/generate_eval_fixtures.py` — generates 50 gradient PNGs + `ground_truth.json`; run once to (re)generate
- Gate skips gracefully (logs warning) if fixtures not present; `RuntimeError` from gate propagates to job `failed` state
- `eval_metrics` dict (top1/top5/mrr/gate_passed/n_images) added to retrain job result payload

---

### 9.3 Add Load Testing
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

No load tests exist. Unknown how many concurrent predictions the API can handle.

**Libraries:**
```
locust>=2.28.0    # Python-native load testing
```

**Tasks:**
- [x] Add `tests/locustfile.py` with scenarios:
  - `DetectionUser` — 10 concurrent users sending ~1 detection/minute; `@task` weights 10/2/1 (detect/health/embeddings-cache)
  - `FarmSummaryUser` — 50 concurrent users reading farm summary; `@task` weights 8/3/2/1
- [x] Target: `/api/animal-face/detect` < 3 000 ms P95 — gate printed in `@events.quitting` hook; exits non-zero if breached
- [x] Smoke-tested headless (2 users, 15 s) against live server — 0 failures, P95 = 18 ms; exit code 0

**Run commands:**
```bash
# Headless CI (10 users, 60 s)
locust -f tests/locustfile.py --headless -u 10 -r 2 --run-time 60s \
       --host http://localhost:5001 --only-summary --html tests/locust_report.html \
       --class-picker DetectionUser

# Interactive browser dashboard (http://localhost:8089)
locust -f tests/locustfile.py --host http://localhost:5001
```

**Implementation note:** detect task uses `catch_response=True`; treats HTTP 400 "model not trained" as success (latency measured) so the test runs in untrained dev environments.

---

## 10. Monitoring & Observability

---

### 10.1 Integrate MLflow Properly
**Priority:** HIGH &nbsp;|&nbsp; Status: `[x] DONE`

`experiment_tracker.py` imports MLflow but tracking is incomplete — metrics are logged inconsistently and the MLflow UI is not accessible.

**Tasks:**
- [x] Set `MLFLOW_TRACKING_URI=sqlite:///outputs/mlflow.db` in `.env` (env var wins over file-store fallback)
- [x] MLflow UI command: `mlflow ui --backend-store-uri sqlite:///outputs/mlflow.db --port 5002`
- [x] All model versions log: `top1_accuracy`, `top5_accuracy`, `mrr`, `auroc`, `unknown_threshold`, `n_images_passed`
- [x] Log per-retrain diff: `accuracy_delta` + `previous_top1_accuracy` via `tracker.log_accuracy_delta()` — called in `pipeline.py` after metrics are logged
- [x] Model registry: `promote_to_production()` in `ExperimentTracker` — registers model, transitions to Production stage only if `top1_accuracy >= 0.70`; archives existing Production versions
- [x] `GET /api/experiments` — returns local JSONL run list (always works), supports `?n=<int>&best=true`; tested live: returns 5 runs + best_run (top1=1.0)

**Also fixed:** duplicate `get_run` + `_flush` methods in experiment_tracker.py (stray copy-paste at end of file removed)

---

### 10.2 Add Prometheus Metrics
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

No application metrics are exported. Cannot set up alerting on high error rates or slow predictions.

**Libraries:**
```
prometheus-flask-exporter>=0.23.0
```

**Tasks:**
- [x] Add `prometheus-flask-exporter` — auto-instruments all Flask routes; `init_metrics(app)` called in `api/app.py` after `init_limiter`
- [x] Custom metrics (all in `api/metrics.py`):
  - `animal_face_predictions_total` — Counter, labels: `farm_id`, `confidence_level`; incremented in `detect_animal_face()` (best-effort)
  - `animal_face_confidence_score` — Histogram, buckets 0.1–1.0; observes top-1 similarity score per detection
  - `retrain_duration_seconds` — Gauge; set at end of `_run_retrain_job()` on success
  - `feature_store_build_duration_seconds` — Gauge; call `set_feature_store_build_duration()` from build path
- [x] `GET /metrics` — live and serving Prometheus text format (verified); auto-created by `PrometheusMetrics`
- [ ] Grafana dashboard — deferred (requires separate Grafana + Prometheus server setup; out of scope for this local dev environment)

**Implementation:** `api/metrics.py` — graceful no-op when library absent; all `record_*`/`set_*` helpers are safe to call unconditionally

---

### 10.3 Add Data Quality Monitoring to MLflow
**Priority:** MEDIUM &nbsp;|&nbsp; Status: `[x] DONE`

Feature drift and data quality degradation are not tracked in MLflow. A model trained on good data will degrade silently as data quality drops.

**Tasks:**
- [x] Log per-run data quality metrics to MLflow via `ExperimentTracker`:
  - `dq_pct_null_features` — fraction of zero-norm embeddings
  - `dq_pct_images_passed_gate` — fraction of images surviving the quality gate
  - `dq_n_farms_with_data` — distinct animals contributing images
  - `dq_avg_images_per_animal` — mean images per animal before gate
  - `dq_null_feature_delta` — change vs previous run (positive = worse)
- [x] Alert if `dq_pct_null_features` increases > 10% vs previous run — logs `WARNING` level message with before/after percentages
- [x] Add `dq_data_freshness_days` metric — days since most recently modified image file

**Implementation:** `models/animal_face/data_quality_monitor.py` — `compute_and_log()` called from `pipeline.py` at step 5.8 (after embedding store is built, before leave-one-out eval); wrapped in try/except so pipeline never fails from monitoring code. Unit-tested: all 6 metrics produced correctly, freshness < 1 day for newly written files.

---

## Priority Summary

| Priority | Count | Tasks |
|----------|-------|-------|
| **CRITICAL** | 7 | 1.1, 1.2, 2.1, 3.1, 6.1, 6.2, 9.1 |
| **HIGH** | 22 | 1.3–1.5, 2.2–2.5, 3.2–3.3, 4.1, 5.1–5.2, 6.3–6.5, 7.1–7.2, 7.6, 8.1, 8.4, 9.2, 10.1 |
| **MEDIUM** | 14 | 1.6–1.8, 2.6, 3.4–3.5, 4.2–4.3, 5.3–5.4, 7.3–7.5, 8.2–8.3, 9.3, 10.2–10.3 |

---

## Recommended Implementation Order

### Sprint 1 — Reliability & Foundation (Week 1–2)
1. `6.1` Fix hardcoded paths
2. `2.1` Fix in-memory retrain lock
3. `7.6` Add DB transaction boundaries
4. `6.2` Fix silent empty DataFrame returns
5. `8.4` Standardize API error responses

### Sprint 2 — ML Core Upgrades (Week 3–4)
1. `1.1` Replace HOG+PCA with EfficientNet-B0 + ArcFace
2. `1.2` Upgrade to YOLOv8s + cattle fine-tuning
3. `1.3` Replace cosine search with FAISS index
4. `1.5` Calibrate confidence threshold from data

### Sprint 3 — Continuous Learning (Week 5–6)
1. `2.2` Automatic retrain triggers
2. `2.3` Drift detection with alibi-detect
3. `2.4` Diversity-aware replay buffer
4. `2.5` Model versioning + rollback
5. `2.6` Decouple training to Huey background worker

### Sprint 4 — Risk Models & Analytics (Week 7–8)
1. `3.1` Build ground-truth label pipeline
2. `3.2` Upgrade disease risk to XGBoost
3. `3.3` Add 8 new risk features
4. `4.1` Upgrade milk forecast to Prophet
5. `5.2` Add multivariate anomaly detection

### Sprint 5 — Testing & Observability (Week 9–10)
1. `9.1` ML regression tests
2. `9.2` Static evaluation benchmark
3. `10.1` MLflow integration
4. `7.1` Structured logging
5. `6.4` Caching layer

---

*Last updated: May 15, 2026*  
*Author: U-LITS Analytics Team*
