# U-LITS System Comprehensive Context Documentation

## 1. Purpose Of This Document
This document provides a single, consolidated understanding of the full U-LITS system across:
- Mobile frontend: Flutter app in `ulits`
- Backend API + admin platform: Laravel app in `etag-web`
- Analytics target workspace: Python folder in `etag-web-py`

It is written to support analytics, data engineering, feature onboarding, and technical decision-making.

## 2. Workspace Context

### 2.1 Multi-root workspace roles
- `ulits`:
  - Flutter mobile application (Android/iOS)
  - Offline-first local caching and sync behavior
  - End-user workflows: farms, animals, events, movements, slaughter, butchery, packaging, analytics, users
- `etag-web`:
  - Laravel backend monolith
  - REST API for mobile app
  - Admin + business logic + PDF/label generation + analytics APIs
  - Main database schema and domain models
- `etag-web-py`:
  - Currently empty
  - Intended analytics/data-analysis implementation space

### 2.2 System purpose (business view)
U-LITS is a livestock management and traceability platform centered on:
- Farm and animal registration/maintenance
- Health/events tracking (disease, treatment, vaccination, breeding, milking)
- Movement and regulatory workflows
- Slaughter and butchery processing workflows
- Packaging and printable labeling
- Dashboard analytics for farm performance
- Offline-capable mobile operations with eventual server synchronization

## 3. High-Level Architecture

### 3.1 Logical architecture
1. Mobile app (Flutter) is the operational client.
2. Mobile stores and reads local data (SQLite) for performance/offline usage.
3. Mobile syncs via HTTP API calls to Laravel backend.
4. Laravel persists and processes business logic in MySQL.
5. Specialized backend services generate PDFs/labels and analytics payloads.
6. Analytics layer (to be built in Python) should consume API and/or DB snapshots to produce reports, aggregates, and deeper analysis.

### 3.2 Technology stack

#### Frontend (mobile)
- Flutter (Dart), SDK 3.7.2+ range in project
- State: GetX-based controller approach
- UI frameworks: FlutX + custom theme layers
- Networking: Dio via centralized utility methods
- Local persistence: SQLite (`sqflite`) + SharedPreferences
- Notifications: OneSignal
- PDF/print: `pdf`, `printing`

#### Backend
- Laravel 8 (from composer constraints)
- PHP 7.3/8.0 compatible
- MySQL (large migration history)
- Admin stack: `encore/laravel-admin`
- Auth-related packages present: Sanctum, Passport, JWT packages
- PDF/barcode/QR: dompdf, barcode packages, custom services

#### Build/deploy support
- Laravel Mix frontend tooling in backend project
- Environment via `.env`
- Mobile app configured with production base URL `https://u-lits.com`

## 4. Frontend (Flutter) Architecture

## 4.1 Entry and routing
- App entry: `lib/main.dart`
- Uses `GetMaterialApp` with named routes and screen mapping.
- Main startup screen currently points to boarding flow.

## 4.2 Configuration and constants
- `lib/utils/AppConfig.dart` centralizes:
  - Base URLs
  - app constants and route keys
  - role keys and cache keys
  - API-related constants

Notable:
- `BASE_URL` configured to `https://u-lits.com`.
- Database naming/version constants are present.

## 4.3 Networking layer
- Core request utility: `lib/utils/Utils.dart`
- `http_get(path, body)` requests `${BASE_URL}/api/${path}` and injects user headers and user fields.
- `http_post(path, body)` requests `${BASE_URL}/${path}` and injects user metadata fields.

Important integration behavior:
- Mobile injects multiple user-identification keys (`user`, `user_id`, `User-Id`, etc.) for compatibility with backend request parsing.
- Connectivity checks gate online calls.

## 4.4 Local persistence and offline pattern
- SQLite model-per-table pattern across many domain entities.
- Typical model methods:
  - `getLocalData`
  - `getOnlineItems`
  - `getItems` (local-first, background refresh style)
  - table initialization and upsert batching
- This establishes an offline-first and cache-first behavior for many screens.

## 4.5 Key frontend modules

