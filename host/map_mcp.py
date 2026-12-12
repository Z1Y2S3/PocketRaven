"""One authorized map query, with credentials and coordinates bound to a single provider."""

import html
import http.client
import json
import math
import os
import re
import time
from typing import ClassVar
from urllib.parse import urlencode

MODES = {"walking": "步行", "driving": "驾车", "transit": "公交"}
MAX_BYTES = 1_000_000
UNAVAILABLE = "地图暂不可用，请检查网络、密钥和所选服务的权限。"


class MapError(ValueError):
    """Only these messages are safe to return to the client."""


def _read_reply(response, request_id):
    if response.headers.get_content_type() != "text/event-stream":
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise MapError(UNAVAILABLE)
        return json.loads(raw)
    # An SSE stream can stay open after the requested JSON-RPC response.
    remaining = MAX_BYTES
    event = []
    while remaining > 0:
        line = response.readline(remaining)
        if not line:
            break
        remaining -= len(line)
        if line.startswith(b"data:"):
            event.append(line[5:].strip())
        elif not line.strip() and event:
            reply = json.loads(b"\n".join(event))
            if reply.get("id") == request_id:
                return reply
            event.clear()
    raise MapError(UNAVAILABLE)


def _coordinates(lat, lng):
    if (
        type(lat) not in (int, float)
        or type(lng) not in (int, float)
        or not -90 <= lat <= 90
        or not -180 <= lng <= 180
    ):
        raise MapError("位置无法识别，请手动填写城市和地标。")
    return f"{lat:.6f},{lng:.6f}"


class _MapClient:
    def __init__(self, key):
        self.key = key
        self.deadline = time.monotonic() + 25
        self.headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        self.counter = 0

    def _connect(self, host):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise MapError("地图查询超时，请稍后重试。")
        return http.client.HTTPSConnection(host, timeout=min(remaining, 8))

    def rpc(self, method, params):
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if method != "notifications/initialized":
            self.counter += 1
            packet["id"] = self.counter
        conn = self._connect(self.host)
        try:
            conn.request(
                "POST", "/mcp?" + urlencode({self.key_param: self.key}), json.dumps(packet), self.headers
            )
            response = conn.getresponse()
            if response.status not in (200, 202, 204):
                raise MapError(UNAVAILABLE)
            if "id" not in packet:
                return
            if method == "initialize" and response.getheader("Mcp-Session-Id"):
                self.headers["Mcp-Session-Id"] = response.getheader("Mcp-Session-Id")
            reply = _read_reply(response, self.counter)
            if reply.get("id") != self.counter or "error" in reply:
                raise MapError(UNAVAILABLE)
            return reply["result"]
        finally:
            conn.close()

    def initialize(self):
        info = self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pocket-raven", "version": "1.0"},
            },
        )
        self.headers["MCP-Protocol-Version"] = info["protocolVersion"]
        self.rpc("notifications/initialized", {})
        tools = self.rpc("tools/list", {})["tools"]
        self.schemas = {t["name"]: t["inputSchema"]["properties"] for t in tools if t["name"] in self.tools}

    def call(self, name, **arguments):
        if name not in self.tools or name not in self.schemas:
            raise MapError("当前地图服务未提供所需的查询工具。")
        if not arguments.keys() <= self.schemas[name].keys():
            raise MapError("所选地图工具参数已变化，请更新适配器。")
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise MapError("地图查询失败，请核对地点、城市和服务权限。")
        data = result.get("structuredContent")
        if data is None:
            data = json.loads(result["content"][0]["text"])
        if isinstance(data, dict):
            return data.get("result", data)
        return data

    def label(self, text):
        if not isinstance(text, str):
            return ""
        text = re.sub(r"<[^>]*>", "", html.unescape(text))
        if self.key in text or re.search(r"https?://|[-+]?\d{1,3}\.\d{4,}|\d+\.\d+\s*[,，]\s*[-+]?\d", text):
            return ""
        return " ".join(text.split())[:100]

    def nearby(self, origin, kind):
        args = {self.keyword: "美食" if kind == "food" else "旅游景点", "location": origin}
        radius = self.schemas.get(self.search_tool, {}).get("radius")
        if radius:
            args["radius"] = "1500" if radius.get("type") == "string" else 1500
        places = self.call(self.search_tool, **args)
        if isinstance(places, dict):
            places = places.get("results", places.get("pois", []))
        lines = []
        for place in places:
            name, address = self.label(place.get("name")), self.label(place.get("address"))
            if name:
                lines.append(name + (" · " + address if address else ""))
            if len(lines) == 3:
                break
        return "\n".join(lines) if lines else "附近暂未找到合适的地点，可以换一个地标。"

    def describe(self, routes, mode):
        if not routes:
            raise MapError("未找到可用路线，请换一种出行方式。")
        route = routes[0]
        meters, seconds = float(route["distance"]), float(route["duration"])
        if not 0 <= meters < 50_000_000 or not 0 <= seconds < 31_536_000:
            raise MapError("未能核实路线距离和时间。")
        distance = f"{meters:.0f} 米" if meters < 1000 else f"{meters / 1000:.1f} 公里"
        lines = [f"{MODES[mode]}约 {distance}，预计 {math.ceil(seconds / 60)} 分钟。"]
        for step in route.get("steps", []):
            for part in step if isinstance(step, list) else [step]:
                if isinstance(part, dict):
                    part = part.get("instruction") or part.get("instructions")
                instruction = self.label(part)
                if instruction:
                    lines.append(instruction)
                if len(lines) == 7:
                    return "\n".join(lines) + "\n后续路段请查看地图导航。"
        return "\n".join(lines)

    def convert(self, host, path, params):
        conn = self._connect(host)
        try:
            conn.request("GET", path + "?" + urlencode(params))
            response = conn.getresponse()
            if response.status == 200:
                return json.loads(response.read(4096))
        finally:
            conn.close()
        raise MapError("坐标转换失败，请手动填写起点，或检查坐标转换权限。")


