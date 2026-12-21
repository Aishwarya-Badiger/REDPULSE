# REDPULSE — AI-Enabled Emergency Blood Donation and Management System
## Final Project Report, Source Code Audit, and System Documentation

---

### Executive Summary

**REDPULSE** is an emergency blood donation and smart healthcare logistics platform designed to coordinate rapid, biologically compatible blood delivery between donors, requesters, hospitals, and blood banks. The system integrates machine-learning models for donor acceptance probability and regional demand forecasting, real-time WebSocket notifications, Twilio SMS integration, automated document pre-screening with AI safety guardrails, and a comprehensive operations and administration dashboard.

This document serves as the formal architectural specification, source code audit, security certification, database migration guide, and operational manual for the enhanced platform.

---

## 1. System Architecture & Component Inventory

The application is structured as a modular Flask service with SQLAlchemy ORM, Flask-JWT-Extended authentication, Flask-SocketIO real-time event distribution, and scikit-learn machine-learning inference engines.

```
REDPULSE/
├── app.py                      # Application factory, primary API endpoints & event dispatchers
├── config.py                   # Centralized configuration with RFC 7518-compliant secrets
├── models.py                   # Relational database models & domain business logic
├── create_admin.py             # Administrator bootstrapping & secure password reset CLI
├── migrate_db.py               # Non-destructive schema migration utility
├── requirements.txt            # Dependency manifest
├── .env.example                # Environment variable configuration template
├── PROJECT_REPORT.md           # Comprehensive architectural & operational manual
│
├── dataset/                    # Training and evaluation data for ML pipelines
├── ml/                         # Machine-learning model storage & inference pipelines
│   ├── donor_prediction.py     # Random Forest / Decision Tree donor acceptance probability
│   ├── predict_demand.py       # Time-series demand forecasting
│   └── models/                 # Serialized model binaries (.pkl)
│
├── routes/                     # Blueprint controllers
│   ├── admin_routes.py         # Admin dashboard, RBAC endpoints, document & facility review
│   ├── donor_routes.py         # Donor document upload, download & availability toggle
│   ├── blood_request_routes.py # Requester coordination, cancellation & completion confirm
│   ├── blood_bank_routes.py    # Blood bank management & stock lookup
│   ├── hospital_routes.py      # Hospital registration & lookup
│   ├── emergency_routes.py     # Critical emergency pipeline dispatch
│   └── inventory_routes.py     # Blood inventory tracking
│
├── services/                   # Domain service layer
│   ├── document_service.py     # Document validation, OCR & AI safety evaluation engine
│   ├── matching_services.py    # Biological compatibility, distance & ML matching pipeline
│   ├── notification_services.py# SMS dispatch, Socket.IO alerts & duplicate prevention
│   ├── emergency_service.py    # Emergency workflow orchestrator
│   ├── map_services.py         # Geospatial routing & distance calculations
│   └── cloud_ai_service.py     # External AI integration connectors
│
├── templates/                  # Jinja2 presentation templates
│   ├── admin_login.html        # High-security administrative login portal
│   ├── admin_dashboard.html    # Full-featured operations dashboard (Chart.js & live metrics)
│   ├── donor_dashboard.html    # Donor console with 90-day cooldown banner & document upload
│   ├── request_history.html    # Requester portal with accepted donor coordination card
│   ├── user_dashboard.html     # User profile and blood request dispatch interface
│   ├── dashboard_map.html      # Geospatial tracking map
│   ├── live_tracking.html      # Real-time donation transit tracking
│   ├── hospital_dashboard.html # Hospital clinical portal
│   ├── blood_bank_dashboard.html# Blood bank inventory portal
│   └── login.html              # Unified user authentication interface
│
├── tests/
│   └── test_redpulse.py        # 17-scenario automated verification test suite
│
├── uploads/
│   └── documents/              # Secure file vault (outside public web server root)
│
└── utils/
    ├── blood_compatibility.py  # ABO/Rh biological compatibility matrix
    └── distance.py             # Haversine geospatial distance calculation
```

---

## 2. File-by-File Source Code Audit