### 4.5.1 Animals and events
- Animal model endpoint defaults to `animals-v2`.
- Event model uses memory-optimized endpoint `events-v4` and chunked local writes.
- Bulk-change UI integrated with offline change queue and sync.

### 4.5.2 Offline changes
- `AnimalOfflineChange` model maintains local queue table.
- UI screens include:
  - offline queue monitor
  - retry/sync controls
  - bulk-change forms (farm/group/status/sex/breed/type/dob/worth/sire/mother/conception etc.)
- Sync behavior:
  - create local change
  - if online, submit immediately
  - failed entries persist locally for retry

### 4.5.3 Slaughter, butchery, label printing, packaging
- Workflow screens orchestrate carcass -> quarters -> cuts -> packaging steps.
- Packaging and label task models call dedicated API endpoints.
- Butchery workflow screen includes optimization/caching patterns and direct endpoint checks for packaging-by-carcass retrieval.

### 4.5.4 Analytics dashboard frontend
- `FarmGraphsModel` requests consolidated endpoints:
  - `farm-analysis/{farm_id}/dashboard-kpis`
  - `farm-analysis/{farm_id}/dashboard-graphs`
- Stores analytics payload in local SQLite table for quick access.

## 5. Backend (Laravel) Architecture

## 5.1 API layer shape
- Main API routes are concentrated in `routes/api.php`.
- Contains a broad monolithic set of endpoints, including:
  - auth/profile/user-management
  - farms/animals/events/movements
  - slaughter/butchery/distribution
  - packaging records
  - label printing tasks
  - offline changes
  - analytics dashboards

## 5.2 Controller architecture (domain-oriented, large controllers)
Key controllers:
- `ApiAnimalController`: animals, slaughter, distribution, butchery, labels, event endpoints, many core operations.
- `ApiFarmController`: farms/locations and access-sensitive farm retrieval.
- `ApiLoginController`: login/profile/role operations and dynamic-list endpoint.
- `ApiUserManagementController`: modernized user-management endpoints.
- `AnimalOfflineChangeController`: robust offline-change server processing.
- `PackagingRecordController`: packaging CRUD + PDF operations.
- `FarmAnalysisController`: consolidated KPI and graph analytics endpoints.

## 5.3 Service layer
- `LabelPdfGenerator`
- `PackagingRecordPdfService`
- `GuardianService`

These encapsulate specialized generation/security functionality rather than bloating controllers further.

## 5.4 Data and model layer
- Very broad domain model set in `app/Models`.
- Core domains include:
  - geographic hierarchy
  - farm + animal lifecycle
  - events and health
  - movement/transport/checkpoints
  - slaughter and butchery
  - packaging and label tasks
  - users, roles, permissions, farm access
  - analytics support records
  - security and logging records

## 5.5 Response conventions
- Backend has a shared `Utils::response(...)` helper.
- Current helper outputs both `code` and `status` fields in top-level payload (kept in sync for compatibility).
- Many controllers send `status` in call site, while some newer docs emphasize `code`; both are actively in ecosystem.

Implication for clients and analytics parsers:
- Treat operation success as true if either `code == 1` or `status == 1`.

## 5.6 Authentication/identity pattern in practice
Although auth packages exist, many API flows identify user through request headers/fields consumed by `Utils::get_user_id(...)`.
Mobile intentionally sends multiple variants (`user`, `user_id`, `User-Id`, etc.) to maximize compatibility.

## 6. End-to-End Data Flows

## 6.1 Core entity lifecycle
1. User logs in and app loads context.
2. App fetches farms/animals/events and caches locally.
3. User performs operations (create/update/events/etc.).
4. App submits to API; local cache refreshes from server responses.
5. Dashboards aggregate from backend data and return consolidated metrics/graphs.

## 6.2 Offline bulk changes flow (important)
1. User selects many animals and chooses bulk change type.
2. App writes queue record into local SQLite (`animal_offline_changes`).
3. If online, app submits immediately; else pending remains local.
4. Backend `AnimalOfflineChangeController@store` normalizes payload, validates, stores, then processes pending changes.
5. Backend applies changes with graceful per-animal handling where relevant.
6. Status becomes `synced` or `failed`; client retries failed entries later.

