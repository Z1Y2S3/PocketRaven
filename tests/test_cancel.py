import asyncio
import io
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from test_p0 import local

from host import assistant, web_search
from host.api import Host
from host.store import Message


@pytest.fixture
def host(tmp_path):
    h = Host(tmp_path)
    h.store.set_pref("model", {"provider": "codex"})
    yield h
    h.close()


def test_stop_queued_and_late_answer(host, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def answer(text, context, model, progress, *, quick_voice, stop):
        calls.append(text)
        if text == "长任务":
            progress("正在思考", "公开摘要")
            entered.set()
            assert release.wait(5)
            assert stop.done()
        return {"answer": "正常回答"}

    monkeypatch.setattr(assistant, "assistant_answer", answer)
    c = local(host)

    def send(id, text):
        return c.post("/v1/messages", json={"id": id, "text": text})

    path = "/v1/cancel/slow"
    try:
        assert send("slow", "长任务").is_success and entered.wait(2)
        assert c.post(path, json={}, headers={"Authorization": ""}).status_code == 401
        assert TestClient(host.remote).post(path, json={}).status_code == 404
        with host.store.tx() as db:
            db.execute("INSERT INTO devices(id,name,pub,status) VALUES('phone','p','k','active')")
        host.assistant.submit(Message(id="mobile", text="手机提问"), "phone")
        assert c.post("/v1/cancel/mobile", json={}).json() == {"stopped": False}
        # More than the queue limit must be possible when each queued turn is stopped.
        for i in range(9):
            assert send(f"q{i}", "排队").is_success
            assert c.post(f"/v1/cancel/q{i}", json={}).json() == {"stopped": True}
        assert send("next", "新问题").is_success
        assert c.post(path, json={}).json() == {"stopped": True}
        assert c.post(path, json={}).json() == {"stopped": False}
        assert c.get("/v1/progress/slow").json() is None
        assert send("slow", "长任务").json()["status"] == "failed"
    finally:
        release.set()
    host.assistant.pool.shutdown(wait=True)
    rows = {r["id"]: r for r in c.get("/v1/events").json()["items"]}
    assert calls == ["长任务", "手机提问", "新问题"]
    assert rows["slow"]["text"] == "长任务" and rows["slow"]["answer"] == "已停止回答。"
    assert rows["q0"]["status"] == "failed"
    assert c.post("/v1/cancel/next", json={}).json() == {"stopped": False}
    assert rows["next"]["answer"] == "正常回答" and rows["mobile"]["status"] == "done"


def test_stop_while_codex_is_silent(host, monkeypatch):
    reading, terminated = threading.Event(), threading.Event()

    class Silent:
        stdin = io.StringIO()

        @property
        def stdout(self):
            reading.set()
            terminated.wait(5)
            return ()

        def terminate(self):
            terminated.set()

        def wait(self, timeout):
            assert terminated.is_set()

    monkeypatch.setattr(web_search, "codex_path", lambda: "fake")
    monkeypatch.setattr(web_search.subprocess, "Popen", lambda *a, **kw: Silent())
    c = local(host)
    try:
        assert c.post("/v1/messages", json={"id": "one", "text": "等很久"}).is_success
        assert reading.wait(2)
        assert c.post("/v1/cancel/one", json={}).json()["stopped"]
        assert terminated.wait(1)
    finally:
        terminated.set()


def test_stop_compatible_releases_worker(host, monkeypatch):
    # Guard the old synchronous client too, so a regression cannot leave the process.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("network"))
    host.store.set_pref("model", {"provider": "compatible", "url": "https://invalid.test", "model": "fake"})
    started, closed = threading.Event(), threading.Event()

    async def post(self, url, **kwargs):
        if not started.is_set():
            started.set()
            try:
                await asyncio.sleep(4)
            finally:
                closed.set()
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": "下一题答案"}}]},
        )

    monkeypatch.setattr(assistant, "get_key", lambda _: "")
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    c = local(host)
    assert c.post("/v1/messages", json={"id": "slow", "text": "等很久"}).is_success
    assert started.wait(2)
    assert c.post("/v1/messages", json={"id": "next", "text": "新问题"}).is_success
    assert c.post("/v1/cancel/slow", json={}).json()["stopped"]
    assert closed.wait(1)
    host.assistant.pool.shutdown(wait=True)
    answers = {r["id"]: r["answer"] for r in c.get("/v1/events").json()["items"]}
    assert answers == {"slow": "已停止回答。", "next": "下一题答案"}


def test_stop_as_soon_as_pending_visible(host, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    saved, register, release = threading.Event(), threading.Event(), threading.Event()
    host.assistant.pool.submit(release.wait, 4)
    original = host.store.save

    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        saved.set()
        assert register.wait(3)
        return result

    monkeypatch.setattr(host.store, "save", pause)
    monkeypatch.setattr(assistant, "assistant_answer", lambda *a, **kw: {"answer": "不应执行"})
    with ThreadPoolExecutor(2) as pool:
        try:
            pending = pool.submit(host.assistant.submit, Message(id="queued", text="排队的问题"), "pc")
            assert saved.wait(1)
            assert host.store.delta("pc", 0)["items"][0]["status"] == "pending"
            done = threading.Event()
            cancelled = pool.submit(host.assistant.cancel, "queued")
            cancelled.add_done_callback(lambda _: done.set())
            done.wait(0.1)
            register.set()
            pending.result(timeout=1)
            assert cancelled.result(timeout=1)
        finally:
            register.set()
            release.set()
