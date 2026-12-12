import io
import json
import queue
import wave

import pytest
from test_p0 import local

from host import assistant
from host.api import Host
from host.voice import ROOT, Listener


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    app = Host(tmp_path)
    yield app
    app.close()


def test_shortcuts_do_not_wait_for_model_slots(host, monkeypatch):
    c = local(host)
    host.store.set_pref("model", {"provider": "codex", "context": True})
    monkeypatch.setattr(assistant, "assistant_answer", lambda *a: pytest.fail("unexpected model call"))
    for _ in range(8):
        assert host.assistant.slots.acquire(False)
    try:
        for i, (text, expected) in enumerate(
            [
                ("渡鸦，你是谁？", "我是口袋渡鸦，你的个人语音助手。"),
                ("你 好！", "你好，我在。"),
                ("在吗", "我在。"),
                ("你叫什么名字", "我是口袋渡鸦，你的个人语音助手。"),
            ]
        ):
            data = {"id": f"instant{i}", "text": text}
            row = c.post("/v1/messages", json=data).json()
            assert row["answer"] == expected and row["status"] == "done"
            assert c.post("/v1/messages", json=data).json() == row
        for question in ["你好，今天天气怎么样？", "你是谁的助手", "他问你是谁", "你好，帮我查路线"]:
            assert c.post("/v1/messages", json={"id": "normal", "text": question}).status_code == 429
        assert c.post("/v1/messages", json={"id": "unsafe", "text": "你好，帮我付款"}).status_code == 403
        assert len(c.get("/v1/events").json()["items"]) == 4
    finally:
        for _ in range(8):
            host.assistant.slots.release()


def test_bundled_audio_is_valid_without_synthesis(host, monkeypatch):
    c = local(host)
    replies = json.loads((ROOT / "shortcuts.json").read_text(encoding="utf8"))
    monkeypatch.setattr(host.speech, "render", lambda *a: pytest.fail("unexpected synthesis"))
    assert c.post("/v1/voice", json={"voice": "../day", "text": replies["here"]}).status_code == 409
    for voice in ["day", "night", "tide"]:
        for text in replies.values():
            r = c.post("/v1/voice", json={"voice": voice, "text": text})
            assert r.status_code == 200
            with wave.open(io.BytesIO(r.content)) as audio:
                assert audio.getnframes() > 2000 and audio.getnchannels() == 1
                assert audio.getsampwidth() == 2 and any(audio.readframes(audio.getnframes()))


def test_listen_batches_available_events():
    listener = Listener.__new__(Listener)
    listener.events = queue.SimpleQueue()
    events = [{"kind": "question", "text": "你好"}, {"kind": "done"}]
    for event in events:
        listener.events.put(event)
    assert listener.drain() == events


def test_quick_voice_is_opt_in_per_request(host, monkeypatch):
    quick = []

    def answer(question, context, model, progress, *, quick_voice, stop):
        quick.append(quick_voice)
        return {"answer": "可以。"}

    monkeypatch.setattr(assistant, "assistant_answer", answer)
    host.store.set_pref("model", {"provider": "codex"})
    c = local(host)
    for i, suffix in enumerate(["?quick_voice=true", ""]):
        response = c.post("/v1/messages" + suffix, json={"id": f"ask{i}", "text": "帮我把这个问题解释一下"})
        assert response.is_success
    host.assistant.pool.shutdown(wait=True)
    assert quick == [True, False]
