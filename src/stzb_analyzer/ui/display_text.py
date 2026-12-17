"""显示层文案压缩：位置前缀与长战法名。

只影响界面渲染，不改数据库、不改抓取结果：
- `strip_positions` 去掉「大营: / 中军: / 前锋:」与「【大营】」这类位置字样；
- `short_skill` 把战法名截到前两个字（一骑当千 → 一骑）。
"""
from __future__ import annotations

import re
from typing import Any

POSITION_WORDS = ("大营", "中军", "前锋")

_BRACKET = re.compile(r"[【\[]\s*(?:大营|中军|前锋)\s*[】\]]\s*")
_PREFIX = re.compile(r"(?:大营|中军|前锋)\s*[:：]\s*")
_SPACES = re.compile(r"\s{2,}")


def has_position(text: str) -> bool:
    return any(word in text for word in POSITION_WORDS)


def strip_positions(text: Any) -> str:
    """「大营:曹操 + 中军:荀彧 + 前锋:张辽」→「曹操 + 荀彧 + 张辽」。"""
    if text is None:
        return ""
    out = str(text)
    if not has_position(out):
        return out
    out = _BRACKET.sub("", out)
    out = _PREFIX.sub("", out)
    out = _SPACES.sub(" ", out).strip()
    return out


def short_skill(name: Any, width: int = 2) -> str:
    """战法名只保留前两个字：一骑当千 → 一骑，战必断金 → 战必。"""
    text = str(name or "").strip()
    if not text:
        return ""
    return text[:width] if len(text) > width else text
