"""
LabSecure AI v2 — Centralized Biometric Database Manager
DRY service for loading and hot-reloading face descriptors (Users & Guests)
into the active VisionPipeline.
"""

import logging
from typing import Optional, Any
import numpy as np

from backend.config import get_config
from backend.db.repositories import UserRepository, GuestRepository

logger = logging.getLogger(__name__)


def load_face_database(expected_dim: Optional[int] = None) -> tuple[dict[str, np.ndarray], dict[str, dict]]:
    """
    Fetch enrolled users and active guests descriptors from Firestore.
    
    Args:
        expected_dim: Target embedding dimension (128 for SFace, 512 for InsightFace).
                      If None, auto-detected from config.yaml vision.engine_type.
                      
    Returns:
        (face_db, user_info_map)
    """
    if expected_dim is None:
        vision_cfg = get_config("vision")
        engine_type = vision_cfg.get("engine_type", "sface").lower()
        expected_dim = 128 if engine_type in ("sface", "commercial") else 512

    face_db: dict[str, np.ndarray] = {}
    user_info_map: dict[str, dict] = {}
    skipped = 0

    try:
        # 1. Load registered personnel
        user_descriptors = UserRepository.get_all_descriptors()
        for entry in user_descriptors:
            uid = entry["user_id"]
            desc = entry.get("descriptor")
            if not desc or len(desc) == 0:
                continue
            if len(desc) != expected_dim:
                skipped += 1
                logger.warning(
                    f"Skipping {len(desc)}-dim descriptor for user {uid!r} "
                    f"('{entry.get('name', '?')}') — expected {expected_dim}-dim."
                )
                continue
            face_db[uid] = np.array(desc, dtype=np.float32)
            user_info_map[uid] = {
                "name": entry.get("name", "Unknown"),
                "role": entry.get("role", ""),
                "is_guest": False,
            }

        # 2. Load active guests
        guest_descriptors = GuestRepository.get_all_descriptors(active_only=True)
        for entry in guest_descriptors:
            gid = entry["user_id"]
            desc = entry.get("descriptor")
            if not desc or len(desc) == 0:
                continue
            if len(desc) != expected_dim:
                skipped += 1
                logger.warning(
                    f"Skipping {len(desc)}-dim descriptor for guest {gid!r} "
                    f"('{entry.get('name', '?')}') — expected {expected_dim}-dim."
                )
                continue
            face_db[gid] = np.array(desc, dtype=np.float32)
            user_info_map[gid] = {
                "name": entry.get("name", "Guest"),
                "role": "guest",
                "is_guest": True,
            }

    except Exception as db_err:
        logger.warning(f"Could not load face descriptors from Firestore: {db_err}")

    if skipped:
        logger.warning(
            f"{skipped} descriptor(s) skipped (wrong dimension). "
            "Re-enroll those identities via the app to restore recognition."
        )

    return face_db, user_info_map


def reload_pipeline_database(pipeline: Optional[Any] = None) -> int:
    """
    Hot-reload all user and guest face descriptors into the running VisionPipeline.
    
    Args:
        pipeline: VisionPipeline instance. If None, retrieves from backend.dependencies.
        
    Returns:
        Count of enrolled identities currently active in the pipeline.
    """
    if pipeline is None:
        from backend import dependencies
        pipeline = dependencies.vision_pipeline

    if pipeline is None:
        logger.debug("Cannot hot-reload: Vision pipeline is not currently running.")
        return 0

    expected_dim = getattr(pipeline.face_engine, "embedding_dimension", 128)
    face_db, user_info_map = load_face_database(expected_dim=expected_dim)
    pipeline.update_database(face_db, user_info_map)
    logger.info(f"✓ Pipeline face database reloaded: {len(face_db)} active identities ({expected_dim}-dim)")
    return len(face_db)
