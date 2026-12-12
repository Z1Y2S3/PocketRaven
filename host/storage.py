"""Local snapshots and restart-time migration. Never replace an existing database."""

import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import HTTPException
from pydantic import Field

from .store import Input, now


class Folder(Input):
    path: str = Field(min_length=1, max_length=320)


class Archive(Folder):
    password: str = Field(min_length=12, max_length=256)


MAGIC = b"RAVEN01\n"


def location(path):
    folder = Path(path)
    if not folder.is_absolute() or str(path).startswith(("\\\\", "//")) or ".." in folder.parts:
        raise HTTPException(422, "请选择本机绝对路径")
    return folder.resolve()


def snapshot(source, target, sanitize=False):
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(target)) as dst,
    ):
        src.backup(dst, pages=256)
        dst.execute("PRAGMA journal_mode=DELETE")
        if sanitize:
            for name in ["devices", "nonces", "actions", "prefs"]:
                dst.execute(f"DELETE FROM {name}")
            dst.commit()
            dst.execute("VACUUM")
        verify(dst)


def verify(db):
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA user_version").fetchone()[0] != 1
    ):
        raise ValueError("数据库校验失败")
    db.execute("SELECT id,seq FROM records LIMIT 1").fetchone()


def key(password, salt):
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())


def backup(source, folder, password):
    folder = location(folder)
    if not folder.is_dir():
        raise HTTPException(422, "请选择已有的备份文件夹")
    output = folder / f"PocketRaven-{now()}.raven"
    with tempfile.TemporaryDirectory(dir=source.parent) as work:
        temp = Path(work) / "snapshot.sqlite3"
        snapshot(source, temp, True)
        salt, iv = os.urandom(16), os.urandom(12)
        enc = Cipher(algorithms.AES(key(password, salt)), modes.GCM(iv)).encryptor()
        with tempfile.NamedTemporaryFile(dir=folder, delete_on_close=False) as f:
            f.write(MAGIC + salt + iv)
            with temp.open("rb") as data:
                while buf := data.read(1024 * 256):
                    f.write(enc.update(buf))
            f.write(enc.finalize() + enc.tag)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.rename(f.name, output)
    return output


def restore(file, destination, password):
    file = location(file)
    destination = location(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError("恢复目录必须为空")
    try:
        with tempfile.TemporaryDirectory(dir=destination) as work, file.open("rb") as data:
            if data.read(len(MAGIC)) != MAGIC:
                raise ValueError("备份格式不匹配")
            salt, iv = data.read(16), data.read(12)
            start = data.tell()
            data.seek(-16, 2)
            size = data.tell() - start
            dec = Cipher(algorithms.AES(key(password, salt)), modes.GCM(iv, data.read(16))).decryptor()
            data.seek(start)
            temp = Path(work) / "recovered.db"
            with temp.open("wb") as f:
                while size > 0:
                    buf = data.read(min(1024 * 256, size))
                    if not buf:
                        raise ValueError("文件不完整")
                    f.write(dec.update(buf))
                    size -= len(buf)
                f.write(dec.finalize())
            with closing(sqlite3.connect(temp)) as db:
                verify(db)
            temp.rename(destination / "raven.sqlite3")
    except InvalidTag:
        raise ValueError("备份已损坏或密码不正确") from None


def atomic_text(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(str(value), encoding="utf8")
    os.replace(temp, path)


def schedule(base, source, path):
    target = location(path)
    if not target.is_dir() or any(target.iterdir()) or source.parent in target.parents:
        raise HTTPException(422, "目标必须是现有的独立空目录")
    if shutil.disk_usage(target).free < source.stat().st_size * 2 + 256 * 1024 * 1024:
        raise HTTPException(409, "目标盘剩余空间不足")
    atomic_text(base / "pending.txt", target)


def startup(base):
    base.mkdir(parents=True, exist_ok=True)
    config = base / "location.txt"
    pending = base / "pending.txt"
    data = Path(config.read_text(encoding="utf8")) if config.exists() else base / "data"
    if config.exists() and not (data / "raven.sqlite3").is_file():
        raise OSError("已配置的存储目录不可用，未创建新库")
    if pending.exists():
        target = location(pending.read_text(encoding="utf8"))
        if target == data:
            pending.unlink()
            return data
        try:
            if not target.is_dir() or any(target.iterdir()):
                raise OSError("迁移目标不可用")
            with tempfile.TemporaryDirectory(dir=target) as work:
                tmp = Path(work) / "migrating.db"
                snapshot(data / "raven.sqlite3", tmp)
                for name in ("server.key", "server.pem"):
                    if (data / name).is_file():
                        shutil.copyfile(data / name, target / name)
                tmp.rename(target / "raven.sqlite3")
            atomic_text(config, target)
            data = target
        except (ValueError, OSError, sqlite3.Error):
            atomic_text(
                base / "migration-error.txt", "迁移未完成，仍使用原数据库。请检查目标目录与剩余空间。"
            )
        else:
            (base / "migration-error.txt").unlink(missing_ok=True)
        pending.unlink(missing_ok=True)
    return data
