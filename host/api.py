import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import study
from .assistant import Assistant, MapRequest, Maps, Model, Prompt, Provider, instant_reply
from .link import Enroll, Link, addresses
from .storage import Archive, Folder, backup, schedule
from .store import Action, Input, Message, MobileTurn, Store, check
from .voice import ROOT, SHORTCUTS, Listener, SpeechWorker
from .web_search import CodexError, assistant_answer


class Approve(Input):
    actions: bool = False


class Address(Input):
    ip: str


class Edit(Input):
    revision: int
    text: str | None = Field(default=None, min_length=1, max_length=120000)


class Voice(Input):
    voice: str
    text: str = Field(min_length=1, max_length=400)


class Listen(Input):
    phrase: str = Field(default="__dictate", min_length=1, max_length=16, pattern=r"^[\w ]+$")
    voice: str | None = None


def app_base(local):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def secure(request, call_next):
        headers = request.headers
        if local:
            host = headers.get("host", "")
            if (
                host.split(":")[0] != "127.0.0.1"
                or headers.get("origin", "http://" + host) != "http://" + host
            ):
                return JSONResponse({"detail": "非本机来源"}, 403)
        if request.method in ("POST", "PUT", "PATCH"):
            size = headers.get("content-length", "")
            if not size.isdigit() or len(size) > 7 or int(size) > 550000 or "transfer-encoding" in headers:
                return JSONResponse({"detail": "请求过大或缺失长度"}, 413)
            if int(size) and headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "仅支持 JSON"}, 415)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'self'; object-src 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return JSONResponse({"detail": "输入无效，请检查内容与长度"}, 422)

    @app.exception_handler(sqlite3.Error)
    async def storage(request, exc):
        return JSONResponse({"detail": "未完成读写，请检查可用空间并重试"}, 503)

    return app


def shared(app, auth, store, assistant):
    @app.get("/v1/events")
    def events(cursor: int = Query(0, ge=0, le=2**63 - 1), actor=Depends(auth)):
        return store.delta(actor, cursor)

    @app.post("/v1/messages")
    def send(m: Message, quick_voice: bool = False, actor=Depends(auth)):
        return assistant.submit(m, actor, quick_voice=quick_voice and actor == "pc")

    @app.post("/v1/actions")
    def start_action(a: Action, actor=Depends(auth)):
        return store.action(actor, a)

    @app.get("/v1/actions/{id}")
    def receipt(id: str, actor=Depends(auth)):
        with store.tx(actor, write=False, action=True) as db:
            return store.receipt(db, actor, id)


