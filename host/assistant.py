import asyncio
import os
import re
import sqlite3
import threading
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from functools import partial
from typing import Literal

import keyring
from fastapi import HTTPException
from pydantic import Field

from . import compatible
from .map_mcp import MapError, query_map
from .progress import Progress
from .store import Input, check, digest, lookup
from .voice import SHORTCUTS
from .web_search import CodexError, assistant_answer, model_id


def instant_reply(text):
    # Only a whole greeting or identity question is safe to answer without context.
    words = re.sub(r"[\s，。！？,.!?]+", "", text)
    words = re.sub(r"^(?:口袋)?渡鸦", "", words)
    if words in ("你好", "您好", "你好呀", "嗨", "哈喽"):
        return SHORTCUTS["hello"]
    if words in ("在吗", "你在吗", "在不在", "你在不在"):
        return SHORTCUTS["here"]
    if words in ("你是谁", "你是谁呀", "你叫什么", "你叫什么名字"):
        return SHORTCUTS["identity"]
    return ""


class Prompt(Input):
    text: str = Field(min_length=1, max_length=8000)

    def intent(self):
        text = self.text
        check(text)
        if re.match(r"^(请)?(帮我)?记(一下|下(?!了|的|吗|没|什么|[?？]|$)|一笔|住)", text):
            return "note"
        if re.fullmatch(r"(帮我记这节课|开始学习|开始记课)[。！! ]*", text):
            return "start"
        if text.startswith("帮我记") and not text.startswith(("帮我记下", "帮我记这节课")):
            return "note"
        if re.fullmatch(r"(结束学习|停止记课|结束并整理)[。！! ]*", text):
            return "stop"
        if re.search(r"(接入|连接|启用|断开).{0,15}(地图|MCP)", text, re.IGNORECASE):
            return "tools"
        if re.search(r"附近|怎么去|到.+(多远|怎么走)|规划路线", text):
            return "map"
        return "turn"


class Model(Input):
    provider: Literal["local", "codex", "compatible"] = "local"
    model: str = Field(default="", max_length=128)
    url: str = Field(default="", max_length=300)
    context: bool = False
    key: str = Field(default="", max_length=512)

    def credentials(self, *, probe=False):
        if self.provider != "compatible":
            raise HTTPException(422, "请选择兼容接口")
        original = self.url
        self.url = compatible.endpoint(original, self.model, probe)
        key = self.key
        if not key:
            # Older builds keyed credentials by the literal URL, including trailing slashes.
            for url in dict.fromkeys((self.url, original, self.url + "/")):
                key = get_key("model-" + digest(url))
                if key:
                    break
        return compatible.api_key(key, self.url in compatible.PRESETS)

    def test(self):
        key = self.credentials(probe=True)
        asyncio.run(compatible.complete(self.url, self.model, key))

    def configure(self, store):
        if self.provider == "compatible":
            key = self.credentials()
            account = "model-" + digest(self.url)
            previous = get_key(account) if key else ""
            if key and key != previous:
                save_key(account, key)
                try:
                    store.set_pref("model", self.model_dump(exclude={"key"}))
                except sqlite3.Error:
                    save_key(account, previous)
                    raise
                return
        else:
            self.url = ""
            if self.provider == "codex" and self.model:
                try:
                    self.model = model_id(self.model, assistant_answer(None))
                except CodexError as exc:
                    raise HTTPException(422, str(exc)) from None
        store.set_pref("model", self.model_dump(exclude={"key"}))


def save_key(name, key):
    try:
        if key:
            keyring.set_password("PocketRaven", name, key)
        else:
            keyring.delete_password("PocketRaven", name)
    except (keyring.errors.KeyringError, OSError, RuntimeError):
        raise HTTPException(503, "系统凭据库不可用，未保存密钥") from None


def get_key(name):
    try:
        return keyring.get_password("PocketRaven", name) or ""
    except (keyring.errors.KeyringError, OSError, RuntimeError):
        raise HTTPException(503, "无法访问系统凭据库") from None