### Supported change families (backend)
- farm/group/status
- e_id/v_id
- breed/sex/type
- dob, worth
- conception
- sire/mother relationship updates

## 6.3 Butchery and packaging flow
1. Slaughter record (carcass) exists.
2. Distribution records created:
  - quarters
  - cuts (prime/offal)
3. Butcher records created from distribution entries (with sold/buyer details).
4. Label printing task can generate PDF labels for butcher records.
5. Packaging records created against slaughter/cut context and PDF labels generated.

Critical architecture rule in docs/code:
- Cuts are associated directly to carcass context, and filtering/type fields distinguish cut categories.

## 6.4 Analytics dashboard flow
1. Mobile requests consolidated KPI endpoint and consolidated graph endpoint.
2. Backend computes aggregates from animals/events/pregnancy/vaccination/archive domains.
3. Response includes metrics + demographics + reproduction funnel + chart datasets.
4. Mobile stores analytics payload in local SQLite for dashboard rendering.

## 7. Database Domain Map (high-level)

This system has a large migration history through 2026. Below is a practical domain map for analytics orientation.

### 7.1 Geography and farm ownership
- `districts`, `sub_counties`, `parishes`, `locations`
- `farms`
- farm access/permissions tables

### 7.2 Animal registry and lifecycle
- `animals`
- `archived_animals`
- `images`
- parent/sire, breed, sex, worth, advanced production fields

### 7.3 Events and health
- `events`
- `diseases`, `medicines`, `vaccines`
- `drug_reports`, `vet_drugs`
- `pregnant_animals`, `sick_animals`
- `farm_vaccination_records`

### 7.4 Movement and compliance
- `movements`, `movement_animals`, `movement_routes`
- checkpoints and trip-related tables

### 7.5 Slaughter and butchery operations
- `slaughter_records`
- `slaughter_distribution_records`
- `butcher_records`
- `label_printing_tasks`
- `packaging_records`

### 7.6 Commerce and user ecosystem
- products/orders/chat related models
- user/admin role tables
- user profile and role management structures

### 7.7 Operational and security records
- request logs and blocked IP tables
- system alerts

## 8. Documentation vs Code Drift (Important)

The workspace includes many historical implementation documents. Most are useful, but there are inconsistencies over time.

### 8.1 Noted drift examples
- Analytics docs may describe older segmented endpoints (`kpi-grid`, `milk-trend`, etc.), while current mobile implementation uses consolidated `dashboard-kpis` and `dashboard-graphs`.
- Response standardization docs emphasize `code`, but shared response helper still emits both `code` and `status` for compatibility.
- Some docs are milestone records ("complete", "final", "perfect") and should be read as release snapshots, not always current-state truth.

### 8.2 Practical rule
For implementation truth:
1. Prefer controller + route code.
2. Use docs for business intent and history.
3. Treat docs as versioned context, not always canonical.

## 9. Integration Guidance For Python Analytics Workspace (`etag-web-py`)

## 9.1 Role of Python layer
The Python workspace should become:
- reproducible analytics pipelines
- quality checks and reconciliations
- feature engineering for BI/ML
- API-level and/or DB-level extract-transform-analyze workflows

## 9.2 Recommended Python package architecture
Suggested structure:
- `config/`:
  - environment and credentials config
- `extract/`:
  - API clients for key endpoints (animals/events/farms/analytics/offline changes/butchery/packaging)
- `transform/`:
  - schema normalization, date cleaning, code/status harmonization
- `models/`:
  - typed data contracts (pydantic/dataclasses)
- `pipelines/`:
  - scheduled ingestion + daily snapshots
- `quality/`:
  - integrity checks (duplicate IDs, invalid date ranges, orphan references)
- `reports/`:
  - KPI report generation and exports

