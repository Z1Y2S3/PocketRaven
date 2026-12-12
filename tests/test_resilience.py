import json
import socket
import sqlite3
import ssl
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from test_p0 import Device, local

from host import study
from host.api import Host
from host.link import certificate
from host.store import Message, Store, now


def test_unread_receipt_fifty_tls_reconnects(tmp_path):
    host = Host(tmp_path)
    try:
        host.link.start(host.remote, "127.0.0.1", 0)
        invite = json.loads(host.link.invite()["payload"])
        phone = Device(invite["url"], invite["pin"])
        assert phone.pair(invite["ticket"]).is_success
        host.link.approve(phone.id, True)
        payload = {"id": "r1", "kind": "status", "target": "pc", "expires": now() + 14000}
        action = phone.signed("/v1/actions", payload)
        headers = "".join(f"{k}: {v}\r\n" for k, v in action.headers.items())
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        port = int(host.link.url.rsplit(":", 1)[1])
        with (
            socket.create_connection(("127.0.0.1", port), timeout=2) as raw,
            context.wrap_socket(raw) as stream,
        ):
            stream.sendall(("POST /v1/actions HTTP/1.1\r\n" + headers + "\r\n").encode() + action.content)
            for _ in range(100):
                with host.store.tx(write=False) as db:
                    if db.execute("SELECT 1 FROM actions WHERE id='r1'").fetchone():
                        break
                time.sleep(0.01)
            else:
                pytest.fail("未写入回执")
            # Drop the transport without reading any bytes from the response.
        for _ in range(50):
            result = phone.call("/v1/actions/r1")
            assert result.status_code == 200
            assert result.json()["executed"] == 1
        assert phone.call("/v1/actions", payload).json()["executed"] == 1
        assert phone.call("/v1/actions", {**payload, "expires": now() + 2000}).status_code == 409
        phone.client.close()
    finally:
        host.close()


def test_expired_qr_and_capabilities(tmp_path):
    h = Host(tmp_path)
    try:
        h.link.start(h.remote, "127.0.0.1", 0)
        pc = local(h)
        qr = json.loads(h.link.invite()["payload"])
        phone = Device(qr["url"], qr["pin"])
        h.link.until = now() - 1
        assert phone.pair(qr["ticket"]).status_code == 403
        qr = json.loads(h.link.invite()["payload"])
        assert phone.pair(qr["ticket"]).is_success
        h.link.approve(phone.id, False)
        assert (
            phone.call(
                "/v1/actions", {"id": "no", "target": "pc", "kind": "status", "expires": now() + 5000}
            ).status_code
            == 403
        )
        assert (
            phone.call("/v1/messages", {"id": "no", "text": "我想更新偏好", "kind": "memory"}).status_code
            == 403
        )
        assert phone.call("/v1/messages", {"id": "one", "text": "允许写速记", "kind": "note"}).is_success
        assert pc.get("/v1/events").json()["items"][0]["text"] == "允许写速记"
        phone.client.close()
        assert certificate(tmp_path)[2] == qr["pin"]
    finally:
        h.close()


def test_full_db_rolls_back(monkeypatch, tmp_path):
    s = Store(tmp_path)
    connect = sqlite3.connect

    def at_limit(*args, **kwargs):
        conn = connect(*args, **kwargs)
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        conn.execute(f"PRAGMA max_page_count={pages}")
        return conn

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", at_limit)
        with pytest.raises(sqlite3.OperationalError, match="full"):
            s.save(Message(id="full", kind="source", text="测试内容" * 20000), "pc")
    assert s.delta("pc", 0)["items"] == []
    assert s.save(Message(id="full", kind="note", text="已恢复"), "pc")[0]["seq"] == 1


def test_course_scope_does_not_repeat(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(study, "installed", lambda: Path("StudyAgent.exe"))
    monkeypatch.setattr(
        study.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd) or SimpleNamespace(returncode=0)
    )
    s = Store(tmp_path)
    with pytest.raises(ValidationError):
        study.StudyCommand(id="a", kind="start", confirmed=False, expires=now() + 2000)
    with pytest.raises(ValidationError):
        study.StudyCommand(id="a", kind="install", confirmed=True, expires=now() + 2000)
    with pytest.raises(HTTPException):
        study.run(s, study.StudyCommand(id="a", kind="start", confirmed=True, expires=now() - 1))
    assert calls == []
    cmd = study.StudyCommand(id="a", kind="start", confirmed=True, expires=now() + 13000)
    for _ in range(2):
        assert study.run(s, cmd)["status"] == "done"
    assert calls == [["StudyAgent.exe", "--start"]]
