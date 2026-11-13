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

import copy
import dataclasses
import enum
import hashlib
import pickle
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable

import numpy as np

from bloonsim.match.events import EventLog

if TYPE_CHECKING:
    from bloonsim.match.state import MatchState

_MAGIC = b"BLOONSIM-STATE-1\n"


def clone_state(state: "MatchState", *, drop_events: bool = False) -> "MatchState":
    """Independent deep copy (the pickle round trip), except that the append-only logs of frozen records
    (``events`` and ``action_results``) and the frozen ``config`` are shared, not copied: the clone gets new lists
    holding the same immutable ``Event``/``ActionResult`` objects. [perf] These logs grow all match long and were
    ~90% of the clone time; the result is digest-identical to :func:`clone_state_pickle`.

    ``drop_events=True`` (lighter what-if forks): the clone starts with an empty event log (same ``keep_all``). The
    history never changes the future, so stepping it gives the same states, digest-identical except the log
    (``state_digest(..., events=False)``).

    Never mutates ``state``: the placeholders go on a shallow copy, which is what gets pickled, so a thread reading
    the original meanwhile (``fast.bridge.state_pack`` on a shared belief state, e10_match11) always sees its real
    ``config`` / ``events`` / ``action_results``."""
    events, results, config = state.events, state.action_results, state.config
    shell = copy.copy(state)
    shell.events, shell.action_results, shell.config = _EMPTY_LOG, _EMPTY_LIST, _CONFIG_PLACEHOLDER
    c = pickle.loads(pickle.dumps(shell, pickle.HIGHEST_PROTOCOL))
    c.events = type(events)(events=[] if drop_events else list(events.events), keep_all=events.keep_all)
    c.action_results = list(results)
    c.config = config
    return c


def clone_state_pickle(state: "MatchState") -> "MatchState":
    """The reference clone: a full pickle round trip."""
    return pickle.loads(pickle.dumps(state, pickle.HIGHEST_PROTOCOL))


_EMPTY_LIST: list = []
_EMPTY_LOG = EventLog()
_CONFIG_PLACEHOLDER: Any = None


def _default_of(f: "dataclasses.Field") -> Any:
    """A field's default value (its ``default_factory()`` when it has one)."""
    if f.default is dataclasses.MISSING and f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
        return f.default_factory()  # type: ignore[misc]
    return f.default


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
            dg = f.metadata.get("digest", True)
            if dg is not True:
                if dg is False:
                    continue  # [perf] e.g. MatchConfig.core: how to compute, not what
                if dg == "unless_default" and getattr(obj, f.name) == _default_of(f):
                    continue  # [hooks] e.g. SideState.target_exclude_types: digested only when set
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


def state_digest(state: "MatchState", *, events: bool = True) -> str:
    """sha256 of the canonical walk. ``events=False`` digests the state as if its event log were empty (the
    history does not change the future: a memo key for what-ifs). Never mutates ``state``."""
    h = hashlib.sha256()
    if events or not state.events.events:
        _walk(state, h.update)
        return h.hexdigest()
    out = h.update
    empty = type(state.events)(events=[], keep_all=state.events.keep_all)
    out(b"D" + type(state).__qualname__.encode() + b"{")  # the dataclass branch of _walk, events swapped
    for f in dataclasses.fields(state):
        v = empty if f.name == "events" else getattr(state, f.name)
        dg = f.metadata.get("digest", True)
        if dg is False or (dg == "unless_default" and v == f.default):
            continue
        out(f.name.encode() + b"=")
        _walk(v, out)
    out(b"}")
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
