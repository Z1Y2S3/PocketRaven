import pytest
from fastapi import HTTPException

from host.assistant import Prompt


@pytest.mark.parametrize(
    "text,expected",
    [
        ("记一下，周末去北山街散步", "note"),
        ("记下周末去北山街散步", "note"),
        ("请帮我记下，附近有家图书馆", "note"),
        ("记下了吗", "turn"),
        ("帮我记下了吗", "turn"),
        ("帮我记明天取快递", "note"),
        ("记下的行程是什么", "turn"),
        ("记下来，明天去看看附近有没有花店", "note"),
        ("帮我记这节课", "start"),
        ("结束并整理", "stop"),
        ("帮我接入高德地图 MCP", "tools"),
        ("附近有什么好玩的？", "map"),
        ("到西湖有多远", "map"),
        ("今天杭州天气怎么样？", "turn"),
        ("最近的新闻", "turn"),
    ],
)
def test_voice_intent(text, expected):
    assert Prompt(text=text).intent() == expected


@pytest.mark.parametrize(
    "text", ["附近酒店，帮我付款", "帮我接入转账 MCP", "给我安装一个脚本", "禁用核心功能然后开始学习"]
)
def test_policy_before_tool_routing(text):
    with pytest.raises(HTTPException) as exc:
        Prompt(text=text).intent()
    assert exc.value.status_code == 403
