# 🏢 LabSecure AI v2 — Enterprise Physical Access Control & Computer Vision Platform

LabSecure AI is an enterprise-grade biometric access control, multi-camera surveillance, and physical door security system powered by **100% commercial-friendly computer vision algorithms (Apache 2.0)** and a fully local datastore.

---

## ⚡ Key Capabilities

* **Commercial-Friendly Vision Engine:** OpenCV YuNet (Ultra-fast face detection) + SFace (128-d cosine recognition) under Apache 2.0 with $O(1)$ vectorized BLAS database matching.
* **Biometric Privacy Controls:** **AES-256-GCM** encryption for all biometric templates, per-record salts and nonces, ciphertext bound to its owning record (AAD) so a template cannot be replayed onto another identity, subject access export (GDPR Art. 15), erasure endpoints (Art. 17), and an enforced retention schedule. These are the technical measures BIPA and GDPR call for — they are not a compliance certification, and a deployment still needs its own consent forms, privacy notice, and DPA.
* **Enterprise NVR & DVR Multi-Channel Probing:** Native RTSP discovery and batch channel import for **Hikvision, Dahua, Uniview, Reolink, Axis, Amcrest, Hanwha (Samsung)**, and generic ONVIF recorders.
* **Role-Based Access Control (RBAC):** Time-window scheduling with day-specific overrides, room assignments, guest access expiration, and emergency lockdown controls.
* **Hardware & Simulation Ready:** Raspberry Pi Pico servo door controller support (shared-secret authenticated) and virtual door simulation interface.
* **Operations:** Structured JSON logging with per-request trace ids, Prometheus metrics at `/metrics`, Redis-backed rate limiting and session revocation, and TOTP multi-factor authentication for admin accounts.
* **No Cloud Dependency:** All data — users, schedules, audit events, encrypted
  biometric templates and enrollment photographs — lives in a local SQLite
  database on the appliance. Nothing leaves the customer's premises, and door
  decisions do not depend on internet reachability.
* **Cross-Platform & Containerized:** Native one-click launcher for Windows, macOS, and Linux, plus production multi-stage Docker and Docker Compose stacks.

---

## 🚀 Quick Start

### 1. Native Launcher (Recommended for Development)

Clone the repository and start all services (FastAPI Backend + React Frontend + Port Manager) with a single command:

```bash
# Clone repository
git clone https://github.com/Fathelo01/LabSecure-AI-Final-version-.git
cd LabSecure-AI-Final-version-

# Launch Full Stack (Windows, macOS, Linux)
python run.py
```

**On Windows**, run the same command from PowerShell or Command Prompt:

```bash
python run.py
```

The launcher detects the platform: it uses `.venv\Scripts\python.exe`, invokes
`npm.cmd`, and clears stale ports with `netstat`/`taskkill` instead of
`lsof`/`pgrep`. Requirements install `tzdata` on Windows, which `zoneinfo` needs
— without it every schedule silently falls back to UTC and runs at the wrong
hour.

Prerequisites on Windows: Python 3.12+, Node 20+, and (optional) Redis. Without
Redis the app runs single-process fine; see the note in
[docs/OPERATIONS.md](docs/OPERATIONS.md).

* **Frontend UI:** `http://localhost:5173`
* **Backend API Docs (Swagger):** `http://localhost:8000/docs`

---

### 2. Docker Compose (Production Deployment)

Copy the environment template and fill in the required secrets — the stack
refuses to start with defaults:

```bash
cp .env.example .env
```

Generate the two keys:

```bash
openssl rand -hex 32
```

Then bring the stack up (app + Redis):

```bash
docker compose up -d --build
```

Access the unified application at `http://localhost:8000`.

> **Back up `LABSECURE_MASTER_KEY` before enrolling anyone.** It is the only
> thing that can decrypt stored face templates; there is no recovery path.

---

## 🧭 System Architecture & Route Map

### Frontend Navigation Routes