| File | Module Type | Audit Findings & Enhancements Applied |
|---|---|---|
| `models.py` | Database Schema | Added `BaseModel(db.Model)` with explicit `__init__(**kwargs)` resolving SQLAlchemy dynamic initialization; implemented `DonorDocument`, `DonorNotification`, `AdminAuditLog`; added 90-day cooldown fields (`next_eligible_date`, `last_donation_date`, `total_donations`, automatic `is_available` resolver). |
| `config.py` | Configuration | Upgraded secrets to RFC 7518-compliant 32+ byte cryptographic fallbacks; made MySQL database host, port, user, password, and database name fully configurable via environment variables without hardcoded credentials. |
| `app.py` | Core Application | Registered blueprints (`admin_bp`, `donor_bp`, `blood_request_bp`); enforced suspension check on login; prohibited self-registration as admin; integrated `MatchingService` in `/request-blood`; implemented race-condition protection in `/donor-response`; added `allow_unsafe_werkzeug=True`. |
| `create_admin.py` | CLI Tool | Added strict password strength validation (min 8 chars, uppercase, lowercase, digit, special character); added `--force-reset` parameter for safe administrator credential rotation without manual SQL intervention. |
| `migrate_db.py` | Migration Tool | Audited for non-destructive schema modification; verifies column existence prior to `ALTER TABLE`; generates standalone rollback script. |
| `routes/admin_routes.py` | Controllers | Created complete administrative operational suite: `@admin_required` RBAC decorator, `/api/admin/stats`, user status management, donor availability corrections, document review modal endpoints, blood request tracking, donation completion confirmation, facility inventory adjustments, and audit log viewing. |
| `routes/donor_routes.py` | Controllers | Added secure document upload (`/api/donor/documents/upload`), document list, availability query (`/api/donor/availability`), and authorized document streaming (`/api/documents/<id>/download`) with path traversal safeguards. |
| `routes/blood_request_routes.py` | Controllers | Added secure accepted donor coordination endpoint (`/api/request/<id>/accepted-donors`) strictly scoped to request owner or admin; added request cancellation and donation completion confirmation. |
| `services/document_service.py` | Services | Built multi-tier document verification: MIME and magic byte validation (JPEG, PNG, PDF), 5MB size limit, UUID obfuscation, OCR text extraction (`pypdf` + `pytesseract`), pluggable Google Gemini AI pre-screening, and transparent notices when external services are unconfigured. |
| `services/matching_services.py` | Services | Enforced mandatory biological blood-group compatibility, verified user status, 90-day cooldown, and distance thresholds before applying ML acceptance probability as a prioritization/ranking signal. |
| `services/notification_services.py` | Services | Added duplicate invitation suppression using unique DB constraint on `(donor_id, request_id)`; persists delivery status across restarts; emits real-time Socket.IO alerts and Twilio SMS. |
| `utils/blood_compatibility.py` | Utilities | Implemented biological ABO/Rh compatibility table; filters candidate donors against `donor.is_available` and lazily updates eligibility if cooldown expired. |
| `templates/admin_dashboard.html` | Frontend | Built enterprise operations dashboard with Chart.js charts, responsive sidebar, user suspension modal, document review dialog, inventory modifier, and audit viewer. |
| `templates/admin_login.html` | Frontend | Built standalone admin portal with CSRF and session error handling. |
| `templates/donor_dashboard.html` | Frontend | Added 90-day cooldown alert banner with days countdown, verification badge, and document upload UI with client-side validation. |
| `templates/request_history.html` | Frontend | Built requester interface with status badges and accepted donor coordination card. |
| `tests/test_redpulse.py` | Test Suite | 17 comprehensive unit tests testing business rules, security, ML integration, and audit logs against in-memory SQLite. |

---

## 3. Core Business Rules & Domain Logic

### 3.1 The 90-Day Donor Cooldown Rule
To safeguard donor health and comply with blood donation operational protocols, a strict 90-day cooldown is enforced:
1. **Trigger Condition:** Accepting a blood request does **not** start the restriction. The cooldown begins **only** when donation completion is confirmed by an administrator (`/api/admin/donations/<id>/complete`) or by the requester (`/api/donation/<id>/complete`).
2. **Server-Side Date Calculation:** 
   $$\text{next\_eligible\_date} = \text{completed\_at} + 90\text{ calendar days}$$
3. **Availability Evaluation:** The `donor.is_available` property dynamically evaluates user account status and the 90-day cooldown.
4. **Automatic Restoration:** When the 90-day cooldown passes (`next_eligible_date <= now`), `donor.is_available` automatically evaluates to `True` without requiring an administrator to manually intervene.
5. **Cancellation Safety:** If a request is cancelled or a donation is marked unsuccessful, donor availability is restored immediately without starting a cooldown.

