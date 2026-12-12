"""Install the upstream voice packs and unmodified demos for a personal Windows installation."""

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import venv
from pathlib import Path

PACKS = json.loads(Path(__file__).with_name("voice_packs.json").read_text(encoding="utf8"))
RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"


def verify(path, digest):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != digest:
            raise ValueError(f"文件校验失败，未安装 {path.name}")


def install_pack(root, pack, archive=None, sample=None):
    folder = pack["folder"]
    target = root / folder
    files = [pack["model"], "tokens.txt", "lexicon.txt", *pack["rules"], pack["sample"]]
    if target.exists():
        if not all((target / name).is_file() for name in files):
            raise FileExistsError(f"已有目录不完整，已保留 {target}")
        verify(target / pack["sample"], pack["audio_sha256"])
        return
    with tempfile.TemporaryDirectory(dir=root) as staging:
        if archive is None:
            archive = Path(staging) / (folder + ".tar.bz2")
            urllib.request.urlretrieve(RELEASE + archive.name, archive)
        if sample is None:
            sample = Path(staging) / pack["sample"]
            urllib.request.urlretrieve(pack["audio"], sample)
        verify(archive, pack["sha256"])
        verify(sample, pack["audio_sha256"])
        with tarfile.open(archive) as package:
            package.extractall(staging, filter="data")
        payload = Path(staging) / folder
        shutil.copyfile(sample, payload / pack["sample"])
        if not all((payload / name).is_file() and (payload / name).stat().st_size for name in files):
            raise ValueError(f"语音包不完整 {folder}")
        payload.rename(target)


def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "PocketRaven/speech"
    root.mkdir(parents=True, exist_ok=True)
    python = root / "venv/Scripts/python.exe"
    if not python.is_file():
        venv.create(root / "venv", with_pip=True)
    subprocess.run([str(python), "-m", "pip", "install", "sherpa-onnx==2.0.4", "numpy"], check=True)
    for pack in PACKS:
        install_pack(root, pack)
        print(f"{pack['name']} 已安装")


if __name__ == "__main__":
    main()
