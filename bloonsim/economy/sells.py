"""The eco towers, their sell-back and the plain eco send groups (moved verbatim out of ``decision/reactions.py``,
2026-11-07; the re-export shim is gone).

* :data:`ECO_TOWERS`: the tower types a defender sells for cash under pressure;
* :func:`sell_values`: (tower id, what a sale pays) of a side's towers of those types, the engine's rule
  (``engine.towers.sale_proceeds``: the sell value + a bank's balance);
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


def sell_values(ms: "MatchState", gd: "GameData", side: int, types: Iterable[str] = ECO_TOWERS, *,
                proceeds: bool = True) -> list[tuple[int, float]]:
    """(tower id, what selling it pays) of ``side``'s towers of ``types``, by id: ``engine.towers.sale_proceeds``
    (the sell value + a bank's balance, which the engine's sale credits). ``proceeds=False``: the sell value alone,
    for a valuation that counts the banks' balances as a term of its own (``search.value.features_at``)."""
    from bloonsim.engine.towers import sale_proceeds, sell_value

    sd = ms.sides[side]
    eco = {t for t in types if t in gd.towers}
    rnd = int(sd.round.round)
    unk = ms.config.unknowns
    if not proceeds:
        return [(t.id, float(sell_value(t, gd, rnd, unknowns=unk))) for t in _towers(ms, gd, side) if t.type_name in eco]
    return [(t.id, float(sale_proceeds(t, gd, rnd, unknowns=unk))) for t in _towers(ms, gd, side) if t.type_name in eco]


__all__ = ["ECO_GROUP_SETS", "ECO_TOWERS", "sell_values"]