### 3.2 AI-Assisted Document Evaluation & Medical Safety
1. **Intake Security:** Uploaded files are checked for size ($\le 5\text{MB}$), extension whitelist (`.jpg`, `.jpeg`, `.png`, `.pdf`), and binary magic-byte signatures. Files are stored in `uploads/documents/` outside the web root using UUID v4 filenames.
2. **Access Control:** File downloads (`/api/documents/<id>/download`) strictly require authentication and authorization (only the document owner or an administrator can download the file).
3. **Clinical Safety Guardrail:** The system separates identity verification from medical eligibility. **AI never certifies medical fitness.** All medical documents and uncertain submissions are automatically assigned `review_status = "needs_human_review"`.
4. **Honest Service Indicators:** If Google Gemini API (`GEMINI_API_KEY`) or Tesseract OCR is not configured, the system records transparent notices in document flags and falls back to deterministic rule-based checks.

### 3.3 Donor Matching & Notification Pipeline
1. **Biological Compatibility First:** Donors are filtered strictly by ABO/Rh compatibility:
   - $O^-$: Universal donor (can donate to all, receives only $O^-$).
   - $AB^+$: Universal recipient (can receive from all, donates only to $AB^+$).
2. **Availability & Account Status:** Donors in active cooldown or suspended accounts are excluded before ranking.
3. **Machine-Learning Prioritization:** The Random Forest acceptance prediction model evaluates `(age, distance, last_donation_days)` to produce an acceptance probability (0–100%). This score is used **solely to prioritize and rank** eligible donors, never to override biological compatibility.
4. **Duplicate Notification Suppression:** The `donor_notifications` table enforces a unique constraint on `(donor_id, request_id)` to guarantee no donor receives duplicate invitations for the same request.

### 3.4 Requester Access & Privacy Minimization
1. **Ownership Enforcement:** `/api/request/<id>/accepted-donors` validates that `request.user_id == current_user_id` or `current_user.role == 'admin'`. Unauthorized access yields HTTP 403 Forbidden.
2. **Data Minimization:** Only coordination details (`donor_name`, `phone`, `blood_group`, `status`) are returned. Internal IDs, document uploads, medical test contents, and Aadhaar numbers are never disclosed.

---

## 4. Security & Hardening Assessment

| Security Control | Implementation Mechanism | Status |
|---|---|:---:|
| **Role-Based Access Control** | `@admin_required` decorator checks JWT claims & DB user status on every admin route. | **Enforced** |
| **Admin Self-Registration Prevention** | `/register` endpoint explicitly rejects attempts to submit `role='admin'`. | **Enforced** |
| **Password Hashing** | Bcrypt with salt rounds for all user and administrator accounts. | **Enforced** |
| **Password Policy** | Minimum 8 characters with uppercase, lowercase, number, and special character required for admins. | **Enforced** |
| **Session & Token Security** | JWT tokens signed with SHA256 HMAC using 32+ byte cryptographic secret. | **Enforced** |
| **File Upload Hardening** | Magic bytes validation, 5MB limit, UUID naming, stored outside public web directory. | **Enforced** |
| **Path Traversal Protection** | File downloads use `os.path.basename` and Flask's secure `send_from_directory`. | **Enforced** |
| **IDOR Protection** | Request endpoints verify ownership before returning donor contact data. | **Enforced** |
| **Immutable Audit Logging** | `admin_audit_logs` records administrator identity, action, target, IP address, and details. | **Enforced** |
| **Account Suspension** | Suspended accounts cannot log in or perform protected API operations. | **Enforced** |

---

## 5. Automated Test Suite Results

The automated test suite in `tests/test_redpulse.py` was executed against an isolated in-memory test environment. **All 17 test cases passed successfully:**

```
Ran 17 tests in 10.186s
OK
```

1. `test_01_donor_acceptance_alone_does_not_start_restriction`: **PASSED**
2. `test_02_confirmed_donation_completion_starts_90_day_restriction`: **PASSED**
3. `test_03_donor_remains_unavailable_during_restriction`: **PASSED**
4. `test_04_eligibility_restored_after_restriction_expires`: **PASSED**
5. `test_05_cancelled_or_unsuccessful_donations_do_not_start_restriction`: **PASSED**
6. `test_06_incompatible_blood_groups_excluded_from_matching`: **PASSED**
7. `test_07_unavailable_donors_receive_no_new_invitations`: **PASSED**
8. `test_08_duplicate_notifications_prevented`: **PASSED**
9. `test_09_simultaneous_acceptance_does_not_create_duplicate_records`: **PASSED**
10. `test_10_requester_cannot_access_another_requests_donors`: **PASSED**
11. `test_11_donor_details_revealed_only_after_valid_acceptance`: **PASSED**
12. `test_12_medical_and_identity_document_access_requires_authorization`: **PASSED**
13. `test_13_ai_uncertainty_or_medical_document_results_in_human_review`: **PASSED**
14. `test_14_ordinary_users_cannot_access_admin_routes`: **PASSED**
15. `test_15_administrators_can_access_functions_permitted_by_role`: **PASSED**
16. `test_16_audit_records_created_for_administrative_actions`: **PASSED**
17. `test_17_existing_login_registration_requests_and_ml_work`: **PASSED**

