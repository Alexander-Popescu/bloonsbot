"""[client] Which fields of a match are mirrors (ES §1.3), from ``MatchConfig.spectator`` / ``MatchConfig.local_slot``.

* lockstep (the default): both fields authoritative, the sim is its own host (``UnknownsConfig.host_slot``);
* spectator (``MatchConfig.spectator``, Battles TV): both fields mirrors;
* client (``MatchConfig.local_slot``, a private-match recording): the local field authoritative, the other a mirror;
  the client is the **guest** when its slot is not the host slot (session P: ``local_slot`` 1, the host slot 0's
  client scheduled every round; ``tests/trace_real/test_private_park_economy.py::
  test_guest_round_timers_are_the_host_messages``, ``tests/trace/test_client_mode.py``).
"""

from __future__ import annotations

from typing import Any


def local_slot(config: Any) -> int | None:
    return getattr(config, "local_slot", None)


def mirror_slot(config: Any) -> int | None:
    """The one mirror field of a client config, else None (lockstep: none; spectator: both, see :func:`is_mirror`)."""
    ls = local_slot(config)
    return None if ls is None else 1 - int(ls)


def is_mirror(config: Any, slot: int) -> bool:
    """Field ``slot`` is a mirror (``eSimulationType`` 1): a spectator's both fields, a client's other field."""
    if getattr(config, "spectator", False):
        return True
    return mirror_slot(config) == int(slot)


def is_local(config: Any, slot: int) -> bool:
    """Field ``slot`` is the recording client's own field (type 0) of a client config."""
    ls = local_slot(config)
    return ls is not None and int(ls) == int(slot)


def is_guest(config: Any, host_slot: int) -> bool:
    """A client config whose local slot is not the host's: round-start timers arrive as ``SHostStartingARound``."""
    ls = local_slot(config)
    return ls is not None and not getattr(config, "spectator", False) and int(ls) != int(host_slot)


def schedules_rounds(config: Any, host_slot: int) -> bool:
    """Whether the sim runs the host scheduler (fail-safe, +4.5 / +4.0 / +2.0 s, round seed, reseed at the start):
    lockstep and a host client; not a spectator, not a guest."""
    return not getattr(config, "spectator", False) and not is_guest(config, host_slot)
