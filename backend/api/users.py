"""
LabSecure AI v2 — User Management API
CRUD endpoints for managing lab users and their face enrollments.
"""

import logging

from fastapi import APIRouter, HTTPException, UploadFile, File, Depends

from backend.db.schemas import UserModel, UserCreate, UserUpdate, UserRole, EventCreate, EventType, EventSeverity, AdminModel
from backend.db.repositories import UserRepository, EventRepository
from backend.api.auth import get_current_admin

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users", tags=["Users"])


@router.get("/", response_model=list[UserModel])
def list_users(active_only: bool = False, current_admin: AdminModel = Depends(get_current_admin)):
    """List all users, optionally filtering to active only (requires admin authentication)."""
    return UserRepository.get_all(active_only=active_only)


@router.get("/descriptors")
def get_all_descriptors(current_admin: AdminModel = Depends(get_current_admin)):
    """Return face descriptors for all enrolled users (requires admin authentication)."""
    return UserRepository.get_all_descriptors()


@router.get("/{user_id}", response_model=UserModel)
def get_user(user_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Get a single user by ID (requires admin authentication)."""
    user = UserRepository.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.post("/", response_model=UserModel, status_code=201)
def create_user(data: UserCreate, current_admin: AdminModel = Depends(get_current_admin)):
    """Create a new user (requires admin authentication)."""
    user = UserRepository.create(data)

    # Log event
    EventRepository.create(EventCreate(
        type=EventType.USER_CREATED,
        user_id=user.id,
        details={"name": user.name, "role": user.role.value if hasattr(user.role, 'value') else user.role, "created_by": current_admin.username},
        severity=EventSeverity.INFO,
    ))

    return user


@router.put("/{user_id}", response_model=UserModel)
def update_user(user_id: str, data: UserUpdate, current_admin: AdminModel = Depends(get_current_admin)):
    """Update user fields (requires admin authentication)."""
    user = UserRepository.update(user_id, data)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Log role changes
    if data.role is not None:
        EventRepository.create(EventCreate(
            type=EventType.ROLE_CHANGE,
            user_id=user_id,
            details={"new_role": data.role.value if hasattr(data.role, 'value') else str(data.role), "name": user.name, "updated_by": current_admin.username},
            severity=EventSeverity.WARNING,
        ))

    # Log general updates (name, student_id, active status)
    changes = {}
    if data.name is not None:
        changes["name"] = data.name
    if data.student_id is not None:
        changes["student_id"] = data.student_id
    if data.active is not None:
        changes["active"] = data.active
    if changes:
        EventRepository.create(EventCreate(
            type=EventType.USER_UPDATED,
            user_id=user_id,
            details={"name": user.name, **changes, "updated_by": current_admin.username},
            severity=EventSeverity.INFO,
        ))

    return user


@router.delete("/{user_id}")
def delete_user(user_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Delete a user (requires admin authentication)."""
    user = UserRepository.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not UserRepository.delete(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    EventRepository.create(EventCreate(
        type=EventType.USER_DELETED,
        user_id=user_id,
        details={"name": user.name, "role": user.role.value if hasattr(user.role, 'value') else user.role, "deleted_by": current_admin.username},
        severity=EventSeverity.WARNING,
    ))

    return {"status": "deleted", "user_id": user_id}



@router.post("/{user_id}/enroll-face")
async def enroll_face(user_id: str, photo: UploadFile = File(...), current_admin: AdminModel = Depends(get_current_admin)):
    """
    Enroll a face for a user.
    Runs InsightFace detection in a thread-pool executor so the FastAPI event loop
    stays responsive during the 200-400ms CPU inference (GIL-friendly).
    """
    import asyncio
    import cv2
    import numpy as np
    import logging
    from backend import dependencies

    log = logging.getLogger(__name__)

    # Verify user exists
    user = UserRepository.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Check biometric consent
    if not getattr(user, "biometric_consent", False):
        raise HTTPException(
            status_code=400,
            detail="Biometric enrollment denied. Consent form has not been signed for this user."
        )

    # Validate file size (max 10 MB) and MIME type before running inference
    MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
    ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
    if photo.size is not None and photo.size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Photo exceeds the 10 MB size limit.")
    content_type = (photo.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type '{content_type}'. Accepted: JPEG, PNG, WebP."
        )

    # Read photo bytes (fast — no inference yet)
    image_bytes = await photo.read()
    if len(image_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Photo exceeds the 10 MB size limit.")
    nparr = np.frombuffer(image_bytes, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Could not decode image — ensure it is a valid JPEG/PNG.")

    pipeline = dependencies.vision_pipeline
    if pipeline is None:
        raise HTTPException(status_code=503, detail="Vision pipeline is not running.")

    # ── Run InsightFace inference in a thread pool ────────────
    # This releases the asyncio event loop while waiting for the inference lock,
    # so other HTTP requests (UI, health checks, etc.) remain responsive.
    loop = asyncio.get_event_loop()
    try:
        faces = await loop.run_in_executor(None, pipeline.face_engine.detect, frame)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Face embedding extraction failed: {e}")

    if not faces:
        raise HTTPException(status_code=422, detail="No face detected. Please use a clear, well-lit frontal photo.")
    if len(faces) > 1:
        raise HTTPException(status_code=422, detail=f"{len(faces)} faces detected. Please capture only one face.")

    # Quality checks on the FACE crop only — full-frame Laplacian fails on
    # smooth walls / large backgrounds even when the face itself is usable.
    face_crop = pipeline.face_engine.get_face_crop(frame, faces[0]["bbox"], padding=10)
    if face_crop is None or face_crop.size == 0:
        raise HTTPException(status_code=422, detail="Could not crop face region. Please center your face and try again.")
    gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY)
    mean_brightness = float(gray.mean())
    if mean_brightness < 35:
        raise HTTPException(status_code=422, detail="Face photo is too dark. Please provide a well-lit photo.")
    if mean_brightness > 230:
        raise HTTPException(status_code=422, detail="Face photo is overexposed. Please reduce bright lighting.")
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # Webcam face crops often land ~25–80; reject only truly soft/out-of-focus faces.
    if sharpness < 20:
        raise HTTPException(
            status_code=422,
            detail=f"Face photo is too blurry (sharpness {sharpness:.0f}, need 20+). Please take a clearer picture.",
        )
    log.info(
        f"Enrollment quality for {user_id}: brightness={mean_brightness:.1f}, "
        f"sharpness={sharpness:.1f}, face_crop={face_crop.shape}"
    )

    embedding: np.ndarray = faces[0]["embedding"]
    if embedding is None:
        raise HTTPException(status_code=422, detail="Could not extract embedding. Please try a different photo.")

    desc_list: list[float] = embedding.tolist()

    # Save descriptor to Firestore (encrypted at rest)
    blob_path = f"face_photos/{user_id}/photo.jpg"
    try:
        UserRepository.update_face_data(user_id, desc_list, blob_path)
    except ValueError as key_err:
        raise HTTPException(
            status_code=503,
            detail=f"Biometric encryption unavailable: {key_err}",
        )
    log.info(f"Saved {len(desc_list)}-dim face descriptor for user {user_id}")

    # Hot-reload pipeline database (so recognition works immediately, no restart needed)
    try:
        from backend.services.face_db_manager import reload_pipeline_database
        reload_pipeline_database(pipeline)
    except Exception as reload_err:
        log.warning(f"Pipeline hot-reload after enrollment failed: {reload_err}")

    # Upload photo to Firebase Storage encrypted at rest (AES-256-GCM)
    try:
        from backend.db.firebase_client import get_storage_bucket
        from backend.core.encryption import BiometricEncryptor
        bucket = get_storage_bucket()
        if bucket:
            encryptor = BiometricEncryptor()
            encrypted_photo_bytes = encryptor.encrypt(image_bytes)
            blob = bucket.blob(blob_path)
            blob.upload_from_string(encrypted_photo_bytes, content_type="application/octet-stream")
    except Exception as upload_err:
        log.warning(f"Photo upload to Firebase Storage failed for {user_id}: {upload_err}")

    EventRepository.create(EventCreate(
        type=EventType.FACE_ENROLLED,
        user_id=user_id,
        details={
            "name": user.name,
            "role": user.role.value if hasattr(user.role, "value") else user.role,
            "embedding_dim": len(desc_list),
            "subject": "user",
        },
        severity=EventSeverity.INFO,
    ))

    return {
        "status": "enrolled",
        "user_id": user_id,
        "embedding_dim": len(desc_list),
        "face_encoding_ref": blob_path,
    }


@router.get("/{user_id}/photo")
def get_user_photo(user_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Fetch and decrypt the user's enrolled biometric photo (requires admin authentication)."""
    from fastapi.responses import Response
    from backend.db.firebase_client import get_storage_bucket
    from backend.core.encryption import BiometricEncryptor

    user = UserRepository.get_by_id(user_id)
    if not user or not user.face_encoding_ref:
        raise HTTPException(status_code=404, detail="Photo not found for this user")

    bucket = get_storage_bucket()
    if not bucket:
        raise HTTPException(status_code=503, detail="Storage service unavailable")

    blob = bucket.blob(user.face_encoding_ref)
    if not blob.exists():
        raise HTTPException(status_code=404, detail="Photo file not found in storage")

    raw_bytes = blob.download_as_bytes()
    try:
        encryptor = BiometricEncryptor()
        decrypted_jpeg = encryptor.decrypt(raw_bytes)
    except Exception:
        # Fallback if legacy plaintext photo
        decrypted_jpeg = raw_bytes

    return Response(content=decrypted_jpeg, media_type="image/jpeg")


@router.post("/{user_id}/gdpr-erase")
def gdpr_erase_user(user_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """
    GDPR Article 17 'Right to be Forgotten' & BIPA permanent erasure endpoint.
    Permanently destroys biometric templates, encrypted photo storage, and user records.
    Requires superadmin role.
    """
    if current_admin.role != "admin":
        raise HTTPException(status_code=403, detail="Superadmin privilege required for GDPR erasure.")

    user = UserRepository.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # 1. Delete photo from storage if exists
    if user.face_encoding_ref:
        try:
            from backend.db.firebase_client import get_storage_bucket
            bucket = get_storage_bucket()
            if bucket:
                blob = bucket.blob(user.face_encoding_ref)
                if blob.exists():
                    blob.delete()
        except Exception as st_err:
            log.warning(f"Failed to delete storage blob during GDPR erase: {st_err}")

    # 2. Hard delete user document from Firestore
    UserRepository.delete(user_id)

    # 3. Hot reload vision pipeline to immediately remove from live gallery
    try:
        from backend.services.face_db_manager import reload_pipeline_database
        reload_pipeline_database()
    except Exception as rl_err:
        log.warning(f"Pipeline reload failed during GDPR erase: {rl_err}")

    # 4. Log compliance erasure audit event
    EventRepository.create(EventCreate(
        type=EventType.GDPR_ERASURE,
        user_id=user_id,
        details={
            "name": user.name,
            "action": "permanently_erased",
            "erased_by": current_admin.username,
            "compliance": "GDPR_Art17_BIPA",
        },
        severity=EventSeverity.WARNING,
    ))

    return {
        "status": "erased",
        "user_id": user_id,
        "message": "Biometric templates, credentials, and records permanently shredded.",
    }

