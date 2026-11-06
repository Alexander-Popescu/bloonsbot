"""The v2 planner's static horizon H (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §2; INTERFACES §2).

    H = min(t + horizon_max, max(t + 2 x payout, t + horizon_ticks, T_blimp))

* ``horizon_ticks`` (593): the pro p50 gap between a pro's consecutive decision episodes, ``payout_ticks`` (360):
  the income period, ``horizon_max_ticks`` (4800): ``econ.horizon_max_ticks``; all read from
  ``bloonsim/decision/plan_timing.json`` (its ``note`` cites the sources), never a literal here. A behaviour's
  ``plan.horizon_ticks`` / ``plan.payout_ticks`` / ``plan.horizon_max_ticks`` override the file.
* ``T_blimp`` applies when a MOAB-class bloon is alive on either field, queued in either side's send queue, still
  to spawn from a natural wave, or in flight on the network (a ``sent_wave``): the kill finder's horizon rule
  (``KillFinder.horizon_end`` -> ``analysis.coverage.rush_tail_s``): the last spawn + the slowest crossing of the
  MOAB-class bloons' trees x (1 + ``CROSS_MARGIN_FRAC`` 0.10) + ``CROSS_MARGIN_S`` 2 s. ``horizon_end`` needs a
  RushPlan and a KillFinder, so the rule is recomputed here from the same pieces (``coverage.cross_s`` /
  ``bloon_tree`` / ``sent_route_length`` and the field's round), per side, over what that side's field holds.
* ``T_clear`` (both fields clear) is read in the fork (forks.py), not here.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

#: plan_timing.json (A4; schema ``plan_timing/1``)
TIMING_FILE = Path(__file__).resolve().parent.parent / "plan_timing.json"
_TIMING: dict[str, Any] | None = None

#: the keys a behaviour may override (``plan.<key>``)
OVERRIDABLE = ("horizon_ticks", "payout_ticks", "horizon_max_ticks", "churn_ticks", "decision_period_ticks")


def load_timing(path: Path | str | None = None) -> dict[str, Any]:
    """``plan_timing.json`` (cached for the default path)."""
    global _TIMING
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    if _TIMING is None:
        _TIMING = json.loads(TIMING_FILE.read_text(encoding="utf-8"))
    return _TIMING


def timing_knobs(knobs: Any = None) -> dict[str, Any]:
    """The timing values: plan_timing.json, overridden by ``knobs``: a mapping of the file's keys (``horizon_ticks``
    or ``plan.horizon_ticks``), or a behaviour (anything with ``.get``: its ``plan.<key>`` params)."""
    out = dict(load_timing())
    if knobs is None:
        return out
    if isinstance(knobs, Mapping):
        for k, v in knobs.items():
            key = str(k)[5:] if str(k).startswith("plan.") else str(k)
            if v is not None:
                out[key] = v
        return out
    get = getattr(knobs, "get", None)
    if get is None:
        return out
    for k in OVERRIDABLE:
        try:
            v = get(f"plan.{k}", None)
        except Exception:  # noqa: BLE001 - a stub behaviour
            v = None
        if v is not None:
            out[k] = v
    return out


# ---- MOAB-class detection -------------------------------------------------------------------------------------

def is_moab_name(gd: Any, name: str) -> bool:
    """A MOAB-class bloon type: the engine's ``is_moab`` flag (``engine.bloons.tables``), else the names of
    ``econ.MOAB_CLASS`` (MOAB / BFB / ZOMG / DDT)."""
    from bloonsim.decision.econ import MOAB_CLASS

    n = str(name)
    if n.endswith(".bloon"):
        n = n[:-6]
    if gd is not None:
        try:
            from bloonsim.engine.bloons import tables

            t = tables(gd)
            i = t.index.get(n)
            if i is not None:
                return bool(t.is_moab[i])
        except Exception:  # noqa: BLE001 - no game data tables: the name rule
            pass
    up = n.upper()
    return any(m in up for m in MOAB_CLASS)


def _send_bloon(gd: Any, bloonset: str) -> str:
    try:
        return str(gd.send(bloonset).bloon)
    except Exception:  # noqa: BLE001 - unknown set / no game data: the set name carries the type
        return str(bloonset)


def _bloon_name(gd: Any, type_idx: int) -> str:
    return str(gd.bloon_order[int(type_idx)])


def _field_moabs(state: Any, gd: Any, side: int) -> Iterable[tuple[str, str, Any]]:
    """(source, bloon type, item) of every MOAB-class bloon on / toward ``side``'s field: ``alive`` (the bloon
    table's index), ``queue`` / ``natural`` (a WaveRuntime with bloons left), ``network`` (a NetMessage)."""
    sd = state.sides[side]
    bl = sd.bloons
    for i in range(int(getattr(bl, "n", 0))):
        if bool(bl.alive[i]):
            name = _bloon_name(gd, bl.type_idx[i])
            if is_moab_name(gd, name):
                yield "alive", name, i
    sp = sd.spawner
    for w in getattr(sp, "send_queue", ()):
        if int(w.remaining_count) > 0 and is_moab_name(gd, w.bloon):
            yield "queue", str(w.bloon), w
    for w in getattr(sp, "natural_waves", ()):
        if int(w.remaining_count) > 0 and is_moab_name(gd, w.bloon):
            yield "natural", str(w.bloon), w
    for m in getattr(state, "network", ()):
        # a sent wave of the OTHER player lands on this field
        if getattr(m, "kind", "") == "sent_wave" and int(getattr(m, "sender", -1)) == 1 - side:
            name = _send_bloon(gd, m.payload.get("bloonset", ""))
            if is_moab_name(gd, name):
                yield "network", name, m


