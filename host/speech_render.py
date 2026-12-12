"""Local Chinese speech. The caller chooses a bundled voice preset."""

import io
import json
import os
import sys
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx

MODEL_NAME = "kokoro-int8-multi-lang-v1_1"
SPEECH = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PocketRaven" / "speech"
MODEL = SPEECH / MODEL_NAME
ROOT = Path(__file__).resolve().parent


def load_pack(pack):
    folder = SPEECH / pack["folder"]
    voice = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(folder / pack["model"]),
        tokens=str(folder / "tokens.txt"),
        lexicon=str(folder / "lexicon.txt"),
    )
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(vits=voice, num_threads=3),
        rule_fsts=",".join(str(folder / rule) for rule in pack["rules"]),
    )
    return sherpa_onnx.OfflineTts(config)


def load_engine():
    kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
        model=str(MODEL / "model.int8.onnx"),
        voices=str(MODEL / "voices.bin"),
        tokens=str(MODEL / "tokens.txt"),
        lexicon=str(MODEL / "lexicon-zh.txt") + "," + str(MODEL / "lexicon-us-en.txt"),
        data_dir=str(MODEL / "espeak-ng-data"),
        dict_dir=str(MODEL / "dict"),
        lang="",
    )
    model = sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=3)
    config = sherpa_onnx.OfflineTtsConfig(
        model=model,
        rule_fsts=",".join(str(MODEL / name) for name in ("date-zh.fst", "number-zh.fst", "phone-zh.fst")),
    )
    return sherpa_onnx.OfflineTts(config)


def render(engine, text, preset):
    generated = engine.generate(text, sid=preset["speaker"], speed=preset["speed"])
    samples = np.asarray(generated.samples, dtype=np.float32)
    if not samples.size or not np.isfinite(samples).all():
        raise ValueError("语音合成未生成音频")
    peak = max(0.05, float(np.max(np.abs(samples))))
    pcm = (np.clip(samples * (0.9 / peak), -1, 1) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, round(generated.sample_rate * preset["pitch"]), 0, "NONE", ""))
        output.writeframes(pcm.tobytes())
    return buffer.getvalue()


if __name__ == "__main__":
    presets = {v["id"]: v for v in json.loads((ROOT / "voices.json").read_text(encoding="utf8"))}
    packs = {v["id"]: v for v in json.loads((ROOT / "voice_packs.json").read_text(encoding="utf8"))}
    active = None
    engine = None if any((SPEECH / p["folder"]).is_dir() for p in packs.values()) else load_engine()
    worker = "--worker" in sys.argv
    for line in sys.stdin.buffer if worker else [sys.stdin.buffer.read()]:
        request = json.loads(line)
        voice = request["voice"]
        pack = packs.get(voice)
        if engine is None or pack != active:
            engine = None  # Keep only one model resident when changing voices.
            engine = load_pack(pack) if pack else load_engine()
            active = pack
        if worker and request.get("warmup"):
            continue
        preset = {"speaker": 0, "speed": 1.0, "pitch": 1.0} if pack else presets[voice]
        wav = render(engine, request["text"], preset)
        if worker:
            sys.stdout.buffer.write(len(wav).to_bytes(4, "big"))
        sys.stdout.buffer.write(wav)
        sys.stdout.buffer.flush()
        del request, line, wav
