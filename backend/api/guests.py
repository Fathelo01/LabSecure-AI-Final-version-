"""
LabSecure AI v2 — Guest Access API
Register, list, and revoke temporary guest access.
"""

import logging

from fastapi import APIRouter, HTTPException, UploadFile, File, Depends

from backend.db.schemas import GuestModel, GuestCreate, EventCreate, EventType, EventSeverity, AdminModel
from backend.db.repositories import GuestRepository, EventRepository
from backend.api.auth import get_current_admin

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guests", tags=["Guests"])


@router.get("/", response_model=list[GuestModel])
def list_guests(include_expired: bool = False, current_admin: AdminModel = Depends(get_current_admin)):
    """List all guests (requires admin authentication). By default only shows active guests."""
    return GuestRepository.get_all(include_expired=include_expired)


@router.get("/{guest_id}", response_model=GuestModel)
def get_guest(guest_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Get a single guest by ID (requires admin authentication)."""
    guest = GuestRepository.get_by_id(guest_id)
    if not guest:
        raise HTTPException(status_code=404, detail="Guest not found")
    return guest


@router.post("/", response_model=GuestModel, status_code=201)
def register_guest(data: GuestCreate, current_admin: AdminModel = Depends(get_current_admin)):
    """Register a new temporary guest with a time-limited access window (requires admin authentication)."""
    guest = GuestRepository.create(data)

    EventRepository.create(EventCreate(
        type=EventType.GUEST_REGISTERED,
        details={
            "guest_name": guest.name,
            "sponsor_id": guest.sponsor_id,
            "valid_from": data.valid_from.isoformat(),
            "valid_until": data.valid_until.isoformat(),
            "created_by": current_admin.username,
        },
        severity=EventSeverity.INFO,
    ))

    return guest


@router.delete("/{guest_id}")
def revoke_guest(guest_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Revoke a guest's access immediately (requires admin authentication)."""
    if not GuestRepository.revoke(guest_id):
        raise HTTPException(status_code=404, detail="Guest not found")

    EventRepository.create(EventCreate(
        type=EventType.GUEST_REVOKED,
        details={"guest_id": guest_id, "action": "revoked", "revoked_by": current_admin.username},
        severity=EventSeverity.WARNING,
    ))

    return {"status": "revoked", "guest_id": guest_id}


@router.post("/{guest_id}/enroll-face")
async def enroll_guest_face(guest_id: str, photo: UploadFile = File(...), current_admin: AdminModel = Depends(get_current_admin)):
    """
    Enroll a face for a guest.
    Runs InsightFace detection in a thread-pool executor so the FastAPI event loop
    stays responsive during the 200-400ms CPU inference (GIL-friendly).
    """
    import asyncio
    import cv2
    import numpy as np
    import logging
    from backend import dependencies

    log = logging.getLogger(__name__)

    guest = GuestRepository.get_by_id(guest_id)
    if not guest:
        raise HTTPException(status_code=404, detail="Guest not found")

    # Decode image (fast — no inference yet)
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
    loop = asyncio.get_event_loop()
    try:
        faces = await loop.run_in_executor(None, pipeline.face_engine.detect, frame)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Face embedding extraction failed: {e}")

    if not faces:
        raise HTTPException(status_code=422, detail="No face detected. Please use a clear, well-lit frontal photo.")
    if len(faces) > 1:
        raise HTTPException(status_code=422, detail=f"{len(faces)} faces detected. Please capture only one face.")

    # Quality on face crop only (full-frame Laplacian fails on smooth walls).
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
    if sharpness < 20:
        raise HTTPException(
            status_code=422,
            detail=f"Face photo is too blurry (sharpness {sharpness:.0f}, need 20+). Please take a clearer picture.",
        )
    log.info(
        f"Guest enrollment quality for {guest_id}: brightness={mean_brightness:.1f}, "
        f"sharpness={sharpness:.1f}, face_crop={face_crop.shape}"
    )

    embedding: np.ndarray = faces[0]["embedding"]
    if embedding is None:
        raise HTTPException(status_code=422, detail="Could not extract embedding. Please try a different photo.")

    desc_list: list[float] = embedding.tolist()

    # Save descriptor to Firestore (encrypted at rest)
    blob_path = f"face_photos/guests/{guest_id}/photo.jpg"
    try:
        GuestRepository.update_face_data(guest_id, desc_list, blob_path)
    except ValueError as key_err:
        raise HTTPException(
            status_code=503,
            detail=f"Biometric encryption unavailable: {key_err}",
        )
    log.info(f"Saved {len(desc_list)}-dim face descriptor for guest {guest_id}")

    # Hot-reload pipeline database (so guest is recognized immediately)
    try:
        from backend.services.face_db_manager import reload_pipeline_database
        reload_pipeline_database(pipeline)
    except Exception as reload_err:
        log.warning(f"Pipeline hot-reload after guest enrollment failed: {reload_err}")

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
        log.warning(f"Photo upload to Firebase Storage failed for guest {guest_id}: {upload_err}")

    EventRepository.create(EventCreate(
        type=EventType.FACE_ENROLLED,
        details={
            "guest_id": guest_id,
            "name": guest.name,
            "embedding_dim": len(desc_list),
            "subject": "guest",
        },
        severity=EventSeverity.INFO,
    ))

    return {
        "status": "enrolled",
        "guest_id": guest_id,
        "embedding_dim": len(desc_list),
        "face_encoding_ref": blob_path,
    }


@router.get("/{guest_id}/photo")
def get_guest_photo(guest_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Fetch and decrypt the guest's enrolled biometric photo (requires admin authentication)."""
    from fastapi.responses import Response
    from backend.db.firebase_client import get_storage_bucket
    from backend.core.encryption import BiometricEncryptor

    guest = GuestRepository.get_by_id(guest_id)
    if not guest or not guest.face_encoding_ref:
        raise HTTPException(status_code=404, detail="Photo not found for this guest")

    bucket = get_storage_bucket()
    if not bucket:
        raise HTTPException(status_code=503, detail="Storage service unavailable")

    blob = bucket.blob(guest.face_encoding_ref)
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


@router.post("/{guest_id}/gdpr-erase")
def gdpr_erase_guest(guest_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """
    GDPR Article 17 & BIPA permanent erasure endpoint for guest passes.
    Permanently destroys guest biometric templates, encrypted photo storage, and records.
    Requires superadmin role.
    """
    if current_admin.role != "admin":
        raise HTTPException(status_code=403, detail="Superadmin privilege required for GDPR erasure.")

    guest = GuestRepository.get_by_id(guest_id)
    if not guest:
        raise HTTPException(status_code=404, detail="Guest not found")

    # 1. Delete photo from storage if exists
    if guest.face_encoding_ref:
        try:
            from backend.db.firebase_client import get_storage_bucket
            bucket = get_storage_bucket()
            if bucket:
                blob = bucket.blob(guest.face_encoding_ref)
                if blob.exists():
                    blob.delete()
        except Exception as st_err:
            log.warning(f"Failed to delete guest storage blob during GDPR erase: {st_err}")

    # 2. Hard delete guest document from Firestore
    GuestRepository.delete(guest_id)

    # 3. Hot reload vision pipeline
    try:
        from backend.services.face_db_manager import reload_pipeline_database
        reload_pipeline_database()
    except Exception as rl_err:
        log.warning(f"Pipeline reload failed during guest GDPR erase: {rl_err}")

    # 4. Log compliance erasure audit event
    EventRepository.create(EventCreate(
        type=EventType.GDPR_ERASURE,
        details={
            "guest_id": guest_id,
            "name": guest.name,
            "action": "permanently_erased",
            "erased_by": current_admin.username,
            "compliance": "GDPR_Art17_BIPA",
        },
        severity=EventSeverity.WARNING,
    ))

    return {
        "status": "erased",
        "guest_id": guest_id,
        "message": "Guest biometric templates, photo storage, and pass records permanently shredded.",
    }