class Assistant:
    def __init__(self, store):
        self.store = store
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="raven")
        self.slots = threading.BoundedSemaphore(8)
        self.progress = Progress()
        self.jobs = {}
        self.lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.model_revision = 0

    def configure(self, model):
        with self.model_lock:
            model.configure(self.store)
            # The API key is intentionally absent from the persisted model settings.
            self.model_revision += 1

    def _release(self, id, future):
        with self.lock:
            self.jobs.pop(id, None)
        self.slots.release()

    def cancel(self, id):
        with self.lock:
            job = self.jobs.get(id)
        # The transaction decides which wins if completion races a stop.
        if not job or not self.store.finish(id, "failed", "已停止回答。"):
            return False
        stop, future = job
        stop.set_result(None)
        future.cancel()
        self.progress.discard(id)
        return True

    def submit(self, m, actor, *, quick_voice=False):
        if m.kind != "turn":
            return self.store.save(m, actor)[0]
        check(m.text)
        if answer := instant_reply(m.text):
            return self.store.save(m, actor, local_answer=answer)[0]
        if not self.slots.acquire(False):
            raise HTTPException(429, "回答队列忙，稍后再试")
        fresh = False
        try:
            with self.lock:
                revision = self.model_revision
                row, fresh = self.store.save(m, actor)
                if fresh:
                    self.progress.start(m.id)
                    config = self.store.prefs().get("model", {})
                    stop = Future()
                    future = self.pool.submit(self.answer, m, actor, config, quick_voice, stop, revision)
                    if actor == "pc":
                        self.jobs[m.id] = (stop, future)
            # Callbacks can run synchronously if the turn is already complete.
            if fresh:
                future.add_done_callback(partial(self._release, m.id))
            else:
                self.slots.release()
            return row
        except Exception:
            if fresh:
                self.progress.discard(m.id)
                self.store.finish(m.id, "failed", "回答服务未能启动，本次提问未发送。")
            self.slots.release()
            raise

    def answer(self, m, actor, config, quick_voice, stop, revision):
        progress = partial(self.progress.update, m.id)
        success = False
        try:
            if stop.done():
                return
            progress("正在准备回答")
            with self.model_lock:
                if revision != self.model_revision or self.store.prefs().get("model", {}) != config:
                    raise HTTPException(409, "模型配置已更改，本次提问未发送。")
                model = Model(**config)
                key = model.credentials() if model.provider == "compatible" else ""
            intent = Prompt(text=m.text).intent()
            if intent == "map":
                result = {"answer": "请在电脑端选择地图工具，确认起点后再查询。"}
            elif intent in ("tools", "start", "stop") or re.search(r"帮我(播放|打开|操作)|我想听", m.text):
                result = {"answer": "请在设置中查看已授权的工具。未执行设备操作。"}
            else:
                if model.provider == "local" or model.context:
                    progress("正在检索本机资料")
                hits = (
                    self.store.search(m.text, m.scene, 5, include_turns=False)
                    if model.provider == "local" or model.context
                    else []
                )
                excerpts = [{"title": r["title"], "text": r["text"][:420]} for r in hits]
                with self.store.tx(actor, write=False) as db:
                    lookup(db, m.id)
                    if model.context:
                        recent = [
                            {"question": r[0][:500], "answer": r[1][:500]}
                            for r in db.execute(
                                "SELECT text,answer FROM records WHERE room=? AND scene=? AND kind='turn' AND status='done' AND created<=? ORDER BY created DESC LIMIT 5",
                                (m.room, m.scene, m.created),
                            )
                        ]
                        prefs = [
                            r[0][:240]
                            for r in db.execute(
                                "SELECT text FROM records WHERE kind='memory' AND status='saved' AND scene=? ORDER BY seq DESC LIMIT 6",
                                (m.scene,),
                            )
                        ]
                ctx = (
                    {"excerpts": excerpts, "recent": list(reversed(recent)), "preferences": prefs}
                    if model.context
                    else {}
                )
                if model.provider == "local":
                    result = {
                        "answer": "\n\n".join((h["title"] + "  " + h["text"]).strip() for h in excerpts)
                        or "在当前场景没有找到相关资料。可在设置中启用对话模型。"
                    }
                elif model.provider == "codex":
                    progress("正在连接 Codex")
                    result = assistant_answer(
                        m.text, ctx, model.model, progress, quick_voice=quick_voice, stop=stop
                    )
                else:
                    progress("正在等待模型回答")
                    result = asyncio.run(compatible.complete(model.url, model.model, key, m.text, ctx, stop))
            answer = result["answer"]
            if not isinstance(answer, str) or not 0 < len(answer.strip()) <= 20000:
                raise ValueError()
            check(answer, *[s["title"] for s in result.get("sources", [])])
            self.store.finish(m.id, "done", answer, result.get("sources", []))
            success = True
        except CancelledError:
            return
        except HTTPException as exc:
            self.store.finish(m.id, "failed", exc.detail)
        except CodexError as exc:
            self.store.finish(m.id, "failed", str(exc))
        except Exception:  # noqa: BLE001 - provider exceptions can contain credentials, fail this turn privately.
            self.store.finish(m.id, "failed", "未生成回答。请检查模型配置、登录状态及网络。原文已保留。")
        finally:
            self.progress.finish(m.id, success)


class Provider(Input):
    provider: Literal["amap", "baidu", "off"]
    key: str = Field(default="", max_length=128, pattern=r"^[\w-]*$")


class Location(Input):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(gt=0, le=200)


class MapRequest(Input):
    provider: Literal["amap", "baidu"]
    kind: Literal["route", "food", "fun"]
    mode: Literal["walking", "transit", "driving"] = "walking"
    origin: Location | str
    consent: bool = False
    city: str = Field(default="", max_length=100)
    destination: str = Field(default="", max_length=100)


class Maps:
    def __init__(self):
        self.provider = "off"
        self.verified = False
        self.slot = threading.Lock()

    def configure(self, p):
        if not self.slot.acquire(False):
            raise HTTPException(409, "请等待当前查询结束")
        try:
            if p.provider != "off" and p.key:
                save_key(p.provider, p.key)
            self.provider = p.provider
            self.verified = False
        finally:
            self.slot.release()

    def query(self, m):
        if not self.slot.acquire(False):
            raise HTTPException(429, "已有地图查询进行中")
        try:
            if m.provider != self.provider:
                raise HTTPException(403, "请先授权对应地图服务")
            if isinstance(m.origin, Location) and not m.consent:
                raise HTTPException(403, "本次定位尚未获准")
            check(m.city, m.destination, m.origin if isinstance(m.origin, str) else "")
            data = m.model_dump(exclude={"consent"})
            data["ak"] = os.getenv("AMAP_MAP_KEY" if self.provider == "amap" else "BAIDU_MAP_AK") or get_key(
                m.provider
            )
            result = query_map(data)
            check(result["answer"])
            self.verified = True
            return result
        except MapError as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            self.slot.release()
