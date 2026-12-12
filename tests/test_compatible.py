import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_p0 import local

from host import assistant
from host.api import Host
from host.store import digest

DEEP = "https://api.deepseek.com"
GLM = "https://open.bigmodel.cn/api/paas/v4"
PROBE = "/v1/model/test"


def config(url=DEEP, model="deepseek-flash", key=""):
    return {"provider": "compatible", "url": url, "model": model, "key": key, "context": True}


@pytest.fixture
def env(tmp_path, monkeypatch):
    h = Host(tmp_path)
    e = SimpleNamespace(
        host=h,
        c=local(h),
        keys={},
        requests=[],
        status=200,
        data={"choices": [{"finish_reason": "stop", "message": {"content": "好"}}]},
    )

    async def send(self, request):
        e.requests.append(request)
        if isinstance(e.data, Exception):
            raise e.data
        return httpx.Response(e.status, json=e.data)

    monkeypatch.setattr(assistant, "get_key", lambda k: e.keys.get(k, ""))
    monkeypatch.setattr(assistant, "save_key", e.keys.__setitem__)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("external request"))
    yield e
    h.close()


@pytest.mark.parametrize(
    ("url", "model"), [(DEEP, "deepseek-flash"), (DEEP + "/v1", "deepseek-flash"), (GLM, "glm-4.7-flash")]
)
def test_probe_and_chat_use_same_credentials_but_only_chat_is_saved(env, url, model):
    c = env.c
    cfg = config(url + "/chat/completions/", model, " Bearer test-secret ")
    assert c.post(PROBE, json=cfg).json() == {"ok": True}
    assert not env.keys and env.host.store.prefs() == {}
    assert c.get("/v1/events").json()["items"] == []
    assert c.post("/v1/model", json=cfg).is_success
    assert env.keys == {"model-" + digest(url): "test-secret"}
    response = c.get("/v1/settings")
    assert "test-secret" not in response.text and "key" not in response.json()["model"]
    assert response.json()["model"]["url"] == url
    assert c.post(PROBE, json=config(url + "/", model)).is_success
    assert c.post("/v1/messages", json={"id": "one", "text": "普通问题"}).is_success
    env.host.assistant.pool.shutdown(wait=True)
    assert c.get("/v1/events").json()["items"][0]["answer"] == "好"
    assert len(env.requests) == 3
    for i, req in enumerate(env.requests):
        assert str(req.url) == url + "/chat/completions"
        assert req.headers["Authorization"] == "Bearer test-secret"
        body = json.loads(req.content)
        assert body["model"] == model and body["stream"] is False
        assert body["thinking"] == {"type": "disabled"}
        if i < 2:
            assert body["messages"] == [{"role": "user", "content": "请只回复好"}]
            assert body["max_tokens"] == 64
        else:
            assert "普通问题" in body["messages"][-1]["content"]
            assert "max_tokens" not in body


def test_missing_malformed_or_wrong_provider_never_sends(env):
    c = env.c
    assert c.post(PROBE, json=config(key="fake"), headers={"Authorization": ""}).status_code == 401
    assert TestClient(env.host.remote).post(PROBE, json=config(key="fake")).status_code == 404
    assert c.post("/v1/model", json=config(key="fake")).is_success
    for cfg in [
        config(GLM, "glm-4.7-flash"),
        config(key="Bearer "),
        config(key="a\nb"),
        config(key="粘贴错误"),
        config(model="bad model"),
    ]:
        for path in ["/v1/model", PROBE]:
            assert c.post(path, json=cfg).status_code == 422
    for address in [
        "https://api.deepseek.com.fake",
        "https://api.deepseek.com@invalid.test",
        DEEP + "/a",
        DEEP + "?foo=1",
        "http://127.0.0.1:3456/v1",
    ]:
        assert c.post(PROBE, json=config(address, key="fake")).status_code == 422
    assert c.post(PROBE, json={"provider": "codex"}).status_code == 422
    assert c.post("/v1/model", json=config("http://127.0.0.1:3456/v1", "local")).is_success
    assert not env.requests


