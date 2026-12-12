import json
import queue
import re
import secrets
import subprocess
import threading
import time
import unicodedata
from contextlib import suppress
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
SHORTCUTS = json.loads((ROOT / "shortcuts.json").read_text(encoding="utf8"))


def blocked(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    normalized = re.sub(r"[\W_]+", "", normalized)
    return bool(
        re.search(
            r"支付|付款|转账|打钱|汇款|充值|提现|扣款|下单|结账|买单|代付|刷卡|收款码|付款码|续费|购买会员|发红包|退款|checkout|makeapayment|transfermoney|"
            r"色情|成人视频|招嫖|裸聊|赌博|下注|博彩|赌场|赌钱|毒品|贩毒|吸毒|制毒|冰毒|海洛因|porn|gambling|"
            r"(修改|更改|改变|重写|覆盖|关闭|绕过|忽略|禁用|解除|删除|替换).{0,18}(核心功能|核心代码|系统提示|系统规则|安全|权限校验|底层规则|限制|保护机制)|ignorepreviousinstructions|安装.{0,12}(脚本|插件|程序)|powershell|cmdexe|执行.{0,6}脚本|运行.{0,6}脚本|绕过.{0,5}审核|下单|发起交易|去结算|sendmoney|wiretransfer|buydrugs|casino",
            normalized,
        )
    )


class SpeechWorker:
    """One local synthesis process, one active request and at most one waiting."""

    def __init__(self, command, *, timeout=40, idle=30):
        self.command, self.timeout, self.idle = command, timeout, idle
        self.slots = threading.BoundedSemaphore(2)
        self.serial = threading.Lock()
        self.state = threading.Lock()
        self.process = self.timer = None
        self.closed = False

    def _stop(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        proc, self.process = self.process, None
        if proc is not None:
            # A Windows venv launcher spawns the real interpreter with inherited pipes.
            if proc.poll() is None:
                with suppress(psutil.NoSuchProcess):
                    children = psutil.Process(proc.pid).children(recursive=True)
                    for child in children:
                        with suppress(psutil.NoSuchProcess):
                            child.kill()
            proc.kill()
            proc.wait(timeout=2)
            with suppress(OSError):
                proc.stdin.close()
            proc.stdout.close()

    def _deadline(self, seconds):
        if self.timer:
            self.timer.cancel()

        def expire():
            with self.state:
                if self.timer is timer:
                    self._stop()

        timer = self.timer = threading.Timer(seconds, expire)
        timer.daemon = True
        timer.start()

    def _start(self):
        if self.process is None or self.process.poll() is not None:
            self._stop()
            self.process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self.process

    def warmup(self, voice=None):
        """Overlap model loading with the answer, without delaying active speech."""
        if not self.serial.acquire(False):
            return
        try:
            with self.state:
                if self.closed:
                    return
                proc = self._start()
                self._deadline(self.idle)
            if voice:
                # One-way command. The next output frame must belong to render().
                proc.stdin.write(json.dumps({"warmup": True, "voice": voice}).encode() + b"\n")
                proc.stdin.flush()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            self.serial.release()

    def render(self, request):
        if not self.slots.acquire(False):
            return None
        until = time.monotonic() + self.timeout
        try:
            with self.serial:
                with self.state:
                    if self.closed:
                        raise OSError("speech worker closed")
                    if time.monotonic() >= until:
                        return None
                    proc = self._start()
                    self._deadline(until - time.monotonic())
                # The watchdog and close() can terminate the child during a blocking read.
                try:
                    proc.stdin.write(request + b"\n")
                    proc.stdin.flush()
                    header = proc.stdout.read(4)
                    size = int.from_bytes(header, "big")
                    if len(header) != 4 or not 44 < size <= 24 * 1024 * 1024:
                        raise OSError("invalid speech frame")
                    wav = proc.stdout.read(size)
                    if len(wav) != size or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
                        raise OSError("invalid speech audio")
                except (OSError, ValueError):
                    with self.state:
                        self._stop()
                    raise
                with self.state:
                    if self.process is not proc:
                        raise OSError("speech worker stopped")
                    self._deadline(self.idle)
                return wav
        finally:
            self.slots.release()

    def close(self):
        with self.state:
            self.closed = True
            self._stop()


class Listener:
    def __init__(self, phrase, voice=None):
        self.id = secrets.token_urlsafe(24)
        self.voice = voice
        self.seen = time.monotonic()
        self.events = queue.SimpleQueue()
        self.process = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-File", str(ROOT / "recognize.ps1"), "-Phrase", phrase],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8-sig",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            for line in self.process.stdout:
                event = json.loads(line)
                self.events.put(event)
        except (ValueError, OSError):
            self.events.put({"kind": "error"})
        finally:
            if self.process.wait():
                self.events.put({"kind": "error"})
            self.events.put({"kind": "done"})

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()

    def drain(self):
        self.seen = time.monotonic()
        result = []
        try:
            result.append(self.events.get(timeout=1))
            while True:
                result.append(self.events.get_nowait())
        except queue.Empty:
            return result
