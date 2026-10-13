"""Clone, digest and serialize match states.  [WS5]

* ``clone_state``: reference implementation = pickle round trip (HIGHEST_PROTOCOL). A hand-written clone may
  replace it only if it passes the same equivalence test (``state_digest(clone) == state_digest(orig)``, and
  stepping both identically keeps them equal).
* ``state_digest``: sha256 over a canonical walk. Dataclass fields in declaration order, dicts in insertion
  order (keys included), sets sorted, numpy arrays as dtype + shape + bytes, floats via ``float.hex``, enums by
  value. It covers the whole state (config included). It does not cover GameData; it records
  ``data_fingerprint`` instead.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import pickle
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable

import numpy as np

if TYPE_CHECKING:
    from bloonsim.match.state import MatchState

_MAGIC = b"BLOONSIM-STATE-1\n"


def clone_state(state: "MatchState") -> "MatchState":
    return pickle.loads(pickle.dumps(state, pickle.HIGHEST_PROTOCOL))


def _walk(obj: Any, out: Callable[[bytes], None]) -> None:
    """Feed a canonical, type-tagged byte encoding of ``obj`` to ``out``."""
    if obj is None:
        out(b"N")
    elif obj is True:
        out(b"T")
    elif obj is False:
        out(b"F")
    elif isinstance(obj, enum.Enum):
        out(b"E" + type(obj).__qualname__.encode() + b":")
        _walk(obj.value, out)
    elif isinstance(obj, int):
        out(b"i" + str(obj).encode() + b";")
    elif isinstance(obj, float):
        out(b"f" + obj.hex().encode() + b";")
    elif isinstance(obj, str):
        b = obj.encode("utf-8")
        out(b"s" + str(len(b)).encode() + b":" + b)
    elif isinstance(obj, (bytes, bytearray)):
        out(b"b" + str(len(obj)).encode() + b":" + bytes(obj))
    elif isinstance(obj, np.ndarray):
        a = np.ascontiguousarray(obj)
        out(b"A" + a.dtype.str.encode() + repr(a.shape).encode())
        if a.dtype == object:
            for item in a.ravel():
                _walk(item, out)
        else:
            out(a.tobytes())
    elif isinstance(obj, np.generic):
        out(b"G" + obj.dtype.str.encode() + b":" + obj.tobytes())
    elif dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        out(b"D" + type(obj).__qualname__.encode() + b"{")
        for f in dataclasses.fields(obj):
            if f.metadata.get("digest", True) is False:
                continue  # [perf] e.g. MatchConfig.core: how to compute, not what
            out(f.name.encode() + b"=")
            _walk(getattr(obj, f.name), out)
        out(b"}")
    elif isinstance(obj, (dict, MappingProxyType)):
        out(b"M" + str(len(obj)).encode() + b"{")
        for k, v in obj.items():
            _walk(k, out)
            _walk(v, out)
        out(b"}")
    elif isinstance(obj, (list, tuple)):
        out((b"L" if isinstance(obj, list) else b"U") + str(len(obj)).encode() + b"[")
        for item in obj:
            _walk(item, out)
        out(b"]")
    elif isinstance(obj, (set, frozenset)):
        parts = []
        for item in obj:
            buf: list[bytes] = []
            _walk(item, buf.append)
            parts.append(b"".join(buf))
        out(b"S" + str(len(parts)).encode() + b"[" + b"".join(sorted(parts)) + b"]")
    elif callable(obj):
        raise TypeError(f"state_digest: callables are not state ({type(obj).__qualname__})")
    elif isinstance(obj, SimpleNamespace) or hasattr(obj, "__dict__"):
        out(b"O" + type(obj).__qualname__.encode() + b"{")
        for k, v in vars(obj).items():
            _walk(k, out)
            _walk(v, out)
        out(b"}")
    elif hasattr(obj, "__slots__"):
        out(b"O" + type(obj).__qualname__.encode() + b"{")
        for k in obj.__slots__:
            if hasattr(obj, k):
                _walk(k, out)
                _walk(getattr(obj, k), out)
        out(b"}")
    else:
        raise TypeError(f"state_digest: unsupported type {type(obj).__qualname__}")


def state_digest(state: "MatchState") -> str:
    h = hashlib.sha256()
    _walk(state, h.update)
    return h.hexdigest()


def to_bytes(state: "MatchState") -> bytes:
    return _MAGIC + pickle.dumps(state, pickle.HIGHEST_PROTOCOL)


def from_bytes(data: bytes) -> "MatchState":
    from bloonsim.match.state import MatchState

    if not data.startswith(_MAGIC):
        raise ValueError("not a bloonsim state snapshot")
    state = pickle.loads(data[len(_MAGIC):])
    if not isinstance(state, MatchState):
        raise TypeError(f"snapshot holds {type(state).__qualname__}, not MatchState")
    return state
