"""The pro-loadout mode (``ROUND_LADDER.md`` §1.3, brief L3).

``--loadout pro``: the bot plays the three towers of the pro in the seat (the record's slot the bot takes), his
lottery tower dropped (``players.pro.record_slot(rec, slot)["towers"]``). A seat whose three hold a manual-aim tower
(``loadout.loadouts.MANUAL_AIM_TOWERS``) or a tower the native engine does not model falls back to the bot's own
(``league.game.bot_towers_for``) and is marked ``fallback: <tower>``. With ``pro`` only the towers change: the bot
keeps its own powers (``league.game.bot_powers_for``).

Round 6 decision 1: powers are part of the loadout. ``pro_p``: P's towers and P's powers (a candidate of the loadout
search); ``q_<A>+<B>+<C>@<P1>+<P2>+<P3>``: any three towers with powers from ``POWERS_AVAILABLE``
(:func:`powers_available`; default every power seen in the ZOMG records).
"""

from __future__ import annotations

import dataclasses
from typing import Any, Mapping

LOADOUTS = ("own", "pro", "pro_p")
#: S8 (2026-11-13 round 4): any three towers, ``q_<A>+<B>+<C>`` (a loadout candidate of ``loadouts2``)
Q_PREFIX = "q_"


def q_name(towers: Any, powers: Any = None) -> str:
    """``q_<A>+<B>+<C>`` (the bot's own powers) or ``q_<A>+<B>+<C>@<P1>+<P2>+<P3>`` (round 6: powers chosen too)."""
    s = Q_PREFIX + "+".join(str(t) for t in towers)
    if powers:
        s += "@" + "+".join(str(p) for p in powers)
    return s


def powers_available(p2: Any = None) -> tuple[str, ...]:
    """Round 6 decision 1: the powers the bot may take (``SearchV2Params.POWERS_AVAILABLE``; empty: every power
    seen in the ZOMG records, i.e. in the ladder seats' power lists of the pool)."""
    lst = tuple(getattr(p2, "POWERS_AVAILABLE", ()) or ()) if p2 is not None else ()
    if lst:
        return tuple(str(x) for x in lst)
    from bloonsim.league import pool as P

    seen: set[str] = set()
    for s in P.ladder_seats(P.load_pool() or {}):
        for x in s.get("powers") or ():
            seen.add(str(x))
    return tuple(sorted(seen))


def q_powers(loadout: str) -> tuple[str, ...] | None:
    """The powers of a ``q_..@..`` loadout (None: the bot's own)."""
    s = str(loadout)
    if not s.startswith(Q_PREFIX) or "@" not in s:
        return None
    return tuple(p for p in s.split("@", 1)[1].split("+") if p)


def q_towers(loadout: str, gd: Any) -> tuple[str, ...]:
    """The towers of a ``q_`` loadout; a manual-aim tower, one not in the data or not native is refused."""
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    towers = tuple(t for t in str(loadout)[len(Q_PREFIX):].split("@", 1)[0].split("+") if t)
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
    if loadout == "pro_p":  # round 6 decision 1: the candidate "P's towers and P's powers" (powers are loadout)
        from bloonsim.players.pro import record_slot

        powers = tuple(str(x) for x in record_slot(_record(fixture), 1 - int(fixture["seat_row"]["slot"]))["powers"])
        note = (note + "; " if note else "") + "the pro's powers"
    qp = q_powers(str(loadout))
    if qp is not None:  # round 6 decision 1: a q_ loadout with its own powers, from POWERS_AVAILABLE
        from ladder_lib.params2 import SearchV2Params

        avail = set(powers_available(SearchV2Params()))
        bad = [x for x in qp if avail and x not in avail]
        if bad:
            raise ValueError(f"loadout {loadout!r}: powers not available {bad}")
        powers = tuple(qp)
    los[b] = Loadout(tuple(towers), powers)
    cfg = dataclasses.replace(cfg, loadouts=(los[0], los[1]))
    if len(towers) > 3:  # a diagnostic q_ loadout with the pro's lottery tower (never the bot's live loadout)
        cfg = dataclasses.replace(cfg, lottery_tower=True)
        note = "lottery tower in the loadout (diagnostic)"
    game["bot_towers"] = list(towers)
    return cfg, note


__all__ = ["LOADOUTS", "apply_loadout", "powers_available", "pro_loadout", "q_name", "q_powers", "q_towers"]
