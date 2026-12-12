import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from test_p0 import Device, local

from host.api import Host
from host.store import Message, MobileTurn


def test_answered_on_mobile_without_pc_inference(tmp_path, monkeypatch):
    h = Host(tmp_path)
    try:
        pc = local(h)
        h.link.start(h.remote, "127.0.0.1", 0)
        invitation = json.loads(pc.post("/v1/invite").json()["payload"])
        phone = Device(invitation["url"], invitation["pin"])
        assert phone.pair(invitation["ticket"]).is_success
        path = "/v1/mobile-turns"
        turn = {"kind": "turn", "text": "请解释潮汐", "answer": "主要与引力有关", "id": "direct"}
        assert phone.call(path, turn).status_code == 403
        assert pc.post("/v1/approve/" + phone.id, json={}).is_success
        monkeypatch.setattr(h.assistant, "submit", lambda *a: pytest.fail("duplicate inference"))
        assert pc.post(path, json=turn).status_code == 404
        assert phone.call(path, dict(turn, kind="memory")).status_code == 422
        assert phone.call(path, dict(turn, answer="去付款")).status_code == 403
        assert phone.call(path, dict(turn, key="nope")).status_code == 422
        first = phone.call(path, turn).json()
        assert first["answer"] == turn["answer"] and first["status"] == "done"
        assert phone.call(path, turn).json() == first
        assert phone.call(path, dict(turn, answer="篡改")).status_code == 409
        assert pc.get("/v1/events").json()["items"] == [first]
        assert h.store.search("引力")[0]["id"] == turn["id"]
        assert pc.post("/v1/revoke/" + phone.id).is_success
        assert phone.call(path, turn).status_code == 403
    finally:
        h.close()


def test_concurrent_mobile_import_has_one_revision(tmp_path):
    h = Host(tmp_path)
    try:
        record = MobileTurn(id="m1", text="天气", answer="请说明城市。")
        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(lambda _: h.store.save(record, "pc"), range(12)))
        assert sum(fresh for _, fresh in results) == 1
        assert h.store.delta("pc", 0)["cursor"] == 1
        with pytest.raises(HTTPException) as conflict:
            h.store.save(Message(id="m1", text="天气"), "pc")
        assert conflict.value.status_code == 409
    finally:
        h.close()
