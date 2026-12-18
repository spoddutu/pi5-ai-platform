from __future__ import annotations

import io
import logging

logger = logging.getLogger(__name__)

SUPPORTED_LOCAL_STYLES = frozenset({"original", "bw", "charcoal", "cartoon"})


class LocalStyleEngine:
    """Fast offline photobooth styles (OpenCV optional)."""

    def apply(self, image_bytes: bytes, style: str) -> bytes:
        normalized = style.strip().lower() or "original"
        if normalized == "original":
            return image_bytes
        if normalized not in SUPPORTED_LOCAL_STYLES:
            logger.warning("Unknown local style %r; returning original", style)
            return image_bytes

        try:
            import cv2
            import numpy as np
        except ImportError:
            logger.warning("OpenCV not available; returning original for style %r", style)
            return image_bytes

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None:
            logger.warning("Unable to decode image for local style %r", style)
            return image_bytes

        if normalized == "bw":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            styled = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        elif normalized == "charcoal":
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            inv = 255 - gray
            blur = cv2.GaussianBlur(inv, (21, 21), 0)
            denom = 255 - blur
            denom = np.clip(denom, 1, 255)
            sketch = cv2.divide(gray, denom, scale=256.0)
            styled = cv2.cvtColor(sketch, cv2.COLOR_GRAY2BGR)
        elif normalized == "cartoon":
            color = cv2.bilateralFilter(bgr, d=9, sigmaColor=75, sigmaSpace=75)
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            blur = cv2.medianBlur(gray, 7)
            edges = cv2.adaptiveThreshold(
                blur,
                255,
                cv2.ADAPTIVE_THRESH_MEAN_C,
                cv2.THRESH_BINARY,
                blockSize=9,
                C=2,
            )
            edges = cv2.cvtColor(edges, cv2.COLOR_GRAY2BGR)
            styled = cv2.bitwise_and(color, edges)
        else:
            styled = bgr

        ok, encoded = cv2.imencode(".jpg", styled, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            return image_bytes
        return encoded.tobytes()