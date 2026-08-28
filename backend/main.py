"""
LabSecure AI v2 — FastAPI Application Entry Point
Initializes all subsystems and mounts API routers.
"""

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from backend.config import get_config
from backend import dependencies
from backend.api import users, schedules, permissions, events, guests, emergency, cameras, ws_feed, rooms, auth
from backend.api import door_controller as door_ctrl
from backend.utils.sim_clock import router as sim_clock_router

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("server_debug.log", mode="a"),
    ]
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown lifecycle."""
    logger.info("=" * 60)
    logger.info("  LabSecure AI v2 — Starting Up")
    logger.info("=" * 60)

    # ── Production Security Validation ────────────────────
    import os
    _cfg_debug = app_config.get("debug", False)
    _jwt_secret = os.environ.get("LABSECURE_JWT_SECRET", "")
    _is_dev_secret = (not _jwt_secret) or _jwt_secret == "DEV_SECRET_KEY_CHANGE_ME_IN_PROD"
    if _is_dev_secret and not _cfg_debug:
        raise RuntimeError(
            "STARTUP ABORTED: LABSECURE_JWT_SECRET is not set or uses the insecure dev default. "
            "Set a strong random secret (e.g. `openssl rand -hex 32`) before running in production."
        )

    _master_key = os.environ.get("LABSECURE_MASTER_KEY", "")
    if not _master_key and not _cfg_debug:
        logger.warning(
            "⚠️ LABSECURE_MASTER_KEY is not set. The encryption key will be auto-generated "
            "and saved to .master.key — THIS FILE MUST BE BACKED UP or all biometric data "
            "will be permanently unrecoverable if the container is recreated."
        )

    # ── Seed Default Admin ─────────────────────────────────
    try:
        from backend.db.repositories import AdminRepository
        from backend.db.schemas import AdminCreate
        admins = AdminRepository.get_all()
        if not admins:
            default_user = os.environ.get("ADMIN_DEFAULT_USER", "admin")
            default_pass = os.environ.get("ADMIN_DEFAULT_PASS", "")
            if not default_pass:
                import secrets as _secrets
                default_pass = _secrets.token_urlsafe(16)
                logger.warning(
                    f"⚠️ ADMIN_DEFAULT_PASS not set. Creating initial admin '{default_user}' "
                    f"with auto-generated password: {default_pass}\n"
                    "  ↳ Save this password — it will not be shown again!"
                )
            else:
                logger.warning(
                    f"⚠️ No admins found. Creating initial admin account ('{default_user}'). "
                    "Change this password immediately via Admin Accounts page!"
                )
            AdminRepository.create(AdminCreate(username=default_user, password=default_pass))
    except Exception as e:
        logger.warning(f"Failed to check/seed default admin: {e}")

    # ── Initialize Firebase ────────────────────────────────
    try:
        from backend.db.firebase_client import init_firebase
        init_firebase()
        logger.info("✓ Firebase initialized")
    except Exception as e:
        logger.warning(f"✗ Firebase init failed (will retry on first use): {e}")

    # ── Start Event Batch Writer ───────────────────────────
    try:
        from backend.db.repositories import start_event_writer
        start_event_writer()
        logger.info("✓ Event batch writer started")
    except Exception as e:
        logger.warning(f"✗ Event batch writer failed: {e}")

    # ── Initialize Access Controller ───────────────────────
    try:
        from backend.core.access_control import AccessController
        dependencies.access_controller = AccessController()
        logger.info("✓ Access Controller initialized")
    except Exception as e:
        logger.warning(f"✗ Access Controller init failed: {e}")

    # ── Initialize Anomaly Detector ─────────────────────  
    try:
        from backend.core.anomaly_detector import AnomalyDetector
        dependencies.anomaly_detector = AnomalyDetector.from_config()
        logger.info("✓ Anomaly Detector initialized")
    except Exception as e:
        logger.warning(f"✗ Anomaly Detector init failed: {e}")

    # ── Initialize Camera Monitor ─────────────────────────
    try:
        from backend.services.camera_monitor import CameraMonitor
        dependencies.camera_monitor = CameraMonitor()
        dependencies.camera_monitor.start()
        cameras.set_monitor(dependencies.camera_monitor)
        logger.info("✓ Camera Monitor started")
    except Exception as e:
        logger.warning(f"✗ Camera Monitor init failed: {e}")

    # ── Initialize Vision Pipeline ────────────────────────
    try:
        from backend.vision.pipeline import VisionPipeline
        from backend.services.face_db_manager import load_face_database

        face_db, user_info_map = load_face_database()
        logger.info(f"✓ Loaded {len(face_db)} face descriptor(s) from Firestore (Users & Guests)")

        dependencies.vision_pipeline = VisionPipeline(
            face_database=face_db,
            user_info=user_info_map,
            on_access_event=_handle_access_event,
        )
        dependencies.vision_pipeline.start()
        cameras.set_pipeline(dependencies.vision_pipeline)
        ws_feed.set_pipeline(dependencies.vision_pipeline)
        logger.info("✓ Vision Pipeline started")
    except Exception as e:
        logger.warning(f"✗ Vision Pipeline start failed: {e}")
        logger.warning("  System will run without live face recognition")

    # ── Start Door Auto-Lock Thread ────────────────────────
    try:
        from backend.api.door_controller import start_autolock
        start_autolock()
        logger.info("✓ Door auto-lock thread started")
    except Exception as e:
        logger.warning(f"✗ Door auto-lock thread failed: {e}")

    # ── Database Biometric Encryption Migration ────────────
    # Runs once: gated by a 'biometric_migration_v1_complete' flag in Firestore.
    # After the first successful run the flag is set and this block is a no-op.
    try:
        from backend.db.firebase_client import get_firestore
        from backend.core.encryption import BiometricEncryptor
        import numpy as np
        from google.cloud import firestore

        db = get_firestore()

        # Check migration flag — skip if already completed
        migration_flag_ref = db.collection("_system").document("biometric_migration_v1")
        flag_doc = migration_flag_ref.get()
        if flag_doc.exists and flag_doc.to_dict().get("complete"):
            logger.info("✓ Biometric migration already completed — skipping.")
        else:
            encryptor = BiometricEncryptor()

            # 1. Migrate Users
            users_ref = db.collection("users").stream()
            migrated_users = 0
            for doc in users_ref:
                data = doc.to_dict()
                if "face_descriptor" in data and "face_descriptor_encrypted" not in data:
                    desc = data["face_descriptor"]
                    if desc and isinstance(desc, list) and len(desc) in (128, 512):
                        embedding_arr = np.array(desc, dtype=np.float32)
                        serialized = BiometricEncryptor.serialize_embedding(embedding_arr)
                        encrypted_payload = encryptor.encrypt(serialized)
                        db.collection("users").document(doc.id).update({
                            "face_descriptor_encrypted": encrypted_payload,
                            "face_descriptor": firestore.DELETE_FIELD,
                        })
                        migrated_users += 1
            if migrated_users > 0:
                logger.info(f"✓ Migrated {migrated_users} user face descriptors to encrypted format.")

            # 2. Migrate Guests
            guests_ref = db.collection("guests").stream()
            migrated_guests = 0
            for doc in guests_ref:
                data = doc.to_dict()
                if "face_descriptor" in data and "face_descriptor_encrypted" not in data:
                    desc_str = data["face_descriptor"]
                    if desc_str and isinstance(desc_str, str):
                        try:
                            desc = [float(x) for x in desc_str.split(",") if x.strip()]
                            if len(desc) in (128, 512):
                                embedding_arr = np.array(desc, dtype=np.float32)
                                serialized = BiometricEncryptor.serialize_embedding(embedding_arr)
                                encrypted_payload = encryptor.encrypt(serialized)
                                db.collection("guests").document(doc.id).update({
                                    "face_descriptor_encrypted": encrypted_payload,
                                    "face_descriptor": firestore.DELETE_FIELD,
                                })
                                migrated_guests += 1
                        except Exception:
                            pass
                    elif isinstance(desc_str, list) and len(desc_str) in (128, 512):
                        embedding_arr = np.array(desc_str, dtype=np.float32)
                        serialized = BiometricEncryptor.serialize_embedding(embedding_arr)
                        encrypted_payload = encryptor.encrypt(serialized)
                        db.collection("guests").document(doc.id).update({
                            "face_descriptor_encrypted": encrypted_payload,
                            "face_descriptor": firestore.DELETE_FIELD,
                        })
                        migrated_guests += 1
            if migrated_guests > 0:
                logger.info(f"✓ Migrated {migrated_guests} guest face descriptors to encrypted format.")

            # Mark migration as complete so it never runs again
            migration_flag_ref.set({"complete": True, "migrated_at": firestore.SERVER_TIMESTAMP})
            logger.info("✓ Biometric migration flag set — future startups will skip this step.")
    except Exception as migration_err:
        logger.warning(f"Skipping database biometric migration: {migration_err}")

    # ── Start Automated Data Retention Scheduler ─────────────
    try:
        from backend.services.retention import purge_expired_guest_biometrics, purge_old_events
        import asyncio

        async def retention_scheduler():
            while True:
                try:
                    purge_expired_guest_biometrics()
                    purge_old_events(retention_days=90)
                except Exception as scheduler_err:
                    logger.error(f"Error in data retention job: {scheduler_err}")
                # Run once every 24 hours
                await asyncio.sleep(24 * 3600)

        asyncio.create_task(retention_scheduler())
        logger.info("✓ Automated Data Retention Scheduler started")
    except Exception as scheduler_init_err:
        logger.warning(f"✗ Automated Biometric Data Retention Scheduler init failed: {scheduler_init_err}")

    logger.info("=" * 60)
    logger.info("  LabSecure AI v2 — Ready")
    logger.info("=" * 60)

    yield

    # ── Shutdown ──────────────────────────────────────────
    logger.info("Shutting down LabSecure AI v2...")

    if dependencies.vision_pipeline:
        dependencies.vision_pipeline.stop()

    try:
        from backend.api.door_controller import stop_autolock
        stop_autolock()
    except Exception:
        pass

    if dependencies.camera_monitor:
        dependencies.camera_monitor.stop()

    # Flush remaining events before exiting
    try:
        from backend.db.repositories import stop_event_writer
        stop_event_writer()
        logger.info("✓ Event batch writer stopped")
    except Exception:
        pass

    logger.info("Shutdown complete.")


def _handle_access_event(camera_id: str, user_id: Optional[str], identity: dict):
    """Callback from vision pipeline when a face is recognized, unknown, or spoofed."""
    from backend.db.schemas import EventCreate, EventType, EventSeverity
    from backend.db.repositories import EventRepository

    try:
        status = identity.get("status", "unknown")
        embedding = identity.get("embedding")

        if status == "unknown" or user_id is None:
            # Report to anomaly detector with face embedding for cross-camera correlation
            if dependencies.anomaly_detector:
                dependencies.anomaly_detector.report_unknown(camera_id, embedding=embedding)

            EventRepository.create(EventCreate(
                type=EventType.UNKNOWN_FACE,
                camera_id=camera_id,
                details={"confidence": identity.get("confidence", 0), "liveness": identity.get("liveness_score", 0)},
                severity=EventSeverity.WARNING,
            ))
        else:
            # Run access validation
            if dependencies.access_controller:
                decision = dependencies.access_controller.validate(
                    user_id=user_id,
                    role=identity.get("role"),
                    is_live=identity.get("is_live", True),
                    liveness_score=identity.get("liveness_score", 1.0),
                )

                EventRepository.create(EventCreate(
                    type=decision.event_type,
                    user_id=user_id,
                    camera_id=camera_id,
                    details={
                        "name": identity.get("name"),
                        "role": identity.get("role"),
                        "confidence": identity.get("confidence"),
                        "liveness": identity.get("liveness_score"),
                        "reason": decision.reason,
                    },
                    severity=EventSeverity.INFO if decision.granted else EventSeverity.WARNING,
                ))
    except Exception as e:
        logger.error(f"Access event handler error: {e}")


# ── Create FastAPI App ─────────────────────────────────────

app_config = get_config("app")

app = FastAPI(
    title="LabSecure AI v2",
    description="Enterprise-grade biometric access control for University Telematics Lab",
    version=app_config.get("version", "2.0.0"),
    lifespan=lifespan,
)

# CORS for React dev server & web clients
cors_origins = app_config.get("cors_origins", [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
])
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning", "X-Pico-Key"],
)

# Mount routers
app.include_router(users.router)
app.include_router(schedules.router)
app.include_router(permissions.router)
app.include_router(events.router)
app.include_router(guests.router)
app.include_router(emergency.router)
app.include_router(cameras.router)
app.include_router(rooms.router)
app.include_router(auth.router)
app.include_router(ws_feed.router)
app.include_router(door_ctrl.router)
app.include_router(sim_clock_router)


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "vision_pipeline": dependencies.vision_pipeline is not None,
        "camera_monitor": dependencies.camera_monitor is not None,
        "access_controller": dependencies.access_controller is not None,
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Mask raw internal stack traces while logging full details for security auditing."""
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )
    logger.exception(f"Unhandled server error on {request.method} {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. The incident has been recorded for security audit."},
    )


# ── Production Static Frontend (SPA) ──────────────────────
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pathlib import Path

frontend_dist = Path(__file__).parent.parent / "frontend" / "dist"
if frontend_dist.exists() and (frontend_dist / "index.html").exists():
    assets_dir = frontend_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        file_path = frontend_dist / full_path
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(frontend_dist / "index.html")
else:
    @app.get("/")
    def root():
        return {
            "name": "LabSecure AI v2",
            "version": app_config.get("version", "2.0.0"),
            "status": "operational",
        }
