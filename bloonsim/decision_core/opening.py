"""The opening of :class:`~.rules.RuleCoreV2` (rule R0): Red Hot Spikes near the end of the track (from a random
round-1 tick, due until the end of round 2), then the pro line's first purchases for this map and loadout
(``loadout/plans/pro/<map>/<loadout key>.json``, the ``build`` steps with ``min_round`` <= 2, read as data), each step
taken as soon as it is affordable.

:func:`opening_plan` is the static step list of a (map, loadout); :func:`opening_steps` binds the steps not yet done
to the current state as ``(Action, cost)`` rows, in order:

* ``power``: ``ActivatePower(TrackPower_RedHotSpikes, x, y)`` at the core's route fraction (default the spot
  ``lab.answers`` builds the spikes power row at: ``opponent.instant.track_point`` at ``RHS_FRACTION`` of our sent
  route); rounds 1-2 only, done once the power has a use spent (or when we do not hold it);
* ``place``: the line's recorded position on its recorded side (mirrored to ours by ``maps_ai.placement._mirror``),
  else the farm spot (an eco tower) / the pro spot / the coverage spot; the k-th place step of a type is done when k
  towers of the type stand;
* ``upgrade``: the line's ref is the k-th placed tower of its type (by id); done when its tier on the path reaches
  the count of the ref's upgrade steps on that path so far. An upgrade whose tower is not standing yet stops the list
  (the next decision binds it).

A map / loadout without a pro line opens with the spikes and the first farm at the farm spot (when the loadout has an
eco tower). Pure functions of the state (never mutated).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

#: the line steps of these rounds are the opening (round 3 finishes what is left)
OPENING_ROUNDS = 2


@dataclass(frozen=True)
class OpeningStep:
    """One opening step: ``kind`` power / place / upgrade; ``tower`` the type (an upgrade: its ref's type); ``ref``
    the line's tower ref; ``nth`` the ref's placement ordinal among the type's place steps (1-based); ``path`` /
    ``tier`` an upgrade's path and the tier it reaches; ``x`` / ``y`` / ``side`` a recorded position."""

    kind: str
    tower: str = ""
    ref: str = ""
    nth: int = 0
    path: int = 0
    tier: int = 0
    x: float | None = None
    y: float | None = None
    side: str | None = None
    min_round: int = 1

    @property
    def label(self) -> str:
        if self.kind == "power":
            return "spikes"
        if self.kind == "place":
            return f"place {self.tower}#{self.nth}"
        return f"up {self.tower}#{self.nth}.{self.path}->{self.tier}"


def _main_loadout(loadout: Sequence[str]) -> tuple[str, ...]:
    from bloonsim.economy.sells import ECO_TOWERS

    lt = tuple(str(t) for t in loadout)
    lottery = lt[3] if len(lt) > 3 and lt[3] not in ECO_TOWERS else ""
    return tuple(t for t in lt if t != lottery)


@lru_cache(maxsize=None)
def _pro_build(map_name: str, key: str) -> tuple[dict, ...]:
    from bloonsim.loadout.lines import PLANS_DIR

    p = PLANS_DIR / "pro" / str(map_name) / f"{key}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple(dict(s) for s in d.get("build") or ())


def _farm_type(loadout: Sequence[str]) -> str | None:
    from bloonsim.economy.sells import ECO_TOWERS

    lt = [str(t) for t in loadout]
    if "BananaFarm" in lt:
        return "BananaFarm"
    return next((t for t in lt if t in ECO_TOWERS), None)


def opening_plan(map_name: str, loadout: Sequence[str], *, rounds: int = OPENING_ROUNDS) -> tuple[OpeningStep, ...]:
    """The opening's steps (module docstring): the spikes, then the pro line's place / upgrade steps of rounds 1 to
    ``rounds`` (no line: the first farm)."""
    from bloonsim.loadout.loadouts import loadout_key

    main = _main_loadout(loadout)
    out: list[OpeningStep] = [OpeningStep(kind="power", min_round=1)]
    build = _pro_build(str(map_name), loadout_key(main)) if main else ()
    refs: dict[str, tuple[str, int]] = {}
    placed: dict[str, int] = {}
    ups: dict[tuple[str, int], int] = {}
    for s in build:
        kind = str(s.get("kind") or "")
        if int(s.get("min_round") or 0) > int(rounds):
            break  # the line is in purchase order: the opening ends at the first later step
        if kind == "place" and s.get("tower"):
            t = str(s["tower"])
            if t not in main:
                continue
            placed[t] = placed.get(t, 0) + 1
            refs[str(s.get("ref") or "")] = (t, placed[t])
            pos = s.get("position")
            out.append(OpeningStep(kind="place", tower=t, ref=str(s.get("ref") or ""), nth=placed[t],
                                   x=None if not pos else float(pos[0]), y=None if not pos else float(pos[1]),
                                   side=s.get("position_side"), min_round=int(s.get("min_round") or 1)))
        elif kind == "upgrade":
            ref = str(s.get("ref") or "")
            if ref not in refs:
                continue
            t, nth = refs[ref]
            path = int(s.get("path") or 0)
            ups[(ref, path)] = ups.get((ref, path), 0) + 1
            out.append(OpeningStep(kind="upgrade", tower=t, ref=ref, nth=nth, path=path, tier=ups[(ref, path)],
                                   min_round=int(s.get("min_round") or 1)))
    if len(out) == 1:
        farm = _farm_type(main)
        if farm is not None:
            out.append(OpeningStep(kind="place", tower=farm, ref="farm", nth=1, min_round=1))
    return tuple(out)


def _towers_of(state: Any, me: int, typ: str) -> list[Any]:
    sd = state.sides[int(me)]
    return [t for _i, t in sorted(sd.towers.items()) if getattr(t, "kind", "tower") == "tower" and t.type_name == typ]


def _power_entry(state: Any, me: int, power: str) -> Any:
    for tr in getattr(state.players[int(me)], "powers", ()) or ():
        if str(tr.power) == power:
            return tr
    return None


def natural_nodes(state: Any, me: int, gd: Any) -> tuple[int, ...]:
    """The path nodes our field's natural bloons of the current round spawn from, in rotation order (the map's
    pattern row at the field's ``pattern_round``, else the first spawn node: ``MapSideDef
    .natural_spawn_nodes_for_round``, the engine's ``natural_spawn_node``); () when the state cannot say."""
    try:
        sd = state.sides[int(me)]
        ms = gd.map(sd.map_name).sides[sd.map_side]
        pr = int(getattr(getattr(sd, "round", None), "pattern_round", 0) or 0)
        return tuple(int(n) for n in ms.natural_spawn_nodes_for_round(pr, "first_spawn_flagged"))
    except Exception:  # noqa: BLE001 - a stand-in state
        return ()


def spikes_action(state: Any, me: int, gd: Any, fraction: float | None = None) -> Any | None:
    """Red Hot Spikes at ``fraction`` (default ``RHS_FRACTION``) of the route the current round's natural bloons take
    (:func:`natural_nodes`; the opening spikes are against the natural round, and on maps whose sends enter on another
    lane, e.g. frozen_river, the sent route's point at 0.85 is 42 px off the natural lane and pops nothing), the sent
    route when the state cannot say; None without a track point."""
    from bloonsim.match.actions import ActivatePower
    from bloonsim.opponent.instant import RED_HOT_SPIKES, RHS_FRACTION, track_point

    sd = state.sides[int(me)]
    pt = track_point(gd, sd.map_name, sd.map_side, RED_HOT_SPIKES,
                     RHS_FRACTION if fraction is None else float(fraction),
                     route_nodes=natural_nodes(state, me, gd) or None)
    return None if pt is None else ActivatePower(RED_HOT_SPIKES, x=float(pt[0]), y=float(pt[1]))


#: B3: the pros' recorded round-1/2 spike points per map and side (``tools/build_spike_points.py``)
SPIKE_POINTS_PATH = Path(__file__).resolve().parent / "spike_points.json"
#: B3: the route fractions of the spike rows on every natural lane, after the pros' points
SPIKE_FRACTIONS = (0.5, 0.65, 0.75, 0.85, 0.95)
#: B3: a spike candidate within this many px of an earlier one is the same row
SPIKE_SAME_PX = 6.0


@lru_cache(maxsize=1)
def _spike_points() -> dict:
    try:
        return dict(json.loads(SPIKE_POINTS_PATH.read_text(encoding="utf-8")).get("maps") or {})
    except (OSError, ValueError):
        return {}


def pro_spike_points(map_name: str, side: str) -> list[tuple[float, float]]:
    """The pros' recorded round-1/2 Red Hot Spikes points on ``side`` of ``map_name`` (recorded there or mirrored),
    winners' uses first (``spike_points.json``)."""
    return [(float(p["x"]), float(p["y"])) for p in (_spike_points().get(str(map_name)) or {}).get(str(side)) or ()]


def _jitter(seed: int, map_name: str, side: str, x: float, y: float, px: float) -> tuple[float, float]:
    import hashlib

    d = hashlib.sha256(f"{int(seed)}:{map_name}:{side}:{x:.1f}:{y:.1f}:spike-jitter".encode()).digest()
    u = int.from_bytes(d[:8], "big") / float(2 ** 64)
    v = int.from_bytes(d[8:16], "big") / float(2 ** 64)
    return float(x) + (2.0 * u - 1.0) * float(px), float(y) + (2.0 * v - 1.0) * float(px)


def spike_spots(state: Any, me: int, gd: Any, max_rows: int, *, jitter_px: float = 0.0,
                seed: int = 1) -> list[tuple[float, float, str]]:
    """B3: the candidate Red Hot Spikes points of the spike rows, at most ``max_rows``, as (x, y, source): the pros'
    recorded round-1/2 points on our side (:func:`pro_spike_points`), then :data:`SPIKE_FRACTIONS` of every lane the
    current round's natural bloons take (:func:`natural_nodes`), each placeable by the engine's track-power test; a
    point within :data:`SPIKE_SAME_PX` of an earlier one is skipped; then, beyond the cap, ``RHS_FRACTION`` of our
    sent route (the switch-off's one row: his sends' lane) unless it is one of them. ``jitter_px`` > 0: each point
    moved by a seeded
    offset of up to that many px per axis (the same for a seed, map, side and point: the row keys stay put across
    roots), kept only when the moved point is placeable (else the point itself); the row forks the moved point."""
    from bloonsim.opponent.instant import RED_HOT_SPIKES, RHS_FRACTION, track_planner, track_point

    n = max(0, int(max_rows))
    if n == 0:
        return []
    sd = state.sides[int(me)]
    m, side = str(sd.map_name), str(sd.map_side)
    pl = track_planner(gd, m, side, RED_HOT_SPIKES)
    if pl is None:
        return []
    geom = pl[0]
    cands: list[tuple[float, float, str]] = []
    for i, (x, y) in enumerate(pro_spike_points(m, side)):
        cands.append((x, y, f"pro{i + 1}"))
    for node in dict.fromkeys(natural_nodes(state, me, gd)):
        for f in SPIKE_FRACTIONS:
            pt = track_point(gd, m, side, RED_HOT_SPIKES, f, route_nodes=(int(node),))
            if pt is not None:
                cands.append((float(pt[0]), float(pt[1]), f"n{int(node)}@{f:g}"))
    out: list[tuple[float, float, str]] = []
    for x, y, src in cands:
        if len(out) >= n:
            break
        if not geom.on_path(x, y):
            continue
        if any((x - a) ** 2 + (y - b) ** 2 <= SPIKE_SAME_PX ** 2 for a, b, _s in out):
            continue
        out.append((x, y, src))
    # his sends enter on the sent route, which on some maps is another lane than the natural round's (frozen_river):
    # the one row of the switch-off (RHS_FRACTION of the sent route) stays a candidate beside the capped ones
    sent = track_point(gd, m, side, RED_HOT_SPIKES, RHS_FRACTION)
    if sent is not None and geom.on_path(float(sent[0]), float(sent[1])) and not any(
            (float(sent[0]) - a) ** 2 + (float(sent[1]) - b) ** 2 <= SPIKE_SAME_PX ** 2 for a, b, _s in out):
        out.append((float(sent[0]), float(sent[1]), f"sent@{RHS_FRACTION:g}"))
    if jitter_px > 0.0:
        moved = []
        for x, y, src in out:
            jx, jy = _jitter(seed, m, side, x, y, jitter_px)
            moved.append((round(jx, 1), round(jy, 1), src + "~j") if geom.on_path(jx, jy) else (x, y, src))
        out = moved
    return out


def spot_fraction(state: Any, me: int, gd: Any, x: float, y: float) -> float:
    """B3's tie-break: the route fraction, on the current round's first natural lane (else the sent route), of the
    route sample nearest ``(x, y)``; -1 without the geometry."""
    from bloonsim.opponent.instant import RED_HOT_SPIKES, route_index, track_planner

    try:
        sd = state.sides[int(me)]
        pl = track_planner(gd, str(sd.map_name), str(sd.map_side), RED_HOT_SPIKES)
        if pl is None:
            return -1.0
        sp = pl[1]
        nodes = natural_nodes(state, me, gd)
        ri = route_index(gd, str(sd.map_name), str(sd.map_side), nodes[0]) if nodes else 0
        import numpy as np

        sel = np.nonzero(sp.route_index == (0 if ri is None else ri))[0]
        if len(sel) == 0:
            return -1.0
        d2 = (sp.samples[sel, 0] - float(x)) ** 2 + (sp.samples[sel, 1] - float(y)) ** 2
        return float(sp.frac[sel[int(np.argmin(d2))]])
    except Exception:  # noqa: BLE001 - a stand-in state
        return -1.0


def step_done(step: OpeningStep, state: Any, me: int, *, rnd: int, spiked: bool = False) -> bool | None:
    """True: done (or skipped); False: to take; None: not bindable yet (an upgrade of a tower not standing)."""
    from bloonsim.opponent.instant import RED_HOT_SPIKES

    if step.kind == "power":
        if spiked or int(rnd) > 2:  # due until the end of round 2 (a short round 1 does not lose them)
            return True
        tr = _power_entry(state, me, RED_HOT_SPIKES)
        return tr is None or int(tr.uses) > 0 or int(tr.uses) >= int(tr.max_uses)
    have = _towers_of(state, me, step.tower)
    if step.kind == "place":
        return len(have) >= int(step.nth)
    if len(have) < int(step.nth):
        return None
    t = have[int(step.nth) - 1]
    return int(t.upgrade_seq.count(int(step.path))) >= int(step.tier)


def bind_step(step: OpeningStep, state: Any, me: int, gd: Any, loadout: Sequence[str],
              bad_spots: Sequence[Any] = (), spike_fraction: float | None = None) -> tuple[Any, float] | None:
    """The (Action, cash cost) of a step not done on ``state``; None when it cannot be bound (no spot, an illegal
    tier, no track point)."""
    from bloonsim.lab.answers import _spot_env, price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    me = int(me)
    if step.kind == "power":
        a = spikes_action(state, me, gd, spike_fraction)
        return None if a is None else (a, 0.0)
    if step.kind == "place":
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.maps_ai.placement import _mirror, best_spot, can_place, farm_spot, pro_spot

        env = _spot_env(state, me, gd, loadout, bad_spots)
        p = None
        if step.x is not None and step.y is not None:
            q = (step.x, step.y) if (step.side in (None, env.side)) else _mirror(env, step.x, step.y, str(step.side))
            if q is not None and can_place(env, step.tower, q[0], q[1]):
                p = q
        if p is None:
            try:
                p = farm_spot(env, step.tower) if step.tower in ECO_TOWERS else pro_spot(env, step.tower)
                if p is None:
                    p = best_spot(env, step.tower)
            except Exception:  # noqa: BLE001 - no spot this state
                p = None
        if p is None or not can_place(env, step.tower, p[0], p[1]):
            return None
        a = PlaceTower(step.tower, float(p[0]), float(p[1]))
        c = price_actions(state, me, gd, (a,))
        return None if c is None else (a, float(c))
    have = _towers_of(state, me, step.tower)
    if len(have) < int(step.nth):
        return None
    a = UpgradeTower(int(have[int(step.nth) - 1].id), int(step.path))
    c = price_actions(state, me, gd, (a,))
    return None if c is None else (a, float(c))


def opening_steps(map_name: str, side: str, loadout: Sequence[str], *, state: Any, me: int, gd: Any,
                  bad_spots: Sequence[Any] = (), rnd: int | None = None, spiked: bool = False,
                  rounds: int = OPENING_ROUNDS, spike_fraction: float | None = None,
                  skip_types: Sequence[str] = (), flags: list[str] | None = None
                  ) -> list[tuple[Any, float, OpeningStep]]:
    """The opening steps not yet done on ``state`` as (Action, cash cost, step), in order (module docstring). ``side``
    is our map side (the spots are read from ``state``'s, which it must match). Stops at the first step that cannot
    be bound yet; a step that can never be bound (no spot, an illegal tier) is skipped. ``skip_types`` (B4 (b)): the
    place and upgrade steps of these tower types are done (R2 sold one this match)."""
    r = int(rnd if rnd is not None else (state.round.current or 1))
    skip = {str(t) for t in skip_types}
    out: list[tuple[Any, float, OpeningStep]] = []
    for s in opening_plan(map_name, loadout, rounds=rounds):
        if skip and s.kind in ("place", "upgrade") and s.tower in skip:
            continue
        done = step_done(s, state, me, rnd=r, spiked=spiked)
        if done:
            continue
        if done is None or out and s.kind == "upgrade" and any(o[2].kind == "place" and o[2].tower == s.tower
                                                                and o[2].nth == s.nth for o in out):
            break
        b = bind_step(s, state, me, gd, loadout, bad_spots, spike_fraction)
        if b is None:
            if s.kind == "power" and flags is not None and "r0_spikes_unbindable" not in flags:
                flags.append("r0_spikes_unbindable")  # due, but no track point takes them (e.g. a map mask)
            continue
        out.append((b[0], b[1], s))
    return out


__all__ = ["OPENING_ROUNDS", "OpeningStep", "SPIKE_FRACTIONS", "bind_step", "natural_nodes", "opening_plan",
           "opening_steps", "pro_spike_points", "spike_spots", "spikes_action", "spot_fraction", "step_done"]
