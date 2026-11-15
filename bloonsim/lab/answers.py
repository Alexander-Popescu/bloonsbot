"""Small facts about actions on a position that the decision core and the ladder tools share: the engine's price of
purchases (:func:`price_actions`), the placement environment (:func:`_spot_env`), the engine's own check of a power
button (:func:`power_refused_now`), actions as plain data, the enact latency and the human gaps. The answer
enumeration these came from is ``archive/table_core/answers.py``.
"""

from __future__ import annotations

from dataclasses import fields
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

#: the tower id an upgrade names for the tower a PlaceTower earlier in the same list puts down
NEW_TOWER = -1
#: the ticks from a decision to its action landing live (the search's enact latency)
ENACT_TICKS = 48


def _name(a: Any) -> str:
    return type(a).__name__


def action_to_dict(a: Any) -> dict[str, Any]:
    """An Action as plain data: ``{"type": <class>, <field>: <value>, ...}`` (``rng_state`` left out while None)."""
    d: dict[str, Any] = {"type": _name(a)}
    for f in fields(a):
        v = getattr(a, f.name)
        if f.name == "rng_state" and v is None:
            continue
        d[f.name] = list(v) if isinstance(v, tuple) else v
    return d


def action_from_dict(d: Mapping[str, Any]) -> Any:
    from bloonsim.match.actions import ACTION_TYPES

    cls = {c.__name__: c for c in ACTION_TYPES}[str(d["type"])]
    kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in d.items() if k != "type"}
    return cls(**kw)


def _gaps() -> tuple[int, int]:
    """The human gaps (ticks) between two steps of one row: the same action again, another one."""
    try:
        from bloonsim.rush.burst import human_gap_s

        return (max(1, int(round(human_gap_s(True) * 60.0))), max(1, int(round(human_gap_s(False) * 60.0))))
    except Exception:  # noqa: BLE001 - no burst table: one tick
        return 1, 1


def _spot_env(state: Any, me: int, gd: Any, loadout: Sequence[str], bad_spots: Iterable[Any] = ()) -> Any:
    """The light ``search.moves.Env`` stand-in ``maps_ai.placement``'s spot functions read."""
    from bloonsim.economy.sells import ECO_TOWERS

    sd = state.sides[int(me)]
    lt = tuple(str(t) for t in loadout)
    lottery = lt[3] if len(lt) > 3 and lt[3] not in ECO_TOWERS else ""
    towers = {int(tid): t for tid, t in sd.towers.items()
              if getattr(t, "kind", "tower") == "tower" and t.type_name in gd.towers}
    return SimpleNamespace(ctx=SimpleNamespace(cache={"bad_spots": tuple(bad_spots or ())}), state=state, gd=gd,
                           me=int(me), loadout=lt, lottery=lottery, map_name=str(sd.map_name),
                           side=str(sd.map_side), towers=towers, notes=[])


def _tiers(t: Any) -> list[int]:
    return [int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))]


def price_actions(state: Any, me: int, gd: Any, acts: Sequence[Any]) -> float | None:
    """The cash ``acts`` cost in order (``match.match.tower_price``, the engine's rule: base / tier price x
    PriceModifier, village Cost modifiers, multiples of 5), tier by tier per tower; a tier of :data:`NEW_TOWER` at
    the row's placement spot. None: a tier past the path's last, an id not on the board, an illegal combo, an upgrade
    the C++ engine refuses."""
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.match import tower_price

    me = int(me)
    sd = state.sides[me]
    total = 0.0
    tiers: dict[int, list[int]] = {}
    seqs: dict[int, tuple[int, ...]] = {}
    types: dict[int, str] = {}
    spots: dict[int, tuple[float, float]] = {}
    for a in acts:
        n = _name(a)
        if n == "PlaceTower":
            td = gd.towers.get(str(a.tower))
            if td is None:
                return None
            total += float(tower_price(state, gd, me, float(td.base_cost), float(a.x), float(a.y),
                                       type_name=str(a.tower)))
            tiers[NEW_TOWER], seqs[NEW_TOWER], types[NEW_TOWER] = [0, 0], (), str(a.tower)
            spots[NEW_TOWER] = (float(a.x), float(a.y))
        elif n == "UpgradeTower":
            tid, path = int(a.tower_id), int(a.path)
            if tid not in tiers:
                t = sd.towers.get(tid)
                if t is None or getattr(t, "kind", "tower") != "tower":
                    return None
                tiers[tid], seqs[tid], types[tid] = _tiers(t), tuple(t.upgrade_seq), str(t.type_name)
                spots[tid] = (float(t.x), float(t.y))
            td = gd.towers[types[tid]]
            cur = tiers[tid]
            if path not in (0, 1) or cur[path] >= len(td.upgrade_prices[path]):
                return None
            nxt = list(cur)
            nxt[path] += 1
            if tuple(nxt) not in td.legal_combos or not upgrade_native(gd, types[tid], seqs[tid], path):
                return None
            base = float(td.upgrade_prices[path][cur[path]])
            x, y = spots[tid]
            if tid == NEW_TOWER:
                total += float(tower_price(state, gd, me, base, x, y, type_name=types[tid]))
            else:
                total += float(tower_price(state, gd, me, base, x, y, tower_id=tid))
            tiers[tid] = nxt
            seqs[tid] = seqs[tid] + (path,)
    return total


def power_refused_now(state: Any, gd: Any, me: int, name: str) -> str | None:
    """The reason the engine's own button check (``match.powers.activate_power``, before placement: Power Lock
    sabotage, no uses left, the global power lock, the tracker's cooldown) refuses ``name`` for player ``me`` on
    ``state`` now (``not_in_loadout`` / ``power_locked`` / ``power_no_uses`` / ``power_not_ready``); None when it
    would accept the press. A state the check cannot read (a stand-in) reads None."""
    try:
        from bloonsim.engine.tasks import powers_sabotage as sab
        from bloonsim.match import powers as mp

        t = mp.tracker(state, int(me), str(name))
        if t is None:
            return "not_in_loadout"
        if sab.ui_feature_disabled(state, int(me), sab.FEATURE_POWERS):
            return "power_locked"
        if int(t.uses) >= int(t.max_uses):
            return "power_no_uses"
        if float(state.players[int(me)].global_power_lock or 0.0) > 0.0:
            return "power_locked"
        if float(t.elapsed) < float(mp.cooldown_of(state, gd, int(me), str(name))):
            return "power_not_ready"
    except Exception:  # noqa: BLE001 - a stand-in state: the match decides
        return None
    return None


__all__ = ["ENACT_TICKS", "NEW_TOWER", "action_from_dict", "action_to_dict", "power_refused_now", "price_actions"]
