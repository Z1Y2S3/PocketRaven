"""Verify and bundle offline Mandarin recognition and speech for the arm64 Android app."""

import hashlib
import json
import shutil
import tarfile
import urllib.request
import wave
import zipfile
from pathlib import Path

import onnx

root = Path(__file__).resolve().parents[1]
work = root / ".tooling/android-build"
assets = work / "assets-app"
assets.mkdir(parents=True, exist_ok=True)
base = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
model = "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"


def dependency(name, url, expected):
    path = root / ".tooling" / name
    if not path.is_file():
        with urllib.request.urlopen(url, timeout=90) as response, path.open("wb") as sink:
            shutil.copyfileobj(response, sink)
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(name + " checksum mismatch")
    return path


aar = dependency(
    "sherpa.aar",
    base + "v1.12.28/sherpa-onnx-static-link-onnxruntime-1.12.28.aar",
    "66e9506f0d3d76f45c4b98bba6bc489995e9e08ef251bf3c310e45f1646c53c8",
)
dependency(
    "kotlin.jar",
    "https://repo.maven.apache.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/2.1.21/kotlin-stdlib-2.1.21.jar",
    "263bdc679e1f62012db7b091796279b6d71cf36f4797a98ff1ace05835f201c8",
)
archive = dependency(
    "asr.tar.bz2",
    base + "asr-models/" + model + ".tar.bz2",
    "b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b",
)
wake = dependency(
    "kws.tar.bz2",
    base + "kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2",
    "b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f",
)
with tarfile.open(wake) as t:
    folder = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01/"
    for name in ("encoder", "decoder", "joiner", "tokens"):
        ext = ".txt" if name == "tokens" else "-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
        file = name + ext
        with (
            t.extractfile(folder + file) as src,
            (assets / ("wake-" + name + Path(file).suffix)).open("wb") as sink,
        ):
            shutil.copyfileobj(src, sink)
(assets / "wake.txt").write_text("d ù y ā @渡鸦\n", encoding="utf8")
abi = "arm64-v8a"
with zipfile.ZipFile(aar) as app:
    (work / "classes.jar").write_bytes(app.read("classes.jar"))
    lib = work / "lib" / abi
    lib.mkdir(parents=True, exist_ok=True)
    name = "libsherpa-onnx-jni.so"
    (lib / name).write_bytes(app.read(f"jni/{abi}/{name}"))
with tarfile.open(archive) as t:
    for entry in t:
        if entry.isfile() and Path(entry.name).name in {"model.int8.onnx", "tokens.txt"}:
            with t.extractfile(entry) as src, (assets / Path(entry.name).name).open("wb") as sink:
                shutil.copyfileobj(src, sink)
shutil.copyfile(root / "android/voice/command.pcm", assets / "command.pcm")

# Keep the three presets shared with Windows. The archive has 103 fixed-size voice tables.
tts = work / "tts"
tts.mkdir(exist_ok=True)
presets = json.loads((root / "host/voices.json").read_text(encoding="utf8"))
if [v["id"] for v in presets] != ["day", "night", "tide"]:
    raise ValueError("Android voice indexes must match the settings migration")
(tts / "voices.json").write_text(json.dumps(presets, ensure_ascii=False), encoding="utf8")
name = "kokoro-int8-multi-lang-v1_1.tar.bz2"
speech = dependency(
    name, base + "tts-models/" + name, "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c"
)
with (
    tarfile.open(speech, "r|bz2") as t,
    zipfile.ZipFile(tts / "dictionary.zip", "w", zipfile.ZIP_DEFLATED) as dictionary,
):
    for entry in t:
        if not entry.isfile():
            continue
        path = entry.name.partition("/")[2]
        if path.startswith(("dict/", "espeak-ng-data/")):
            dictionary.writestr(path, t.extractfile(entry).read())
        elif path == "voices.bin":
            data = t.extractfile(entry).read()
            width = 510 * 256 * 4
            if len(data) != 103 * width:
                raise ValueError("Unexpected speaker table")
            (tts / path).write_bytes(
                b"".join(data[v["speaker"] * width : (v["speaker"] + 1) * width] for v in presets)
            )
        elif path in {
            "model.int8.onnx",
            "tokens.txt",
            "lexicon-zh.txt",
            "lexicon-us-en.txt",
            "date-zh.fst",
            "number-zh.fst",
            "phone-zh.fst",
            "LICENSE",
        }:
            with t.extractfile(entry) as src, (tts / path).open("wb") as sink:
                shutil.copyfileobj(src, sink)

model_path = tts / "model.int8.onnx"
speech_model = onnx.load(model_path)
metadata = {field.key: field.value for field in speech_model.metadata_props}
if metadata["n_speakers"] != "103":
    raise ValueError("Unexpected speaker metadata")
speakers = dict(pair.split("->", 1) for pair in metadata["id2speaker"].split(",") if "->" in pair)
metadata["n_speakers"] = str(len(presets))
selected = [speakers[str(v["speaker"])] for v in presets]
metadata["id2speaker"] = ",".join(f"{i}->{name}" for i, name in enumerate(selected))
metadata["speaker2id"] = ",".join(f"{name}->{i}" for i, name in enumerate(selected))
metadata["speaker_names"] = ",".join(selected)
# Only the speaker table changes. Preserve the upstream quantized graph byte for byte.
graph_hash = hashlib.sha256(speech_model.graph.SerializeToString()).digest()
onnx.helper.set_model_props(speech_model, metadata)
onnx.save(speech_model, model_path)
del speech_model
if hashlib.sha256(onnx.load(model_path).graph.SerializeToString()).digest() != graph_hash:
    raise ValueError("Unexpected change in the acoustic model")

# Reuse the existing offline clips. Packaging must not synthesize new speech.
for index, preset in enumerate(presets):
    voice = preset["id"]
    shutil.copyfile(root / "android/voice" / f"{voice}-sample.pcm", assets / f"synth-sample-{index}.pcm")
    for key in ("hello", "here", "identity", "noted"):
        with wave.open(str(root / "host/shortcuts" / f"{voice}-{key}.wav"), "rb") as clip:
            if clip.getparams()[:3] != (1, 2, 24000) or clip.getcomptype() != "NONE":
                raise ValueError("Expected mono 24 kHz PCM16")
            kind = "note" if key == "noted" else key
            (assets / f"synth-{kind}-{index}.pcm").write_bytes(clip.readframes(clip.getnframes()))

for file in (
    "model.int8.onnx",
    "voices.bin",
    "voices.json",
    "dictionary.zip",
    "lexicon-zh.txt",
    "lexicon-us-en.txt",
    "tokens.txt",
    "number-zh.fst",
    "date-zh.fst",
    "phone-zh.fst",
    "LICENSE",
):
    shutil.copyfile(tts / file, assets / ("synth-" + file))
