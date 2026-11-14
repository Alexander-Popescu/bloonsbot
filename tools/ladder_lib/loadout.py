"""The pro-loadout mode (``ROUND_LADDER.md`` §1.3, brief L3).

``--loadout pro``: the bot plays the three towers of the pro in the seat (the record's slot the bot takes), his
lottery tower dropped (``players.pro.record_slot(rec, slot)["towers"]``). A seat whose three hold a manual-aim tower
(``loadout.loadouts.MANUAL_AIM_TOWERS``) or a tower the native engine does not model falls back to the bot's own
(``league.game.bot_towers_for``) and is marked ``fallback: <tower>``. Only the towers change: the bot keeps its own
powers (``league.game.bot_powers_for``).
"""

from __future__ import annotations

import dataclasses
from typing import Any, Mapping

LOADOUTS = ("own", "pro")
#: S8 (2026-11-13 round 4): any three towers, ``q_<A>+<B>+<C>`` (a loadout candidate of ``loadouts2``)
Q_PREFIX = "q_"


def q_name(towers: Any) -> str:
    return Q_PREFIX + "+".join(str(t) for t in towers)


def q_towers(loadout: str, gd: Any) -> tuple[str, ...]:
    """The towers of a ``q_`` loadout; a manual-aim tower, one not in the data or not native is refused."""
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    towers = tuple(t for t in str(loadout)[len(Q_PREFIX):].split("+") if t)
    native = native_tower_types()
    for t in towers:
        if t in MANUAL_AIM_TOWERS or t not in gd.towers or (native is not None and t not in native):
            raise ValueError(f"loadout {loadout!r}: tower {t} is manual-aim, unknown or not native")
    return towers


def _record(fixture: Mapping[str, Any]) -> dict[str, Any]:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    seat = fixture["seat_row"]
    mid = str(seat["match_id"])
    ds = paths.records_dataset(fixture.get("dataset"), mid)
    return load_records(str(ds))[mid]


def pro_loadout(fixture: Mapping[str, Any], gd: Any) -> tuple[tuple[str, ...], str | None]:
    """(towers, note) of the pro in the seat of ``fixture`` (module docstring); ``note`` None when his three are
    played, ``"fallback: <tower>"`` when the bot's own are."""
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.league.game import bot_towers_for
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.players.pro import record_slot

    seat = fixture["seat_row"]
    b = 1 - int(seat["slot"])
    rec = _record(fixture)
    towers = tuple(str(t) for t in record_slot(rec, b)["towers"])
    native = native_tower_types()
    for t in towers:
        if t in MANUAL_AIM_TOWERS or t not in gd.towers or (native is not None and t not in native):
            return tuple(bot_towers_for(str(seat["map"]), gd)), f"fallback: {t}"
    if not towers:
        return tuple(bot_towers_for(str(seat["map"]), gd)), "fallback: no towers in the record"
    return towers, None


def apply_loadout(cfg: Any, game: dict[str, Any], fixture: Mapping[str, Any], gd: Any,
                  loadout: str) -> tuple[Any, str | None]:
    """(``cfg`` with the bot's ``Loadout`` towers replaced for ``loadout == "pro"`` (``dataclasses.replace``), the
    note); ``game["bot_towers"]`` is updated in place. ``"own"``: ``cfg`` unchanged, note None."""
    if loadout == "own":
        return cfg, None
    if loadout not in ("pro", "pro_p") and not str(loadout).startswith(Q_PREFIX):
        raise ValueError(f"loadout {loadout!r}: one of {LOADOUTS}, pro_p or {Q_PREFIX}<A>+<B>+<C>")
    from bloonsim.match.config import Loadout

    b = int(game["bot_slot"])
    if loadout in ("pro", "pro_p"):
        towers, note = pro_loadout(fixture, gd)
    else:
        towers, note = q_towers(str(loadout), gd), None
    los = list(cfg.loadouts)
    powers = tuple(los[b].powers)
    if loadout == "pro_p":  # round 5 (diagnostic): the pro's own powers too (the bot keeps its own in "pro")
        from bloonsim.players.pro import record_slot

        powers = tuple(str(x) for x in record_slot(_record(fixture), 1 - int(fixture["seat_row"]["slot"]))["powers"])
        note = (note + "; " if note else "") + "the pro's powers (diagnostic)"
    los[b] = Loadout(tuple(towers), powers)
    cfg = dataclasses.replace(cfg, loadouts=(los[0], los[1]))
    if len(towers) > 3:  # a diagnostic q_ loadout with the pro's lottery tower (never the bot's live loadout)
        cfg = dataclasses.replace(cfg, lottery_tower=True)
        note = "lottery tower in the loadout (diagnostic)"
    game["bot_towers"] = list(towers)
    return cfg, note


__all__ = ["LOADOUTS", "apply_loadout", "pro_loadout"]
