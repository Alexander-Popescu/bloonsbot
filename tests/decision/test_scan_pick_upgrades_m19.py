"""E10 match 19 (e10_match19_moab, LOSS r12; owner: "you use too many towers, focus on upgrades more"): the scan's
fix pick ranked a sale + a new tower over an upgrade at equal lives on the net cost (t8704 r7 sell:492+plan:2 $170
-24 over up:Bloonc#534.0->10 $250 -24), and sold and rebought the Ace twice (t2686, t2970).
:func:`vulnfinder._prefer_kind` prefers the upgrade within ``scan.kind_tie_lives``;
:func:`vulnfinder._sell_rebuys_same_type` drops the same-type sell + rebuy."""

from types import SimpleNamespace

from bloonsim.decision.search import DefenceCandidate
from bloonsim.decision.vulnfinder import (ForkOutcome, _kind_rank, _pick_hold, _prefer_kind, _scan_key,
                                          _sell_rebuys_same_type)
from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SetTargeting, UpgradeTower


def _up(tid: int, cost: float) -> DefenceCandidate:
    return DefenceCandidate(actions=(UpgradeTower(tid, 0),), cost=cost, label=f"up:Bloonc#{tid}.0->10", kind="extra")


def _new(tower: str, cost: float) -> DefenceCandidate:
    return DefenceCandidate(actions=(PlaceTower(tower, 100.0, 100.0),), cost=cost, label=f"new:{tower[:8]}",
                            kind="extra")


def _sell(tid: int, tower: str, net: float) -> DefenceCandidate:
    return DefenceCandidate(actions=(SellTower(tid), PlaceTower(tower, 100.0, 100.0)), cost=net,
                            label=f"sell:{tid}+plan:2", kind="sell")


def _o(lost: int, dead: bool = False) -> ForkOutcome:
    return ForkOutcome(verdict="dead" if dead else "survived", set_key="scan", lives_lost=lost,
                       death_tick=1 if dead else None)


def _deep(rows):
    return {str(c.label): _scan_key(o) for c, o in rows}


def _old_pick(rows, deep):
    # the non-holder order before the fix: depth verdict, lives, cost
    return min(rows, key=lambda x: (deep.get(str(x[0].label), (1, 0)), _scan_key(x[1]), float(x[0].cost)))


def test_kind_rank():
    assert _kind_rank(_up(534, 250)) == 0
    assert _kind_rank(DefenceCandidate(actions=(SetTargeting(684, "Strong"),), cost=0.0, label="tgt:x")) == 0
    assert _kind_rank(DefenceCandidate(actions=(ActivatePower("TowerPower_Boost"),), cost=0.0, label="p")) == 0
    assert _kind_rank(_new("MonkeyAce", 850)) == 1
    assert _kind_rank(_sell(492, "MonkeyAce", 170)) == 2


def test_t8704_equal_lives_upgrade_beats_cheaper_new_tower_and_sale():
    up, new, sale = _up(534, 250), _new("MonkeyAce", 200), _sell(492, "MonkeyAce", 170)
    rows = [(sale, _o(24)), (new, _o(24)), (up, _o(24))]
    best = _old_pick(rows, {})
    assert best[0] is sale  # the bug: the net cost won the tie
    c, _o2, note = _prefer_kind(rows, best, {}, 1)
    assert c is up
    assert note == "scan.prefer_upgrade: up:Bloonc#534.0->10 over sell:492+plan:2 (lives 24 vs 24 within 1)"
    # within the margin (one life worse) at depth too
    rows = [(sale, _o(30)), (new, _o(31)), (up, _o(31))]
    deep = _deep([(sale, _o(40)), (new, _o(40)), (up, _o(41))])
    c, _o2, note = _prefer_kind(rows, _old_pick(rows, deep), deep, 1)
    assert c is up and note.endswith("(lives 41 vs 40 within 1 at depth)")
    # no upgrade within the margin: the new tower before the sale
    rows = [(sale, _o(24)), (new, _o(25)), (up, _o(30))]
    c, _o2, note = _prefer_kind(rows, _old_pick(rows, {}), {}, 1)
    assert c is new and note.startswith("scan.prefer_upgrade: new:MonkeyAc over sell:492")


def test_difference_above_margin_keeps_the_fewer_lives():
    up, new, sale = _up(534, 250), _new("MonkeyAce", 200), _sell(492, "MonkeyAce", 170)
    rows = [(sale, _o(20)), (new, _o(22)), (up, _o(24))]
    best = _old_pick(rows, {})
    c, _o2, note = _prefer_kind(rows, best, {}, 1)
    assert c is sale and note is None
    # equal over the short window, worse past the margin at depth
    rows = [(sale, _o(24)), (up, _o(24))]
    deep = _deep([(sale, _o(10)), (up, _o(20))])
    c, _o2, note = _prefer_kind(rows, _old_pick(rows, deep), deep, 1)
    assert c is sale and note is None
    # dead at depth / unforked at depth: no alternative
    deep = _deep([(sale, _o(10)), (up, _o(0, dead=True))])
    assert _prefer_kind(rows, _old_pick(rows, deep), deep, 1)[0] is sale
    assert _prefer_kind(rows, (sale, _o(24)), _deep([(sale, _o(10))]), 1)[0] is sale
    # off (< 0)
    assert _prefer_kind(rows, (sale, _o(24)), {}, -1)[0] is sale


def test_holders_pick_prefers_the_upgrade_and_keeps_the_power():
    up, new = _up(228, 300), _new("BombTower", 550)
    boost = DefenceCandidate(actions=(ActivatePower("TowerPower_Boost"),), cost=0.0, label="power:Boost", kind="power")
    # match 17 t2523: up:Bomb#228 1->01 $300 -2 tied with new:Bomb $550 -2 at depth, the new tower won the tie there
    pick = [(new, _o(2)), (up, _o(2))]
    deep = _deep([(new, _o(2)), (up, _o(3))])
    c, o, _kept = _pick_hold(pick, deep, 10)
    assert c is new
    c, _o2, note = _prefer_kind(pick, (c, o), deep, 1)
    assert c is up and note.startswith("scan.prefer_upgrade: up:Bloonc#228.0->10 over new:BombTowe")
    # a power use is never the alternative to a purchase (the match 17 power-kept rule stands)
    pick = [(new, _o(2)), (boost, _o(2))]
    c, _o2, note = _prefer_kind(pick, (new, _o(2)), {}, 1)
    assert c is new and note is None


def test_same_type_sell_rebuy_excluded():
    towers = {145: SimpleNamespace(type_name="MonkeyAce"), 492: SimpleNamespace(type_name="BoomerangMonkey")}
    assert _sell_rebuys_same_type((145,), _new("MonkeyAce", 850), towers)
    assert not _sell_rebuys_same_type((492,), _new("MonkeyAce", 850), towers)
    assert _sell_rebuys_same_type((492, 145), _new("MonkeyAce", 850), towers)
    assert not _sell_rebuys_same_type((145,), _up(534, 250), towers)
    assert not _sell_rebuys_same_type((999,), _new("MonkeyAce", 850), towers)