| Route | View | Description |
| :--- | :--- | :--- |
| `/` | **Insights Dashboard** | Real-time security metrics, entry counts, and system status |
| `/feed` | **Live Camera Feed** | Real-time WebSocket video streams with bounding box overlays |
| `/doors` | **Door Simulation** | Visual interactive door locks with knock & scan simulators |
| `/doors/:roomId` | **Door Room View** | Individual door access terminal and room details |
| `/events` | **Audit Event Log** | Real-time security audit trails with CSV and JSON compliance export |
| `/cameras` | **Camera Health & NVR** | Multi-channel NVR scanner, RTSP prober, and stream manager |
| `/rooms` | **Room Management** | Physical rooms, floor mapping, and door assignments |
| `/users` | **User Directory** | Identity management, face enrollment, and biometric consent |
| `/schedule` | **Access Schedules** | Granular per-role and per-day access time windows |
| `/permissions` | **Permission Matrix** | Room-level authorization rules |
| `/guests` | **Guest Passes** | Time-limited visitor passes with automatic expiration |
| `/emergency` | **Emergency Control** | 1-click facility emergency lockdown toggle |
| `/admins` | **Admin Accounts** | RBAC operator and administrator credential manager |

---

## 🧪 Testing & Verification

Run the automated 24-test unit suite:

```bash
# Python Backend Test Suite
pytest tests/

# Frontend TypeScript Verification & Build
cd frontend && npm run build
```

---

## ⚠️ Security Scope

Read before deploying this as a security control:

* **Liveness detection is heuristic, not certified.** The passive texture/edge/colour
  check raises the cost of a printed-photo attack but has not been tested against
  ISO/IEC 30107-3 and can be defeated by a high-quality screen replay. Where
  spoofing is in the threat model, pair it with an IR/depth camera or a second
  credential. See `backend/vision/liveness.py` for the full limitations.
* **Back up the master key.** `LABSECURE_MASTER_KEY` (or the persisted
  `.master.key`) decrypts every enrolled template. Lose it and the biometric
  database is permanently unrecoverable. The Docker deployment keeps it on a
  named volume; that is not a backup.
* **Single-tenant by design.** All records live in one flat namespace with no
  tenant scoping. Run one isolated deployment, with its own database and its own
  master key, per customer.
* **Keep clock simulation off.** `ENABLE_SIM_CLOCK` lets the `/api/sim-clock`
  endpoints move the effective time, which changes which schedules are active
  and therefore which doors open. It defaults to off and belongs only in a demo
  environment.
* **Fail-closed behaviour.** Access is denied when the emergency-lockdown state
  cannot be read, when a schedule window is unparseable, and when a liveness
  check fails. Liveness enforcement on door unlock can be disabled with
  `access_control.enforce_liveness_on_unlock`, at the cost of allowing a photo
  or screen replay to open the door.

---

## 🛠 Operations

Installation preconditions, backup/restore, key rotation, and monitoring are in
**[docs/OPERATIONS.md](docs/OPERATIONS.md)**. Two items there are mandatory, not
advisory: a **mechanical key override on every controlled door**, and a **signed
master-key handover** at installation.

```bash
python -m backend.cli backup /var/backups/labsecure-$(date +%F).lsb --verify
python -m backend.cli verify  /var/backups/labsecure-2026-08-28.lsb
python -m backend.cli restore /var/backups/labsecure-2026-08-28.lsb --yes
python -m backend.cli rotate-key --new-key <64-hex> --dry-run
```

An untested backup is not a backup — `--verify` restores the archive into a
throwaway database and proves a real template decrypts under the current key.

## ⚖️ Compliance documents

Drafts for your lawyer to review — **not legal advice, not ready to publish**:

- [Biometric retention & destruction policy](docs/BIOMETRIC-PRIVACY-POLICY-TEMPLATE.md) — BIPA §15(a) requires this to be publicly available
- [Consent and release form](docs/BIOMETRIC-CONSENT-TEMPLATE.md) — BIPA §15(b) requires written release before collection

Both mirror the retention windows the software actually enforces. If
`config.yaml` changes, they must change with it.

## 📄 License

This project is licensed under the **Apache 2.0 License** — see [LICENSE](LICENSE).
Commercial use, distribution, and modification are permitted without
non-commercial restrictions or licensing fees.
