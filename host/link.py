"""Device enrollment and signed requests on a separate, explicitly enabled TLS listener."""

import base64
import datetime as dt
import hashlib
import io
import ipaddress
import json
import secrets
import socket
import threading
import time

import psutil
import qrcode
import qrcode.image.svg
import uvicorn
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException, Request
from pydantic import Field

from .store import Input, now


def addresses():
    return sorted(
        {
            a.address
            for nic in psutil.net_if_addrs().values()
            for a in nic
            if a.family == socket.AF_INET
            and ipaddress.ip_address(a.address).is_private
            and not ipaddress.ip_address(a.address).is_loopback
            and not ipaddress.ip_address(a.address).is_link_local
        },
        key=lambda ip: (not ip.startswith("192.168."), ip),
    )


def certificate(path):
    keyfile = path / "server.key"
    certfile = path / "server.pem"
    if not certfile.exists() or not keyfile.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Pocket Raven")])
        today = dt.datetime.now(dt.UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(today - dt.timedelta(days=1))
            .not_valid_after(today + dt.timedelta(days=825))
            .sign(key, hashes.SHA256())
        )
        keyfile.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    cert = x509.load_pem_x509_certificate(certfile.read_bytes())
    return str(certfile), str(keyfile), cert.fingerprint(hashes.SHA256()).hex()


class Enroll(Input):
    ticket: str = Field(min_length=32, max_length=60)
    pub: str = Field(min_length=124, max_length=124)
    name: str = Field(min_length=1, max_length=32, pattern=r"^[\w .()-]+$")


class Link:
    def __init__(self, store):
        self.store = store
        self.server = None
        self.lock = threading.RLock()
        self.ticket = ""
        self.url = ""
        self.until = 0

    def start(self, app, ip, port=54932):
        with self.lock:
            if self.server:
                raise HTTPException(409, "已有局域网连接")
            cert, key, self.pin = certificate(self.store.path.parent)
            try:
                sock = socket.socket()
                sock.bind((ip, port))
                cfg = uvicorn.Config(
                    app,
                    host=ip,
                    port=port,
                    ssl_certfile=cert,
                    ssl_keyfile=key,
                    access_log=False,
                    log_config=None,
                    log_level="critical",
                    timeout_keep_alive=4,
                    timeout_graceful_shutdown=4,
                    proxy_headers=False,
                    limit_concurrency=32,
                    ws="none",
                )
                self.server = uvicorn.Server(cfg)
                self.worker = threading.Thread(
                    target=self.server.run, kwargs={"sockets": [sock]}, daemon=True
                )
                self.worker.start()
                for _ in range(100):
                    if self.server.started:
                        break
                    time.sleep(0.02)
                if not self.server.started:
                    raise OSError()
                self.url = f"https://{ip}:{sock.getsockname()[1]}"
            except OSError:
                self.stop()
                raise HTTPException(409, "局域网监听启动失败，请检查网络和端口") from None

    def stop(self):
        with self.lock:
            self.ticket = self.url = ""
            with self.store.tx() as db:
                db.execute("DELETE FROM devices WHERE status='pending'")
            server = self.server
            self.server = None
        if server:
            server.should_exit = True
            self.worker.join(timeout=6)

    def invite(self):
        with self.lock:
            if not self.url:
                raise HTTPException(409, "请先开启局域网")
            self.ticket = secrets.token_urlsafe(32)
            self.until = now() + 120000
            payload = json.dumps(
                {"v": 1, "url": self.url, "pc": socket.gethostname(), "pin": self.pin, "ticket": self.ticket},
                separators=(",", ":"),
            )
            buf = io.BytesIO()
            qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
            return {
                "svg": base64.b64encode(buf.getvalue()).decode(),
                "expires": self.until,
                "payload": payload,
            }

    def enroll(self, p):
        with self.lock:
            if (
                not self.url
                or now() >= self.until
                or not secrets.compare_digest(self.ticket.encode(), p.ticket.encode())
            ):
                raise HTTPException(403, "二维码已使用或失效")
            try:
                data = base64.b64decode(p.pub, validate=True)
                key = serialization.load_der_public_key(data)
                if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                    raise TypeError()
            except (ValueError, TypeError):
                raise HTTPException(422, "无效的设备公钥") from None
            id = secrets.token_hex(16)
            code = f"{secrets.randbelow(1000000):06}"
            with self.store.tx() as db:
                if db.execute("SELECT 1 FROM devices WHERE pub=?", (p.pub,)).fetchone():
                    raise HTTPException(409, "请生成新的设备密钥")
                db.execute(
                    "INSERT INTO devices VALUES(?,?,?,?,?,?,0)",
                    (id, p.name, p.pub, "pending", code, self.until),
                )
            self.ticket = ""
            return {"id": id, "code": code}

    def devices(self):
        with self.store.tx(write=False) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,name,status,code,actions FROM devices WHERE status='active' OR (status='pending' AND expires>?)",
                    (now(),),
                )
            ]

    def approve(self, id, allow):
        with self.store.tx() as db:
            if not db.execute(
                """UPDATE devices SET status='active',code=NULL,actions=?
                    WHERE id=? AND status='pending' AND expires>?""",
                (allow, id, now()),
            ).rowcount:
                raise HTTPException(409, "已失效，请重新扫码")

    def set_actions(self, id, allow):
        with self.store.tx() as db:
            if not db.execute(
                "UPDATE devices SET actions=? WHERE id=? AND status='active'", (allow, id)
            ).rowcount:
                raise HTTPException(409, "设备未配对或已撤销")

    def revoke(self, id):
        with self.store.tx() as db:
            db.execute("UPDATE devices SET status='revoked',code=NULL,actions=0 WHERE id=?", (id,))

    async def authenticate(self, request: Request):
        h = request.headers
        device = h.get("x-device", "")
        nonce = h.get("x-nonce", "")
        stamp = h.get("x-time", "")
        invalid = HTTPException(401, "设备签名无效或请求已过期")
        if (
            not self.url
            or len(device) != 32
            or not stamp.isdecimal()
            or len(stamp) != 13
            or abs(int(stamp) - now()) > 60000
            or len(nonce) != 32
        ):
            raise invalid
        with self.store.tx(device, write=False) as db:
            pub = db.execute("SELECT pub FROM devices WHERE id=?", (device,)).fetchone()[0]
        target = request.url.path + ("?" + request.url.query if request.url.query else "")
        content = hashlib.sha256(await request.body()).hexdigest()
        msg = f"{device}\n{stamp}\n{nonce}\n{request.method}\n{target}\n{content}".encode()
        try:
            key = serialization.load_der_public_key(base64.b64decode(pub))
            key.verify(base64.b64decode(h.get("x-sign", ""), validate=True), msg, ec.ECDSA(hashes.SHA256()))
        except (ValueError, InvalidSignature):
            raise invalid from None
        with self.store.tx(device) as db:
            db.execute("DELETE FROM nonces WHERE until<?", (now(),))
            if not db.execute(
                "INSERT OR IGNORE INTO nonces VALUES(?,?)", (device + nonce, now() + 121000)
            ).rowcount:
                raise HTTPException(409, "重复请求")
        return device
