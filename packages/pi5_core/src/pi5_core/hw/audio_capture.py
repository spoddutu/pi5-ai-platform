from __future__ import annotations

from typing import Any

from pi5_core.hw._deps import HwDependencyError


def resolve_input_device_index(sd: Any, device_index: int | None) -> int:
    if device_index is not None:
        return device_index
    default_in = sd.default.device[0]
    if default_in is None:
        raise HwDependencyError("No default PortAudio input device is configured.")
    return int(default_in)


def resolve_input_samplerate(sd: Any, device_index: int, *, preferred: int = 16000) -> int:
    """Pick a sample rate the mic actually supports (many Pi USB devices reject 16 kHz)."""
    candidates: list[int] = [preferred]
    try:
        info = sd.query_devices(device_index, "input")
        default_sr = int(float(info.get("default_samplerate") or 0))
        if default_sr > 0 and default_sr not in candidates:
            candidates.append(default_sr)
    except Exception:
        pass
    for rate in (48000, 44100, 32000, 22050, 8000):
        if rate not in candidates:
            candidates.append(rate)
    for rate in candidates:
        try:
            sd.check_input_settings(
                device=device_index,
                samplerate=rate,
                channels=1,
                dtype="int16",
            )
            return rate
        except Exception:
            continue
    raise HwDependencyError(
        f"No supported mono int16 capture rate for input device {device_index}. "
        f"Tried: {candidates}"
    )


def resample_int16_pcm(pcm: Any, numpy: Any, *, from_rate: int, to_rate: int) -> Any:
    if from_rate == to_rate or pcm.size == 0:
        return pcm
    new_len = max(1, int(round(pcm.size * to_rate / from_rate)))
    x_old = numpy.arange(pcm.size, dtype=numpy.float64)
    x_new = numpy.linspace(0, pcm.size - 1, new_len)
    return numpy.interp(x_new, x_old, pcm.astype(numpy.float64)).astype(numpy.int16)


def resample_float32_pcm(pcm: Any, numpy: Any, *, from_rate: int, to_rate: int) -> Any:
    if from_rate == to_rate or pcm.size == 0:
        return pcm
    new_len = max(1, int(round(pcm.size * to_rate / from_rate)))
    x_old = numpy.arange(pcm.size, dtype=numpy.float64)
    x_new = numpy.linspace(0, pcm.size - 1, new_len)
    return numpy.interp(x_new, x_old, pcm.astype(numpy.float64)).astype(numpy.float32)