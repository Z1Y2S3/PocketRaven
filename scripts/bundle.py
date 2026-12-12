"""Check the two release assets and generate their GitHub Release checksums."""

import hashlib
import json
import tomllib
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
out = root / "artifacts" / f"v{version}"
windows = out / "PocketRaven-Setup.exe"
android = out / "PocketRaven-android-test.apk"

with windows.open("rb") as setup:
    if setup.read(2) != b"MZ":
        raise ValueError("Invalid Windows installer")

with zipfile.ZipFile(android) as apk:
    if apk.testzip() is not None:
        raise ValueError("Corrupt APK")
    voices = json.loads(apk.read("assets/synth-voices.json"))
    for path in ("host/voices.json", "web/public/voices.json"):
        if voices != json.loads((root / path).read_text(encoding="utf8")):
            raise ValueError(f"Voice catalog mismatch: {path}")
    for i in range(len(voices)):
        for clip in ("note", "sample", "hello", "here", "identity"):
            if not apk.getinfo(f"assets/synth-{clip}-{i}.pcm").file_size:
                raise ValueError(f"Empty voice clip: {clip}-{i}")
    for asset in ("model.int8.onnx", "wake-encoder.onnx", "synth-model.int8.onnx", "synth-dictionary.zip"):
        if not apk.getinfo("assets/" + asset).file_size:
            raise ValueError(f"Missing model data: {asset}")

lines = []
for path in (windows, android):
    with path.open("rb") as f:
        lines.append(f"{hashlib.file_digest(f, 'sha256').hexdigest()}  {path.name}\n")
(out / "SHA256SUMS.txt").write_text("".join(lines), encoding="ascii", newline="\n")
