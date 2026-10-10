"""Lenient JSON loader for game files.  [WS1]

The game's JSON contains ``//`` line comments, ``/* */`` blocks and trailing commas (research/towers/
_schema_group_a.md §1). Duplicate keys: last value wins (MonkeySub/MonkeySubPulse.weapon), as Python does.
Comment stripping must respect string literals (URLs, sprite paths).

Strategy: try strict ``json.loads`` first (almost every file is strict JSON); on failure, run one string-aware
pass that drops comments and trailing commas, then parse again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_BOM = "﻿"


def clean(text: str) -> str:
    """Remove ``//`` and ``/* */`` comments and trailing commas outside string literals."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                j = text.find("\n", i)
                i = n if j < 0 else j
                continue
            if nxt == "*":
                j = text.find("*/", i + 2)
                i = n if j < 0 else j + 2
                continue
        if c in "}]":
            # drop a trailing comma: the last significant char emitted so far
            k = len(out) - 1
            while k >= 0 and out[k] in " \t\r\n":
                k -= 1
            if k >= 0 and out[k] == ",":
                del out[k]
        out.append(c)
        i += 1
    return "".join(out)


def loads(text: str) -> Any:
    """Parse lenient JSON text into Python objects (dict/list/str/int/float/bool/None)."""
    if text.startswith(_BOM):
        text = text[1:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(clean(text))


def load(path: str | Path) -> Any:
    """Read and parse one file (UTF-8; tolerate a BOM)."""
    return loads(Path(path).read_bytes().decode("utf-8-sig"))