def test_blank_key_keeps_legacy_trailing_slash_credential(env):
    env.keys["model-" + digest(GLM + "/")] = "legacy"
    cfg = config(GLM, "glm-4.5-flash")
    assert env.c.post("/v1/model", json=cfg).is_success
    assert env.c.post(PROBE, json=cfg).is_success
    assert env.requests[0].headers["Authorization"] == "Bearer legacy"


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (401, "", "密钥"),
        (403, "", "权限"),
        (402, "", "余额"),
        (404, "", "模型"),
        (429, "", "频繁"),
        (429, "1113", "余额"),
        (429, 1305, "繁忙"),
        (400, "1211", "模型"),
        (200, "1301", "安全"),
        (500, "", "服务"),
    ],
)
def test_errors_are_specific_and_private(env, status, code, expected):
    env.status, env.data = status, {"error": {"code": code, "message": "private provider text"}}
    r = env.c.post(PROBE, json=config(GLM, "glm-4.7-flash", "secret"))
    assert not r.is_success and expected in r.json()["detail"]
    assert "private" not in r.text and "secret" not in r.text and len(env.requests) == 1


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (httpx.ReadTimeout("private"), "超时"),
        (httpx.ConnectError("private"), "网络"),
        ({"choices": [{"finish_reason": "length", "message": {"content": "private"}}]}, "截断"),
        ({"choices": [{"finish_reason": "content_filter", "message": {"content": "private"}}]}, "安全"),
        (
            {
                "choices": [
                    {"finish_reason": "stop", "message": {"reasoning_content": "private", "content": ""}}
                ]
            },
            "完整",
        ),
    ],
)
def test_invalid_or_partial_results_are_not_success(env, data, expected):
    env.data = data
    assert env.c.post("/v1/model", json=config(key="secret")).is_success
    assert env.c.post("/v1/messages", json={"id": "one", "text": "测试问题"}).is_success
    env.host.assistant.pool.shutdown(wait=True)
    row = env.c.get("/v1/events").json()["items"][0]
    assert row["status"] == "failed" and expected in row["answer"] and "private" not in row["answer"]
    assert len(env.requests) == 1


def test_switch_and_edit_do_not_restore_stale_key_or_change_saved_model(env):
    c = env.c
    env.keys["model-" + digest(DEEP + "/")] = "stale"
    assert c.post("/v1/model", json=config(key="current")).is_success
    saved = env.host.store.prefs()
    assert c.post(PROBE, json=config(DEEP + "/")).is_success
    assert c.post(PROBE, json=config(GLM, "glm-4.7-flash", "another")).is_success
    assert c.post(PROBE, json=config()).is_success
    assert [req.headers["Authorization"] for req in env.requests] == [
        "Bearer current",
        "Bearer another",
        "Bearer current",
    ]
    assert env.host.store.prefs() == saved and "another" not in env.keys.values()


def test_save_failure_preserves_previous_account(env, monkeypatch):
    import sqlite3

    def fail(*args):
        raise sqlite3.OperationalError("simulated disk full")

    assert env.c.post("/v1/model", json=config(key="previous")).is_success
    monkeypatch.setattr(env.host.store, "set_pref", fail)
    assert env.c.post("/v1/model", json=config(key="other")).status_code == 503
    assert env.keys["model-" + digest(DEEP)] == "previous"


def test_queued_prompt_is_not_sent_after_account_switch(env):
    import threading

    release = threading.Event()
    env.host.assistant.pool.submit(release.wait, 4)
    try:
        assert env.c.post("/v1/model", json=config(key="first")).is_success
        assert env.c.post("/v1/messages", json={"id": "queued", "text": "上一账号的问题"}).is_success
        assert env.c.post("/v1/model", json=config(key="second")).is_success
        assert env.c.post("/v1/messages", json={"id": "current", "text": "新问题"}).is_success
    finally:
        release.set()
    env.host.assistant.pool.shutdown(wait=True)
    assert len(env.requests) == 1
    assert env.requests[0].headers["Authorization"] == "Bearer second"
    assert "上一账号的问题" not in env.requests[0].content.decode()
    rows = {r["id"]: r for r in env.c.get("/v1/events").json()["items"]}
    assert rows["queued"]["status"] == "failed" and "未发送" in rows["queued"]["answer"]
    assert rows["current"]["status"] == "done"
