import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
from test_p0 import local

from host import assistant
from host.api import Host
from host.progress import Progress
from host.web_search import _TurnEvents


def test_progress_is_per_turn_temporary_and_local_only(tmp_path, monkeypatch):
    host = Host(tmp_path)
    host.store.set_pref("model", {"provider": "codex"})
    started = threading.Event()
    release = threading.Event()

    def answer(question, context, model, progress, *, quick_voice, stop):
        assert not quick_voice
        progress("正在思考", "公开摘要")
        if question == "第一题":
            progress("正在联网搜索")
            started.set()
            assert release.wait(5)
            return {"answer": "回答"}
        raise assistant.CodexError("未生成回答")

    monkeypatch.setattr(assistant, "assistant_answer", answer)
    c = local(host)
    path = "/v1/progress/first"
    try:
        assert c.get(path).json() is None
        assert c.get(path, headers={"Authorization": ""}).status_code == 401
        assert TestClient(host.remote).get(path).status_code == 404
        first = {"id": "first", "text": "第一题"}
        assert c.post("/v1/messages", json=first).is_success
        assert started.wait(2)
        assert c.post("/v1/messages", json=dict(first, text="冲突")).status_code == 409
        assert c.post("/v1/messages", json=first).is_success
        assert c.post("/v1/messages", json={"id": "second", "text": "第二题"}).is_success
        assert c.get("/v1/progress/second").json()["stage"] == "正在排队"
        r = c.get(path)
        assert r.headers["Cache-Control"] == "no-store"
        data = r.json()
        assert set(data) == {"stage", "elapsed_ms", "summary", "steps"}
        assert data["stage"] == "正在联网搜索" and data["summary"] == "公开摘要"
        assert data["steps"][-1]["label"] == "连接 Codex"
        assert data["elapsed_ms"] >= 0
        release.set()
        host.assistant.pool.shutdown(wait=True)
        done = c.get(path).json()
        assert done["steps"][-1]["label"] == "联网搜索"
        assert done["summary"] == "公开摘要" and done["elapsed_ms"] >= data["elapsed_ms"]
        time.sleep(0.01)
        assert c.get(path).json() == done
        assert c.get("/v1/progress/second").json()["summary"] == ""
        assert "公开摘要" not in c.get("/v1/events").text
        assert c.post("/v1/records/first", json={"revision": 1}).is_success
        assert c.get(path).json() is None
    finally:
        release.set()
        host.close()


def test_preheat_only_after_voice_question(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    exe = tmp_path / "PocketRaven/speech/venv/Scripts/python.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    host = Host(tmp_path)
    calls = []
    events = [{"kind": "wake"}]
    host.listener = SimpleNamespace(id="voice", drain=lambda: events, stop=lambda: None)
    monkeypatch.setattr(host.speech, "warmup", lambda: calls.append(True))
    try:
        c = local(host)
        assert c.get("/v1/listen/voice").json() == events
        assert not calls
        events[:] = [{"kind": "question", "text": "你好"}, {"kind": "done"}]
        assert c.get("/v1/listen/voice").json() == events
        assert not calls
        events[0]["text"] = "明天天气怎么样？"
        assert c.get("/v1/listen/voice").json() == events
        assert calls == [True]
    finally:
        host.close()


def test_web_events_and_limited_summary(monkeypatch):
    p = Progress()
    p.start("a")
    event = _TurnEvents(lambda *args: p.update("a", *args))
    event({"method": "item/started", "params": {"item": {"type": "webSearch", "query": "private"}}})
    assert p.read("a")["stage"] == "正在联网搜索" and "private" not in str(p.read("a"))
    event({"method": "item/completed", "params": {"item": {"type": "webSearch"}}})
    assert p.read("a")["stage"] == "正在整理搜索结果"
    for summary in ("正常摘要", "转账", "测" * 2000):
        event(
            {
                "method": "item/completed",
                "params": {
                    "item": {"type": "reasoning", "id": "q", "summary": [summary], "content": ["private"]}
                },
            }
        )
        assert p.read("a")["summary"] == ("" if summary == "转账" else summary[:1200])
    p.finish("a", True)
    later = time.monotonic() + 601
    monkeypatch.setattr(time, "monotonic", lambda: later)
    assert p.read("a") is None
    for i in range(33):
        p.start(i)
        p.finish(i, True)
    assert p.read(0) is None and p.read(32)["stage"] == "已回答"
