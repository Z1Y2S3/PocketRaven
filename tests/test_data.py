import json
import time

import pytest
from fastapi import HTTPException

from host import assistant
from host.api import Host
from host.assistant import MapRequest, Maps, Model, Provider
from host.storage import backup, restore, schedule, startup
from host.store import Message, Store


def test_encrypted_roundtrip_clean_restore(tmp_path):
    s = Store(tmp_path / "origin")
    s.save(Message(id="backup", text="不要泄露我的日记", kind="note"), "pc")
    s.set_pref("model", {"provider": "compatible"})
    with s.tx() as db:
        db.execute("INSERT INTO devices VALUES('dev','dev','key','active',NULL,NULL,1)")
    output = backup(s.path, tmp_path, "original password")
    assert "不要泄露我的日记".encode() not in output.read_bytes()
    with pytest.raises(ValueError):
        restore(output, tmp_path / "wrong", "password bad")
    assert not list((tmp_path / "wrong").iterdir())
    restore(output, tmp_path / "new", "original password")
    fresh = Store(tmp_path / "new")
    assert fresh.prefs() == {}
    assert fresh.search("日记")[0]["text"] == "不要泄露我的日记"
    with pytest.raises(HTTPException):
        fresh.delta("dev", 0)
    with pytest.raises(ValueError):
        restore(output, tmp_path / "new", "original password")
    corrupted = output.read_bytes()
    output.write_bytes(corrupted[:-2] + bytes([corrupted[-2] ^ 1, corrupted[-1]]))
    with pytest.raises(ValueError):
        restore(output, tmp_path / "bad", "original password")


def test_move_and_fallback(tmp_path):
    base = tmp_path / "settings"
    first = startup(base)
    s = Store(first)
    s.save(Message(id="a", kind="note", text="北山街"), "pc")
    target = tmp_path / "new"
    target.mkdir()
    schedule(base, s.path, target)
    s.save(Message(id="b", kind="note", text="迁移前最终写入"), "pc")
    assert startup(base) == target
    assert startup(base) == target
    assert Store(target).delta("pc", 0) == s.delta("pc", 0)
    with pytest.raises(HTTPException):
        schedule(base, s.path, target)
    broken = tmp_path / "invalid"
    broken.mkdir()
    schedule(base, Store(target).path, broken)
    (broken / "foreign").write_text("owned", encoding="utf8")
    assert startup(base) == target
    assert (broken / "foreign").read_text(encoding="utf8") == "owned"
    assert (base / "migration-error.txt").exists()


def test_map_consent_independent_provider(monkeypatch):
    maps = Maps()
    calls = []
    monkeypatch.setenv("AMAP_MAP_KEY", "testkey")
    monkeypatch.setattr(assistant, "query_map", lambda m: calls.append(m) or {"answer": "周边信息"})
    q = MapRequest(provider="amap", kind="food", origin={"latitude": 30.2, "longitude": 120.3, "accuracy": 6})
    with pytest.raises(HTTPException):
        maps.query(q)
    maps.configure(Provider(provider="amap"))
    with pytest.raises(HTTPException):
        maps.query(q)
    with pytest.raises(HTTPException):
        maps.query(q.model_copy(update={"consent": True, "provider": "baidu"}))
    assert not calls and not maps.verified
    maps.query(q.model_copy(update={"consent": True}))
    assert len(calls) == 1 and maps.verified
    maps.configure(Provider(provider="off"))
    with pytest.raises(HTTPException):
        maps.query(q)
    assert len(calls) == 1 and not maps.verified
    maps.configure(Provider(provider="amap"))
    maps.query(MapRequest(provider="amap", kind="route", origin="西湖", destination="西溪湿地"))
    assert calls[-1]["origin"] == "西湖"


def test_context_and_output(tmp_path, monkeypatch):
    host = Host(tmp_path)
    ctx = []

    def answer(question, context, model, progress, *, quick_voice, stop):
        assert not quick_voice
        ctx.append(context)
        return {"answer": "转账" if question == "输出测试" else "收到"}

    monkeypatch.setattr(assistant, "assistant_answer", answer)
    store = host.store
    store.save(Message(id="a", kind="memory", text="喜欢散步"), "pc")
    store.save(Message(id="b", kind="memory", scene="私人", text="另一场景的偏好"), "pc")
    for i in range(3):
        Model(provider="codex", context=bool(i)).configure(store)
        row = host.assistant.submit(Message(id=f"test{i}", text="散步" if i < 2 else "输出测试"), "pc")
        for _ in range(80):
            row = next(x for x in store.delta("pc", 0)["items"] if x["id"] == row["id"])
            if row["status"] != "pending":
                break
            time.sleep(0.02)
    host.close()
    assert ctx[0] == {}
    assert ctx[1]["preferences"] == ["喜欢散步"]
    assert "另一场景" not in json.dumps(ctx, ensure_ascii=False)
    assert row["status"] == "failed" and "转账" not in row["answer"]


def test_no_cleartext_external_model(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(HTTPException):
        Model(provider="compatible", url="http://example.org/v1", model="x").configure(store)
    assert not store.prefs()


def test_import_idempotent(tmp_path):
    s = Store(tmp_path)
    m = Message(id="doc1", kind="source", text="阅读笔记", title="学习.md")
    s.save(m, "pc")
    assert not s.save(m.model_copy(update={"id": "doc2"}), "pc")[1]
    assert s.save(m.model_copy(update={"id": "doc3", "scene": "学习"}), "pc")[1]


def test_prior_answers_cannot_crowd_out_notes(tmp_path):
    host = Host(tmp_path)
    try:
        store = host.store
        for i in range(8):
            store.save(Message(id=f"turn{i}", text="西湖散步"), "pc", local_answer="西湖散步")
        store.save(Message(id="note", kind="note", text="周六早上九点去西湖散步，沿着北山街一直走"), "pc")
        host.assistant.submit(Message(id="question", text="西湖散步"), "pc")
        host.assistant.pool.shutdown(wait=True)
        rows = {r["id"]: r for r in store.delta("pc", 0)["items"]}
        assert "北山街" in rows["question"]["answer"]
        assert any(r["kind"] == "turn" for r in store.search("西湖散步"))
    finally:
        host.close()