def blimp_on_field(state: Any, gd: Any) -> bool:
    """A MOAB-class bloon alive on either field, queued (send queue / a natural wave still spawning) or in flight
    on the network toward either field."""
    for side in range(len(state.sides)):
        for _ in _field_moabs(state, gd, side):
            return True
    return False


# ---- T_blimp ---------------------------------------------------------------------------------------------------

def _routes(state: Any, gd: Any, side: int) -> dict[int, Any]:
    from bloonsim.engine.paths import side_routes

    sd = state.sides[side]
    unk = state.config.unknowns
    return side_routes(gd, sd.map_name, sd.map_side, unk.link_flag_underground_bit,
                       underground_span=unk.underground_span)


def _tree_cross_s(gd: Any, bloon: str, dist: float, rnd: int) -> float:
    """``coverage.rush_cross_s`` for one bloon type: the slowest crossing of ``dist`` px over its tree."""
    from bloonsim.analysis.coverage import bloon_tree, cross_s

    try:
        types = bloon_tree(gd, bloon)
    except Exception:  # noqa: BLE001 - a type outside the tree tables
        types = (bloon,)
    return max((cross_s(gd, t, dist, rnd) for t in types), default=0.0)


def _tail_s(cross: float) -> float:
    """The kill finder's margin on a crossing (``coverage.rush_tail_s`` without its ``sim_s`` floor: the floor of
    the plan's horizon is ``horizon_ticks``)."""
    from bloonsim.analysis.coverage import CROSS_MARGIN_FRAC, CROSS_MARGIN_S

    return float(cross) * (1.0 + CROSS_MARGIN_FRAC) + CROSS_MARGIN_S


def blimp_end_tick(state: Any, gd: Any, tick: int) -> int | None:
    """``T_blimp``: the latest tick a MOAB-class bloon on / toward either field is still crossing it (the last
    spawn + the slowest crossing x 1.1 + 2 s, per side); None without one."""
    from bloonsim.analysis.coverage import sent_route_length
    from bloonsim.constants import DT

    now_s = float(getattr(state, "time", int(tick) * float(DT)))
    best: int | None = None
    for side in range(len(state.sides)):
        items = list(_field_moabs(state, gd, side))
        if not items:
            continue
        sd = state.sides[side]
        rnd = max(1, int(sd.round.round))
        routes = _routes(state, gd, side)
        sent_len = float(sent_route_length(gd, state, side))
        nat_len = max((float(r.length) for r in routes.values()), default=sent_len)
        # the send queue drains back to back from the head: a queued wave's last spawn is the sum of the spans
        # of the waves up to it; network waves join the queue's tail on delivery
        q_end = 0.0
        q_last: dict[int, float] = {}
        for w in sd.spawner.send_queue:
            q_end += max(0.0, -float(w.timer)) + max(0, int(w.remaining_count)) * float(w.interval)
            q_last[id(w)] = q_end
        net_end = q_end
        tails: list[float] = []  # seconds from now
        for src, name, item in items:
            if src == "alive":
                r = routes.get(int(sd.bloons.route[item]))
                length = float(r.length) if r is not None else sent_len
                dist = max(0.0, length - float(sd.bloons.distance[item]))
                tails.append(_tail_s(_tree_cross_s(gd, name, dist, rnd)))
            elif src == "queue":
                tails.append(q_last[id(item)] + _tail_s(_tree_cross_s(gd, name, sent_len, rnd)))
            elif src == "natural":
                spawn = max(0.0, -float(item.timer)) + max(0, int(item.remaining_count)) * float(item.interval)
                tails.append(spawn + _tail_s(_tree_cross_s(gd, name, nat_len, rnd)))
            else:  # network
                try:
                    s = gd.send(item.payload.get("bloonset", ""))
                    span = int(s.quantity) * float(s.interval)
                except Exception:  # noqa: BLE001
                    span = 0.0
                net_end = max(net_end, float(item.deliver_at) - now_s) + span
                tails.append(net_end + _tail_s(_tree_cross_s(gd, name, sent_len, rnd)))
        if tails:
            t = max(tails)
            if math.isfinite(t):
                end = int(tick) + int(math.ceil(t / float(DT)))
                best = end if best is None else max(best, end)
    return best


def horizon(state: Any, me: int, gd: Any, tick: int, *, knobs: Any = None) -> int:
    """The absolute static horizon tick H (spec §2): ``min(t + horizon_max, max(t + 2 x payout, t + horizon_ticks,
    T_blimp))``; ``T_blimp`` only when :func:`blimp_on_field`. ``me`` is part of the contract (the horizon is the
    same for both sides: either field's blimp extends it)."""
    k = timing_knobs(knobs)
    t = int(tick)
    floor = max(t + 2 * int(k["payout_ticks"]), t + int(k["horizon_ticks"]))
    h = floor
    if state is not None and blimp_on_field(state, gd):
        tb = blimp_end_tick(state, gd, t)
        if tb is not None:
            h = max(h, int(tb))
    return min(t + int(k["horizon_max_ticks"]), int(h))


__all__ = ["OVERRIDABLE", "TIMING_FILE", "blimp_end_tick", "blimp_on_field", "horizon", "is_moab_name",
           "load_timing", "timing_knobs"]