class _Baidu(_MapClient):
    host = "mcp.map.baidu.com"
    key_param = "ak"
    keyword = "query"
    search_tool = "map_search_places"
    tools: ClassVar[set[str]] = {"map_geocode", search_tool, "map_directions"}

    def gps(self, position):
        # Baidu geoconv v2 model 2 accepts GPS longitude first. MCP expects BD09LL latitude first.
        lat, lng = position["latitude"], position["longitude"]
        data = self.convert(
            "api.map.baidu.com",
            "/geoconv/v2/",
            {"model": 2, "coords": f"{lng:.6f},{lat:.6f}", "ak": self.key},
        )
        if data.get("status") != 0 or not data.get("result"):
            raise MapError("百度坐标转换不可用，请手动填写起点，或检查 AK 的坐标转换权限。")
        point = data["result"][0]
        return _coordinates(point["y"], point["x"])

    def locate(self, place, city):
        if isinstance(place, dict):
            return self.gps(place)
        args = {"address": place}
        if city and "city" in self.schemas.get("map_geocode", {}):
            args["city"] = city
        elif city and city not in place:
            args["address"] = city + place
        result = self.call("map_geocode", **args)
        if not result or not result.get("location"):
            raise MapError("未能确定地标，请补充城市和具体地址。")
        point = result["location"]
        return _coordinates(point["lat"], point["lng"])

    def route(self, origin, destination, mode):
        # The remote README uses 'model', while the open-source TypeScript schema uses 'mode'.
        fields = self.schemas.get("map_directions", {})
        key = "model" if "model" in fields else "mode"
        if key not in fields:
            raise MapError("当前地图服务暂无法选择出行方式。")
        data = self.call("map_directions", origin=origin, destination=destination, **{key: mode})
        routes = data.get("routes", [data]) if isinstance(data, dict) else data
        return self.describe(routes, mode)


