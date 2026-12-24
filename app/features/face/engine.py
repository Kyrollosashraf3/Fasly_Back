"""InsightFace (ArcFace) embeddings, loaded lazily on CPU.

The heavy libraries (numpy / onnxruntime / opencv / insightface) are imported
only when a face is actually processed, so the API boots even before the
requirements are installed. When they are missing, the caller gets one clear
Arabic message instead of an import traceback.
"""

from __future__ import annotations

import os
import threading

from app.config.logger import get_logger

logger = get_logger(__name__)

MODEL_NAME = os.getenv("FACE_MODEL_NAME", "buffalo_sc")
DET_SIZE = int(os.getenv("FACE_DET_SIZE", "640"))
MATCH_THRESHOLD = float(os.getenv("FACE_MATCH_THRESHOLD", "0.5"))

_lock = threading.Lock()
_app = None


class FaceEngineUnavailable(RuntimeError):
    """InsightFace / onnxruntime are not installed on the server."""


class FaceInputError(ValueError):
    """The uploaded image cannot be used (not an image / no face found)."""


def _load():
    global _app
    if _app is not None:
        return _app
    with _lock:
        if _app is not None:
            return _app
        try:
            import onnxruntime  # noqa: F401
            from insightface.app import FaceAnalysis
        except Exception as exc:  # pragma: no cover - depends on server env
            logger.error("Face engine import failed: %r", exc)
            raise FaceEngineUnavailable(
                "مكتبات التعرف على الوجه غير مهيأة على السيرفر "
                "(تأكد من استخدام opencv-python-headless بدل opencv-python). "
                "شغّل: pip install -r requirements.txt "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        try:
            app = FaceAnalysis(name=MODEL_NAME, providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1, det_size=(DET_SIZE, DET_SIZE))
        except Exception as exc:  # pragma: no cover - model download / onnx
            logger.error("Face model %s load failed: %r", MODEL_NAME, exc)
            raise FaceEngineUnavailable(
                f"مقدرناش نحمّل موديل الوجه ({MODEL_NAME}) على السيرفر. "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        _app = app
        return _app


def embedding_from_bytes(data: bytes) -> list[float]:
    """Return the L2-normalised ArcFace embedding of the largest face in an image."""
    if not data:
        raise FaceInputError("لم يتم إرسال صورة.")
    try:
        import cv2
        import numpy as np
    except Exception as exc:  # pragma: no cover
        logger.error("Face engine import failed: %r", exc)
        raise FaceEngineUnavailable(
            "مكتبات التعرف على الوجه غير مثبتة على السيرفر. "
            "شغّل: pip install -r requirements.txt "
            f"({type(exc).__name__}: {exc})"
        ) from exc

    buffer = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise FaceInputError("الملف المرفوع ليس صورة صالحة.")

    app = _load()
    faces = app.get(image)
    if not faces:
        raise FaceInputError("مفيش وجه واضح في الصورة. جرّب صورة أقرب وأوضح.")

    def area(face) -> float:
        x1, y1, x2, y2 = [float(v) for v in face.bbox]
        return (x2 - x1) * (y2 - y1)

    best = max(faces, key=area)
    vector = np.asarray(getattr(best, "normed_embedding", None), dtype="float32")
    if vector.ndim != 1 or vector.size == 0:
        raise FaceInputError("مقدرناش نستخرج بصمة الوجه من الصورة.")
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        raise FaceInputError("مقدرناش نستخرج بصمة الوجه من الصورة.")
    vector = vector / norm
    return [float(v) for v in vector.tolist()]
