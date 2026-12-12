"""Start the loopback UI. The LAN listener is opt-in and has no admin routes."""

import argparse
import contextlib
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from host.api import Host
from host.storage import restore, startup


def main():
    parser = argparse.ArgumentParser(prog="PocketRavenHost")
    parser.add_argument("--sidecar", action="store_true")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--port", type=int, default=54931)
    parser.add_argument("--restore", type=Path, help="decrypt backup to an empty --data directory")
    args = parser.parse_args()
    if args.restore:
        if not args.data:
            parser.error("--restore requires --data")
        import getpass

        restore(args.restore, args.data, getpass.getpass("Backup password: "))
        return
    if args.data:
        base = args.data.resolve()
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PocketRaven"
    static = Path(__file__).resolve().parent / "web/dist"
    if not static.is_dir():
        parser.error("Run npm --prefix web run build first")
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError:
            parser.error("Pocket Raven is already running or the local port is unavailable.")
        data = base if args.data else startup(base)
        host = Host(data, static, base)
        config = uvicorn.Config(
            host.local,
            access_log=False,
            log_level="critical",
            proxy_headers=False,
            ws="none",
            timeout_graceful_shutdown=5,
            log_config=None,
        )
        server = uvicorn.Server(config)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/#{host.secret}"

        def start():
            while not server.started:
                time.sleep(0.03)
            if args.sidecar:
                print(url, flush=True)
                sys.stdin.buffer.read(1)
                server.should_exit = True
            else:
                print("Pocket Raven is running. Press Ctrl+C to exit.", flush=True)
                webbrowser.open(url)

        threading.Thread(target=start, daemon=True).start()
        try:
            with contextlib.suppress(KeyboardInterrupt):
                server.run(sockets=[listener])
        finally:
            host.close()


if __name__ == "__main__":
    main()
