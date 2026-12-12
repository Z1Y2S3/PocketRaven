import json
from types import SimpleNamespace

from test_p0 import local

from host.api import Host
from host.voice import ROOT, SHORTCUTS


def pack_files(tmp_path, pack):
    folder = tmp_path / "PocketRaven/speech"
    py = folder / "venv/Scripts/python.exe"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.touch()
    home = folder / pack["folder"]
    home.mkdir()
    for filename in [pack["model"], "tokens.txt", "lexicon.txt", *pack["rules"]]:
        (home / filename).write_bytes(b"fixture")
    return home


def test_pack_sample_is_original_and_shortcuts_use_selected_model(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    pack = json.loads((ROOT / "voice_packs.json").read_text(encoding="utf8"))[0]
    home = pack_files(tmp_path, pack)
    partial = Host(tmp_path / "data")
    try:
        assert local(partial).get("/v1/settings").json()["voicePacks"] == []
    finally:
        partial.close()
    original = b"ID3 original test fixture"
    (home / pack["sample"]).write_bytes(original)
    h = Host(tmp_path / "data")
    requests = []

    def render(payload):
        requests.append(json.loads(payload))
        return b"mock"

    monkeypatch.setattr(h.speech, "render", render)
    try:
        c = local(h)
        assert c.get("/v1/settings").json()["voicePacks"] == [
            {key: pack[key] for key in ("id", "name", "style")}
        ]
        path = "/v1/voice-samples/" + pack["id"]
        assert c.get(path, headers={"Authorization": ""}).status_code == 401
        assert c.get("/v1/voice-samples/day").status_code == 404
        response = c.get(path)
        assert response.content == original
        assert response.headers["content-type"] == "audio/mpeg"
        assert not requests
        for text in list(SHORTCUTS.values()) * 2:
            assert c.post("/v1/voice", json={"voice": pack["id"], "text": text}).content == b"mock"
        assert [r["voice"] for r in requests] == [pack["id"]] * len(SHORTCUTS)
        for _ in range(2):
            c.post("/v1/voice", json={"voice": pack["id"], "text": SHORTCUTS["hello"] + "周末去散步"})
        assert len(requests) == len(SHORTCUTS) + 2
        assert c.post("/v1/voice", json={"voice": "uninstalled", "text": "你好"}).status_code == 409
    finally:
        h.close()


def test_pack_shortcuts_are_separate_and_size_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    packs = json.loads((ROOT / "voice_packs.json").read_text(encoding="utf8"))[:2]
    for pack in packs:
        (pack_files(tmp_path, pack) / pack["sample"]).write_bytes(b"sample")
    host = Host(tmp_path / "data")
    calls = []

    def render(payload):
        voice = json.loads(payload)["voice"]
        calls.append(voice)
        return voice.encode() if voice == packs[0]["id"] else bytes(512 * 1024 + 1)

    monkeypatch.setattr(host.speech, "render", render)
    try:
        c = local(host)
        first, second = (p["id"] for p in packs)
        for voice in (first, second, first, second):
            r = c.post("/v1/voice", json={"voice": voice, "text": SHORTCUTS["here"]})
            assert r.content == (first.encode() if voice == first else bytes(512 * 1024 + 1))
        assert calls == [first, second, second]
    finally:
        host.close()


def test_selected_pack_warms_on_dictation_or_wake_only(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    packs = json.loads((ROOT / "voice_packs.json").read_text(encoding="utf8"))[:2]
    for pack in packs:
        (pack_files(tmp_path, pack) / pack["sample"]).write_bytes(b"sample")
    host = Host(tmp_path / "data")
    events, calls = [], []

    def listener(phrase, voice=None):
        return SimpleNamespace(id="mic", voice=voice, stop=lambda: None, drain=lambda: events)

    monkeypatch.setattr("host.api.Listener", listener)
    monkeypatch.setattr(host, "watch", lambda id: None)
    monkeypatch.setattr(host.speech, "warmup", lambda voice=None: calls.append(voice))
    try:
        c = local(host)
        first, second = (p["id"] for p in packs)
        assert c.post("/v1/listen", json={"phrase": "渡鸦", "voice": first}).status_code == 200
        events[:] = [{"kind": "ready"}]
        assert c.get("/v1/listen/mic").json() == events
        assert calls == []
        events[:] = [{"kind": "wake"}]
        assert c.get("/v1/listen/mic").json() == events
        events[:] = [{"kind": "question", "text": "你好"}]
        assert c.get("/v1/listen/mic").json() == events
        assert calls == [first]
        assert c.post("/v1/listen", json={"voice": second}).status_code == 200
        assert calls == [first, second]
        assert c.post("/v1/listen", json={"voice": "unknown"}).status_code == 200
        assert c.post("/v1/listen", json={}).status_code == 200
        assert calls == [first, second]
        assert c.get("/v1/listen/mic").json() == events
        assert calls == [first, second, None]
    finally:
        host.close()
