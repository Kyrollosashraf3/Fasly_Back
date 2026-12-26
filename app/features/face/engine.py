"""OpenCV SFace face embeddings on CPU (YuNet detector + SFace recognizer).

Only ``numpy`` and ``opencv-python-headless`` are needed — both ship prebuilt
wheels, so the server installs in seconds and does not compile InsightFace or
pull scipy / scikit-image / onnxruntime. The two small model files are
downloaded once on first use and cached on disk (``FACE_MODEL_DIR``).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import urllib.request

from app.config.logger import get_logger

logger = get_logger(__name__)

# Bump this name whenever the model changes: stored rows with another model
# name are treated as «بدون وجه» and simply need one re-registration.
MODEL_NAME = "sface"
DET_SIZE = int(os.getenv("FACE_DET_SIZE", "640"))
# SFace cosine similarity: OpenCV's recommended same-person threshold is 0.363.
MATCH_THRESHOLD = float(os.getenv("FACE_MATCH_THRESHOLD", "0.4"))

MODEL_DIR = os.getenv(
    "FACE_MODEL_DIR", os.path.join(tempfile.gettempdir(), "fasly-face-models")
)
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
DETECTOR_URL = os.getenv(
    "FACE_DETECTOR_URL",
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx",
)
RECOGNIZER_URL = os.getenv(
    "FACE_RECOGNIZER_URL",
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_recognition_sface/face_recognition_sface_2021dec.onnx",
)
MIN_MODEL_BYTES = 50_000

_lock = threading.Lock()
_infer_lock = threading.Lock()
_engine = None


class FaceEngineUnavailable(RuntimeError):
    """OpenCV is missing, or the face models cannot be downloaded."""


class FaceInputError(ValueError):
    """The uploaded image cannot be used (not an image / no face found)."""


def _download(url: str, target: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    temporary = f"{target}.part"
    request = urllib.request.Request(url, headers={"User-Agent": "Fasly/1.0"})
    with urllib.request.urlopen(request, timeout=180) as response, open(temporary, "wb") as handle:
        shutil.copyfileobj(response, handle, length=256 * 1024)
    if os.path.getsize(temporary) < MIN_MODEL_BYTES:
        os.remove(temporary)
        raise RuntimeError(f"model file from {url} is too small")
    os.replace(temporary, target)


def _model_path(file_name: str, url: str) -> str:
    target = os.path.join(MODEL_DIR, file_name)
    if os.path.exists(target) and os.path.getsize(target) >= MIN_MODEL_BYTES:
        return target
    logger.info("Downloading face model %s from %s", file_name, url)
    _download(url, target)
    logger.info("Face model ready %s (%s bytes)", file_name, os.path.getsize(target))
    return target


def _load():
    global _engine
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is not None:
            return _engine
        try:
            import cv2  # noqa: F401
        except Exception as exc:  # pragma: no cover - depends on server env
            logger.error("Face engine import failed: %r", exc)
            raise FaceEngineUnavailable(
                "مكتبات التعرف على الوجه غير مثبتة على السيرفر. "
                "شغّل: pip install -r requirements.txt "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        try:
            detector_path = _model_path(DETECTOR_FILE, DETECTOR_URL)
            recognizer_path = _model_path(RECOGNIZER_FILE, RECOGNIZER_URL)
        except Exception as exc:  # pragma: no cover - network / disk
            logger.error("Face model download failed: %r", exc)
            raise FaceEngineUnavailable(
                "مقدرناش نحمّل موديل الوجه على السيرفر. "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        try:
            detector = cv2.FaceDetectorYN.create(
                detector_path, "", (DET_SIZE, DET_SIZE), 0.6, 0.3, 5000
            )
            recognizer = cv2.FaceRecognizerSF.create(recognizer_path, "")
        except Exception as exc:  # pragma: no cover - bad model file
            logger.error("Face model init failed: %r", exc)
            raise FaceEngineUnavailable(
                "مقدرناش نجهّز موديل الوجه على السيرفر. "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        _engine = (detector, recognizer)
        return _engine


def embedding_from_bytes(data: bytes) -> list[float]:
    """Return the L2-normalised SFace embedding of the largest face in an image."""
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

    height, width = image.shape[:2]
    if width < 10 or height < 10:
        raise FaceInputError("الصورة صغيرة جداً.")

    detector, recognizer = _load()
    with _infer_lock:
        detector.setInputSize((int(width), int(height)))
        _, faces = detector.detect(image)
        if faces is None or len(faces) == 0:
            raise FaceInputError("مفيش وجه واضح في الصورة. جرّب صورة أقرب وأوضح.")
        # YuNet rows: x, y, w, h, 5 landmarks, score, ... -> the biggest face wins.
        best = max(faces, key=lambda row: float(row[2]) * float(row[3]))
        aligned = recognizer.alignCrop(image, best)
        vector = np.asarray(recognizer.feature(aligned), dtype="float32").reshape(-1)

    if vector.size == 0:
        raise FaceInputError("مقدرناش نستخرج بصمة الوجه من الصورة.")
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        raise FaceInputError("مقدرناش نستخرج بصمة الوجه من الصورة.")
    vector = vector / norm
    return [float(v) for v in vector.tolist()]
