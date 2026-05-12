# Continuous Learning for Animal Face Detection and Identification

## 1) Feasibility

Yes, this is possible and practical.

We can build a system that:
- learns each animal identity from at least 3 images,
- predicts top-5 most likely animal IDs for a new face image,
- returns confidence percentages,
- accepts feedback (correct or wrong), and
- keeps improving as new animals and new images are added.

The best approach is an embedding-based recognition pipeline with open-set recognition and a continual learning loop.

## 2) Core Observations

1. Animal identity should not be trained as a fixed closed class list.
An embedding model with vector retrieval is better than a fixed softmax classifier because animals can be added at any time.

2. Three images per animal is a minimum, not ideal.
Accuracy improves significantly if those 3 images are diverse (angle, distance, lighting).

3. Unknown handling is mandatory.
The system must be allowed to say "unknown" when confidence is low, instead of forcing a wrong ID.

4. Feedback data quality controls long-term model quality.
If users submit wrong corrections, the model can drift. We need a review gate for low-confidence corrections.

5. Continuous learning must avoid catastrophic forgetting.
When learning new animals, the model must still remember old animals. Replay buffer and periodic re-training are required.

6. Percentage confidence must be calibrated.
Raw cosine similarity is not a true probability. Confidence should be calibrated on validation data.

## 3) Recommended Technologies and Their Roles

### Detection and Face Crop

1. SCRFD (recommended detector)
- Role: robust and efficient face detection before recognition embedding.
- Why: strong speed and accuracy tradeoff.

2. Ultralytics YOLO (alternative detector path)
- Role: fast detector fine-tuned on animal face bounding boxes.
- Why: easy training and deployment workflow.
- Note: review AGPL or enterprise license requirements before production use.

### Face Embedding / Identification

1. ArcFace-style embedding model (recommended)
- Role: produce discriminative identity vectors where same-animal faces are close and different-animal faces are far.
- Why: strong identity separation in face recognition tasks.

2. FaceNet (fallback baseline)
- Role: baseline embedding model and benchmark reference.
- Why: stable and well-understood retrieval behavior.

### Vector Search (Top-5 Retrieval)

1. FAISS (recommended first)
- Role: nearest-neighbor search over embedding vectors to return top-5 candidates.
- Why: high performance, simple local deployment, excellent Python support.

2. Qdrant or Milvus (when scaling to distributed deployment)
- Role: production vector database with metadata filtering, persistence, and scalable search.
- Why: better operational features for large multi-farm deployment.

### Continual Learning

1. Avalanche (ContinualAI)
- Role: experimentation framework for incremental learning strategies and forgetting control.
- Why: standard toolkit for continual learning research-to-production transition.

2. Replay Buffer + Distillation or EWC
- Role: preserve old identity knowledge during incremental updates.
- Why: mitigates catastrophic forgetting.

### Model and Data Ops

1. PyTorch
- Role: model training and incremental fine-tuning framework.

2. Albumentations
- Role: realistic augmentation for barn conditions (blur, brightness, occlusion, noise).

3. MLflow or Weights and Biases
- Role: track experiments, model versions, metrics, and comparisons.

4. FastAPI or Flask API serving
- Role: expose inference endpoints and feedback endpoints for app integration.

5. PostgreSQL or MySQL
- Role: store animal metadata, image metadata, prediction logs, and feedback labels.

## 4) Suggested System Architecture

1. Image input
- capture from mobile or camera stream.

2. Quality gate
- blur check, face size check, lighting check.

3. Face detection and alignment
- SCRFD or YOLO detector outputs face crop.

4. Embedding extraction
- ArcFace model converts face crop to vector.

5. Vector search
- FAISS returns top-5 nearest known animal embeddings.

6. Open-set decision
- if best score is below threshold, mark as unknown.

7. Confidence calibration
- transform retrieval scores into calibrated percentages.

8. Feedback capture
- user marks result as correct, wrong, or unknown.

9. Continual update pipeline
- new verified samples are added to replay buffer and used in scheduled incremental training.

## 5) Data Design Requirements

For each animal:
- minimum 3 enrollment images,
- each image should satisfy diversity constraints:
	- frontal or near-frontal,
	- slight left or right profile,
	- different lighting condition.

Store per image:
- image path,
- capture device,
- timestamp,
- quality score,
- detector confidence,
- embedding version,
- annotation status (verified or pending).

Store per prediction event:
- top-5 IDs,
- raw scores,
- calibrated percentages,
- unknown flag,
- user feedback,
- post-review final label.

## 6) Training and Validation Plan

### Phase A: Baseline Build

1. Build detection dataset and train detector.
2. Train embedding model with ArcFace loss.
3. Build FAISS retrieval index.
4. Implement top-5 API with open-set threshold.

Deliverable:
- working end-to-end top-5 identification pipeline.

### Phase B: Confidence and Open-set Reliability

1. Calibrate confidence percentages.
2. Tune unknown threshold on validation set.
3. Add unknown-specific test cases.

