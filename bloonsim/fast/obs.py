"""Native observation path: ``build_observation`` on the live C++ state, without an export.  [D]

``Sim.observation`` (``bloonsim/cpp/full/fs_obs.cpp``) builds the same :class:`~bloonsim.match.observation.Observation`
the Python builder returns for the exported state, field by field (tests/fast/test_observation_native.py), directly
as the frozen dataclasses (no Python ``__init__`` runs). :meth:`bloonsim.fast.Rollout.observe` is the entry point::

    obs = rollout.observe(player, visibility, since_tick)   # native while the Rollout is native

This module registers the dataclasses with the extension once per process (:func:`ensure_registered`), packs a
``VisibilityConfig`` into the call's small tuple (:func:`vis_pack`, cached per object identity, never ``hash()``), and
copies the part of the event / action-result logs that is already in the Rollout's Python mirror (what the last export
wrote) since ``since_tick`` (:func:`mirror_parts`).

Switch: ``NATIVE_OBSERVATION`` (default True; ``BLOONSIM_NATIVE_OBS=0`` turns it off for the process).
"""

from __future__ import annotations

import dataclasses
import os
from typing import TYPE_CHECKING, Any

from bloonsim.fast import FallbackReason

if TYPE_CHECKING:
    from bloonsim.match.config import VisibilityConfig

#: default of the native observation path (Rollout.observe, the pool's match loop)
NATIVE_OBSERVATION = os.environ.get("BLOONSIM_NATIVE_OBS", "1").strip().lower() not in ("0", "false", "no", "off")

#: the VisibilityConfig fields in the order of the pack (fs_obs.cpp ``Vis``)
VIS_FIELDS = ("opponent_cash", "opponent_income", "opponent_lives", "opponent_power_state", "opponent_loadout",
              "opponent_send_queue", "opponent_towers", "opponent_tower_targeting", "opponent_bloons",
              "opponent_collectables", "bloon_health")

_REGISTERED: list[Any] = []  # [None] once registered, [FallbackReason] when the registration failed
_VIS_CACHE: dict[int, tuple[Any, tuple]] = {}


def ensure_registered() -> FallbackReason | None:
    """Register the Observation dataclasses with ``bloonsim._cfull`` (once); None on success, else why not."""
    if _REGISTERED:
        return _REGISTERED[0]
    from bloonsim import fast

    why = fast.extension_problem()
    if why is None and not hasattr(fast.lib, "obs_register"):
        why = FallbackReason("extension", "bloonsim._cfull has no obs_register (rebuild: tools/build_core.py)")
    if why is None:
        from bloonsim.match import observation as o
        from bloonsim.match.actions import ActionResult, RejectReason
        from bloonsim.match.events import Event, EventKind

        classes = {c.__name__: (c, tuple(f.name for f in dataclasses.fields(c)))
                   for c in (o.Observation, o.PlayerView, o.BoardView, o.TowerView, o.BloonView, o.CollectableView,
                             o.PowerView, o.SendView, o.SendOption, Event, ActionResult)}
        try:
            fast.lib.obs_register({"classes": classes, "EventKind": EventKind, "RejectReason": RejectReason})
        except (ValueError, TypeError) as e:
            why = FallbackReason("observation", f"obs_register refused the dataclasses: {e}")
    _REGISTERED.append(why)
    return why


def _code(v: Any) -> int:
    from bloonsim.match.config import Visibility

    return 1 if v is Visibility.HIDDEN else 2 if v is Visibility.NET_SYNCED else 0


def opponent_event_mask(vis: "VisibilityConfig") -> int:
    """Bit i set: an opponent-owned event of ``EventKind`` member i is visible (``observation._visible_events``)."""
    from bloonsim.match.config import Visibility
    from bloonsim.match.events import EventKind
    from bloonsim.match.observation import OPPONENT_EVENT_VISIBILITY

    mask = 0
    for i, k in enumerate(EventKind):
        field = OPPONENT_EVENT_VISIBILITY.get(k.value)
        if field is None:
            continue
        v = getattr(vis, field)
        if v is Visibility.HIDDEN:
            continue
        if v is Visibility.NET_SYNCED and field in ("opponent_cash", "opponent_income", "opponent_lives"):
            continue
        mask |= 1 << i
    return mask


def vis_pack(vis: "VisibilityConfig") -> tuple:
    """The visibility tuple of ``Sim.observation`` (cached per VisibilityConfig object; the object is kept alive)."""
    ent = _VIS_CACHE.get(id(vis))
    if ent is not None and ent[0] is vis:
        return ent[1]
    pack = tuple(_code(getattr(vis, f)) for f in VIS_FIELDS) + (opponent_event_mask(vis),)
    if len(_VIS_CACHE) > 256:
        _VIS_CACHE.clear()
    _VIS_CACHE[id(vis)] = (vis, pack)
    return pack


def mirror_parts(events: list, results: list, player: int, vis: "VisibilityConfig",
                 since_tick: int) -> tuple[tuple | None, tuple | None]:
    """The visible events / own action results of the Python mirror's logs since ``since_tick`` (copies, as
    ``build_observation`` makes them), or None when there are none."""
    ev = None
    if events and events[-1].tick >= since_tick:
        from types import SimpleNamespace

        from bloonsim.match.events import EventLog
        from bloonsim.match.observation import _visible_events

        ev = _visible_events(SimpleNamespace(events=EventLog(events=events)), player, vis, since_tick) or None
    res = None
    if results:
        from bloonsim.match.observation import _copy_result

        res = tuple(_copy_result(r) for r in results if r.player == player and r.tick >= since_tick) or None
    return ev, res


def mirror_sends(events: list, player: int, since_tick: int) -> tuple | None:
    """``Observation.own_field_sends`` input from the Python mirror's log: the opponent's SEND_STARTED events on
    ``player``'s field from ``since_tick - OWN_SEND_LOOKBACK_TICKS`` (``observation.own_send_starts``), or None."""
    if not events:
        return None
    from bloonsim.match.observation import own_send_starts

    return tuple(own_send_starts(events, player, since_tick)) or None
