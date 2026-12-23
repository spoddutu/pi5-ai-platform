from __future__ import annotations

import json
from pathlib import Path

import pytest

from pi5_core.events import CoreError
from pi5_core.hw.speech_output import build_piper_aplay_commands, piper_sample_rate_hz


def test_build_piper_aplay_commands_uses_raw_pcm_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "pi5_core.hw.speech_output.resolve_piper_argv",
        lambda _name: ["/usr/bin/piper"],
    )
    model = tmp_path / "en_US-lessac-medium.onnx"
    model.write_bytes(b"onnx")
    config = tmp_path / "en_US-lessac-medium.onnx.json"
    config.write_text(
        json.dumps({"audio": {"sample_rate": 22050}}),
        encoding="utf-8",
    )

    cmd_piper, cmd_aplay = build_piper_aplay_commands(
        model_path=model,
        piper_binary="piper",
        aplay_binary="aplay",
        aplay_device="plughw:2,0",
    )

    assert "--output-raw" in cmd_piper
    assert str(model) in cmd_piper
    assert str(config) in cmd_piper
    assert cmd_aplay[:3] == ["aplay", "-D", "plughw:2,0"]
    assert "-r" in cmd_aplay and "22050" in cmd_aplay
    assert "-f" in cmd_aplay and "S16_LE" in cmd_aplay
    assert "-t" in cmd_aplay and "raw" in cmd_aplay


def test_validate_requires_onnx_json(tmp_path: Path) -> None:
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"onnx")
    with pytest.raises(CoreError, match="Missing Piper config"):
        build_piper_aplay_commands(model_path=model)


def test_piper_sample_rate_hz_default_when_config_missing(tmp_path: Path) -> None:
    model = tmp_path / "voice.onnx"
    assert piper_sample_rate_hz(model) == 22050