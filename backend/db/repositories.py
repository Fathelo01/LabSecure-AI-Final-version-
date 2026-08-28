"""
LabSecure AI v2 — Data Access Repositories
Document CRUD operations for all entities, backed by the local SQLite store.
Includes in-memory TTL caching to keep hot reads off disk.
"""

import time
import queue
import logging
import threading
import collections
from datetime import datetime, timezone
from typing import Optional

from backend.db.datastore import get_datastore, FieldFilter, DELETE_FIELD
from backend.db.cache import get_cache, CACHE_TTL
from backend.db.local_store import get_local_store
from backend.core.encryption import record_aad
from backend.db.schemas import (
    UserModel, UserCreate, UserUpdate,
    ScheduleModel, ScheduleCreate, ScheduleUpdate,
    PermissionModel, PermissionCreate, PermissionUpdate,
    GuestModel, GuestCreate,
    EventModel, EventCreate,
    SystemState,
    CameraModel, CameraCreate,
    RoomModel, RoomCreate, RoomUpdate,
    AdminModel, AdminCreate,
)

logger = logging.getLogger(__name__)


def _log_fallback(message: str, exc: Exception) -> None:
    """
    Report that a datastore read failed and the raw store was queried directly.

    Both paths now hit the same SQLite database, so this is genuinely
    unexpected rather than a routine backend difference.
    """
    logger.warning(f"{message} ({exc}). Reading the local store directly.")


from backend.utils.sim_clock import sim_clock

def _now() -> datetime:
    return sim_clock.now()


# ── User Repository ───────────────────────────────────