Deliverable:
- stable unknown handling and meaningful percentage output.

### Phase C: Continuous Learning Loop

1. Build feedback API and labeling workflow.
2. Add replay buffer policy.
3. Schedule incremental training runs (daily or weekly).
4. Version models and embeddings.

Deliverable:
- continuous learning with measurable improvement and controlled forgetting.

## 7) Real-World Testing Protocol

Test in realistic farm conditions:
- day and night,
- indoor and outdoor,
- mud or partial occlusion,
- varying camera distance and motion blur,
- repeated captures over weeks.

Track metrics:
- top-1 accuracy,
- top-5 accuracy,
- unknown detection AUROC,
- false accept rate,
- false reject rate,
- calibration error,
- forgetting score after each incremental update.

Minimum acceptance for pilot:
- top-5 accuracy above target threshold,
- low false accept rate,
- no major degradation on previously known animals after updates.

## 8) API Contract (Practical)

### Predict
`POST /api/animal-face/predict`

Response includes:
- `top5`: array of `{animal_id, score, percentage}`
- `is_unknown`: boolean
- `model_version`
- `embedding_version`

### Feedback
`POST /api/animal-face/feedback`

Payload includes:
- `prediction_id`
- `status`: `correct | wrong | unknown`
- `correct_animal_id` (if wrong and known)
- `review_required`: boolean

### Enrollment
`POST /api/animal-face/enroll`

Payload includes:
- `animal_id`
- `images[]` (minimum 3, with quality checks)

## 9) Implementation Roadmap (Concise)

1. Week 1-2
- collect and clean initial animal face dataset,
- train detector baseline,
- build data schema and storage.

2. Week 3-4
- train ArcFace embedding model,
- build FAISS index and top-5 inference API,
- implement unknown threshold baseline.

3. Week 5-6
- add feedback endpoints and review workflow,
- add confidence calibration,
- start pilot testing on real farm cameras.

4. Week 7+
- add incremental training scheduler,
- deploy replay-based continual learning,
- monitor drift and update thresholds.

## 10) Final Recommended Stack

Use this as the primary stack:
- Detector: SCRFD (or YOLO fine-tuned on animal faces)
- Embedding model: ArcFace-style model on PyTorch
- Retrieval: FAISS (move to Qdrant or Milvus at larger scale)
- Continual learning: replay buffer plus distillation or EWC (Avalanche for CL experimentation)
- API serving: FastAPI or Flask
- Experiment tracking: MLflow or Weights and Biases

This stack directly supports continuous enrollment, top-5 identification with percentages, unknown detection, and feedback-driven improvement in real-world farm environments.

## 11) Integration of Requested Libraries and Frameworks

This section integrates your requested tools into the same continuous-learning design.

### Core ML

1. transformers (Hugging Face)
- Integration role: use for vision backbones and feature-extractor experiments where transformer-based embeddings may outperform CNN baselines.
- Practical use in this project: run A/B model experiments against ArcFace-style baselines for difficult conditions (occlusion, lighting shifts).

2. timm (PyTorch Image Models)
- Integration role: primary model-zoo source for stable backbones (ResNet, ConvNeXt, ViT variants).
- Practical use in this project: build the embedding encoder with timm backbones, then train with ArcFace-style metric losses.

### Face Detection

1. facenet-pytorch (MTCNN)
- Integration role: strong baseline detector/alignment pipeline for prototyping and benchmark comparisons.
- Practical use in this project: first baseline for detection quality and alignment before production detector lock-in.

2. ultralytics (YOLOv8)
- Integration role: production-ready detector option for speed-oriented deployments.
- Practical use in this project: fine-tune YOLOv8 on animal-face bounding boxes and compare latency/accuracy against SCRFD and MTCNN.

### Few-Shot and Continual Learning

1. CLFace framework concepts (paper implementation)
- Integration role: few-shot identity adaptation with continual updates from limited per-animal images.
- Practical use in this project: implement CLFace-style training strategy for low-shot enrollment (minimum 3 images) and new-animal updates.

2. avalanche
- Integration role: experimentation and evaluation framework for continual learning strategies.
- Practical use in this project: evaluate replay, regularization, and class-incremental protocols while tracking forgetting over time.

### APIs and Backend

1. FastAPI or Flask
- Integration role: inference and feedback service.
- Practical use in this project: keep Flask for initial integration speed (existing stack), then optionally migrate to FastAPI if async throughput or stricter schema tooling becomes a priority.

2. Celery with RabbitMQ or Redis
- Integration role: background job system for retraining, embedding refresh, and evaluation jobs.
- Practical use in this project:
	- queue incremental retraining jobs,
	- rebuild vector indexes asynchronously,
	- run periodic calibration and drift checks.

3. PostgreSQL with pgvector
- Integration role: embedding storage and vector similarity retrieval inside relational workflow.
- Practical use in this project: store face embeddings with metadata and perform top-k lookup using pgvector indexes.
- Deployment note: start with FAISS for local speed, or move directly to PostgreSQL plus pgvector if transactional consistency with app data is preferred.