class Host:
    def __init__(self, root, assets=None, base=None):
        base = base or root
        self.backup_slot = threading.Lock()
        store = self.store = Store(root)
        self.secret = secrets.token_urlsafe(32)
        self.assistant = Assistant(store)
        self.link = link = Link(store)
        maps = Maps()
        self.listener = None
        self.listen_lock = threading.Lock()
        self.local = app = app_base(True)
        self.remote = remote = app_base(False)
        speech = (
            Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "PocketRaven/speech/venv/Scripts/python.exe"
        )
        voices = {p["id"] for p in json.loads((ROOT / "voices.json").read_text(encoding="utf8"))}
        packs = {}
        samples = {}
        if speech.is_file():
            for pack in json.loads((ROOT / "voice_packs.json").read_text(encoding="utf8")):
                directory = speech.parents[2] / pack["folder"]
                files = [pack["model"], pack["sample"], "tokens.txt", "lexicon.txt", *pack["rules"]]
                if all((directory / name).is_file() and (directory / name).stat().st_size for name in files):
                    packs[pack["id"]] = {k: pack[k] for k in ("id", "name", "style")}
                    samples[pack["id"]] = directory / pack["sample"]
        self.speech = SpeechWorker([str(speech), str(ROOT / "speech_render.py"), "--worker"])

        def admin(request: Request):
            if not secrets.compare_digest(
                request.headers.get("authorization", "").encode(), ("Bearer " + self.secret).encode()
            ):
                raise HTTPException(401, "请从电脑应用重新打开此页")
            return "pc"

        shared(app, admin, store, self.assistant)
        shared(remote, link.authenticate, store, self.assistant)

        @remote.post("/v1/mobile-turns")
        def import_answer(m: MobileTurn, actor=Depends(link.authenticate)):
            # The phone already paid for this answer. Never submit it to an inference queue.
            return store.save(m, actor)[0]

        @remote.post("/v1/enroll")
        def enroll(p: Enroll):
            return link.enroll(p)

        @app.get("/v1/progress/{id}")
        def progress(id: str, actor=Depends(admin)):
            return self.assistant.progress.read(id)

        @app.post("/v1/cancel/{id}")
        def cancel(id: str, actor=Depends(admin)):
            return {"stopped": self.assistant.cancel(id)}

        @app.post("/v1/intent")
        def intent(p: Prompt, actor=Depends(admin)):
            return p.intent()

        @app.post("/v1/browser")
        def browser(request: Request, actor=Depends(admin)):
            port = request.scope["server"][1]
            if not webbrowser.open(f"http://127.0.0.1:{port}/#{self.secret}"):
                raise HTTPException(409, "无法打开默认浏览器")

        @app.get("/v1/settings")
        def settings(actor=Depends(admin)):
            return {
                "devices": link.devices(),
                "addresses": addresses(),
                "url": link.url,
                "storage": str(store.path.parent),
                "migration": (base / "pending.txt").exists(),
                "migrationError": (base / "migration-error.txt").exists(),
                "free": shutil.disk_usage(root).free,
                "voice": speech.exists(),
                "voicePacks": list(packs.values()),
                "map": maps.provider,
                "verified": maps.verified,
                "model": store.prefs().get("model", Model().model_dump(exclude={"key"})),
            }

        @app.post("/v1/migrate")
        def migrate(p: Folder, actor=Depends(admin)):
            try:
                schedule(base, store.path, p.path)
            except OSError:
                raise HTTPException(409, "无法访问目标文件夹") from None

        @app.post("/v1/backup")
        def archive(p: Archive, actor=Depends(admin)):
            if not self.backup_slot.acquire(False):
                raise HTTPException(429, "正在备份")
            try:
                return {"path": str(backup(store.path, p.path, p.password))}
            except (ValueError, OSError, sqlite3.Error):
                raise HTTPException(409, "备份失败，请检查可用空间与写入权限") from None
            finally:
                self.backup_slot.release()

        @app.post("/v1/lan")
        def lan(p: Address, actor=Depends(admin)):
            if not p.ip:
                link.stop()
            elif p.ip in addresses():
                link.start(remote, p.ip)
            else:
                raise HTTPException(422, "请选择本机的局域网地址")

        @app.post("/v1/invite")
        def invite(actor=Depends(admin)):
            return link.invite()

        @app.post("/v1/approve/{id}")
        def approve(id: str, p: Approve, actor=Depends(admin)):
            link.approve(id, p.actions)

        @app.post("/v1/devices/{id}/actions")
        def device_actions(id: str, p: Approve, actor=Depends(admin)):
            link.set_actions(id, p.actions)

        @app.post("/v1/revoke/{id}")
        def revoke(id: str, actor=Depends(admin)):
            link.revoke(id)

        @app.post("/v1/study")
        def course(p: study.StudyCommand, actor=Depends(admin)):
            return study.run(store, p)

        @app.get("/v1/models")
        def models(actor=Depends(admin)):
            try:
                return assistant_answer(None)
            except CodexError as exc:
                raise HTTPException(409, str(exc)) from None

        @app.post("/v1/model/test")
        def test_model(p: Model, actor=Depends(admin)):
            p.test()
            return {"ok": True}

        @app.post("/v1/model")
        def set_model(p: Model, actor=Depends(admin)):
            self.assistant.configure(p)

        @app.post("/v1/provider")
        def provider(p: Provider, actor=Depends(admin)):
            maps.configure(p)

        @app.post("/v1/maps")
        def query(p: MapRequest, actor=Depends(admin)):
            return maps.query(p)

        @app.post("/v1/records/{id}")
        def update(id: str, p: Edit, actor=Depends(admin)):
            store.change(id, p.revision, p.text)
            if p.text is None:
                self.assistant.progress.discard(id)

        @app.get("/v1/search")
        def search(
            q: str = Query(min_length=1, max_length=100), scene: str | None = None, actor=Depends(admin)
        ):
            return store.search(q, scene)

        @app.get("/v1/voice-samples/{id}")
        def voice_sample(id: str, actor=Depends(admin)):
            sample = samples.get(id)
            if not sample or not sample.is_file():
                raise HTTPException(404, "找不到原版样音")
            mime = "audio/mpeg" if sample.suffix == ".mp3" else "audio/wav"
            return Response(sample.read_bytes(), media_type=mime)

        # Fixed phrases only, keyed by installed pack and shortcut. No conversation audio.
        clips = {}

        @app.post("/v1/voice")
        def tts(p: Voice, actor=Depends(admin)):
            check(p.text)
            if p.voice in {"bell", "pop", "leaf"}:
                p.voice = "day"
            if p.voice not in (packs or voices):
                raise HTTPException(409, "本机音色不可用")
            key = next((k for k, text in SHORTCUTS.items() if p.text == text), None)
            if key and (p.voice, key) in clips:
                return Response(clips[p.voice, key], media_type="audio/wav")
            if key and not packs:
                clip = ROOT / "shortcuts" / f"{p.voice}-{key}.wav"
                if clip.is_file():
                    return Response(clip.read_bytes(), media_type="audio/wav")
            if not speech.exists():
                raise HTTPException(409, "本机音色不可用")
            try:
                wav = self.speech.render(p.model_dump_json().encode())
            except (OSError, ValueError, subprocess.SubprocessError):
                raise HTTPException(503, "语音合成失败") from None
            if wav is None:
                raise HTTPException(429, "语音引擎正忙")
            if key and packs and len(wav) <= 512 * 1024:
                clips[p.voice, key] = wav
            return Response(wav, media_type="audio/wav")

        @app.post("/v1/listen")
        def start_listen(p: Listen, background: BackgroundTasks, actor=Depends(admin)):
            with self.listen_lock:
                if self.listener:
                    self.listener.stop()
                self.listener = Listener(p.phrase, p.voice if p.voice in packs else None)
                self.watch(self.listener.id)
                if self.listener.voice and p.phrase == "__dictate":
                    background.add_task(self.speech.warmup, self.listener.voice)
                return {"id": self.listener.id}

        @app.get("/v1/listen/{id}")
        def poll(id: str, background: BackgroundTasks, actor=Depends(admin)):
            with self.listen_lock:
                if not self.listener or self.listener.id != id:
                    raise HTTPException(404, "监听已停止")
                listener = self.listener
            # Wait for recognition without holding the lock needed by stop / restart.
            events = listener.drain()
            if self.listener is not listener:
                return []
            if packs and listener.voice:
                if any(e.get("kind") == "wake" for e in events):
                    background.add_task(self.speech.warmup, listener.voice)
            elif (
                any(
                    e.get("kind") == "question" and (packs or not instant_reply(e.get("text", "")))
                    for e in events
                )
                and speech.exists()
            ):
                background.add_task(self.speech.warmup)
            return events

        @app.post("/v1/stop/{id}")
        def stop(id: str, actor=Depends(admin)):
            with self.listen_lock:
                if self.listener and self.listener.id == id:
                    self.listener.stop()
                    self.listener = None

        if assets:
            app.mount("/", StaticFiles(directory=assets, html=True))

    def watch(self, id):
        def timer():
            while True:
                time.sleep(4)
                with self.listen_lock:
                    if not self.listener or self.listener.id != id:
                        return
                    if time.monotonic() - self.listener.seen > 10:
                        self.listener.stop()
                        self.listener = None
                        return

        threading.Thread(target=timer, daemon=True).start()

    def close(self):
        self.speech.close()
        if self.listener:
            self.listener.stop()
        self.link.stop()
        self.assistant.pool.shutdown(wait=True)
