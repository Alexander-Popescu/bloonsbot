"""E10 match 17 (e10_match17_ceramic; owner: "you were a bit liberal with the boosts again, you would want to keep
them later in the game unless you truly need them"): the scan's fix pick spent Tower Boost #2 (t16148 r14) and the
last Red Hot Spikes (t17521 r16) where a free targeting change held within the round's tolerance.
:func:`vulnfinder._pick_hold` keeps the power whenever a free non-power hold also holds at depth."""

from bloonsim.decision.search import DefenceCandidate
from bloonsim.decision.vulnfinder import ForkOutcome, _pick_hold, _scan_key
from bloonsim.match.actions import ActivatePower, SetTargeting


def _power(name: str) -> DefenceCandidate:
    return DefenceCandidate(actions=(ActivatePower(name),), cost=0.0, label=f"power:{name.split('_')[-1]}",
                            kind="power")


def _tgt(tid: int, tname: str, mode: str) -> DefenceCandidate:
    return DefenceCandidate(actions=(SetTargeting(tid, mode),), cost=0.0, label=f"tgt:{tname}#{tid}->{mode}",
                            kind="extra")


def _o(lost: int, dead: bool = False) -> ForkOutcome:
    return ForkOutcome(verdict="dead" if dead else "survived", set_key="scan", lives_lost=lost,
                       death_tick=1 if dead else None)


def _deep(rows):
    return {str(c.label): _scan_key(o) for c, o in rows}


def test_t16148_boost_kept_for_an_equal_targeting_hold():
    boost, rhs = _power("TowerPower_Boost"), _power("TrackPower_RedHotSpikes")
    first, strong = _tgt(280, "BombTo", "First"), _tgt(280, "BombTo", "Strong")
    # the log's "best" rows: all four -0 over the short window; at depth the targeting changes lose a life or two
    # (rows below the log's top four), the powers none: the depth key ranked Boost first
    pick = [(boost, _o(0)), (rhs, _o(0)), (first, _o(0)), (strong, _o(0))]
    deep = _deep([(boost, _o(0)), (rhs, _o(0)), (first, _o(1)), (strong, _o(2))])
    c, o, note = _pick_hold(pick, deep, 10)
    assert c.label == "tgt:BombTo#280->First", c.label
    assert note == "scan.power_kept: power:Boost kept, tgt:BombTo#280->First holds (loses 1 <= 10 at depth)"
    # equal at depth too: the free targeting change already won the tie (no power passed over, no note)
    c, o, note = _pick_hold(pick, _deep([(x, _o(0)) for x, _ in pick]), 10)
    assert c.label.startswith("tgt:") and note is None


def test_t17521_last_spikes_kept_for_a_targeting_change_within_tolerance():
    rhs = _power("TrackPower_RedHotSpikes")
    first = _tgt(712, "Bloonc", "First")
    pick = [(rhs, _o(0)), (first, _o(0))]
    deep = _deep([(rhs, _o(0)), (first, _o(1))])
    c, _o2, note = _pick_hold(pick, deep, 10)
    assert c.label == "tgt:Bloonc#712->First"
    assert note is not None and note.startswith("scan.power_kept: power:RedHotSpikes kept, tgt:Bloonc#712->First")
    assert "loses 1 <= 10 at depth" in note


def test_only_the_power_holds_at_depth():
    rhs = _power("TrackPower_RedHotSpikes")
    first = _tgt(712, "Bloonc", "First")
    pick = [(rhs, _o(0)), (first, _o(2))]
    deep = _deep([(rhs, _o(0)), (first, _o(25))])
    c, _o2, note = _pick_hold(pick, deep, 10)
    assert c.label == "power:RedHotSpikes" and note is None
    # dead at depth: no hold either
    c, _o2, note = _pick_hold(pick, _deep([(rhs, _o(0)), (first, _o(0, dead=True))]), 10)
    assert c.label == "power:RedHotSpikes" and note is None


def test_no_depth_stage_free_hold_beats_power_and_purchases_keep_their_order():
    boost = _power("TowerPower_Boost")
    first = _tgt(280, "BombTo", "First")
    up = DefenceCandidate(actions=(SetTargeting(1, "Strong"),), cost=300.0, label="up:x", kind="extra")
    c, _o2, note = _pick_hold([(boost, _o(0)), (first, _o(3)), (up, _o(0))], {}, 10)
    assert c.label == "tgt:BombTo#280->First" and note is None  # the cost tie's ability-before-power order
    # a priced purchase is not a free hold: the power still beats it on cost (the power_over rule decides those)
    c, _o2, note = _pick_hold([(boost, _o(0)), (up, _o(0))], {}, 10)
    assert c.label == "power:Boost" and note is None