class UserRepository:
    COLLECTION = "users"
    _CACHE_PREFIX = "users"

    @staticmethod
    def get_all(active_only: bool = False) -> list[UserModel]:
        cache = get_cache()
        cache_key = f"{UserRepository._CACHE_PREFIX}:all:{active_only}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            ref = db.collection(UserRepository.COLLECTION)
            if active_only:
                ref = ref.where(filter=FieldFilter("active", "==", True))
            docs = ref.stream()
            result = [UserModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(UserRepository.COLLECTION, [u.to_document() for u in result])
        except Exception as e:
            _log_fallback("Datastore users query failed", e)
            local_docs = local_store.get_all_documents(UserRepository.COLLECTION)
            result = [UserModel(**doc) for doc in local_docs]
            if active_only:
                result = [u for u in result if u.active]

        cache.set(cache_key, result, CACHE_TTL["users"])
        return result

    @staticmethod
    def get_by_id(user_id: str) -> Optional[UserModel]:
        cache = get_cache()
        cache_key = f"{UserRepository._CACHE_PREFIX}:id:{user_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(UserRepository.COLLECTION).document(user_id).get()
            if doc.exists:
                result = UserModel(id=doc.id, **doc.to_dict())
                local_store.save_document(UserRepository.COLLECTION, user_id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["users"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get user {user_id} failed", e)
            local_doc = local_store.get_document(UserRepository.COLLECTION, user_id)
            if local_doc:
                result = UserModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["users"])
                return result
            return None

    @staticmethod
    def create(data: UserCreate) -> UserModel:
        db = get_datastore()
        now = _now()
        user = UserModel(
            name=data.name,
            student_id=data.student_id,
            role=data.role,
            active=data.active,
            biometric_consent=data.biometric_consent,
            consent_timestamp=data.consent_timestamp,
            created_at=now,
            updated_at=now,
        )
        doc_ref = db.collection(UserRepository.COLLECTION).document()
        doc_ref.set(user.to_document())
        user.id = doc_ref.id
        get_cache().invalidate_prefix(UserRepository._CACHE_PREFIX)
        return user

    @staticmethod
    def update(user_id: str, data: UserUpdate) -> Optional[UserModel]:
        db = get_datastore()
        doc_ref = db.collection(UserRepository.COLLECTION).document(user_id)
        doc = doc_ref.get()
        if not doc.exists:
            return None
        updates = data.model_dump(exclude_none=True)
        if "role" in updates:
            updates["role"] = updates["role"].value
        updates["updated_at"] = _now()
        doc_ref.update(updates)
        get_cache().invalidate_prefix(UserRepository._CACHE_PREFIX)
        return UserRepository.get_by_id(user_id)

    @staticmethod
    def delete(user_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(UserRepository.COLLECTION).document(user_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(UserRepository._CACHE_PREFIX)
        return True

    @staticmethod
    def update_face_ref(user_id: str, ref_path: str):
        db = get_datastore()
        db.collection(UserRepository.COLLECTION).document(user_id).update({
            "face_encoding_ref": ref_path,
            "updated_at": _now(),
        })
        get_cache().invalidate_prefix(UserRepository._CACHE_PREFIX)

    @staticmethod
    def update_face_data(user_id: str, descriptor: list[float], photo_ref: str):
        db = get_datastore()
        from backend.core.encryption import BiometricEncryptor
        import numpy as np

        encryptor = BiometricEncryptor()
        embedding_arr = np.array(descriptor, dtype=np.float32)
        serialized = BiometricEncryptor.serialize_embedding(embedding_arr)
        # Bind the template to this user's document so it cannot be lifted and
        # replayed onto another record to inherit that person's door access.
        encrypted_payload = encryptor.encrypt(serialized, aad=record_aad("users", user_id))

        db.collection(UserRepository.COLLECTION).document(user_id).update({
            "face_descriptor_encrypted": encrypted_payload,
            "face_descriptor": DELETE_FIELD,
            "face_encoding_ref": photo_ref,
            "updated_at": _now(),
        })
        get_cache().invalidate_prefix(UserRepository._CACHE_PREFIX)

    @staticmethod
    def get_all_descriptors() -> list[dict]:
        """Return user id, name, and face descriptor for all enrolled users."""
        cache = get_cache()
        cache_key = f"{UserRepository._CACHE_PREFIX}:descriptors"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        raw_docs = []
        try:
            db = get_datastore()
            docs = db.collection(UserRepository.COLLECTION).stream()
            for doc in docs:
                d = doc.to_dict()
                d["id"] = doc.id
                raw_docs.append(d)
            local_store.save_documents(UserRepository.COLLECTION, raw_docs)
        except Exception as e:
            _log_fallback("Datastore get_all_descriptors failed", e)
            raw_docs = local_store.get_all_documents(UserRepository.COLLECTION)

        result = []
        from backend.core.encryption import BiometricEncryptor

        encryptor = None
        try:
            encryptor = BiometricEncryptor()
        except Exception as e:
            logger.error(f"Cannot initialize BiometricEncryptor for loading: {e}")

        for data in raw_docs:
            user_id = data.get("id")
            descriptor = None

            # Prefer the encrypted template when available
            if "face_descriptor_encrypted" in data and encryptor:
                try:
                    payload = data["face_descriptor_encrypted"]
                    # AAD must match what update_face_data sealed it with; a
                    # mismatch means the template was moved between records.
                    decrypted_bytes = encryptor.decrypt(
                        payload, aad=record_aad("users", user_id)
                    )
                    descriptor_arr = BiometricEncryptor.deserialize_embedding(decrypted_bytes)
                    descriptor = descriptor_arr.tolist()
                except Exception as dec_err:
                    logger.error(f"Failed to decrypt descriptor for user {user_id}: {dec_err}")
                    continue
            # Fallback to legacy unencrypted field
            elif "face_descriptor" in data:
                descriptor = data["face_descriptor"]

            if descriptor and user_id:
                result.append({
                    "user_id": user_id,
                    "name": data.get("name", "Unknown"),
                    "role": data.get("role", ""),
                    "descriptor": descriptor,
                })
        cache.set(cache_key, result, CACHE_TTL["users"])
        return result


# ── Schedule Repository ───────────────────────────────

class ScheduleRepository:
    COLLECTION = "schedules"
    _CACHE_PREFIX = "schedules"

    @staticmethod
    def get_all(active_only: bool = False) -> list[ScheduleModel]:
        cache = get_cache()
        cache_key = f"{ScheduleRepository._CACHE_PREFIX}:all:{active_only}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            ref = db.collection(ScheduleRepository.COLLECTION)
            if active_only:
                ref = ref.where(filter=FieldFilter("active", "==", True))
            docs = ref.stream()
            results = []
            for doc in docs:
                try:
                    results.append(ScheduleModel(id=doc.id, **doc.to_dict()))
                except Exception as parse_err:
                    # Silently dropping these hid 16 legacy records for months.
                    logger.warning(
                        f"Skipping unreadable schedule {doc.id}: {parse_err}. "
                        "Run `python -m backend.cli migrate-legacy-schedules`."
                    )
            local_store.save_documents(ScheduleRepository.COLLECTION, [s.to_document() for s in results])
        except Exception as e:
            _log_fallback("Datastore schedules query failed", e)
            local_docs = local_store.get_all_documents(ScheduleRepository.COLLECTION)
            results = []
            for doc in local_docs:
                try:
                    results.append(ScheduleModel(**doc))
                except Exception as parse_err:
                    logger.warning(f"Skipping unreadable schedule {doc.get('id')}: {parse_err}")
            if active_only:
                results = [s for s in results if s.active]

        cache.set(cache_key, results, CACHE_TTL["schedules"])
        return results

    @staticmethod
    def get_by_id(schedule_id: str) -> Optional[ScheduleModel]:
        cache = get_cache()
        cache_key = f"{ScheduleRepository._CACHE_PREFIX}:id:{schedule_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(ScheduleRepository.COLLECTION).document(schedule_id).get()
            if doc.exists:
                result = ScheduleModel(id=doc.id, **doc.to_dict())
                local_store.save_document(ScheduleRepository.COLLECTION, schedule_id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["schedules"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get schedule {schedule_id} failed", e)
            local_doc = local_store.get_document(ScheduleRepository.COLLECTION, schedule_id)
            if local_doc:
                result = ScheduleModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["schedules"])
                return result
            return None

    @staticmethod
    def create(data: ScheduleCreate) -> ScheduleModel:
        db = get_datastore()
        schedule = ScheduleModel(
            name=data.name,
            days=data.days,
            start_time=data.start_time,
            end_time=data.end_time,
            day_times=data.day_times,
            roles=[r.value if hasattr(r, "value") else r for r in data.roles],
            user_overrides=data.user_overrides,
            room_id=data.room_id,
            teacher_id=data.teacher_id,
            active=data.active,
        )
        doc_ref = db.collection(ScheduleRepository.COLLECTION).document()
        doc_ref.set(schedule.to_document())
        schedule.id = doc_ref.id
        get_cache().invalidate_prefix(ScheduleRepository._CACHE_PREFIX)
        return schedule

    @staticmethod
    def update(schedule_id: str, data: ScheduleUpdate) -> Optional[ScheduleModel]:
        db = get_datastore()
        doc_ref = db.collection(ScheduleRepository.COLLECTION).document(schedule_id)
        doc = doc_ref.get()
        if not doc.exists:
            return None
        updates = data.model_dump(exclude_none=True)
        if "roles" in updates:
            updates["roles"] = [r.value if hasattr(r, "value") else r for r in updates["roles"]]
        if "day_times" in updates and updates["day_times"] is not None:
            updates["day_times"] = {
                day: (w if isinstance(w, dict) else w)
                for day, w in updates["day_times"].items()
            }
        doc_ref.update(updates)
        get_cache().invalidate_prefix(ScheduleRepository._CACHE_PREFIX)
        return ScheduleRepository.get_by_id(schedule_id)

    @staticmethod
    def delete(schedule_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(ScheduleRepository.COLLECTION).document(schedule_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(ScheduleRepository._CACHE_PREFIX)
        return True


# ── Permission Repository ─────────────────────────────

class PermissionRepository:
    COLLECTION = "permissions"
    _CACHE_PREFIX = "permissions"

    @staticmethod
    def get_all() -> list[PermissionModel]:
        cache = get_cache()
        cache_key = f"{PermissionRepository._CACHE_PREFIX}:all"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            docs = db.collection(PermissionRepository.COLLECTION).stream()
            result = [PermissionModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(PermissionRepository.COLLECTION, [p.to_document() for p in result])
        except Exception as e:
            _log_fallback("Datastore permissions query failed", e)
            local_docs = local_store.get_all_documents(PermissionRepository.COLLECTION)
            result = [PermissionModel(**doc) for doc in local_docs]

        cache.set(cache_key, result, CACHE_TTL["permissions"])
        return result

    @staticmethod
    def get_by_id(perm_id: str) -> Optional[PermissionModel]:
        cache = get_cache()
        cache_key = f"{PermissionRepository._CACHE_PREFIX}:id:{perm_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(PermissionRepository.COLLECTION).document(perm_id).get()
            if doc.exists:
                result = PermissionModel(id=doc.id, **doc.to_dict())
                local_store.save_document(PermissionRepository.COLLECTION, perm_id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["permissions"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get permission {perm_id} failed", e)
            local_doc = local_store.get_document(PermissionRepository.COLLECTION, perm_id)
            if local_doc:
                result = PermissionModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["permissions"])
                return result
            return None

    @staticmethod
    def get_for_user(user_id: str) -> list[PermissionModel]:
        return [p for p in PermissionRepository.get_all() if p.user_id == user_id]

    @staticmethod
    def get_for_role(role: str) -> list[PermissionModel]:
        return [p for p in PermissionRepository.get_all() if p.role == role]

    @staticmethod
    def create(data: PermissionCreate) -> PermissionModel:
        db = get_datastore()
        perm = PermissionModel(
            user_id=data.user_id,
            role=data.role.value if data.role else None,
            schedule_ids=data.schedule_ids,
            can_unlock=data.can_unlock,
            can_access_outside_schedule=data.can_access_outside_schedule,
            granted_by=data.granted_by,
            created_at=_now(),
        )
        doc_ref = db.collection(PermissionRepository.COLLECTION).document()
        doc_ref.set(perm.to_document())
        perm.id = doc_ref.id
        get_cache().invalidate_prefix(PermissionRepository._CACHE_PREFIX)
        return perm

    @staticmethod
    def find_for_user_and_schedule(user_id: str, schedule_id: str) -> Optional[PermissionModel]:
        """Return the first permission that matches a specific user AND covers a specific schedule."""
        for perm in PermissionRepository.get_all():
            if perm.user_id != user_id:
                continue
            if not perm.schedule_ids or schedule_id in perm.schedule_ids:
                return perm
        return None

    @staticmethod
    def update(perm_id: str, data: PermissionUpdate) -> Optional[PermissionModel]:
        db = get_datastore()
        doc_ref = db.collection(PermissionRepository.COLLECTION).document(perm_id)
        doc = doc_ref.get()
        if not doc.exists:
            return None
        updates = data.model_dump(exclude_none=True)
        doc_ref.update(updates)
        get_cache().invalidate_prefix(PermissionRepository._CACHE_PREFIX)
        return PermissionRepository.get_by_id(perm_id)

    @staticmethod
    def delete(perm_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(PermissionRepository.COLLECTION).document(perm_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(PermissionRepository._CACHE_PREFIX)
        return True


# ── Guest Repository ──────────────────────────────────

class GuestRepository:
    COLLECTION = "guests"
    _CACHE_PREFIX = "guests"

    @staticmethod
    def get_all(include_expired: bool = False) -> list[GuestModel]:
        cache = get_cache()
        cache_key = f"{GuestRepository._CACHE_PREFIX}:all:{include_expired}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            ref = db.collection(GuestRepository.COLLECTION)
            if not include_expired:
                ref = ref.where(filter=FieldFilter("revoked", "==", False))
            docs = ref.stream()
            guests = [GuestModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(GuestRepository.COLLECTION, [g.to_document() for g in guests])
        except Exception as e:
            _log_fallback("Datastore guests query failed", e)
            local_docs = local_store.get_all_documents(GuestRepository.COLLECTION)
            guests = [GuestModel(**doc) for doc in local_docs]
            if not include_expired:
                guests = [g for g in guests if not g.revoked]

        if not include_expired:
            now = _now()
            now_utc = now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
            filtered_guests = []
            for g in guests:
                if not g.valid_until:
                    continue
                vu = g.valid_until
                if isinstance(vu, str):
                    try:
                        vu = datetime.fromisoformat(vu.replace("Z", "+00:00"))
                    except Exception:
                        pass
                if isinstance(vu, datetime):
                    vu_utc = vu.astimezone(timezone.utc) if vu.tzinfo is not None else vu.replace(tzinfo=timezone.utc)
                    if vu_utc > now_utc:
                        filtered_guests.append(g)
            guests = filtered_guests

        cache.set(cache_key, guests, CACHE_TTL["guests"])
        return guests

    @staticmethod
    def get_by_id(guest_id: str) -> Optional[GuestModel]:
        cache = get_cache()
        cache_key = f"{GuestRepository._CACHE_PREFIX}:id:{guest_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(GuestRepository.COLLECTION).document(guest_id).get()
            if doc.exists:
                result = GuestModel(id=doc.id, **doc.to_dict())
                local_store.save_document(GuestRepository.COLLECTION, guest_id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["guests"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get guest {guest_id} failed", e)
            local_doc = local_store.get_document(GuestRepository.COLLECTION, guest_id)
            if local_doc:
                result = GuestModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["guests"])
                return result
            return None

    @staticmethod
    def create(data: GuestCreate) -> GuestModel:
        db = get_datastore()
        guest = GuestModel(
            name=data.name,
            purpose=data.purpose,
            sponsor_id=data.sponsor_id,
            valid_from=data.valid_from,
            valid_until=data.valid_until,
            revoked=False,
        )
        doc_ref = db.collection(GuestRepository.COLLECTION).document()
        doc_ref.set(guest.to_document())
        guest.id = doc_ref.id
        get_local_store().save_document(GuestRepository.COLLECTION, guest.id, guest.to_document())
        get_cache().invalidate_prefix(GuestRepository._CACHE_PREFIX)
        return guest

    @staticmethod
    def revoke(guest_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(GuestRepository.COLLECTION).document(guest_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.update({"revoked": True})
        get_local_store().save_document(GuestRepository.COLLECTION, guest_id, {"revoked": True})
        get_cache().invalidate_prefix(GuestRepository._CACHE_PREFIX)
        return True

    @staticmethod
    def delete(guest_id: str) -> bool:
        """Permanently delete a guest record."""
        try:
            db = get_datastore()
            doc_ref = db.collection(GuestRepository.COLLECTION).document(guest_id)
            doc = doc_ref.get()
            if doc.exists:
                doc_ref.delete()
        except Exception as e:
            logger.warning(f"Delete guest failed: {e}")

        get_local_store().delete_document(GuestRepository.COLLECTION, guest_id)
        get_cache().invalidate_prefix(GuestRepository._CACHE_PREFIX)
        return True

    @staticmethod
    def update_face_ref(guest_id: str, ref_path: str):
        db = get_datastore()
        db.collection(GuestRepository.COLLECTION).document(guest_id).update({
            "face_encoding_ref": ref_path,
        })
        get_cache().invalidate_prefix(GuestRepository._CACHE_PREFIX)

    @staticmethod
    def update_face_data(guest_id: str, descriptor: list[float], ref_path: str):
        db = get_datastore()
        from backend.core.encryption import BiometricEncryptor
        import numpy as np

        encryptor = BiometricEncryptor()
        embedding_arr = np.array(descriptor, dtype=np.float32)
        serialized = BiometricEncryptor.serialize_embedding(embedding_arr)
        encrypted_payload = encryptor.encrypt(serialized, aad=record_aad("guests", guest_id))

        db.collection(GuestRepository.COLLECTION).document(guest_id).update({
            "face_encoding_ref": ref_path,
            "face_descriptor_encrypted": encrypted_payload,
            "face_descriptor": DELETE_FIELD,
        })
        get_cache().invalidate_prefix(GuestRepository._CACHE_PREFIX)

    @staticmethod
    def get_all_descriptors(active_only: bool = True) -> list[dict]:
        """Return guest id, name, and face descriptor for all enrolled guests."""
        cache = get_cache()
        cache_key = f"{GuestRepository._CACHE_PREFIX}:descriptors:{active_only}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        raw_docs = []
        try:
            db = get_datastore()
            ref = db.collection(GuestRepository.COLLECTION)
            if active_only:
                ref = ref.where(filter=FieldFilter("revoked", "==", False))
            docs = ref.stream()
            for doc in docs:
                d = doc.to_dict()
                d["id"] = doc.id
                raw_docs.append(d)
            local_store.save_documents(GuestRepository.COLLECTION, raw_docs)
        except Exception as e:
            _log_fallback("Datastore get guest descriptors failed", e)
            raw_docs = local_store.get_all_documents(GuestRepository.COLLECTION)
            if active_only:
                raw_docs = [d for d in raw_docs if not d.get("revoked")]

        result = []
        from backend.core.encryption import BiometricEncryptor

        encryptor = None
        try:
            encryptor = BiometricEncryptor()
        except Exception as e:
            logger.error(f"Cannot initialize BiometricEncryptor for loading guest descriptors: {e}")

        now = _now()
        now_utc = now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)

        for data in raw_docs:
            guest_id = data.get("id")
            if active_only:
                valid_until = data.get("valid_until")
                if valid_until:
                    vu = valid_until
                    if isinstance(vu, str):
                        try:
                            vu = datetime.fromisoformat(vu.replace("Z", "+00:00"))
                        except Exception:
                            pass
                    if isinstance(vu, datetime):
                        vu_utc = vu.astimezone(timezone.utc) if vu.tzinfo is not None else vu.replace(tzinfo=timezone.utc)
                        if vu_utc <= now_utc:
                            continue

            descriptor = None
            if "face_descriptor_encrypted" in data and encryptor:
                try:
                    payload = data["face_descriptor_encrypted"]
                    decrypted_bytes = encryptor.decrypt(
                        payload, aad=record_aad("guests", guest_id)
                    )
                    descriptor_arr = BiometricEncryptor.deserialize_embedding(decrypted_bytes)
                    descriptor = descriptor_arr.tolist()
                except Exception as dec_err:
                    logger.error(f"Failed to decrypt descriptor for guest {guest_id}: {dec_err}")
                    continue
            elif "face_descriptor" in data:
                raw_desc = data["face_descriptor"]
                if isinstance(raw_desc, str):
                    try:
                        descriptor = [float(x) for x in raw_desc.split(",") if x.strip()]
                    except Exception:
                        pass
                elif isinstance(raw_desc, list):
                    descriptor = raw_desc

            if descriptor and guest_id:
                result.append({
                    "user_id": guest_id,
                    "name": data.get("name", "Guest"),
                    "role": "guest",
                    "descriptor": descriptor,
                    "is_guest": True,
                })
        cache.set(cache_key, result, CACHE_TTL["guests"])
        return result


# ── Event Repository ──────────────────────────────────

class _EventWriter:
    """
    Background event writer with in-memory ring buffer.
    Serves live queries instantly from memory with zero disk reads,
    and batches asynchronous writes to the datastore.
    """

    def __init__(self):
        self._queue: queue.Queue[EventModel] = queue.Queue()
        self._lock = threading.Lock()
        self._recent_events: collections.deque[EventModel] = collections.deque(maxlen=1000)
        self._recent_lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._flush_loop, daemon=True)
        self._thread.start()
        logger.info("Event batch writer started")

    def stop(self):
        self._running = False
        self._flush()  # Final flush
        if self._thread:
            self._thread.join(timeout=5)

    def enqueue(self, event: EventModel):
        """Add an event to the in-memory ring buffer, local store, and write queue."""
        with self._recent_lock:
            self._recent_events.appendleft(event)

        try:
            # Written to the indexed events table, not the generic document
            # store, so the audit log stays queryable by time, user and type.
            record = event.to_document()
            record["id"] = event.id or f"ev_{datetime.now(timezone.utc).timestamp()}"
            get_local_store().save_events([record])
        except Exception as e:
            logger.debug(f"Could not persist event locally: {e}")

        self._queue.put(event)
        # Flush immediately if queue is large enough
        if self._queue.qsize() >= 20:
            self._flush()

    def get_recent(
        self,
        event_type: Optional[str] = None,
        severity: Optional[str] = None,
        camera_id: Optional[str] = None,
        user_id: Optional[str] = None,
        from_time: Optional[datetime] = None,
        to_time: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[EventModel]:
        """Query matching events directly from the in-memory ring buffer (no disk reads)."""
        with self._recent_lock:
            events_snapshot = list(self._recent_events)

        matches: list[EventModel] = []
        for ev in events_snapshot:
            if event_type and ev.type != event_type:
                continue
            if severity and ev.severity != severity:
                continue
            if camera_id and ev.camera_id != camera_id:
                continue
            if user_id and ev.user_id != user_id:
                continue
            ts = ev.timestamp
            if ts:
                if from_time and ts < from_time:
                    continue
                if to_time and ts > to_time:
                    continue
            matches.append(ev)

        return matches[offset : offset + limit]

    def _flush_loop(self):
        while self._running:
            time.sleep(5)
            self._flush()

    def _flush(self):
        """Write all queued events to the datastore in a batch."""
        events: list[EventModel] = []
        while not self._queue.empty():
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                break

        if not events:
            return

        try:
            db = get_datastore()
            batch = db.batch()
            count = 0
            for event in events:
                doc_ref = db.collection(EventRepository.COLLECTION).document()
                batch.set(doc_ref, event.to_document())
                event.id = doc_ref.id
                count += 1
                # Batch limit
                if count % 450 == 0:
                    batch.commit()
                    batch = db.batch()
            if count % 450 != 0:
                batch.commit()

            # Invalidate event query cache after writes
            get_cache().invalidate_prefix("events")

            logger.debug(f"Flushed {count} events")
        except Exception as e:
            logger.warning(f"Failed to flush events ({e}). Events safely retained locally.")


# Singleton event writer
_event_writer = _EventWriter()


def start_event_writer():
    """Start the background event writer. Called from app startup."""
    _event_writer.start()


def stop_event_writer():
    """Stop the background event writer. Called from app shutdown."""
    _event_writer.stop()


def flush_events():
    """Force flush queued events immediately."""
    _event_writer._flush()


# Event types that must appear in the UI immediately (flush + short cache).
_IMMEDIATE_EVENT_TYPES = {
    "access_granted",
    "access_denied",
    "unknown_face",
    "door_locked",
    "door_unlocked",
    "emergency_lock",
    "emergency_unlock",
    "admin_login",
    "admin_login_failed",
    "face_enrolled",
    "anomaly_alert",
}


def _event_sort_key(event: EventModel):
    """Prefer real write time so sim-clock stamps don't bury new actions."""
    ts = event.recorded_at or event.timestamp
    if ts is None:
        return datetime.min
    if ts.tzinfo is not None:
        return ts.replace(tzinfo=None)
    return ts


class EventRepository:
    COLLECTION = "events"
    _CACHE_PREFIX = "events"

    @staticmethod
    def create(data: EventCreate, *, flush: Optional[bool] = None) -> EventModel:
        event = EventModel(
            type=data.type.value,
            user_id=data.user_id,
            camera_id=data.camera_id,
            details=data.details,
            timestamp=_now(),
            recorded_at=datetime.now(),
            severity=data.severity.value,
        )
        _event_writer.enqueue(event)
        should_flush = flush if flush is not None else (event.type in _IMMEDIATE_EVENT_TYPES)
        if should_flush:
            _event_writer._flush()
        return event

    @staticmethod
    def query(
        event_type: Optional[str] = None,
        severity: Optional[str] = None,
        camera_id: Optional[str] = None,
        user_id: Optional[str] = None,
        from_time: Optional[datetime] = None,
        to_time: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[EventModel]:
        # Fast path: check in-memory ring buffer first (no disk reads)
        recent_matches = _event_writer.get_recent(
            event_type=event_type,
            severity=severity,
            camera_id=camera_id,
            user_id=user_id,
            from_time=from_time,
            to_time=to_time,
            limit=limit,
            offset=offset,
        )
        if len(recent_matches) >= limit or (not from_time and not to_time and len(recent_matches) > 0 and offset == 0):
            return recent_matches

        # Cache check
        cache = get_cache()
        cache_key = f"{EventRepository._CACHE_PREFIX}:query:{event_type}:{severity}:{camera_id}:{user_id}:{from_time}:{to_time}:{limit}:{offset}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        results = []
        try:
            db = get_datastore()
            ref = db.collection(EventRepository.COLLECTION)

            if event_type:
                ref = ref.where(filter=FieldFilter("type", "==", event_type))
            if severity:
                ref = ref.where(filter=FieldFilter("severity", "==", severity))
            if camera_id:
                ref = ref.where(filter=FieldFilter("camera_id", "==", camera_id))
            if user_id:
                ref = ref.where(filter=FieldFilter("user_id", "==", user_id))

            # Query only the needed window instead of 2000 documents
            ref = ref.limit(min(limit + offset + 20, 200))
            docs = ref.stream()

            for doc in docs:
                data_dict = doc.to_dict()
                ts = data_dict.get("timestamp")
                if ts:
                    if getattr(ts, "tzinfo", None) is None and (from_time or to_time):
                        ts = ts.replace(tzinfo=timezone.utc)
                    if from_time:
                        f_time = from_time if from_time.tzinfo is not None else from_time.replace(tzinfo=getattr(ts, "tzinfo", None))
                        if ts < f_time:
                            continue
                    if to_time:
                        t_time = to_time if to_time.tzinfo is not None else to_time.replace(tzinfo=getattr(ts, "tzinfo", None))
                        if ts > t_time:
                            continue

                results.append(EventModel(id=doc.id, **data_dict))

            # Merge with recent in-memory events
            existing_ids = {r.id for r in results if r.id}
            for ev in recent_matches:
                if ev.id not in existing_ids:
                    results.append(ev)

            results.sort(key=_event_sort_key, reverse=True)
            paginated_result = results[offset : offset + limit]
            cache.set(cache_key, paginated_result, CACHE_TTL["events_query"])
            return paginated_result
        except Exception as e:
            _log_fallback("Datastore events query failed", e)

            # The local store queries the indexed events table in SQL, so the
            # full audit history stays reachable here — not just whatever is
            # still in the in-memory ring buffer.
            local_rows = get_local_store().query_events(
                event_type=event_type,
                severity=severity,
                camera_id=camera_id,
                user_id=user_id,
                from_time=from_time,
                to_time=to_time,
                limit=limit + offset,
                offset=0,
            )

            results = []
            for row in local_rows:
                try:
                    results.append(EventModel(**row))
                except Exception as parse_err:
                    logger.debug(f"Skipping malformed stored event: {parse_err}")

            existing_ids = {r.id for r in results if r.id}
            for ev in recent_matches:
                if ev.id not in existing_ids:
                    results.append(ev)

            results.sort(key=_event_sort_key, reverse=True)
            return results[offset : offset + limit]

    @staticmethod
    def batch_create(events: list[EventCreate]) -> int:
        """Write multiple events via the batched writer."""
        count = 0
        for data in events:
            EventRepository.create(data, flush=False)
            count += 1
        if count:
            flush_events()
        return count


# ── System State Repository ───────────────────────────

class SystemStateRepository:
    COLLECTION = "system_state"
    DOC_ID = "config"
    _CACHE_PREFIX = "system_state"

    @staticmethod
    def get() -> SystemState:
        cache = get_cache()
        cache_key = f"{SystemStateRepository._CACHE_PREFIX}:config"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(SystemStateRepository.COLLECTION).document(SystemStateRepository.DOC_ID).get()
            if doc.exists:
                result = SystemState(**doc.to_dict())
                local_store.save_document(SystemStateRepository.COLLECTION, SystemStateRepository.DOC_ID, result.model_dump())
            else:
                result = SystemState()
        except Exception as e:
            _log_fallback("Datastore system_state query failed", e)
            local_doc = local_store.get_document(SystemStateRepository.COLLECTION, SystemStateRepository.DOC_ID)
            if local_doc:
                result = SystemState(**local_doc)
            else:
                result = SystemState()

        cache.set(cache_key, result, CACHE_TTL["system_state"])
        return result

    @staticmethod
    def set_emergency(activated: bool, activated_by: str = ""):
        data = {
            "emergency_lock": activated,
            "emergency_activated_by": activated_by if activated else None,
            "emergency_activated_at": _now() if activated else None,
        }
        try:
            db = get_datastore()
            db.collection(SystemStateRepository.COLLECTION).document(
                SystemStateRepository.DOC_ID
            ).set(data, merge=True)
        except Exception as e:
            logger.warning(f"Emergency state write failed ({e}). Mirroring locally.")

        get_local_store().save_document(SystemStateRepository.COLLECTION, SystemStateRepository.DOC_ID, data)
        get_cache().invalidate_prefix(SystemStateRepository._CACHE_PREFIX)


# ── Camera Repository ─────────────────────────────────

class CameraRepository:
    COLLECTION = "cameras"
    _CACHE_PREFIX = "cameras"

    @staticmethod
    def get_all() -> list[CameraModel]:
        cache = get_cache()
        cache_key = f"{CameraRepository._CACHE_PREFIX}:all"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            docs = db.collection(CameraRepository.COLLECTION).stream()
            result = [CameraModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(CameraRepository.COLLECTION, [c.model_dump() for c in result])
        except Exception as e:
            _log_fallback("Datastore cameras query failed", e)
            local_docs = local_store.get_all_documents(CameraRepository.COLLECTION)
            result = [CameraModel(**doc) for doc in local_docs]

        cache.set(cache_key, result, CACHE_TTL["cameras"])
        return result

    @staticmethod
    def create(data: CameraCreate) -> CameraModel:
        db = get_datastore()
        cam = CameraModel(
            name=data.name,
            type=data.type,
            enabled=data.enabled,
            ip=data.ip,
            room_id=data.room_id,
            created_at=_now(),
        )
        doc_ref = db.collection(CameraRepository.COLLECTION).document()
        doc_ref.set(cam.model_dump(exclude={"id"}, exclude_none=True))
        cam.id = doc_ref.id
        get_cache().invalidate_prefix(CameraRepository._CACHE_PREFIX)
        return cam

    @staticmethod
    def get_by_id(camera_id: str) -> Optional[CameraModel]:
        cache = get_cache()
        cache_key = f"{CameraRepository._CACHE_PREFIX}:id:{camera_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(CameraRepository.COLLECTION).document(camera_id).get()
            if doc.exists:
                result = CameraModel(id=doc.id, **doc.to_dict())
                local_store.save_document(CameraRepository.COLLECTION, camera_id, result.model_dump())
                cache.set(cache_key, result, CACHE_TTL["cameras"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get camera {camera_id} failed", e)
            local_doc = local_store.get_document(CameraRepository.COLLECTION, camera_id)
            if local_doc:
                result = CameraModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["cameras"])
                return result
            return None

    @staticmethod
    def update(camera_id: str, data: dict) -> Optional[CameraModel]:
        db = get_datastore()
        doc_ref = db.collection(CameraRepository.COLLECTION).document(camera_id)
        doc = doc_ref.get()
        if not doc.exists:
            return None
        update_data = {k: v for k, v in data.items() if k not in ('id', 'created_at') and v is not None}
        if update_data:
            doc_ref.update(update_data)
        updated = doc_ref.get()
        get_cache().invalidate_prefix(CameraRepository._CACHE_PREFIX)
        return CameraModel(id=updated.id, **updated.to_dict())

    @staticmethod
    def delete(camera_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(CameraRepository.COLLECTION).document(camera_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(CameraRepository._CACHE_PREFIX)
        return True


# ── Room Repository ───────────────────────────────────

class RoomRepository:
    COLLECTION = "rooms"
    _CACHE_PREFIX = "rooms"

    @staticmethod
    def get_all() -> list[RoomModel]:
        cache = get_cache()
        cache_key = f"{RoomRepository._CACHE_PREFIX}:all"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            docs = db.collection(RoomRepository.COLLECTION).stream()
            result = [RoomModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(RoomRepository.COLLECTION, [r.to_document() for r in result])
        except Exception as e:
            _log_fallback("Datastore rooms query failed", e)
            local_docs = local_store.get_all_documents(RoomRepository.COLLECTION)
            result = [RoomModel(**doc) for doc in local_docs]

        cache.set(cache_key, result, CACHE_TTL["rooms"])
        return result

    @staticmethod
    def get_by_id(room_id: str) -> Optional[RoomModel]:
        cache = get_cache()
        cache_key = f"{RoomRepository._CACHE_PREFIX}:id:{room_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            doc = db.collection(RoomRepository.COLLECTION).document(room_id).get()
            if doc.exists:
                result = RoomModel(id=doc.id, **doc.to_dict())
                local_store.save_document(RoomRepository.COLLECTION, room_id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["rooms"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get room {room_id} failed", e)
            local_doc = local_store.get_document(RoomRepository.COLLECTION, room_id)
            if local_doc:
                result = RoomModel(**local_doc)
                cache.set(cache_key, result, CACHE_TTL["rooms"])
                return result
            return None

    @staticmethod
    def create(data: RoomCreate) -> RoomModel:
        db = get_datastore()
        room = RoomModel(
            name=data.name,
            description=data.description,
            floor=data.floor,
            created_at=_now(),
        )
        doc_ref = db.collection(RoomRepository.COLLECTION).document()
        doc_ref.set(room.to_document())
        room.id = doc_ref.id
        get_cache().invalidate_prefix(RoomRepository._CACHE_PREFIX)
        return room

    @staticmethod
    def update(room_id: str, data: RoomUpdate) -> Optional[RoomModel]:
        db = get_datastore()
        doc_ref = db.collection(RoomRepository.COLLECTION).document(room_id)
        doc = doc_ref.get()
        if not doc.exists:
            return None
        updates = data.model_dump(exclude_none=True)
        doc_ref.update(updates)
        get_cache().invalidate_prefix(RoomRepository._CACHE_PREFIX)
        return RoomRepository.get_by_id(room_id)

    @staticmethod
    def delete(room_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(RoomRepository.COLLECTION).document(room_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(RoomRepository._CACHE_PREFIX)
        return True


# ── Admin Repository ──────────────────────────────────

class AdminRepository:
    COLLECTION = "admins"
    _CACHE_PREFIX = "admins"

    @staticmethod
    def hash_password(password: str) -> str:
        import bcrypt
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
        return hashed.decode('utf-8')

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        import bcrypt
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))

    @staticmethod
    def get_by_username(username: str) -> Optional[AdminModel]:
        cache = get_cache()
        cache_key = f"{AdminRepository._CACHE_PREFIX}:username:{username}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            docs = db.collection(AdminRepository.COLLECTION).where(filter=FieldFilter("username", "==", username)).limit(1).stream()
            for doc in docs:
                result = AdminModel(id=doc.id, **doc.to_dict())
                local_store.save_document(AdminRepository.COLLECTION, doc.id, result.to_document())
                cache.set(cache_key, result, CACHE_TTL["admins"])
                return result
            return None
        except Exception as e:
            _log_fallback(f"Datastore get admin {username} failed", e)
            for doc in local_store.get_all_documents(AdminRepository.COLLECTION):
                if doc.get("username") == username:
                    result = AdminModel(**doc)
                    cache.set(cache_key, result, CACHE_TTL["admins"])
                    return result
            return None

    @staticmethod
    def get_all() -> list[AdminModel]:
        cache = get_cache()
        cache_key = f"{AdminRepository._CACHE_PREFIX}:all"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        local_store = get_local_store()
        try:
            db = get_datastore()
            docs = db.collection(AdminRepository.COLLECTION).stream()
            result = [AdminModel(id=doc.id, **doc.to_dict()) for doc in docs]
            local_store.save_documents(AdminRepository.COLLECTION, [a.to_document() for a in result])
        except Exception as e:
            _log_fallback("Datastore admins query failed", e)
            local_docs = local_store.get_all_documents(AdminRepository.COLLECTION)
            result = [AdminModel(**doc) for doc in local_docs]

        cache.set(cache_key, result, CACHE_TTL["admins"])
        return result

    @staticmethod
    def create(data: AdminCreate) -> AdminModel:
        db = get_datastore()
        admin = AdminModel(
            username=data.username,
            password_hash=AdminRepository.hash_password(data.password),
            role=data.role,
            created_at=_now()
        )
        doc_ref = db.collection(AdminRepository.COLLECTION).document()
        doc_ref.set(admin.to_document())
        admin.id = doc_ref.id
        get_cache().invalidate_prefix(AdminRepository._CACHE_PREFIX)
        return admin

    @staticmethod
    def delete(admin_id: str) -> bool:
        db = get_datastore()
        doc_ref = db.collection(AdminRepository.COLLECTION).document(admin_id)
        doc = doc_ref.get()
        if not doc.exists:
            return False
        doc_ref.delete()
        get_cache().invalidate_prefix(AdminRepository._CACHE_PREFIX)
        return True
