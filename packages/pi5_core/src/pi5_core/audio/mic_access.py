from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator

from pi5_core.audio.wake_word import WakeWordEngine


@contextmanager
def exclusive_microphone_access(wake_word: WakeWordEngine) -> Iterator[None]:
    """Release the wake-word capture device so another consumer (e.g. local STT) can open it."""
    release = getattr(wake_word, "release_microphone", None)
    resume = getattr(wake_word, "resume_microphone", None)
    if release is not None and resume is not None:
        try:
            release()
        except Exception:
            try:
                resume()
            except Exception:
                pass
            raise
        try:
            yield
        finally:
            resume()
    else:
        try:
            wake_word.pause()
        except Exception:
            try:
                wake_word.resume()
            except Exception:
                pass
            raise
        try:
            yield
        finally:
            wake_word.resume()