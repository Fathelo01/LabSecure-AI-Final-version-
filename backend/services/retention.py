"""
LabSecure AI v2 — Biometric Data Retention Service
Automatically purges biometric face templates and photos for expired guests.
"""

import logging
from datetime import datetime, timezone
from backend.db.datastore import get_datastore, FieldFilter, DELETE_FIELD
from backend.services.photo_storage import get_photo_storage

logger = logging.getLogger(__name__)


def purge_expired_guest_biometrics():
    """Finds all guests where valid_until has passed, and wipes their face templates & photos."""
    db = get_datastore()
    now = datetime.now(timezone.utc)
    
    # Stream all guest records to check validity
    guests_ref = db.collection("guests").stream()
    photos = get_photo_storage()
    
    purged_count = 0
    for doc in guests_ref:
        data = doc.to_dict()
        valid_until = data.get("valid_until")
        if not valid_until:
            continue
            
        now_utc = now.astimezone(timezone.utc) if getattr(now, "tzinfo", None) is not None else now.replace(tzinfo=timezone.utc)
        # Parse stored datetime vs native datetime
        if isinstance(valid_until, datetime):
            vu_utc = valid_until.astimezone(timezone.utc) if valid_until.tzinfo is not None else valid_until.replace(tzinfo=timezone.utc)
            expired = vu_utc < now_utc
        else:
            try:
                # Handle string format if stored as ISO string
                vu_dt = datetime.fromisoformat(str(valid_until).replace("Z", "+00:00"))
                vu_utc = vu_dt.astimezone(timezone.utc) if vu_dt.tzinfo is not None else vu_dt.replace(tzinfo=timezone.utc)
                expired = vu_utc < now_utc
            except Exception:
                expired = False
                
        if expired and (data.get("face_encoding_ref") or "face_descriptor" in data or "face_descriptor_encrypted" in data):
            logger.info(f"Purging expired biometric data for guest: {data.get('name')} (ID: {doc.id})")
            
            # 1. Delete raw image file from Cloud Storage
            photo_ref = data.get("face_encoding_ref")
            if photo_ref:
                try:
                    if photos.delete(photo_ref):
                        logger.info(f"Deleted photo: {photo_ref}")
                except Exception as e:
                    logger.error(f"Failed to delete photo for {doc.id}: {e}")
            
            # 2. Update camera record to wipe fields
            db.collection("guests").document(doc.id).update({
                "face_descriptor": DELETE_FIELD,
                "face_descriptor_encrypted": DELETE_FIELD,
                "face_encoding_ref": DELETE_FIELD,
                "purged_at": now
            })
            purged_count += 1
            
    if purged_count > 0:
        logger.info(f"Successfully purged {purged_count} expired guest biometric records.")


def purge_old_events(retention_days: int = 90) -> int:
    """Purge or prune event log documents older than retention_days (default 90 days)."""
    from datetime import timedelta
    from backend.db.local_store import get_local_store

    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)

    # Always prune the local indexed table — it is the system of record on a
    # deployment.
    local_deleted = get_local_store().purge_events_before(cutoff)
    if local_deleted:
        logger.info(f"Purged {local_deleted} local audit events older than {retention_days} days.")

    try:
        from datetime import timedelta
        db = get_datastore()
        events_ref = db.collection("events").where(filter=FieldFilter("timestamp", "<", cutoff)).limit(500)
        docs = list(events_ref.stream())
        deleted = 0
        batch = db.batch()
        for doc in docs:
            batch.delete(doc.reference)
            deleted += 1
        if deleted > 0:
            batch.commit()
            logger.info(f"Purged {deleted} historical audit log events older than {retention_days} days.")
        return deleted + local_deleted
    except Exception as e:
        logger.warning(f"Error purging old event documents: {e}")
        return local_deleted



def purge_inactive_user_biometrics(inactivity_days: int = 365) -> int:
    """
    Purge face templates for users who have been deactivated longer than the
    retention window.

    BIPA §15(a) requires a published destruction schedule and actual
    destruction — "we keep it until someone asks" is not a policy. Guests were
    already covered by `purge_expired_guest_biometrics`; this closes the same
    gap for regular users.

    The user record itself is kept (it anchors the audit trail, which has its
    own 90-day retention); only the biometric material is destroyed. Full
    record deletion remains a separate, explicit erasure request.
    """
    from datetime import timedelta

    try:
        db = get_datastore()
    except Exception as e:
        logger.warning(f"Cannot purge user biometrics — datastore unavailable: {e}")
        return 0

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=inactivity_days)
    try:
        photos = get_photo_storage()
    except Exception as e:
        # Without storage we cannot destroy the photographs, and a purge that
        # wipes the template while leaving the image behind is worse than no
        # purge — it looks compliant without being so.
        logger.error(f"Photo storage unavailable; skipping user biometric purge: {e}")
        return 0

    purged = 0
    try:
        # Only inactive accounts are candidates; an active user's template is
        # in daily use and must not be destroyed on an age rule.
        docs = db.collection("users").where(filter=FieldFilter("active", "==", False)).stream()
    except Exception as e:
        logger.warning(f"Could not query inactive users: {e}")
        return 0

    for doc in docs:
        data = doc.to_dict() or {}

        has_biometrics = (
            data.get("face_encoding_ref")
            or "face_descriptor" in data
            or "face_descriptor_encrypted" in data
        )
        if not has_biometrics:
            continue

        last_seen = data.get("updated_at") or data.get("created_at")
        if not isinstance(last_seen, datetime):
            # Undatable record: leave it rather than destroy data on a guess.
            logger.debug(f"Skipping user {doc.id} — no usable timestamp for retention.")
            continue

        last_seen_utc = (
            last_seen.astimezone(timezone.utc)
            if last_seen.tzinfo is not None
            else last_seen.replace(tzinfo=timezone.utc)
        )
        if last_seen_utc > cutoff:
            continue

        photo_ref = data.get("face_encoding_ref")
        if photo_ref:
            try:
                photos.delete(photo_ref)
            except Exception as e:
                logger.error(f"Failed to delete photo for user {doc.id}: {e}")

        try:
            db.collection("users").document(doc.id).update({
                "face_descriptor": DELETE_FIELD,
                "face_descriptor_encrypted": DELETE_FIELD,
                "face_encoding_ref": DELETE_FIELD,
                "biometrics_purged_at": now,
            })
        except Exception as e:
            logger.error(f"Failed to purge biometrics for user {doc.id}: {e}")
            continue

        # Destruction is itself an auditable compliance event.
        try:
            from backend.db.repositories import EventRepository
            from backend.db.schemas import EventCreate, EventType, EventSeverity
            EventRepository.create(EventCreate(
                type=EventType.BIOMETRIC_PURGED,
                user_id=doc.id,
                details={
                    "name": data.get("name"),
                    "reason": f"inactive_over_{inactivity_days}_days",
                    "compliance": "BIPA_15a_retention_schedule",
                },
                severity=EventSeverity.INFO,
            ))
        except Exception as e:
            logger.warning(f"Could not log biometric purge for {doc.id}: {e}")

        purged += 1
        logger.info(f"Purged biometrics for inactive user {data.get('name')} ({doc.id})")

    if purged:
        logger.info(f"Purged biometric templates for {purged} inactive user(s).")
    return purged
