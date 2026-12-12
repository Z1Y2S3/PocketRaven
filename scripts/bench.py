"""Run against a disposable database. No microphones, cloud accounts or user files."""

import json
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil

from host.store import Action, Message, Store, now


def bench(root):
    store = Store(root)
    started = time.perf_counter()
    for i in range(10000):
        store.save(
            Message(id=f"file{i}", kind="note", scene=f"项目{i % 20}", text=f"西湖 北山街 心得 {i} 读书笔记"),
            "pc",
        )
    indexed = time.perf_counter()
    assert len(store.search("北山街", "项目1")) == 20
    latencies = []

    def replay(i):
        msg = Message(id=f"offline{i}", text=f"重连速记 {i}", kind="note")
        start = time.perf_counter()
        assert store.save(msg, "pc")[1]
        latencies.append(1000 * (time.perf_counter() - start))
        assert not store.save(msg, "pc")[1]

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(replay, range(1000)))
    with store.tx(write=False) as db:
        assert db.execute("SELECT count(*) FROM records").fetchone()[0] == 11000
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    for n in range(50):
        a = Action(id=f"reconnect{n}", kind="status", target="pc", expires=now() + 13000)
        store.action("pc", a)
        store = Store(root)
        assert store.action("pc", a)["executed"] == 1
    return {
        "notes": 10000,
        "index_seconds": round(indexed - started, 2),
        "offline_notes": 1000,
        "concurrent_writers": 4,
        "replayed_requests": 1000,
        "unique_rows": 11000,
        "cold_reopens": 50,
        "write_p95_ms": round(statistics.quantiles(latencies, n=100)[94], 2),
        "process_rss_mib": round(psutil.Process().memory_info().rss / 1048576, 2),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        metrics = bench(Path(folder))
        print(json.dumps(metrics, indent=2))
        Path("artifacts/bench.json").write_text(json.dumps(metrics, indent=2), encoding="utf8")
