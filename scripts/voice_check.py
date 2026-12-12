"""Opt-in local regression with the installed Windows Chinese recognizer and voice pack."""

import hashlib
import io
import json
import os
import subprocess
import tempfile
import wave
from pathlib import Path

import httpx

root = Path(__file__).resolve().parents[1]
app = Path(os.getenv("RAVEN_HOST", root / "artifacts/PocketRavenHost/PocketRavenHost.exe"))
records = []
with tempfile.TemporaryDirectory() as folder:
    proc = subprocess.Popen(
        [str(app), "--sidecar", "--port", "0", "--data", folder],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        origin, token = proc.stdout.readline().decode().strip().split("#")
        with httpx.Client(
            base_url=origin + "v1/", headers={"Authorization": "Bearer " + token}, timeout=45, trust_env=False
        ) as c:
            packs = c.get("settings").json().get("voicePacks")
            if packs:
                expected = {
                    pack["id"]: pack["audio_sha256"]
                    for pack in json.loads((root / "host/voice_packs.json").read_text(encoding="utf8"))
                }
                for pack in packs:
                    res = c.get("voice-samples/" + pack["id"])
                    res.raise_for_status()
                    assert hashlib.sha256(res.content).hexdigest() == expected[pack["id"]]
                print(f"PASS {len(packs)} original samples, no synthesis or wake test")
                raise SystemExit(0)
            voices = json.loads((root / "host/voices.json").read_text(encoding="utf8"))
            for v in voices:
                response = c.post(
                    "voice", json={"voice": v["id"], "text": "渡鸦" if v["id"] == "day" else v["sample"]}
                )
                assert response.status_code == 200, (response.status_code, v["id"])
                with wave.open(io.BytesIO(response.content)) as wav:
                    frames = wav.getnframes()
                    assert frames > 2000
                    records.append({"voice": v["id"], "samples": frames})
                if v["id"] == "day":
                    path = Path(folder) / "wake.wav"
                    path.write_bytes(response.content)
                    script = app.parent / "_internal/host/recognize.ps1"
                    for keyword, expected in [("渡鸦", True), ("森林", False)]:
                        process = subprocess.run(
                            [
                                "powershell.exe",
                                "-NoProfile",
                                "-File",
                                str(script),
                                "-Phrase",
                                keyword,
                                "-TestInput",
                                str(path),
                            ],
                            capture_output=True,
                            timeout=20,
                            check=True,
                        )
                        events = [
                            json.loads(line)["kind"]
                            for line in process.stdout.decode("utf-8-sig").splitlines()
                        ]
                        assert "error" not in events and ("wake" in events) == expected, (keyword, events)
            print(f"PASS {len(records)} voice presets, positive and negative wake files")
            (root / "artifacts/voices-test.json").write_text(json.dumps(records, indent=2))
    finally:
        proc.stdin.close()
        proc.wait(timeout=15)