### Edge Deployment

1. TensorFlow Lite or LiteRT (Android)
- Integration role: on-device inference path for low-latency field capture.
- Practical use in this project: deploy compressed detector or embedding model to Android devices for offline-first face capture validation.

2. Core ML (iOS)
- Integration role: optimized iOS on-device inference.
- Practical use in this project: run detector or embedding model directly on iPhone/iPad for low-latency and reduced bandwidth dependency.

## 12) Recommended Hybrid Integration Path

For this project, the most practical staged integration is:

1. Training stack
- PyTorch + timm + ArcFace-style loss,
- compare optional transformer backbones from Hugging Face.

2. Detection stack
- benchmark facenet-pytorch MTCNN vs YOLOv8 vs SCRFD,
- promote best speed-accuracy candidate to production.

3. Continual learning stack
- implement CLFace-inspired low-shot update logic,
- use avalanche to validate replay strategy and forgetting control before production rollout.

4. Serving stack
- keep Flask API initially,
- add Celery workers for asynchronous retraining and index maintenance.

5. Retrieval stack
- start with FAISS or PostgreSQL plus pgvector based on operational preference:
	- FAISS-first if highest local search speed is top priority,
	- pgvector-first if unified SQL data and simpler operations are top priority.

6. Mobile edge stack
- export and optimize selected models for TensorFlow Lite or LiteRT (Android) and Core ML (iOS) after server baseline stabilizes.

This integration keeps your report aligned with current best practice while staying compatible with your existing backend and real-world continuous learning requirements.

## 13) Web Portal First Scope (No Mobile in Phase 1)

We will focus on Python backend and web interface first.

Phase 1 excludes:
- mobile app integration,
- on-device TensorFlow Lite or Core ML inference.

Those remain in later phases after web portal validation.

## 14) Clear Path: Selecting Existing Animals for Training

### Selection Rules

1. Pull candidate animals from existing `animals` table.
2. Filter by optional farm and search fields (animal id, EID, VID).
3. Show event history from `events` table to support selection quality.
4. Enforce baseline readiness checks:
- active-like status,
- minimum event history,
- training target of at least 3 images per selected animal.

### Training Session Flow

1. Operator selects eligible animals.
2. Operator queues a training session from the web screen.
3. Session is tracked with status (`queued`, `completed`).
4. Model metadata is updated when training completes.

## 15) Required Web Screens

### A) Training Screen
Purpose:
- select animals from existing DB,
- queue training sessions,
- monitor queued/completed sessions.

### B) Detection and Feedback Screen
Purpose:
- run top-5 identity predictions,
- return confidence percentages,
- capture feedback (`correct`, `wrong`, `unknown`) for continual learning.

### C) Model Status and Training Data Screen
Purpose:
- show model version, detector/embedder/retrieval choices,
- show training session history,
- show prediction and feedback summary.

## 16) Implementation Status (Web Portal)

### Completed in Template Integration

Backend (Flask):
- `GET /api/animal-face/training/candidates`
- `GET /api/animal-face/training/sessions`
- `POST /api/animal-face/training/sessions`
- `POST /api/animal-face/training/sessions/<session_id>/complete`
- `POST /api/animal-face/detect`
- `POST /api/animal-face/feedback`
- `GET /api/animal-face/model/status`

Frontend (React):
- Animal Face Training page
- Animal Face Detect and Feedback page
- Animal Face Model Status page
- Sidebar and routing integration

Data Integration:
- uses existing `animals` and `events` tables for candidate selection,
- persists template model/training state in `outputs/animal_face/portal_state.json`.

### Next Integration Step (Model Binding)

1. Replace template detection with real detector and embedding inference.
2. Bind training session completion to real training jobs.
3. Connect feedback logs to retraining data pipeline.
4. Add quality checks for uploaded face crops and enrollment images.

## 17) Technology Coverage Checklist (Web Portal Plan)

Core ML:
- `timm` for backbone selection and embedding encoder training.
- `transformers` for optional ViT-style embedding experiments.

Face Detection:
- `facenet-pytorch` (MTCNN) for baseline alignment and comparison.
- `ultralytics` (YOLOv8) for production speed candidate.

Few-shot / Continual Learning:
- CLFace-inspired low-shot adaptation strategy.
- `avalanche` for continual learning evaluation and forgetting metrics.

API and Background Jobs:
- Flask (current) or FastAPI (optional future migration).
- Celery + Redis or RabbitMQ for asynchronous retraining/index refresh.

Vector Retrieval and Storage:
- FAISS for first ANN retrieval implementation.
- PostgreSQL + pgvector when unified SQL + vector retrieval is preferred.

Experiment Tracking:
- MLflow or Weights and Biases for run tracking and model versioning.

Edge Tech (deferred to later phase):
- TensorFlow Lite or LiteRT (Android),
- Core ML (iOS).