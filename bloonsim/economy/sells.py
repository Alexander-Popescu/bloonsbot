"""The eco towers, their sell-back and the plain eco send groups (moved verbatim out of ``decision/reactions.py``,
which re-exports them for its importers).

* :data:`ECO_TOWERS`: the tower types a defender sells for cash under pressure;
* :func:`sell_values`: (tower id, sell value) of a side's towers of those types, the engine's rule
  (``engine.towers.sell_value``);
* :data:`ECO_GROUP_SETS`: the plain eco groups (an opponent's eco stream is a window made only of these).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: tower types a defender sells for cash under pressure (those present in the game data)
ECO_TOWERS: tuple[str, ...] = ("BananaFarm", "MonkeyBank")

#: [react-eco] the plain eco groups (the send panel's grouped sets; no spaced set, regrow / camo, MOAB class): a window
#: made only of these below ``ReactionConfig.eco_stream_max_rbe`` is the opponent's eco stream (E10 match 9b r4-r20)
ECO_GROUP_SETS: frozenset[str] = frozenset({"RedGroup1", "BlueGroup1", "GreenGroup1", "YellowGroup1", "PinkGroup1"})


def _towers(ms: "MatchState", gd: "GameData", side: int) -> list[Any]:
    sd = ms.sides[side]
    return sorted((t for t in sd.towers.values() if t.kind == "tower" and t.type_name in gd.towers),
                  key=lambda t: t.id)


def sell_values(ms: "MatchState", gd: "GameData", side: int, types: Iterable[str] = ECO_TOWERS
                ) -> list[tuple[int, float]]:
    """(tower id, sell value) of ``side``'s towers of ``types``, by id."""
    from bloonsim.engine.towers import sell_value

    sd = ms.sides[side]
    eco = {t for t in types if t in gd.towers}
    return [(t.id, float(sell_value(t, gd, int(sd.round.round), unknowns=ms.config.unknowns)))
            for t in _towers(ms, gd, side) if t.type_name in eco]


__all__ = ["ECO_GROUP_SETS", "ECO_TOWERS", "sell_values"]
