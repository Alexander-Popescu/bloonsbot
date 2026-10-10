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

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.match.state import MatchState


def clone_state(state: "MatchState") -> "MatchState":
    raise NotImplementedError("WS5")


def state_digest(state: "MatchState") -> str:
    raise NotImplementedError("WS5")


def to_bytes(state: "MatchState") -> bytes:
    raise NotImplementedError("WS5")


def from_bytes(data: bytes) -> "MatchState":
    raise NotImplementedError("WS5")
