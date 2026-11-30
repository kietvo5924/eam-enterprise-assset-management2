# Enterprise Asset Management (EAM) System

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.2%20LTS-green.svg)](https://www.djangoproject.com/)
[![Flutter](https://img.shields.io/badge/Flutter-3.x-02569B.svg)](https://flutter.dev/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-336791.svg)](https://www.postgresql.org/)
[![MinIO](https://img.shields.io/badge/MinIO-S3%20Storage-C72C48.svg)](https://min.io/)
[![Redis](https://img.shields.io/badge/Redis-7-DC382D.svg)](https://redis.io/)

A modern, multi-tenant **Enterprise Asset Management (EAM / CMMS)** platform designed for industrial manufacturing, logistics, and plant operations. Built with a full-stack **Django monolith**, an **offline-first Flutter mobile application**, and containerized infrastructure.

> **Architecture Modernization**: This system has been consolidated from a legacy distributed stack into a unified, high-performance Django monolith with a Flutter mobile client, dramatically simplifying deployment, reducing operational overhead, and enhancing system reliability.

---

## 🌟 Key Features & Capabilities

### 1. Multi-Tenant Architecture & Granular RBAC
- Complete data isolation per organization/tenant (`TenantMiddleware`).
- Strict Role-Based Access Control:
  - **Super Administrator (`SUPER_ADMIN`)**: Global system management, tenant lifecycle, cross-tenant licensing.
  - **Tenant Administrator (`TENANT_ADMIN`)**: Organization configuration, factory layout, user & role provisioning, AI governance toggles.
  - **Maintenance Manager / Supervisor**: Planning, resource allocation, tool & spare parts approvals.
  - **Field Technician (`TECHNICIAN` / `FIELD_TECHNICIAN`)**: Work order execution, checklist inspection, on-site measurements, direct camera proof upload.
  - **Viewer**: Read-only dashboard and operational KPI monitoring.

### 2. Intelligent Work Order Management
- **Interactive Checklists**: Multi-type inspection steps (`PASS_FAIL`, `NUMBER`, `TEXT`).
- **Real-Time Measurement Validation**: Strict validation on numeric measurements (temperature, vibration, pressure, etc.) preventing incomplete submissions.
- **Mandatory Live Photo Proof**: Strict hardware camera requirement (`ImageSource.camera`) for technicians at machine sites.
- **Automated Resource Lifecycle**:
  - **Spare Parts (`SparePart` & `WorkOrderMaterial`)**: When a Work Order is created with attached materials (`eam_app/workorders/views.py`), the backend immediately validates available `quantity_in_stock`, deducts stock, creates `WorkOrderMaterial`, and records an `ISSUE` `StockTransaction` (with reversal/adjustment on completion or cancellation).
  - **Specialized Tools (`ToolReservation`)**: Managed separately from spare parts inventory via reservation/check-out/check-in workflows linked to `ToolInstance` and `WorkOrder`.

### 3. AI Algorithm Governance & Safe Fallbacks (Trung Tâm Quản Trị Thuật Toán AI)
Each organization/tenant has full granular control to enable or temporarily disable 7 advanced operations research, machine learning, and spatial governance policies with automated defensive safe fallbacks:
- **Hungarian Algorithm Dispatcher (`enable_ai_hungarian`)**: Optimal assignment of pending work orders to technicians based on skill levels, certifications, and location. *When disabled: Falls back cleanly to Manual Dispatch mode.*
- **Genetic Algorithm (GA) Scheduler (`enable_ai_genetic`)**: Multi-day NP-hard Pareto optimization distributing work orders across shifts and teams. *When disabled: Falls back to sequential calendar-based preventive maintenance (Calendar PM).*
- **Predictive Remaining Useful Life (RUL) (`enable_ai_rul`)**: LSTM sequence degradation prototype (`NumpyLSTMRULPredictor`, `v1.0.0-untrained-prototype`, `IS_MODEL_TRAINED = False`) with physics-informed heuristic adjustment and 90% Monte Carlo Dropout uncertainty bands. *When disabled: Falls back to cumulative runtime hours or calendar thresholds.*
- **Real-Time Sensor Anomaly Detection (`enable_ai_anomaly_detection`)**: ISO 10816-3 vibration standards, Sliding Z-Score, Frozen Sensor detection, Theil-Sen robust drift regression, and Isolation Forest. Automatically generates `CORRECTIVE`/`URGENT` Work Orders on `CRITICAL` anomalies (with Hungarian auto-dispatch), and logs alerts + notifies managers on `WARNING` anomalies. *When disabled: Evaluates static min/max thresholds only, skipping automated AI analysis and WO generation.*
- **2D CAD Floorplan & TSP Routing (`enable_tsp_routing`)**: Traveling Salesperson Problem (ATTSP) navigating technicians via stairs and corridors between factory floors. *When disabled: Falls back to pure business priority sequencing.*
- **Maintenance Cost Forecasting (`enable_ai_cost_forecasting`)**: Time-series Quantile Regression Forest (QRF) models for labor and material cost projections. *When disabled: Displays historical actual invoiced expenses.*
- **BLE Spatial Micro-Geofencing (`enable_geofencing`)**: Controls ESP32 BLE proximity verification at Work Order `START_GATE` and `COMPLETE_GATE`.

### 4. Biometric Attendance & BLE Micro-Geofencing (Điểm Danh Thực Địa & Vi Định Vị BLE)
- **ESP32 BLE Proximity Micro-Geofencing**:
  - Utilizes Bluetooth Low Energy (BLE) spatial beacons conforming to the Apple iBeacon specification (UUID, Major, Minor, TxPower).
  - Indoor proximity verification via Log-Distance Path Loss model (`d = 10 ^ ((A - RSSI) / (10 * n))` with `A = -59 dBm`, `n = 2.8`), configured with `MAX_GEOFENCE_RADIUS_METERS = 50.0` and `RSSI_THRESHOLD_50M = -92 dBm`.
  - **Implementation Limitations & Known Issues (Unresolved in Code)**:
    - *RSSI vs. 50m Radius Inconsistency*: With `A = -59` and `n = 2.8`, `RSSI = -92 dBm` corresponds to `~15.09m`, whereas `50m` corresponds to `~-106.57 dBm`. Because the backend (`eam_app/algorithms/biometric/proximity_engine.py`) enforces **both** `distance <= 50.0m` and `rssi >= -92 dBm`, effective range is capped at ~15m rather than 50m. Meanwhile, Flutter (`mobile_app/lib/features/work_orders/services/ble_beacon_service.dart`) only checks `distance <= 50.0m` without the `-92 dBm` cutoff, so mobile may report in-range while the backend rejects check-in.
    - *Beacon Identification & Spoofing Risk*: Flutter `isMatchingBeacon()` returns `true` on advertising name substrings (`EAM`, `BEACON`, `ESP32`, `P102`, `PUMP`, `KUKA`) before validating UUID/Manufacturer Data and may send the configured `targetUuid` as `canonicalBeaconId`. Backend `AttendanceCheckInView` trusts client-supplied `rssi` and `bleBeaconId` without cryptographic challenge-response, so the current BLE mechanism is **not** spoof-proof.
    - *Attendance vs. HSM `ON_HOLD` & RSSI Input Validation*: `AttendanceCheckInView` blocks `COMPLETED`/`CANCELLED` Work Orders but allows `ON_HOLD` to transition to `IN_PROGRESS` without clearing `is_on_hold`, `hold_started_at`, or `hold_accumulated_seconds` (causing HSM/SLA desync). In addition, `AttendanceLog.all_objects.create()` casts `int(rssi_val)` directly, which can raise an unhandled `ValueError` (HTTP 500) on non-numeric `rssi` input.
  - **Granular Asset-Level & Tenant-Level Controls**: Assets feature a `require_ble_beacon` toggle to distinguish on-site physical machinery from remote or virtual inspection tasks, backed by a master `enable_geofencing` tenant policy.
  - **Industrial Low-Power Beacon Firmware**: Included in `scripts/firmware/esp32_asset_beacon.ino` (80MHz CPU downclock, 100ms advertising interval, WiFi radio disabled).
- **Deep Learning Biometric Pipeline (YuNet + SFace)**:
  - **Client Capture & Backend Inference**: Flutter (`FieldAttendanceScreen`) captures a front-camera photo (`camera` `XFile`) and sends `faceImageBase64` to the Django backend (`eam_app/workorders/attendance_views.py`); feature extraction runs on the **backend** (`eam_app/algorithms/biometric/enrollment.py`), not on-device TFLite (though `assets/models/mobilefacenet.tflite` is listed in `mobile_app/pubspec.yaml` and some backend comments/errors still reference MobileFaceNet, the actual inference model is OpenCV SFace).
  - **YuNet Face Detector** (`face_detection_yunet_2023mar.onnx`): Server-side face detection and 5-point facial landmark alignment, with an OpenCV Haar Cascade fallback (`haarcascade_frontalface_default.xml`) when YuNet detects no face.
  - **SFace 128D Deep Feature Extractor** (`face_recognition_sface_2021dec.onnx`): OpenCV SFace model mapping aligned faces into 128-dimensional unit vectors (distinct from MobileFaceNet).
  - **Pure Mathematical Cosine Similarity**: Evaluated from scratch via vector dot product and L2-norm normalization (`cosine_similarity.py`).
  - **Similarity Threshold (`0.55`)**: Code currently applies a `0.55` cosine similarity threshold (`DEFAULT_ACCEPTANCE_THRESHOLD = 0.55`); empirical FAR/FRR calibration benchmark reports are not present in the repository (`Not Verified`).
- **Biometric Data Retention & Encryption**:
  - **Encrypted Audit Snapshots (`MEDIA_ROOT`)**: `save_audit_snapshot()` encrypts received portrait/check-in images with **AES-256-GCM** (`EAM_GCM1`, `.enc`) and writes them to local `MEDIA_ROOT` (`media/biometric_audits/<tenant_id>/`), not directly to MinIO.
  - **Temporary Client Files & Compliance Note**: Flutter `takePicture()` creates a temporary `XFile` on the device without explicit deletion after upload. Therefore, the system should **not** be claimed to never touch disk or to guarantee full legal compliance with Decree 13/2023/ND-CP without an independent legal/privacy audit and retention-purge workflow.

### 5. Enterprise Personalization & Multilingual Experience
- **Personalized Multi-Palette Themes**: 5 curated enterprise themes (**EAM Cyan**, **Emerald**, **Navy Blue**, **Indigo**, **Amber**) customizable directly from the header dropdown, persistently synchronized with each user profile (`User.theme_color`) and runtime Tailwind CSS variables.
- **Client-Side Multilingual Engine**: Seamless in-place UI translation powered by Google Translate client engine (Vietnamese, English, Japanese, Korean, Chinese, German, etc.) without requiring hardcoded per-string translations.

### 6. Fault-Tolerant Storage & Auto-Sync Engine
- **Resilient Media Storage**: S3-compatible MinIO object storage with automatic graceful fallback to Django `default_storage` upon network timeouts or storage unavailability.
- **Background Auto-Sync & Local Purge**: Scheduled Celery background task (`core.tasks.sync_and_purge_local_fallback_files`) that automatically reconciles fallback files to MinIO and safely cleans local disk storage once remote storage connectivity is restored.

### 7. Offline-First Mobile Application (Flutter)
- Built for on-the-ground technicians in network-challenged industrial facilities.
- **Local Embedded Database**: Drift (SQLite) storing work orders, checklists, and asset telemetry locally.
- **Robust Background Sync Engine**: Automatic queue processing, conflict handling, deterministic error management, and tenant data isolation.
- **Two-Step Field Attendance**: Step 1 scans and matches ESP32 BLE Beacons (`flutter_blue_plus`); Step 2 activates front camera face detection (`camera`) for on-site identity verification.
- **Pull-To-Refresh Dashboard**: Native `RefreshIndicator` gesture on the home screen providing instant synchronization of assigned Work Orders and status changes.
- **User Profile & Synchronized Avatar**: Live personal profile with dynamically decoded avatar from server-side encrypted biometric profile.

---

## 🛠 Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & Core** | Python 3.11+, Django 5.2 LTS, Django REST Framework, SimpleJWT, Celery |
| **Algorithms & AI** | NumPy, SciPy, Scikit-learn (Isolation Forest, Theil-Sen, Hungarian algorithm), OpenCV SFace & YuNet Deep Biometrics |
| **IoT & Spatial Firmware** | ESP32 C/C++ DevKit V1 (Apple iBeacon Protocol, RSSI Proximity Calibrated) |
| **Web Frontend** | Django Templates, TailwindCSS, Phosphor Icons, Modern Vanilla JavaScript |
| **Mobile Client** | Flutter 3.x (CI uses `3.50.1`), Dart (`sdk: ^3.13.0` in `mobile_app/pubspec.yaml`), Dio, Provider, GoRouter, Drift (SQLite), flutter_blue_plus (BLE), camera |
| **Data Storage & Cache** | PostgreSQL 15, Redis 7 (Cache & Task Broker), MinIO (S3-compatible Object Storage) |
| **Database Tooling** | pgAdmin 4 |
| **Testing Framework** | Pytest, Microsoft Playwright (E2E), Django Test Runner, Flutter Test |
| **Containerization** | Docker, Docker Compose |

---

## 📁 Repository Structure

```text
eam-enterprise-assset-management/
├── docker-compose.yml          # Container configuration (PostgreSQL, Redis, MinIO, pgAdmin)
├── requirements.txt            # Python dependencies for backend and testing
├── .env.example                # Template for environment variables (does not yet include SECRET_KEY)
├── docs/                       # Architectural specs, migration guides, and idea documentation
├── scenarios/                  # Phase design specs (Algorithms, Mobile, Biometrics, Geofencing)
├── scripts/                    # Industrial firmware and utility tools
│   └── firmware/               # ESP32 Universal Proximity Beacon source (.ino)
├── eam_app/                    # Core Django Backend Monolith
│   ├── manage.py               # Django management CLI
│   ├── config/                 # Settings, ASGI/WSGI, routing configurations
│   ├── core/                   # Multi-tenant middleware, audit logging, base models
│   ├── users/                  # Custom User model, biometric profiles, technician RBAC
│   ├── assets/                 # Asset hierarchy, BLE beacon configurations, spare parts
│   ├── workorders/             # Work order lifecycle, field attendance API, checklists
│   ├── maintenance/            # Preventive maintenance schedules, PM triggers
│   ├── notifications/          # Multi-channel notifications (In-App, Email, FCM Push)
│   ├── analytics/              # KPI summaries, MTBF/MTTR, cost forecasting, report exports
│   ├── assistant/              # RAG maintenance chatbot, PGVector chunks, safety config
│   ├── algorithms/             # Anomaly detection, Hungarian, GA, TSP, RUL, QRF, Biometrics, HSM, RAG
│   ├── portal/                 # Web views, dashboards, CAD floorplan maps
│   ├── templates/              # Server-rendered HTML templates with TailwindCSS
│   └── static/                 # Static assets, JavaScript utilities, stylesheets
├── mobile_app/                 # Offline-First Flutter Mobile App
│   ├── lib/
│   │   ├── core/               # Theme, database (Drift), network (Dio), security
│   │   ├── features/           # Field attendance (BLE+Face), work orders, sync, routing
│   └── test/                   # Flutter unit, widget, and biometric geofencing tests
└── e2e_tests/                  # End-to-End Playwright test suite
```

---

## 🚀 Getting Started (Step-by-Step)

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Docker Compose v2+)
- [Python 3.11+](https://www.python.org/downloads/)
- [Flutter SDK](https://docs.flutter.dev/get-started/install) supporting **Dart SDK `^3.13.0`** (CI runs Flutter `3.50.1` `stable`; required if developing/testing `mobile_app/`)
- [Git](https://git-scm.com/)

---

### Step 1: Clone Repository & Configure Environment

```bash
# Clone the repository
git clone https://github.com/kietvo5924/eam-enterprise-assset-management2.git
cd eam-enterprise-assset-management2

# Copy environment variable template
# On Windows (PowerShell):
Copy-Item .env.example -Destination .env
Copy-Item .env.example -Destination eam_app\.env

# On Linux / macOS:
cp .env.example .env
cp .env.example eam_app/.env
```

Open `.env` (and `eam_app/.env`) to configure environment variables such as `SECRET_KEY` and optional external services (e.g., `RESEND_API_KEY`).

> ⚠️ **Security Warning (`SECRET_KEY`)**: `eam_app/config/settings.py` currently contains a hardcoded fallback `SECRET_KEY` (`django-insecure-...`) when `SECRET_KEY` is not set in the environment, and `.env.example` does not yet include a `SECRET_KEY` placeholder. That fallback is **not safe for production** (and is also used to derive biometric AES-256 keys). Before any non-local or production deployment, generate a unique random `SECRET_KEY` (e.g., via `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`) and set it in `.env` / `eam_app/.env`. Removing the insecure fallback in `settings.py` remains an open source-code issue.

---

### Step 2: Launch Supporting Infrastructure via Docker

Start PostgreSQL, Redis, MinIO, and pgAdmin in detached mode:

```bash
docker-compose up -d
```

Verify that all containers are healthy:
```bash
docker-compose ps
```

---

### Step 3: Set Up Python Virtual Environment

Create and activate a virtual environment, then install dependencies:

```bash
# Create Virtual Environment
python -m venv venv

# Activate (Windows PowerShell):
.\venv\Scripts\activate

# Activate (Linux / macOS):
source venv/bin/activate

# Install all backend and testing dependencies
pip install -r requirements.txt
```

---

### Step 4: Apply Database Migrations & Seed Demo Data

Navigate into the `eam_app` directory to execute Django management commands:

```bash
cd eam_app

# Run database schema migrations
python manage.py migrate

# Seed core tenant/permissions and comprehensive demo data
python manage.py seed_core
python manage.py seed_vanlam_demo
```

---

### Step 5: Start the Django Backend Server

```bash
# Run server on all network interfaces (accessible to mobile emulators and LAN)
python manage.py runserver 0.0.0.0:8000
```

The web application is now active at **http://localhost:8000**.

---

## 🌐 Service Endpoints & Default Credentials

> **Seeded Accounts Distinction**:
> - **System Tenant (`SYSTEM`)**: Created by `python manage.py seed_core` (`superadmin@eam.local`).
> - **Vân Lam Demo Tenant (`VANLAM_DEMO_2026`)**: Created by `python manage.py seed_vanlam_demo` (`vanlam_admin`, `vanlam_manager`, `vanlam_tech_an`, `vanlam_tech_binh`, `vanlam_tech_cuong`, `vanlam_tech_dung`, `vanlam_viewer`). Their password is read from the `VANLAM_DEMO_PASSWORD` environment variable (defaulting to `Admin@123456` in `seed_vanlam_demo.py` when unset — override it in `.env` for non-local use). Running `python manage.py augment_vanlam_scale` adds additional demo users/technicians on top of the base seed.

| Service | Access URL | Credentials | Notes |
| :--- | :--- | :--- | :--- |
| **EAM Web Portal (System)** | `http://localhost:8000` | Username: `superadmin@eam.local`<br>Password: `admin123` | Global System Super Admin (`SUPER_ADMIN`, created by `seed_core`) |
| **Vân Lam Tenant Admin** | `http://localhost:8000` | Username: `vanlam_admin`<br>Password: `VANLAM_DEMO_PASSWORD` (default `Admin@123456`) | Vân Lam Demo Tenant Admin (`TENANT_ADMIN`, created by `seed_vanlam_demo`) |
| **Vân Lam Manager / Techs / Viewer** | Mobile App / Web | `vanlam_manager`, `vanlam_tech_an`, `vanlam_tech_binh`, `vanlam_tech_cuong`, `vanlam_tech_dung`, `vanlam_viewer`<br>Password: `VANLAM_DEMO_PASSWORD` (default `Admin@123456`) | Created by `seed_vanlam_demo` (see [VANLAM_DEMO_GUIDE.md](VANLAM_DEMO_GUIDE.md) for the full augmented demo role directory) |
| **pgAdmin 4 (Web UI)** | `http://localhost:5050` | Email: `admin@admin.com`<br>Password: `admin` | Web-based PostgreSQL browser |
| **MinIO Console** | `http://localhost:9901` | Username: `minioadmin`<br>Password: `minioadmin` | Object storage browser (Host S3 API: `http://localhost:9900`, mapped to internal ports `9000`/`9001`) |
| **PostgreSQL Database** | `localhost:5433` | User: `eam_user`<br>Password: `eam_password`<br>DB: `eam_db` | Direct host connection (internal port: `5432`) |

> 📖 **Demo Tenant Guide**: See [VANLAM_DEMO_GUIDE.md](VANLAM_DEMO_GUIDE.md) for seeded & augmented Vân Lam demo workflows and restore commands. *(Note: `TEST_CREDENTIALS.md` is gitignored and not tracked in this repository.)*

### Connecting pgAdmin to PostgreSQL:
When adding a new server in pgAdmin (`http://localhost:5050`):
- **Host name/address**: `postgres` *(inside Docker container network)*
- **Port**: `5432`
- **Maintenance database**: `eam_db`
- **Username**: `eam_user`
- **Password**: `eam_password`

*(Note: When connecting from desktop SQL tools like DBeaver or DataGrip on your host machine, use Host: `localhost` and Port: `5433`)*.

---

## 📱 Running the Mobile Application (Flutter)

The mobile application is located in `mobile_app/` and supports Android and iOS.

1. Ensure the backend server is running (`python manage.py runserver 0.0.0.0:8000`).
2. Open a separate terminal and navigate to the mobile folder:
   ```bash
   cd mobile_app
   ```
3. Fetch Flutter packages:
   ```bash
   flutter pub get
   ```
4. Run on a connected device or Android Emulator:
   ```bash
   flutter run
   ```

> **Network Note for Emulators**:
> - **Android Emulator**: Automatically routes to the host machine backend via `http://10.0.2.2:8000`.
> - **iOS Simulator**: Connects directly via `http://localhost:8000`.
> - **Physical Devices**: Configure the server IP address to match your computer's local Wi-Fi LAN IP in `mobile_app/lib/core/constants/api_constants.dart`.

---

## 🧪 Testing Suite

> **GitHub Actions CI Scope (`.github/workflows/ci.yml`)**:
> - **Backend CI (`django-backend-checks`)**: Runs `python eam_app/manage.py check` and `python eam_app/manage.py test algorithms.tests analytics core notifications --noinput` against PostgreSQL 15 (`pgvector`) + Redis 7.
> - **Mobile CI (`mobile-checks`)**: Runs `flutter analyze` and `flutter test` using Flutter `3.50.1` (`stable`).
> - **Outside Current CI Workflow**: Tests for `assets`, `maintenance`, `portal`, `users`, `workorders`, `assistant`, and Playwright E2E tests in `e2e_tests/` are **not** executed by the current `.github/workflows/ci.yml` pipeline and must be run manually when verifying those modules.

### 1. Backend Unit & Integration Tests
```bash
cd eam_app

# Run Biometric Face Verification & BLE Micro-Geofencing tests
python manage.py test algorithms.tests.test_biometric_geofencing

# Run all work orders tests
python manage.py test workorders.tests

# Run AI algorithm governance toggles & defensive safe fallbacks
python manage.py test algorithms.tests.test_ai_governance_toggles

# Run fault-tolerant file upload & user preferences tests
python manage.py test core.tests.test_upload_and_preferences

# Run sensor anomaly detection & algorithm tests
pytest algorithms/tests/ -v
```

### 2. End-to-End (E2E) Browser Tests (Playwright)
```bash
# From project root with virtual environment activated:
pytest -v e2e_tests

# If running Playwright for the first time:
playwright install chromium
```

### 3. Flutter Mobile Unit & Biometric Tests
```bash
cd mobile_app

# Run all mobile tests including BLE Geofencing & Biometric pipeline
flutter test
```

---

## 🔧 Common Troubleshooting

1. **Port Conflicts (`5433`, `5050`, `6379`, `8000`, `9900`, `9901`)**
   - Check if existing services or old Docker containers are occupying the ports:
     ```bash
     docker ps
     ```
   - Update host port bindings in `docker-compose.yml` if necessary.

2. **Mobile App Cannot Connect to Backend**
   - Ensure the Django server was started with `0.0.0.0:8000` (not `127.0.0.1:8000`), allowing external interface binding.
   - For Android emulators, ensure you are using `10.0.2.2:8000`.

3. **Complete Environment Reset (Wipe Data & Start Fresh)**
   ```bash
   # Stop and purge all container volumes
   docker-compose down -v

   # Relaunch containers
   docker-compose up -d

   # Reapply migrations and seed data
   cd eam_app
   python manage.py migrate
   python manage.py seed_core
   python manage.py seed_vanlam_demo
   ```

---

## 📄 License

This project is licensed under the MIT License - see the LICENSE file for details.
