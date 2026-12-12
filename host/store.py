"""One SQLite transaction per command. A cursor always describes a committed snapshot."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .voice import blocked

Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]


def now():
    return int(time.time() * 1000)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Message(Input):
    id: Id
    room: Id = "main"
    kind: Literal["note", "turn", "source", "memory"] = "turn"
    scene: str = Field(default="日常", min_length=1, max_length=30)
    text: str = Field(min_length=1, max_length=120000)
    title: str = Field(default="", max_length=140)
    created: int = Field(default_factory=now, gt=0)


class MobileTurn(Message):
    kind: Literal["turn"] = "turn"
    answer: str = Field(min_length=1, max_length=20000)


class Action(Input):
    id: Id
    target: Literal["pc"]
    kind: Literal["status"]
    expires: int


def check(*parts):
    if any(blocked(p) for p in parts):
        raise HTTPException(403, "内容受保护规则限制，未执行任何操作")


def public(row):
    result = dict(row)
    result.pop("fingerprint", None)
    result["sources"] = json.loads(result["sources"])
    return result


SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, pub TEXT NOT NULL UNIQUE,
 status TEXT NOT NULL, code TEXT, expires INTEGER, actions INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS actions (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL, status TEXT NOT NULL,
 executed INTEGER NOT NULL, result TEXT, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS clock (n INTEGER PRIMARY KEY);
INSERT INTO clock SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM clock);
CREATE TABLE IF NOT EXISTS records (
 id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, owner TEXT NOT NULL,
 fingerprint TEXT NOT NULL, room TEXT NOT NULL, kind TEXT NOT NULL,
 title TEXT NOT NULL, scene TEXT NOT NULL, text TEXT NOT NULL, created INTEGER NOT NULL,
 status TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '', sources TEXT NOT NULL DEFAULT '[]',
 revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS rooms ON records(room,created);
CREATE INDEX IF NOT EXISTS by_scene ON records(scene,kind);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(id UNINDEXED, tokens);
CREATE TABLE IF NOT EXISTS prefs (name TEXT PRIMARY KEY, value TEXT NOT NULL);
PRAGMA user_version=1;
"""


def terms(text):
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]{2,50}", text.lower()):
        if word[0].isascii() or len(word) <= 2:
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i : i + 2]


def index(con, record):
    con.execute("DELETE FROM search WHERE rowid=?", (record["rowid"],))
    if record["status"] != "deleted":
        tokens = " ".join(terms(" ".join([record["title"], record["text"], record["answer"]])))
        con.execute(
            "INSERT INTO search(rowid,id,tokens) VALUES(?,?,?)", (record["rowid"], record["id"], tokens)
        )


def tick(con):
    return con.execute("UPDATE clock SET n=n+1 RETURNING n").fetchone()[0]


def lookup(con, id):
    row = con.execute("SELECT * FROM records WHERE id=?", (id,)).fetchone()
    if not row or row["status"] == "deleted":
        raise HTTPException(404, "记录不存在")
    return public(row)


