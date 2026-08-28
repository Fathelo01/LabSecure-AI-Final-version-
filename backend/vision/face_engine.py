"""
LabSecure AI v2 — Commercial-Friendly Face Recognition Engine
High-performance face detection and 128-d feature extraction using OpenCV YuNet + SFace.
100% Apache 2.0 Licensed — Approved for commercial deployment and SaaS monetization.
"""

import os
import logging
import threading
import urllib.request
from pathlib import Path
from typing import Optional
import cv2
import numpy as np

logger = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).parent.parent / "models"
YUNET_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
SFACE_MODEL_NAME = "face_recognition_sface_2021dec.onnx"

YUNET_URL = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE_URL = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"


class FaceEngine:
    """
    Commercial-friendly Face Detection and Recognition Engine.
    Uses OpenCV YuNet (detection) and SFace (128-d embedding extraction),
    both fully licensed under Apache 2.0.
    """

    def __init__(
        self,
        provider: str = "cpu",
        detection_threshold: float = 0.5,
        recognition_threshold: float = 0.4,
        model_name: str = "sface",
        det_size: int = 320,
        engine_type: str = "sface",
    ):
        self.provider = provider
        self.detection_threshold = detection_threshold
        self.recognition_threshold = recognition_threshold
        self.model_name = model_name
        self.det_size = (det_size, det_size)
        self.engine_type = engine_type.lower() if engine_type else "sface"

        self._detector: Optional[cv2.FaceDetectorYN] = None
        self._recognizer: Optional[cv2.FaceRecognizerSF] = None
        self._app = None  # InsightFace fallback if explicitly configured
        self._current_input_size: tuple[int, int] = (det_size, det_size)
        self._initialized = False
        self._inference_lock = threading.Lock()

    @property
    def embedding_dimension(self) -> int:
        """Returns expected embedding dimension (128 for SFace, 512 for InsightFace)."""
        if self.engine_type in ("sface", "commercial"):
            return 128
        return 512

    def _ensure_models_exist(self):
        """Ensure YuNet and SFace ONNX models exist in backend/models/."""
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        yunet_path = MODELS_DIR / YUNET_MODEL_NAME
        sface_path = MODELS_DIR / SFACE_MODEL_NAME

        if not yunet_path.exists() or yunet_path.stat().st_size < 10000:
            logger.info(f"Downloading YuNet commercial face detector model to {yunet_path}...")
            urllib.request.urlretrieve(YUNET_URL, str(yunet_path))

        if not sface_path.exists() or sface_path.stat().st_size < 1000000:
            logger.info(f"Downloading SFace commercial face recognition model to {sface_path}...")
            urllib.request.urlretrieve(SFACE_URL, str(sface_path))

    def initialize(self):
        """Load commercial YuNet + SFace models (Apache 2.0) or fallback."""
        if self._initialized:
            return

        with self._inference_lock:
            if self.engine_type == "sface" or self.engine_type == "commercial":
                try:
                    self._ensure_models_exist()
                    yunet_path = str(MODELS_DIR / YUNET_MODEL_NAME)
                    sface_path = str(MODELS_DIR / SFACE_MODEL_NAME)

                    self._detector = cv2.FaceDetectorYN.create(
                        model=yunet_path,
                        config="",
                        input_size=self.det_size,
                        score_threshold=self.detection_threshold,
                        nms_threshold=0.3,
                        top_k=5000,
                    )

                    self._recognizer = cv2.FaceRecognizerSF.create(
                        model=sface_path,
                        config="",
                    )

                    self._initialized = True
                    logger.info(
                        f"FaceEngine initialized (Commercial Apache 2.0: YuNet + SFace, input_size={self.det_size})"
                    )
                    return
                except Exception as e:
                    logger.error(f"Failed to initialize SFace engine: {e}")
                    raise

            # Optional InsightFace mode
            try:
                import insightface
                from insightface.app import FaceAnalysis

                provider_map = {
                    "openvino": ["OpenVINOExecutionProvider", "CPUExecutionProvider"],
                    "cuda": ["CUDAExecutionProvider", "CPUExecutionProvider"],
                    "cpu": ["CPUExecutionProvider"],
                }
                providers = provider_map.get(self.provider, ["CPUExecutionProvider"])

                self._app = FaceAnalysis(
                    name=self.model_name,
                    providers=providers,
                )
                self._app.prepare(ctx_id=0, det_size=self.det_size, det_thresh=self.detection_threshold)
                self._initialized = True
                logger.info(f"FaceEngine initialized (InsightFace: {self.model_name})")
            except Exception as e:
                logger.error(f"Failed to initialize InsightFace engine: {e}")
                raise

    def detect(self, frame: np.ndarray) -> list[dict]:
        """
        Detect faces in a frame and extract normalized embedding vectors.
        Thread-safe: acquires inference lock.
        """
        if not self._initialized:
            self.initialize()

        if frame is None or frame.size == 0:
            return []

        h, w = frame.shape[:2]

        with self._inference_lock:
            if self.engine_type in ("sface", "commercial"):
                if self._current_input_size != (w, h):
                    self._detector.setInputSize((w, h))
                    self._current_input_size = (w, h)

                _, faces = self._detector.detect(frame)
                if faces is None or len(faces) == 0:
                    return []

                results = []
                for face in faces:
                    x, y, fw, fh = face[0:4]
                    score = float(face[14])
                    if score < self.detection_threshold:
                        continue

                    x1 = max(0, int(x))
                    y1 = max(0, int(y))
                    x2 = min(w, int(x + fw))
                    y2 = min(h, int(y + fh))
                    bbox = [x1, y1, x2, y2]
                    centroid = (int((x1 + x2) / 2), int((y1 + y2) / 2))

                    landmarks = face[4:14].reshape((5, 2)).tolist()

                    aligned = self._recognizer.alignCrop(frame, face)
                    feature = self._recognizer.feature(aligned)
                    embedding = feature.flatten().astype(np.float32)

                    # L2-normalize embedding
                    norm = np.linalg.norm(embedding)
                    if norm > 0:
                        embedding = embedding / norm

                    results.append({
                        "bbox": bbox,
                        "centroid": centroid,
                        "landmarks": landmarks,
                        "embedding": embedding,  # 128-d numpy array
                        "det_score": score,
                    })
                return results

            elif self.engine_type == "insightface":
                faces = self._app.get(frame)
                results = []
                for face in faces:
                    bbox = face.bbox.astype(int).tolist()
                    centroid = (
                        int((bbox[0] + bbox[2]) / 2),
                        int((bbox[1] + bbox[3]) / 2),
                    )
                    results.append({
                        "bbox": bbox,
                        "centroid": centroid,
                        "landmarks": face.landmark_2d_106.tolist() if getattr(face, "landmark_2d_106", None) is not None else None,
                        "embedding": face.embedding.astype(np.float32),
                        "det_score": float(face.det_score),
                    })
                return results

        return []

    def compare(self, embedding1: np.ndarray, embedding2: np.ndarray) -> float:
        """Compute cosine similarity between two face embeddings."""
        if embedding1 is None or embedding2 is None:
            return 0.0
        if embedding1.shape != embedding2.shape:
            return 0.0
        norm1 = np.linalg.norm(embedding1)
        norm2 = np.linalg.norm(embedding2)
        if norm1 == 0 or norm2 == 0:
            return 0.0
        return float(np.dot(embedding1, embedding2) / (norm1 * norm2))

    def recognize(
        self,
        embedding: np.ndarray,
        database: dict[str, np.ndarray],
    ) -> tuple[Optional[str], float]:
        """
        Match an embedding against a database of known faces using vectorized cosine similarity.

        Args:
            embedding: N-d face embedding (128-d for SFace, 512-d for InsightFace)
            database: dict mapping user_id -> embedding (numpy array)

        Returns:
            (user_id or None, similarity_score)
        """
        if embedding is None or not database:
            return None, 0.0

        query_norm = np.linalg.norm(embedding)
        if query_norm == 0:
            return None, 0.0
        query_normalized = embedding / query_norm

        # Filter to matching dimensions and pre-normalize
        valid_users = []
        matrix_list = []
        for uid, db_emb in database.items():
            if db_emb is not None and db_emb.shape == embedding.shape:
                norm = np.linalg.norm(db_emb)
                if norm > 0:
                    valid_users.append(uid)
                    matrix_list.append(db_emb / norm)

        if not matrix_list:
            return None, 0.0

        matrix = np.vstack(matrix_list)  # (N, D)
        scores = np.dot(matrix, query_normalized)  # (N,)

        best_idx = int(np.argmax(scores))
        best_score = float(scores[best_idx])
        best_match = valid_users[best_idx]

        logger.info(f"Match result: id={best_match}, score={best_score:.3f}, threshold={self.recognition_threshold}")
        if best_score >= self.recognition_threshold:
            return best_match, best_score
        return None, best_score

    def get_face_crop(self, frame: np.ndarray, bbox: list[int], padding: int = 20) -> np.ndarray:
        """Extract a padded face crop from the frame."""
        h, w = frame.shape[:2]
        x1 = max(0, bbox[0] - padding)
        y1 = max(0, bbox[1] - padding)
        x2 = min(w, bbox[2] + padding)
        y2 = min(h, bbox[3] + padding)
        return frame[y1:y2, x1:x2]
