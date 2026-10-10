"""Lenient JSON loader for game files.  [WS1]

The game's JSON contains ``//`` line comments, ``/* */`` blocks and trailing commas (research/towers/
_schema_group_a.md §1). Duplicate keys: last value wins (MonkeySub/MonkeySubPulse.weapon), as Python does.
Comment stripping must respect string literals (URLs, sprite paths).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def loads(text: str) -> Any:
    """Parse lenient JSON text into Python objects (dict/list/str/int/float/bool/None)."""
    raise NotImplementedError("WS1: strip comments/trailing commas outside strings, then json.loads")


def load(path: str | Path) -> Any:
    """Read and parse one file (UTF-8; tolerate a BOM)."""
    raise NotImplementedError("WS1")