class _Amap(_MapClient):
    host = "mcp.amap.com"
    key_param = "key"
    keyword = "keywords"
    search_tool = "maps_around_search"
    directions: ClassVar[dict[str, str]] = {
        "walking": "maps_direction_walking",
        "driving": "maps_direction_driving",
        "transit": "maps_direction_transit_integrated",
    }
    tools: ClassVar[set[str]] = {"maps_geo", search_tool, *directions.values()}

    @staticmethod
    def point(location):
        # AMap conversion and all its MCP tools use GCJ-02 longitude,latitude.
        lng, lat = map(float, location.split(","))
        _coordinates(lat, lng)
        return f"{lng:.6f},{lat:.6f}"

    def locate(self, place, city):
        if isinstance(place, dict):
            lat, lng = place["latitude"], place["longitude"]
            result = self.convert(
                "restapi.amap.com",
                "/v3/assistant/coordinate/convert",
                {"locations": f"{lng:.6f},{lat:.6f}", "coordsys": "gps", "output": "json", "key": self.key},
            )
            if str(result.get("status")) != "1" or not result.get("locations"):
                raise MapError("高德坐标转换不可用，请手动填写起点，或检查 Key 的坐标转换权限。")
            return self.point(result["locations"]), city
        args = {"address": place}
        if city and "city" in self.schemas.get("maps_geo", {}):
            args["city"] = city
        result = self.call("maps_geo", **args)
        if isinstance(result, dict):
            result = result.get("return", result.get("geocodes", [result]))
        if len(result) != 1 or not result[0].get("location"):
            raise MapError("未能唯一确定地标，请补充城市和具体地址。")
        resolved = result[0]
        return self.point(resolved["location"]), resolved.get("city") or city

    def nearby(self, origin, kind):
        return super().nearby(origin[0], kind)

    def route(self, origin, destination, mode):
        args = {"origin": origin[0], "destination": destination[0]}
        if mode == "transit":
            if not origin[1] or not destination[1]:
                raise MapError("公交查询需要城市，请填写出发城市并补充目的地所在城市。")
            args.update(city=origin[1], cityd=destination[1])
        data = self.call(self.directions[mode], **args)
        routes = data.get("transits" if mode == "transit" else "paths", [])
        if not routes:
            raise MapError("未找到可用路线，请换一种出行方式。")
        first = routes[0]
        if "duration" not in first:
            first["duration"] = first.get("cost", {}).get("duration")
        if mode == "transit" and not first.get("steps"):
            steps = []
            for segment in first.get("segments", []):
                lines = segment.get("bus", {}).get("buslines", [])
                if lines:
                    line = lines[0]
                    start = self.label(line.get("departure_stop", {}).get("name"))
                    end = self.label(line.get("arrival_stop", {}).get("name"))
                    name = self.label(line.get("name"))
                    if name and start and end:
                        steps.append(f"{start}上车，乘{name}至{end}。")
            first["steps"] = steps
        return self.describe(routes, mode)


def query_map(data):
    """The caller obtains single-use location consent before passing a GPS origin."""
    if not isinstance(data, dict):
        raise MapError("请填写有效的地图查询。")
    provider = data.get("provider")
    if provider == "amap":
        client_type, env, label = _Amap, "AMAP_MAP_KEY", "高德地图 Key"
    elif provider == "baidu":
        client_type, env, label = _Baidu, "BAIDU_MAP_AK", "百度地图 AK"
    else:
        raise MapError("请选择高德地图或百度地图。")
    key = data.get("ak") or os.environ.get(env, "")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key.strip()):
        raise MapError(f"请先配置{label}。")
    kind, mode = data.get("kind"), data.get("mode", "walking")
    if kind not in ("food", "fun", "route") or not isinstance(mode, str) or mode not in MODES:
        raise MapError("请选择周边查询或支持的出行方式。")
    origin, destination, city = data.get("origin"), data.get("destination", ""), data.get("city", "")
    for value in [city, destination] + ([] if isinstance(origin, dict) else [origin]):
        if not isinstance(value, str) or len(value) > 100 or not value.isprintable():
            raise MapError("请填写有效的地标或城市。")
    if (not isinstance(origin, dict) and not origin.strip()) or (kind == "route" and not destination.strip()):
        raise MapError("请补充起点或目的地。")
    if isinstance(origin, dict):
        _coordinates(origin.get("latitude"), origin.get("longitude"))
    try:
        client = client_type(key.strip())
        client.initialize()
        start = client.locate(origin, city)
        if kind == "route":
            answer = client.route(start, client.locate(destination, city), mode)
        else:
            answer = client.nearby(start, kind)
        return {"answer": answer}
    except MapError:
        raise
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        raise MapError(UNAVAILABLE) from None