class Store:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "raven.sqlite3"
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] > 1:
                raise RuntimeError("数据库版本较新，请升级客户端")
            db.executescript(SCHEMA)
        with self.tx() as db:
            db.execute("DELETE FROM devices WHERE status='pending'")
            for row in db.execute("SELECT id FROM records WHERE status='pending'").fetchall():
                db.execute(
                    "UPDATE records SET status='failed',seq=?,answer='服务已重启，请重新提问' WHERE id=?",
                    (tick(db), row["id"]),
                )

    @contextmanager
    def tx(self, actor="pc", write=True, action=False):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if actor != "pc":
                row = db.execute(
                    "SELECT actions FROM devices WHERE id=? AND status='active'", (actor,)
                ).fetchone()
                if not row or (action and not row["actions"]):
                    raise HTTPException(403, "设备未获授权")
            yield db
            db.commit()
        finally:
            db.close()

    def save(self, m, actor, *, local_answer=""):
        if actor != "pc" and m.kind not in ("note", "turn"):
            raise HTTPException(403, "手机只能添加对话和速记")
        if len(m.text) > 8000 and m.kind != "source":
            raise HTTPException(413, "内容过长")
        answer = m.answer if isinstance(m, MobileTurn) else local_answer
        check(m.text, m.title, m.scene, answer)
        fp = digest(m.model_dump_json(exclude={"created"}))
        with self.tx(actor) as db:
            old = db.execute("SELECT * FROM records WHERE id=?", (m.id,)).fetchone()
            if old:
                if old["owner"] != actor or old["fingerprint"] != fp:
                    raise HTTPException(409, "消息标识已使用")
                return public(old), False
            if m.kind == "source":
                old = db.execute(
                    "SELECT * FROM records WHERE kind='source' AND scene=? AND text=? AND status!='deleted' LIMIT 1",
                    (m.scene, m.text),
                ).fetchone()
                if old:
                    return public(old), False
            status = "done" if answer else "pending" if m.kind == "turn" else "saved"
            db.execute(
                """INSERT INTO records(id,seq,owner,fingerprint,room,kind,title,scene,text,created,status,answer)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    m.id,
                    tick(db),
                    actor,
                    fp,
                    m.room,
                    m.kind,
                    m.title,
                    m.scene,
                    m.text,
                    min(m.created, now()),
                    status,
                    answer,
                ),
            )
            index(db, db.execute("SELECT rowid,* FROM records WHERE id=?", (m.id,)).fetchone())
            return lookup(db, m.id), True

    def finish(self, id, status, answer, sources=()):
        with self.tx() as db:
            row = db.execute("SELECT owner,status FROM records WHERE id=?", (id,)).fetchone()
            if not row or row["status"] != "pending":
                return False
            if (
                row["owner"] != "pc"
                and not db.execute(
                    "SELECT 1 FROM devices WHERE id=? AND status='active'", (row["owner"],)
                ).fetchone()
            ):
                status, answer, sources = "failed", "设备已解除配对", []
            db.execute(
                "UPDATE records SET seq=?,status=?,answer=?,sources=? WHERE id=?",
                (tick(db), status, answer, json.dumps(sources), id),
            )
            index(db, db.execute("SELECT rowid,* FROM records WHERE id=?", (id,)).fetchone())
            return True

    def change(self, id, revision, text=None):
        if text is not None:
            check(text)
        with self.tx() as db:
            row = lookup(db, id)
            if revision != row["revision"]:
                raise HTTPException(409, "记录已变化，请保留草稿并重新核对")
            if text is None:
                db.execute(
                    """UPDATE records SET status='deleted',seq=?,revision=revision+1,
                    text='',title='',answer='',scene='',sources='[]' WHERE id=?""",
                    (tick(db), id),
                )
            elif row["kind"] in ("note", "source", "memory"):
                db.execute(
                    "UPDATE records SET seq=?,text=?,revision=revision+1 WHERE id=?", (tick(db), text, id)
                )
            else:
                raise HTTPException(409, "对话不可改写")
            index(db, db.execute("SELECT rowid,* FROM records WHERE id=?", (id,)).fetchone())

    def delta(self, actor, cursor):
        with self.tx(actor, write=False) as db:
            rows = db.execute("SELECT * FROM records WHERE seq>? ORDER BY seq LIMIT 101", (cursor,))
            out = []
            size = 0
            more = False
            for row in rows:
                size += len(row["text"]) + len(row["answer"])
                if len(out) == 100 or (out and size > 220000):
                    more = True
                    break
                out.append(public(row))
            return {"items": out, "cursor": out[-1]["seq"] if out else cursor, "more": more}

    def search(self, query, scene=None, limit=20, *, include_turns=True):
        words = list(dict.fromkeys(terms(query)))[:40]
        if not words:
            return []
        with self.tx(write=False) as db:
            rows = db.execute(
                """SELECT records.* FROM search JOIN records ON records.id=search.id
             WHERE search MATCH ? AND (? IS NULL OR records.scene=?) AND records.status IN ('saved','done')
             AND (? OR records.kind != 'turn') ORDER BY rank LIMIT ?""",
                (" OR ".join(words), scene, scene, include_turns, limit),
            )
            return [public(r) for r in rows]

    def action(self, actor, a):
        fp = digest(a.model_dump_json())
        with self.tx(actor, action=True) as db:
            old = db.execute("SELECT * FROM actions WHERE id=?", (a.id,)).fetchone()
            if old:
                if old["owner"] != actor or old["fingerprint"] != fp:
                    raise HTTPException(409, "动作标识已使用")
            else:
                remaining = a.expires - now()
                if remaining > 15000:
                    raise HTTPException(422, "动作有效期最长 15 秒")
                db.execute(
                    "INSERT INTO actions VALUES(?,?,?,?,?,?,?)",
                    (a.id, actor, fp, "expired", 0, "", a.expires),
                )
                if remaining > 0:
                    # This read-only operation has no side effects outside this transaction.
                    count = db.execute("SELECT COUNT(*) FROM records WHERE status!='deleted'").fetchone()[0]
                    db.execute(
                        "UPDATE actions SET status='done',executed=1,result=? WHERE id=?",
                        (f"电脑在线，共 {count} 条记录", a.id),
                    )
            return self.receipt(db, actor, a.id)

    @staticmethod
    def receipt(db, actor, id):
        result = db.execute(
            "SELECT id,status,executed,result,expires FROM actions WHERE id=? AND owner=?", (id, actor)
        ).fetchone()
        if not result:
            raise HTTPException(404, "结果未知")
        return dict(result)

    def prefs(self):
        with self.tx(write=False) as db:
            return {r[0]: json.loads(r[1]) for r in db.execute("SELECT name,value FROM prefs")}

    def set_pref(self, name, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", (name, json.dumps(value)))
