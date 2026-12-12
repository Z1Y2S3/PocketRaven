"""Offline contract checks. They intentionally don't count as live map provider acceptance."""

import io
from email.message import Message

import pytest

from host.map_mcp import MapError, _Amap, _Baidu, _read_reply, query_map


@pytest.mark.parametrize(
    "provider,tool,point",
    [
        ("amap", "maps_around_search", "120.200000,30.300000"),
        ("baidu", "map_search_places", "30.300000,120.200000"),
    ],
)
def test_nearby_conversion(monkeypatch, provider, tool, point):
    cls = _Amap if provider == "amap" else _Baidu
    called = []

    def convert(self, host, path, params):
        assert params.get("locations", params.get("coords")) == "120.100000,30.100000"
        if provider == "amap":
            assert host == "restapi.amap.com"
            return {"status": "1", "locations": "120.2,30.3"}
        assert host == "api.map.baidu.com"
        return {"status": 0, "result": [{"x": 120.2, "y": 30.3}]}

    def rpc(self, method, args):
        called.append(method)
        if method == "initialize":
            return {"protocolVersion": "2025-06-18"}
        if method == "notifications/initialized":
            return None
        if method == "tools/list":
            return {
                "tools": [
                    {
                        "name": tool,
                        "inputSchema": {
                            "properties": {"location": {}, self.keyword: {}, "radius": {"type": "integer"}}
                        },
                    }
                ]
            }
        assert args["name"] == tool
        assert args["arguments"]["location"] == point
        assert args["arguments"]["radius"] == 1500
        return {
            "structuredContent": {
                "pois": [
                    {"name": "湖畔茶室", "address": "<b>湖边</b>"},
                    {"name": self.key},
                    {"name": "120.123456,30.123456"},
                ]
            }
        }

    monkeypatch.setattr(cls, "convert", convert)
    monkeypatch.setattr(cls, "rpc", rpc)
    answer = query_map(
        {
            "provider": provider,
            "ak": "fixture",
            "kind": "food",
            "origin": {"latitude": 30.1, "longitude": 120.1},
        }
    )
    assert answer == {"answer": "湖畔茶室 · 湖边"}
    assert called == ["initialize", "notifications/initialized", "tools/list", "tools/call"]


@pytest.mark.parametrize("mode", ["walking", "transit", "driving"])
def test_amap_route_units_and_mode(monkeypatch, mode):
    c = _Amap("fixture")

    def call(name, **args):
        assert name == c.directions[mode]
        if mode == "transit":
            assert args["city"] == args["cityd"] == "杭州"
        return {
            "transits" if mode == "transit" else "paths": [{"distance": "1500", "cost": {"duration": "121"}}]
        }

    monkeypatch.setattr(c, "call", call)
    assert "1.5 公里，预计 3 分钟" in c.route(("120,30", "杭州"), ("121,30", "杭州"), mode)


def test_ambiguous_place_and_unknown_tool(monkeypatch):
    c = _Amap("fixture")
    c.schemas = {}
    with pytest.raises(MapError):
        c.call("unlisted")
    monkeypatch.setattr(c, "call", lambda *a, **kw: [{"location": "120,30"}, {"location": "121,31"}])
    with pytest.raises(MapError, match="唯一"):
        c.locate("公园", "杭州")


def test_stream_wrong_id_skipped():
    stream = io.BytesIO(b'data: {"id":1}\n\ndata: {"id":2,"result":{}}\n\n')
    stream.headers = Message()
    stream.headers["Content-Type"] = "text/event-stream"
    assert _read_reply(stream, 2)["id"] == 2
