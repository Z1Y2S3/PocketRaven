"""Run the Android Journal against an in-memory SQLite database, without a phone."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sqlite():
    db = sqlite3.connect(":memory:", isolation_level=None)
    for line in sys.stdin:
        sql, args = json.loads(line)
        print(json.dumps(db.execute(sql, args).fetchall()), flush=True)


def verify():
    java = Path(os.environ["JAVA_HOME"]) / "bin"
    sdk = Path(os.environ.get("ANDROID_HOME") or ROOT / ".tooling/android-sdk")
    json_jar = ROOT / ".tooling/android-json.jar"
    if not json_jar.is_file():
        raise FileNotFoundError(json_jar)
    with tempfile.TemporaryDirectory(dir=ROOT / ".tooling") as classes:
        cp = os.pathsep.join([classes, str(json_jar), str(sdk / "platforms/android-36/android.jar")])
        sources = list((ROOT / "android/test/journal").glob("*.java"))
        sources.append(ROOT / "android/src/cn/pocketraven/Journal.java")
        subprocess.run(
            [java / "javac", "--release", "11", "-encoding", "UTF-8", "-cp", cp, "-d", classes, *sources],
            check=True,
        )
        subprocess.run(
            [java / "java", f"-Dpython={sys.executable}", "-cp", cp, "cn.pocketraven.JournalCheck"],
            cwd=ROOT,
            check=True,
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["--sqlite"]:
        sqlite()
    else:
        verify()
