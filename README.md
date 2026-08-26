# 🏢 LabSecure AI v2 — Enterprise Physical Access Control & Computer Vision Platform

LabSecure AI is an enterprise-grade biometric access control, multi-camera surveillance, and physical door security system powered by **100% commercial-friendly computer vision algorithms (Apache 2.0)** and cloud real-time telemetry.

---

## ⚡ Key Capabilities

* **Commercial-Friendly Vision Engine:** OpenCV YuNet (Ultra-fast face detection) + SFace (128-d cosine recognition) under Apache 2.0 with $O(1)$ vectorized BLAS database matching.
* **Biometric Privacy & Compliance (BIPA / GDPR):** Hardware-accelerated **AES-256-GCM** encryption for all biometric templates, dynamic key derivation with per-record salts and nonces, and automated 90-day data retention purging.
* **Enterprise NVR & DVR Multi-Channel Probing:** Native RTSP discovery and batch channel import for **Hikvision, Dahua, Uniview, Reolink, Axis, Amcrest, Hanwha (Samsung)**, and generic ONVIF recorders.
* **Role-Based Access Control (RBAC):** Time-window scheduling with day-specific overrides, room assignments, guest access expiration, and emergency lockdown controls.
* **Hardware & Simulation Ready:** Raspberry Pi Pico servo door controller support and virtual door simulation interface.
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

* **Frontend UI:** `http://localhost:5173`
* **Backend API Docs (Swagger):** `http://localhost:8000/docs`

---

### 2. Docker Compose (Production Deployment)

```bash
docker compose up -d --build
```

Access the unified application at `http://localhost:8000`.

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

## 📄 License

This project is licensed under the **Apache 2.0 License** — allowing commercial use, distribution, and modification without non-commercial restrictions or licensing fees.