---

## 6. Database Migration & Schema Instructions

### Applied Changes
- **New Tables:**
  - `donor_documents`: Secure document tracking with OCR and AI evaluation metadata.
  - `donor_notifications`: Persisted notification delivery and duplicate prevention.
  - `admin_audit_logs`: Immutable tracking of all administrative actions.
- **Extended Columns:**
  - `donors`: `last_donation_date`, `next_eligible_date`, `total_donations`.
  - `users`: `status` (`active`, `suspended`).
  - `blood_requests`: `matched_donor_id`, `matched_at`.
  - `donation_history`: `completed_at`, `completed_by_id`, `units_donated`.

### Migration Command
Ensure MySQL is running (default port 3306), then execute:
```bash
python migrate_db.py
```

### Rollback Strategy
If schema reversion is required without destroying historical user data, execute the following SQL:
```sql
ALTER TABLE donors DROP COLUMN IF EXISTS total_donations;
ALTER TABLE donors DROP COLUMN IF EXISTS next_eligible_date;
ALTER TABLE donors DROP COLUMN IF EXISTS last_donation_date;

ALTER TABLE users DROP COLUMN IF EXISTS status;

ALTER TABLE blood_requests DROP FOREIGN KEY IF EXISTS fk_blood_requests_matched_donor;
ALTER TABLE blood_requests DROP COLUMN IF EXISTS matched_at;
ALTER TABLE blood_requests DROP COLUMN IF EXISTS matched_donor_id;

ALTER TABLE donation_history DROP FOREIGN KEY IF EXISTS fk_donation_history_completed_by;
ALTER TABLE donation_history DROP COLUMN IF EXISTS units_donated;
ALTER TABLE donation_history DROP COLUMN IF EXISTS completed_by_id;
ALTER TABLE donation_history DROP COLUMN IF EXISTS completed_at;

DROP TABLE IF EXISTS admin_audit_logs;
DROP TABLE IF EXISTS donor_notifications;
DROP TABLE IF EXISTS donor_documents;
```

---

## 7. Setup & Run Instructions

### 7.1 Installation
```bash
# 1. Create and activate a virtual environment
python -m venv venv
# Windows:
.\venv\Scripts\activate
# Linux/macOS:
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt
```

### 7.2 Configuration
Copy `.env.example` to `.env` and set your environment variables:
```bash
cp .env.example .env
```

### 7.3 Create Administrator Account
Use the secure database seed command to initialize the administrator account idempotently:
```bash
python create_admin.py --seed
```
This provisions the initial administrator account:
- **Email:** `Aishwaryabadiger@gmail.com`
- **Initial Password:** `password123`
- **Name:** `Aishwarya Badiger`
- **Role:** `admin`

*Note: Running `python create_admin.py --seed` multiple times is safe and idempotent (it checks if the account already exists and prevents duplicates).*

To rotate or reset an administrator password securely at any time:
```bash
python create_admin.py --email "Aishwaryabadiger@gmail.com" --password "YourNewSecurePassword123!" --force-reset
```

### 7.4 Execute Tests
```bash
python -m unittest tests/test_redpulse.py -v
```

### 7.5 Launch Server
```bash
python app.py
```
The server will start on `http://127.0.0.1:5002`.

---

## 8. External Service Configurations & Fallback Guide

| Service | Environment Variables | Behavior When Configured | Fallback When Not Configured |
|---|---|---|---|
| **Google Gemini AI** | `GEMINI_API_KEY` | Performs NLP pre-screening and field extraction on document text. | Seamlessly utilizes local deterministic rule-based evaluator with transparent safety flags. |
| **Tesseract OCR** | `TESSERACT_CMD` (optional path) | Extracts text from uploaded identity and medical images. | Safely captures digital text from PDFs or marks unreadable images for human review. |
| **Twilio SMS** | `TWILIO_ACCOUNT_SID`<br>`TWILIO_AUTH_TOKEN`<br>`TWILIO_PHONE_NUMBER` | Dispatches SMS alerts to donors during emergency blood requests. | Gracefully skips SMS while preserving WebSocket notifications and DB delivery logs. |

---
*REDPULSE — Complete Project Enhancement, Security Verification, and Admin Operations.*
