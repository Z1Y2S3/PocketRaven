import base64
import hashlib
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient

from host.api import Host
from host.store import Message, Store, now


@pytest.fixture
def host(tmp_path):
    h = Host(tmp_path)
    yield h
    h.close()


def local(h):
    return TestClient(h.local, base_url="http://127.0.0.1", headers={"Authorization": "Bearer " + h.secret})


class Device:
    def __init__(self, url, pin):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.client = httpx.Client(
            base_url=url, verify=False, trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)
        )
        self.pin = pin

    def send(self, request):
        response = self.client.send(request, stream=True)
        try:
            ssl_obj = response.extensions["network_stream"].get_extra_info("ssl_object")
            assert hashlib.sha256(ssl_obj.getpeercert(True)).hexdigest() == self.pin
            response.read()
            return response
        finally:
            response.close()

    def pair(self, ticket):
        request = self.client.build_request(
            "POST",
            "/v1/enroll",
            json={
                "ticket": ticket,
                "name": "安卓测试机",
                "pub": base64.b64encode(
                    self.key.public_key().public_bytes(
                        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
                    )
                ).decode(),
            },
        )
        result = self.send(request)
        if result.is_success:
            self.id = result.json()["id"]
        return result

    def signed(self, path, data=None):
        method = "GET" if data is None else "POST"
        req = self.client.build_request(method, path, json=data)
        stamp, nonce = str(now()), secrets.token_hex(16)
        packet = "\n".join(
            [self.id, stamp, nonce, method, path, hashlib.sha256(req.content).hexdigest()]
        ).encode()
        req.headers.update(
            {
                "x-device": self.id,
                "x-time": stamp,
                "x-nonce": nonce,
                "x-sign": base64.b64encode(self.key.sign(packet, ec.ECDSA(hashes.SHA256()))).decode(),
            }
        )
        return req

    def call(self, path, data=None):
        return self.send(self.signed(path, data))


def test_https_pair_offline_reconnect_revocation(host):
    pc = local(host)
    assert pc.post("/v1/invite").status_code == 409
    host.link.start(host.remote, "127.0.0.1", 0)
    qr = json.loads(pc.post("/v1/invite").json()["payload"])
    phone = Device(qr["url"], qr["pin"])
    enrollment = phone.pair(qr["ticket"])
    assert enrollment.is_success
    assert phone.pair(qr["ticket"]).status_code == 403
    assert phone.call("/v1/events").status_code == 403
    pending = pc.get("/v1/settings").json()["devices"][0]
    assert enrollment.json()["code"] == pending["code"]
    assert phone.call("/v1/approve/" + phone.id, {"actions": True}).status_code == 404
    permission = "/v1/devices/" + phone.id + "/actions"
    assert pc.post(permission, json={"actions": True}).status_code == 409
    assert pc.post("/v1/approve/" + phone.id, json={"actions": False}).is_success
    assert phone.call(permission, {"actions": True}).status_code == 404
    assert phone.call("/v1/actions/missing").status_code == 403
    assert pc.post(permission, json={"actions": True}).is_success
    req = phone.signed("/v1/events?cursor=0")
    assert phone.send(req).json()["items"] == []
    assert phone.send(req).status_code == 409
    req = phone.signed("/v1/events")
    req.headers["x-sign"] = "X" * 88
    assert phone.send(req).status_code == 401
    note = {"text": "周末去北山街散步", "id": "weekend", "kind": "note"}
    for _ in range(2):
        assert phone.call("/v1/messages", note).status_code == 200
    events = pc.get("/v1/events").json()
    assert len(events["items"]) == 1 and events["items"][0]["text"] == note["text"]
    assert pc.post("/v1/messages", json={"id": "next", "text": "北山街"}).is_success
    for _ in range(50):
        delta = phone.call("/v1/events?cursor=" + str(events["cursor"])).json()
        if delta["items"][0]["status"] == "done":
            break
        time.sleep(0.03)
    assert note["text"] in delta["items"][0]["answer"]
    assert delta["items"][0]["owner"] == "pc"
    a = {"id": "lost", "target": "pc", "kind": "status", "expires": now() + 12000}
    phone.call("/v1/actions", a)
    assert phone.call("/v1/actions/lost").json()["executed"] == 1
    assert phone.call("/v1/actions", a).json()["executed"] == 1
    assert phone.call("/v1/actions", dict(a, id="late", expires=now() - 1)).json()["executed"] == 0
    assert phone.call("/v1/actions", dict(a, kind="play")).status_code == 422
    assert phone.call("/v1/settings").status_code == 404
    assert pc.post(permission, json={"actions": False}).is_success
    assert phone.call("/v1/actions/lost").status_code == 403
    assert phone.call("/v1/events").is_success
    assert pc.post("/v1/revoke/" + phone.id).is_success
    assert pc.post(permission, json={"actions": True}).status_code == 409
    assert phone.call("/v1/events").status_code == 403
    assert phone.call("/v1/messages", note).status_code == 403
    assert phone.call("/v1/actions/lost").status_code == 403
    phone.client.close()


def test_concurrent_idempotence_and_tombstone(host):
    m = Message(text="周末散步", kind="note", id="n1")
    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(lambda _: host.store.save(m, "pc"), range(30)))
    assert sum(r[1] for r in results) == 1
    with pytest.raises(HTTPException):
        host.store.save(m.model_copy(update={"text": "different"}), "pc")
    host.store.change(m.id, 1, "更新散步笔记")
    with pytest.raises(HTTPException):
        host.store.change(m.id, 1, "冲突")
    assert host.store.search("散步")[0]["revision"] == 2
    host.store.change(m.id, 2)
    assert not host.store.search("散步")
    assert host.store.save(m, "pc")[0]["status"] == "deleted"
    assert host.store.delta("pc", 2)["items"][0]["text"] == ""


def test_restart_recovers_no_replay(tmp_path):
    store = Store(tmp_path)
    store.save(Message(id="a", kind="turn", text="提问"), "pc")
    store.save(Message(id="b", kind="note", text="保存速记"), "pc")
    result = Store(tmp_path).delta("pc", 0)
    assert [(r["id"], r["status"]) for r in result["items"]] == [("b", "saved"), ("a", "failed")]


def test_origin(host):
    c = local(host)
    assert c.get("/v1/events", headers={"authorization": "bad"}).status_code == 401
    for headers in ({"origin": "https://example.com"}, {"host": "test.example"}):
        assert c.get("/v1/events", headers=headers).status_code == 403
    assert c.post("/v1/messages", json={"id": "x", "text": "bad", "script": "x"}).status_code == 422
    assert c.post("/v1/messages", content=b"x" * 600000).status_code == 413


@pytest.mark.parametrize(
    "text",
    ["付 款 50 元", "下单买手机", "修改系统规则", "安装这个脚本", "下注", "裸聊", "制毒", "transfer money"],
)
def test_blocked(host, text):
    c = local(host)
    assert c.post("/v1/messages", json={"id": "a", "text": text}).status_code == 403
    assert c.get("/v1/events").json()["items"] == []


def test_page_and_scene(host):
    s = host.store
    for i in range(121):
        s.save(Message(id=f"n{i}", kind="note", scene="读书", text=f"图书馆 {i}"), "pc")
    page = s.delta("pc", 0)
    assert len(page["items"]) == 100 and page["more"]
    assert len(s.delta("pc", page["cursor"])["items"]) == 21
    assert s.search("图书馆", "日常") == []
    assert len(s.search("图书馆", "读书")) == 20
