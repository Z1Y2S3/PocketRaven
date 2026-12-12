"""Only the separately installed, pinned StudyAgent desktop program may receive a command."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal

from fastapi import HTTPException

from .store import Id, Input, digest, now

APP_HASH = "f9ee8d4eaf7d10c998c32366f65896202e41c81391f187653384434e84c0eae0"


class StudyCommand(Input):
    kind: Literal["start", "stop"]
    id: Id
    expires: int
    confirmed: Literal[True]


def installed():
    paths = [Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs/StudyAgent/StudyAgent.exe"]
    if not getattr(sys, "frozen", False):
        paths.append(Path(__file__).resolve().parents[2] / "StudyAgent/dist/StudyAgent/StudyAgent.exe")
    for path in paths:
        if path.is_file():
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == APP_HASH:
                    return path
    return None


def run(store, cmd):
    app = installed()
    if not app:
        raise HTTPException(409, "未找到受支持的 StudyAgent 安装版本")
    fp = digest(cmd.model_dump_json())
    with store.tx() as db:
        old = db.execute("SELECT * FROM actions WHERE id=?", (cmd.id,)).fetchone()
        if old:
            if old["fingerprint"] != fp:
                raise HTTPException(409, "操作标识冲突")
            return store.receipt(db, "pc", cmd.id)
        if not 0 < cmd.expires - now() <= 15000:
            raise HTTPException(409, "确认已过期")
        if db.execute("SELECT 1 FROM actions WHERE status='sent' AND expires>?", (now(),)).fetchone():
            raise HTTPException(409, "已有操作提交中")
        db.execute(
            "INSERT INTO actions VALUES(?,?,?,?,?,?,?)",
            (cmd.id, "pc", fp, "sent", 0, "结果未知，请检查 StudyAgent", cmd.expires),
        )
    try:
        proc = subprocess.run(
            [str(app), "--" + cmd.kind],
            cwd=app.parent,
            timeout=12,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            state, result = "done", "StudyAgent 已接收，请在学习窗口确认状态"
        elif proc.returncode == 2:
            state, result = "failed", "没有连接的课程页"
        else:
            state, result = "unknown", "结果未知，请检查 StudyAgent"
    except (OSError, subprocess.TimeoutExpired):
        state, result = "unknown", "结果未知，请检查 StudyAgent"
    with store.tx() as db:
        db.execute("UPDATE actions SET status=?,result=?,executed=1 WHERE id=?", (state, result, cmd.id))
        return store.receipt(db, "pc", cmd.id)
