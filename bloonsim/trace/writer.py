"""Write ``.btrace`` files from Python (simulator export, tests). Same format as the C++ recorder."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any, Mapping

from bloonsim.trace import format as F


def encode_record(t: int, values: Mapping[str, Any]) -> bytes:
    """One record (header + payload) from a dict with every schema field (missing fields default to 0, or to
    :data:`format.FIELD_DEFAULTS`: NaN for the version-3 aim / cursor floats)."""
    s = F.SCHEMAS[t]
    if t in F.VARIABLE:
        values = dict(values)
        if t == F.R_TYPENAMES:
            values["count"] = len(values["names"])
        elif t == F.R_CLASS:
            values["name_len"] = len(values["name"].encode("utf-8"))
        elif t == F.R_SETUP:
            values["map_len"] = len(values.get("map", "").encode("utf-8"))
            for key in ("rules", "towers", "powers"):
                values[f"n_{key}"] = len(values.get(key, ()))
        else:
            values["len"] = len(values["text"].encode("utf-8"))
    vals = []
    dflt = F.FIELD_DEFAULTS.get(t, {})
    for name, code in zip(s.fields, _codes(s.fmt)):
        v = values.get(name, dflt.get(name, 0))
        if code == "s":
            v = bytes(v) if v else b""
        elif code in "fd":
            v = float(v)
        else:
            v = int(v)
        vals.append(v)
    payload = struct.pack(s.fmt, *vals)
    if t == F.R_TYPENAMES:
        for n in values["names"]:
            b = n.encode("utf-8")
            payload += struct.pack("<H", len(b)) + b
    elif t == F.R_CLASS:
        payload += values["name"].encode("utf-8")
    elif t == F.R_NOTE:
        payload += values["text"].encode("utf-8")
    elif t == F.R_SETUP:
        payload += values.get("map", "").encode("utf-8")
        for key in ("rules", "towers", "powers"):
            for n in values.get(key, ()):
                b = n.encode("utf-8")
                payload += struct.pack("<H", len(b)) + b
    return struct.pack("<HHI", t, 0, len(payload)) + payload


def _codes(fmt: str) -> list[str]:
    out, num = [], ""
    for ch in fmt.lstrip("<>=!@"):
        if ch.isdigit():
            num += ch
            continue
        out.append(ch)  # "8s" is one field
        num = ""
    return out


class TraceWriter:
    """``with TraceWriter(path, match={...}) as w: w.record(F.R_FRAME, {...}) ...``"""

    def __init__(self, path: str | Path, *, header_extra: Mapping[str, Any] | None = None,
                 chunk_bytes: int = 1 << 20, level: int = 1) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("wb")
        self._buf = bytearray()
        self.chunk_bytes = chunk_bytes
        self.level = level
        hdr = {"format": F.FORMAT_NAME, "version": F.VERSION, "game": "bloonsim", "every": 1,
               "frame_semantics": "end of tick n of one slot (sim state after step with state.tick == n + 1)",
               "records": F.header_records()}
        hdr.update(header_extra or {})
        js = json.dumps(hdr).encode("utf-8")
        self._fh.write(F.MAGIC + struct.pack("<I", len(js)) + js)

    def record(self, t: int, values: Mapping[str, Any]) -> None:
        self._buf += encode_record(t, values)
        if len(self._buf) >= self.chunk_bytes:
            self.flush()

    def records(self, recs: list[tuple[int, Mapping[str, Any]]]) -> None:
        for t, v in recs:
            self.record(t, v)

    def flush(self) -> None:
        if not self._buf:
            return
        comp = zlib.compress(bytes(self._buf), self.level)
        self._fh.write(F.CHUNK_MAGIC + struct.pack("<II", len(self._buf), len(comp)) + comp)
        self._buf.clear()

    def close(self) -> None:
        if self._fh.closed:
            return
        self.flush()
        self._fh.close()

    def __enter__(self) -> "TraceWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