## 9.3 Priority datasets for first analytics phase
1. Farms + animals snapshot
2. Events timeline (with type breakdown)
3. Pregnancy/reproduction datasets
4. Vaccination records and coverage metrics
5. Slaughter/butchery/packaging throughput
6. Offline change logs (pending/failed/synced behavior)

## 9.4 Normalization rules required in Python
- Success flag normalization:
  - success if `code == 1` OR `status == 1`
- Timestamp harmonization:
  - mixed unix timestamps and datetime strings may coexist
- Key naming harmonization:
  - support both snake_case and camelCase where payloads vary
- Type coercion:
  - numeric fields often arrive as strings in API payloads

## 9.5 Suggested analytics outputs
- Farm productivity KPIs over time
- Animal lifecycle funnel metrics
- Event quality/completeness scorecards
- Reproduction performance and exception reports
- Slaughter-to-packaging conversion metrics
- Offline sync reliability dashboard (failure rates, retries, mean sync delay)

## 10. Runtime/Environment Notes

## 10.1 Backend runtime
- Laravel `.env` indicates MySQL defaults and local host setup.
- NPM scripts use Laravel Mix for assets.

## 10.2 Mobile runtime
- Production URL and OneSignal are configured in app constants.
- Extensive local storage model means app behavior depends on local cache state and sync timing.

## 10.3 Operational implications
- Analytics consumers should not assume every mobile view reflects instant backend state; local cache and delayed sync are design features.

## 11. Key Risks And Considerations

1. Monolithic API controller size increases regression risk on changes.
2. Response-format duality (`code` + `status`) needs strict client normalization.
3. Historical docs can conflict with current routes/logic.
4. Offline queues can create temporary divergence between local and server state.
5. Mixed date and numeric formats across endpoints require robust parsing in analytics pipelines.

## 12. Recommended Onboarding Checklist For New Engineers

1. Read `routes/api.php` end-to-end to understand API surface.
2. Review `ApiAnimalController` domain regions (events, slaughter, butchery, labels).
3. Review `AnimalOfflineChangeController` for sync semantics.
4. Review `FarmAnalysisController` consolidated endpoints for KPI/graph contracts.
5. In mobile app, inspect `Utils.http_get/http_post` and major model sync methods.
6. Validate docs against controllers before implementing new consumers.
7. For analytics, codify normalization rules first (success, dates, types, keys).

## 13. Canonical File References (Current-State Anchors)

### Frontend anchors
- `ulits/lib/main.dart`
- `ulits/lib/utils/AppConfig.dart`
- `ulits/lib/utils/Utils.dart`
- `ulits/lib/model/AnimalModel.dart`
- `ulits/lib/model/EventModel.dart`
- `ulits/lib/model/AnimalOfflineChange.dart`
- `ulits/lib/model/FarmGraphsModel.dart`
- `ulits/lib/model/SlaughterDistributionRecordModel.dart`
- `ulits/lib/model/PackagingRecordModel.dart`
- `ulits/lib/model/LabelPrintingTaskModel.dart`
- `ulits/lib/butcher_records/ButcheryWorkflowScreen.dart`

### Backend anchors
- `etag-web/routes/api.php`
- `etag-web/app/Models/Utils.php`
- `etag-web/app/Http/Controllers/ApiAnimalController.php`
- `etag-web/app/Http/Controllers/AnimalOfflineChangeController.php`
- `etag-web/app/Http/Controllers/FarmAnalysisController.php`
- `etag-web/app/Http/Controllers/PackagingRecordController.php`
- `etag-web/app/Http/Controllers/ApiFarmController.php`
- `etag-web/app/Http/Controllers/ApiLoginController.php`
- `etag-web/app/Http/Controllers/ApiUserManagementController.php`

## 14. Final Summary
U-LITS is a mature, feature-rich livestock platform with:
- a heavily operational Flutter mobile client,
- a large Laravel API/business monolith,
- robust but evolving offline and butchery/packaging subsystems,
- and a strong base for a dedicated Python analytics layer.

The most reliable strategy for future engineering and analytics work is:
- code-first truth from routes/controllers/models,
- docs as historical and product-intent context,
- explicit normalization in Python for API inconsistencies.
