import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_p0 import local

from host import assistant, web_search
from host.api import Host
from host.web_search import CodexError, assistant_answer, model_id

ID = "gpt-6.3-astra"


def test_resolve_model():
    assert model_id("GPT-6.3 Astra", [ID]) == ID
    assert model_id("gpt_6.3_Astra", [ID]) == ID
    assert model_id("", []) == ""
    assert model_id(ID, [ID, "gpt-6.3_astra"]) == ID
    for candidates in ([], ["gpt-6.2-astra"], [ID, "gpt-6.3_astra"]):
        with pytest.raises(CodexError):
            model_id("GPT-6.3 Astra", candidates)


def test_windows_desktop_without_cli_in_path(monkeypatch, tmp_path):
    monkeypatch.setattr(web_search.shutil, "which", lambda _: None)
    root = tmp_path / "WindowsApps" / "OpenAI.Codex_1_x64__2p2nqsd0c76g0"
    exe = root / "app/resources/codex.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    calls = []

    def discover(*a, **kw):
        calls.append(1)
        return SimpleNamespace(stdout=str(root))

    monkeypatch.setattr(web_search.subprocess, "run", discover)
    assert Path(web_search.codex_path()) == exe
    assert Path(web_search.codex_path()) == exe
    assert len(calls) == 1
    exe.unlink()
    with pytest.raises(CodexError, match="未找到"):
        web_search.codex_path()


def test_save_validates_catalog_and_keeps_prior_settings(tmp_path, monkeypatch):
    h = Host(tmp_path)
    try:
        c = local(h)
        monkeypatch.setattr(assistant, "assistant_answer", lambda _: [ID])
        cfg = {"provider": "codex", "model": "GPT-6.3 Astra", "context": True}
        assert c.post("/v1/model", json=cfg).is_success
        assert h.store.prefs()["model"]["model"] == ID
        assert c.post("/v1/model", json=dict(cfg, model="unknown")).status_code == 422
        assert h.store.prefs()["model"]["model"] == ID
    finally:
        h.close()


@pytest.mark.parametrize("quick_voice,supported", [(False, True), (True, True), (True, False)])
def test_existing_display_name_is_mapped_in_same_session(monkeypatch, quick_voice, supported):
    class Fake:
        def __init__(self):
            self.stdin = io.StringIO()
            self.stdout = [
                json.dumps(p)
                for p in [
                    {"id": 1, "result": {}},
                    {
                        "id": 2,
                        "result": {
                            "data": [
                                {
                                    "id": ID,
                                    "model": ID,
                                    "displayName": "GPT-6.3 Astra",
                                    "supportedReasoningEfforts": [
                                        {"reasoningEffort": "low" if supported else "high"}
                                    ],
                                }
                            ]
                        },
                    },
                    {"id": 3, "result": {"thread": {"id": "tmp"}, "model": ID}},
                    {"method": "item/started", "params": {"item": {"type": "reasoning"}}},
                    {"id": 4, "result": {}},
                    {"method": "item/reasoning/textDelta", "params": {"delta": "PRIVATE_TEXT"}},
                    {
                        "method": "item/reasoning/summaryTextDelta",
                        "params": {"itemId": "r", "summaryIndex": 0, "delta": "正在核对"},
                    },
                    {
                        "method": "item/reasoning/summaryTextDelta",
                        "params": {"itemId": "r", "summaryIndex": 0, "delta": "乘积"},
                    },
                    {
                        "method": "item/reasoning/summaryTextDelta",
                        "params": {"itemId": "r", "summaryIndex": 1, "delta": "复算"},
                    },
                    {
                        "method": "item/completed",
                        "params": {
                            "item": {
                                "type": "reasoning",
                                "id": "r",
                                "summary": ["正在核对乘积", "复算"],
                                "content": ["PRIVATE_CONTENT"],
                                "text": "PRIVATE_TEXT",
                            }
                        },
                    },
                    {"method": "item/agentMessage/delta", "params": {"delta": "PRIVATE_JSON"}},
                    {
                        "method": "item/completed",
                        "params": {"item": {"type": "agentMessage", "text": '{"answer":"42","sources":[]}'}},
                    },
                    {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
                ]
            ]

        def terminate(self):
            pass

        def wait(self, timeout):
            pass

    child = Fake()
    monkeypatch.setattr(web_search, "codex_path", lambda: "codex")
    monkeypatch.setattr(web_search.subprocess, "Popen", lambda *a, **kw: child)
    updates = []
    result = assistant_answer(
        "6*7", {}, "GPT-6.3 Astra", lambda *args: updates.append(args), quick_voice=quick_voice
    )
    assert result["answer"] == "42"
    assert ("正在思考",) in updates
    assert ("正在思考", "正在核对乘积") in updates
    assert ("正在思考", "正在核对乘积\n复算") in updates
    assert ("正在撰写回答",) in updates
    assert "PRIVATE" not in str(updates) and "联网" not in str(updates)
    calls = [json.loads(line) for line in child.stdin.getvalue().splitlines()]
    assert next(m for m in calls if m["method"] == "thread/start")["params"]["model"] == ID
    turn = next(m for m in calls if m["method"] == "turn/start")["params"]
    assert turn["summary"] == "concise"
    assert turn.get("effort") == ("low" if quick_voice and supported else None)


def test_no_diagnostic_secret_leak():
    err = web_search.codex_failure({"message": "access_token=private data 401 Unauthorized"})
    assert "private" not in str(err) and "登录" in str(err)
    assert "额度" in str(web_search.codex_failure({"code": 429}))
