import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from host.api import Host
from host.voice import SpeechWorker

# Exercise real pipes without starting a microphone, sound device or speech model.
CHILD = """
import json, sys, time
warmed = "cold"
for line in sys.stdin.buffer:
    request = json.loads(line)
    if request.get("warmup"):
        assert "text" not in request
        warmed = request["voice"]
        continue
    text = request["text"]
    if text == "warmed":
        text = warmed
    if text == "preset":
        text = request["voice"]
    if text == "stall":
        time.sleep(20)
    if text == "crash":
        sys.exit(1)
    wav = b"RIFF0000WAVE" + b"0" * 32 + text.encode()
    if text == "invalid":
        wav = b"x" * 50
    size = 2**31 if text == "oversize" else len(wav)
    sys.stdout.buffer.write(size.to_bytes(4,"big")+wav)
    sys.stdout.buffer.flush()
"""


@pytest.fixture
def worker():
    speech = SpeechWorker([sys.executable, "-c", CHILD], timeout=4)
    yield speech
    speech.close()


def synth(worker, text):
    return worker.render(json.dumps({"text": text}, ensure_ascii=False).encode())


def test_local_speech_api(tmp_path, monkeypatch, worker):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    exe = tmp_path / "PocketRaven/speech/venv/Scripts/python.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    host = Host(tmp_path)
    host.speech = worker
    try:
        with TestClient(
            host.local, base_url="http://127.0.0.1", headers={"Authorization": "Bearer " + host.secret}
        ) as c:
            assert c.post("/v1/voice", json={"voice": "unknown", "text": "不在音色表"}).status_code == 409
            assert worker.process is None
            for voice in ("pop", "bell", "leaf"):
                response = c.post("/v1/voice", json={"voice": voice, "text": "preset"})
                assert response.content[44:] == b"day"
            for voice in ("day", "night", "tide"):
                response = c.post("/v1/voice", json={"voice": voice, "text": "第一句\n第二句"})
                assert response.headers["content-type"] == "audio/wav"
                assert response.content[44:].decode() == "第一句\n第二句"
                if voice == "day":
                    proc = worker.process
                assert worker.process is proc
    finally:
        host.close()
    assert proc.poll() is not None
    with pytest.raises(OSError):
        synth(worker, "closed")


@pytest.mark.parametrize("reason", ["crash", "invalid", "oversize", "stall"])
def test_reset_failed_worker(worker, reason):
    synth(worker, "warm")
    proc = worker.process
    worker.timeout = 0.4
    with pytest.raises((OSError, ValueError)):
        synth(worker, reason)
    assert proc.poll() is not None
    worker.timeout = 4
    assert synth(worker, "recovered").endswith(b"recovered")


def test_idle_shutdown(worker):
    worker.idle = 0.25
    synth(worker, "first")
    proc = worker.process
    proc.wait(timeout=3)
    assert synth(worker, "second").endswith(b"second")
    assert proc is not worker.process


def test_warmup_reuses_worker_and_expires(worker):
    worker.warmup()
    proc = worker.process
    assert proc is not None
    worker.warmup()
    assert synth(worker, "first").endswith(b"first")
    assert worker.process is proc
    worker.idle = 0.25
    worker.warmup()
    proc.wait(timeout=3)
    worker.close()
    worker.warmup()
    assert worker.process is None


def test_pack_warmup_is_silent_and_reuses_process(worker):
    worker.warmup("chaowen")
    proc = worker.process
    assert synth(worker, "warmed")[44:] == b"chaowen"
    worker.warmup("xiao_ya")
    assert synth(worker, "warmed")[44:] == b"xiao_ya"
    assert worker.process is proc
    with worker.serial:
        worker.warmup("chaowen")
    assert synth(worker, "warmed")[44:] == b"xiao_ya"


def test_warmup_skips_busy_or_missing_worker(worker, tmp_path):
    with worker.serial:
        worker.warmup()
        assert worker.process is None
    worker.command = [str(tmp_path / "missing.exe")]
    worker.warmup()
    assert worker.process is None


def test_bounded_queue_and_close(worker):
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker.serial.acquire()
        try:
            futures = [pool.submit(synth, worker, "stall") for _ in range(2)]
            until = time.monotonic() + 2
            while worker.slots.acquire(False):
                worker.slots.release()
                assert time.monotonic() < until
                time.sleep(0.01)
            assert synth(worker, "busy") is None
        finally:
            worker.serial.release()
        until = time.monotonic() + 2
        while worker.process is None:
            assert time.monotonic() < until
            time.sleep(0.01)
        worker.close()
        for job in futures:
            with pytest.raises((OSError, ValueError)):
                job.result(timeout=3)
