"""[T7] RuleCore (``bloonsim/decision_core/rules.py``): today's root rules on synthetic TableSets (no forks, no game
data): P1 by the hold row and the ANSWER table, P3 by the RUSH table with the boosted forced-spend rule, P2 by the
economy moves' eco_value, hold otherwise; every decision carries the table versions it read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

TICK = 1000


def _ours(cash=1000.0, farms=(), banks=(), defence=()):
    return SimpleNamespace(cash=float(cash), round=13, farms=tuple(farms), banks=tuple(banks),
                           defence=tuple(defence))


def _answer(key, pde, *, rank_eco=None, eco_delta=0.0, cost=0.0, sells=(), kind="upgrade", tid=5, forks=13,
            e_lives=0.0, refused=False):
    from bloonsim.lab.answers import AnswerSpec
    from bloonsim.match.actions import SellTower, UpgradeTower

    acts = tuple((0, SellTower(int(t))) for t, _v in sells)
    acts += ((48, UpgradeTower(int(tid), 0)),) if kind != "hold" else ()
    spec = AnswerSpec(kind=kind, actions=acts if kind != "hold" else (), cost=float(cost), sells=tuple(sells),
                      net_cash=float(cost) - sum(v for _t, v in sells), key=key)
    return {"key": key, "base_tick": TICK, "kind": "answer", "confidence": {"forks": forks}, "answer_kind": kind,
            "spec": spec.to_dict(), "cost": float(cost), "sells": [[int(t), float(v)] for t, v in sells],
            "net_cash": spec.net_cash, "priced_cost": float(cost), "eco_delta": float(eco_delta),
            "p_death_expected": float(pde), "passes_p1": pde <= 0.02, "rank_eco": rank_eco,
            "rank_survive_rush": 1, "e_lives_lost": float(e_lives), "refused": refused,
            "p_death_by_horizon": {"now": float(pde)}}


def _plan(boost_tick=None):
    from bloonsim.rush.enumerate import _plan_to_dict, _plan_from_dict

    d = {"sends": [["YellowGroup1", False, True]] * 3, "purchase_ticks": [TICK + 10, TICK + 22, TICK + 34],
         "wave_starts": [TICK + 20], "wave_pops": [0], "first_spawn_tick": TICK + 20, "boost_tick": boost_tick,
         "composition": [["Yellow", 3]], "spacing": "allout", "boost": "none" if boost_tick is None else "exit",
         "fraction": 1.0, "level": 0, "cost": 405.0, "eco": 0.0, "rbe": 69, "prior": 0.0, "tick0": TICK,
         "family": [[], [], "allout", "none" if boost_tick is None else "exit"]}
    return _plan_to_dict(_plan_from_dict(d))


def _rush(key, p_kill, worst, *, e_lives=60.0, eco_delta=-400.0, forced=0.0, boost="none", cost=405.0, forks=5,
          sells=()):
    return {"key": key, "base_tick": TICK, "kind": "rush", "confidence": {"forks": forks}, "p_kill": p_kill,
            "p_kill_worst": worst, "e_his_lives_lost": e_lives, "eco_delta": eco_delta, "e_his_forced_spend": forced,
            "boost": boost, "cost": cost, "sells": list(sells), "rank": p_kill * e_lives,
            "spec": {"plan": _plan(None if boost == "none" else TICK + 30)}}


def _tables(answers=(), rushes=(), threats=(), ours=None):
    from bloonsim.lab.store import TableStore

    store = TableStore()

    def mut(d):
        d.eco = (ours if ours is not None else _ours(), None)
        for r in answers:
            d.put("answer", r)
        for r in rushes:
            d.put("rush", r)
        for r in threats:
            d.put("threat", r)

    store.publish(mut, tick=TICK)
    return store.latest()


def _decide(snap, moves=(), belief=None, **kw):
    from bloonsim.decision_core.interface import CoreContext
    from bloonsim.decision_core.rules import RuleCore

    return RuleCore(**kw).decide(snap, belief=belief, tick=TICK, ctx=CoreContext(economy_moves=tuple(moves)))


def _move(key, gain, cost, move="farm.tier"):
    from bloonsim.economy.moves import EconomyMove
    from bloonsim.match.actions import UpgradeTower

    return EconomyMove(key=key, move=move, actions=((48, UpgradeTower(7, 0)),), cost=float(cost),
                       eco_gain={"+3": float(gain), "end": float(gain)}, tower_id=7)


# ------------------------------------------------------------------------------------------------------------------
# P1
# ------------------------------------------------------------------------------------------------------------------

def test_no_hold_row_no_decision():
    assert _decide(_tables(answers=[_answer("up:a", 0.0, rank_eco=1)])) is None


def test_hold_fails_p1_best_passing_answer_by_rank_eco():
    snap = _tables(answers=[_answer("hold", 0.3, kind="hold", rank_eco=5),
                            _answer("up:cheap_fail", 0.05, rank_eco=3, eco_delta=-100, cost=100),
                            _answer("up:dear", 0.0, rank_eco=2, eco_delta=-900, cost=900, tid=6),
                            _answer("up:best", 0.01, rank_eco=1, eco_delta=-500, cost=500, tid=7)])
    d = _decide(snap)
    assert d.kind == "answer" and d.how == "p1" and d.keys["answer"] == "up:best"
    assert d.p1["hold_p_death"] == pytest.approx(0.3) and not d.p1["hold_passes"]
    assert d.actions[0][0] == 0 and type(d.actions[0][1]).__name__ == "UpgradeTower"
    assert d.actions[0][1].tower_id == 7 and d.cost == 500.0


def test_nothing_passes_lowest_p_death_with_sells():
    snap = _tables(answers=[_answer("hold", 0.4, kind="hold", rank_eco=3),
                            _answer("up:a", 0.2, rank_eco=1, cost=300),
                            _answer("sell:9|up:b", 0.1, rank_eco=2, cost=2000, sells=((9, 700.0),), kind="sell_fund",
                                    tid=6)])
    d = _decide(snap)
    assert d.how == "lethal" and d.keys["answer"] == "sell:9|up:b"
    assert d.sells == (9,)
    names = [type(a).__name__ for _o, a in d.actions]
    assert names == ["SellTower", "UpgradeTower"] and d.actions[0][0] == 0


def test_economy_rows_and_refused_rows_are_not_p1_answers():
    snap = _tables(answers=[_answer("hold", 0.3, kind="hold", rank_eco=4),
                            _answer("eco:withdraw:3", 0.0, rank_eco=1, kind="economy"),
                            _answer("up:refused", 0.0, rank_eco=2, refused=True),
                            _answer("up:ok", 0.0, rank_eco=3, cost=200)])
    assert _decide(snap).keys["answer"] == "up:ok"


# ------------------------------------------------------------------------------------------------------------------
# P3
# ------------------------------------------------------------------------------------------------------------------

_SAFE = [_answer("hold", 0.0, kind="hold", rank_eco=1)]


def test_rush_kill_and_worst_branch_sent():
    d = _decide(_tables(answers=_SAFE, rushes=[_rush("r:yellow", 0.6, 0.4)]))
    assert d.kind == "rush" and d.how == "p3" and d.keys["rush"] == "r:yellow"
    assert d.p3["kills"] and d.p3["p_kill"] == pytest.approx(0.6)
    assert [type(a).__name__ for _o, a in d.actions] == ["SendBloons"] * 3
    assert [o for o, _a in d.actions] == [0, 12, 24]


def test_rush_weak_worst_branch_not_sent():
    d = _decide(_tables(answers=_SAFE, rushes=[_rush("r:yellow", 0.6, 0.2)]))
    assert d.kind == "hold" and d.keys["rush"] is None
    assert d.p3["best_p_kill"]["key"] == "r:yellow"


def test_narrow_belief_lowers_the_threshold():
    belief = SimpleNamespace(row=lambda t: {"p": {"a": 0.8, "b": 0.15, "c": 0.05}})
    snap = _tables(answers=_SAFE, rushes=[_rush("r:y", 0.45, 0.35)])
    assert _decide(snap).kind == "hold"
    d = _decide(snap, belief=belief)
    assert d.kind == "rush" and d.p3["threshold"] == pytest.approx(0.4)


def test_boosted_forced_spend_rush_sent_unboosted_not():
    rows = [_rush("r:boost", 0.1, 0.05, eco_delta=-1000.0, forced=2000.0, boost="exit"),
            _rush("r:plain", 0.1, 0.05, eco_delta=-1000.0, forced=2000.0)]
    d = _decide(_tables(answers=_SAFE, rushes=rows))
    assert d.kind == "rush" and d.how == "p3:boost" and d.keys["rush"] == "r:boost" and not d.p3["kills"]
    d2 = _decide(_tables(answers=_SAFE, rushes=[_rush("r:boost", 0.1, 0.05, eco_delta=-1000.0, forced=1400.0,
                                                      boost="exit")]))
    assert d2.kind == "hold"  # 1,400 < 1.5 x 1,000
    d3 = _decide(_tables(answers=_SAFE, rushes=[rows[1]]))
    assert d3.kind == "hold"


def test_killing_rows_beat_forced_spend_rows():
    rows = [_rush("r:force", 0.1, 0.05, e_lives=140.0, eco_delta=-100.0, forced=900.0, boost="exit"),
            _rush("r:kill", 0.7, 0.5, e_lives=80.0)]
    assert _decide(_tables(answers=_SAFE, rushes=rows)).keys["rush"] == "r:kill"


def test_rush_needs_p1_of_its_spend():
    # the hold passes, the only passing defensive answer costs $900; a $405 rush from $1,000 leaves $595
    answers = [_answer("hold", 0.0, kind="hold", rank_eco=2), _answer("up:fix", 0.0, rank_eco=1, cost=900)]
    d = _decide(_tables(answers=answers, rushes=[_rush("r:y", 0.9, 0.8)]))
    assert d.kind == "hold" and "p3_p1_refused:r:y" in d.flags
    d2 = _decide(_tables(answers=answers, rushes=[_rush("r:y", 0.9, 0.8)], ours=_ours(cash=2000.0)))
    assert d2.kind == "rush"


def test_rush_selling_a_defence_tower_is_refused():
    ours = _ours(cash=500.0, defence=(SimpleNamespace(tower_id=11, sell_value=800.0),))
    rows = [_rush("r:l2", 0.1, 0.05, eco_delta=-500.0, forced=3000.0, boost="exit", cost=1200.0, sells=(11,))]
    d = _decide(_tables(answers=_SAFE, rushes=rows, ours=ours))
    assert d.kind == "hold" and "p3_defence_sell:r:l2" in d.flags


def test_rushes_below_the_fork_count_are_not_read():
    d = _decide(_tables(answers=_SAFE, rushes=[_rush("r:y", 0.9, 0.9, forks=2)]))
    assert d.kind == "hold" and d.p3["rows"] == 0


# ------------------------------------------------------------------------------------------------------------------
# P2 and hold
# ------------------------------------------------------------------------------------------------------------------

def test_economy_move_chosen_when_safe():
    moves = [_move("eco:farm.tier:7.0->10", 900.0, 500.0), _move("eco:withdraw:3", 0.0, 0.0, move="withdraw"),
             _move("eco:farm.place:x", 600.0, 250.0, move="farm.place")]
    d = _decide(_tables(answers=_SAFE), moves=moves)
    assert d.kind == "economy" and d.how == "p2" and d.keys["economy"] == "eco:farm.tier:7.0->10"
    assert d.p2["eco_value"] == pytest.approx(400.0)
    assert d.actions[0][0] == 0  # the enact offset is not a wait


def test_economy_ties_go_to_the_owner_priors():
    moves = [_move("eco:farm.place:x", 600.0, 200.0, move="farm.place"), _move("eco:z.tier", 900.0, 500.0)]
    assert _decide(_tables(answers=_SAFE), moves=moves).keys["economy"] == "eco:z.tier"  # upgrades over towers


def test_economy_move_with_its_own_failing_answer_row_is_refused():
    moves = [_move("eco:farm.tier:7.0->10", 900.0, 500.0)]
    answers = _SAFE + [_answer("eco:farm.tier:7.0->10", 0.05, kind="economy", rank_eco=2)]
    d = _decide(_tables(answers=answers), moves=moves)
    assert d.kind == "hold" and d.p2["p1_passing"] == 0


def test_hold_otherwise():
    moves = [_move("eco:farm.tier:7.0->10", 300.0, 500.0)]
    d = _decide(_tables(answers=_SAFE), moves=moves)
    assert d.kind == "hold" and d.how == "hold" and d.actions == () and d.transaction() is None
    assert d.p2["best"]["eco_value"] == pytest.approx(-200.0)


def test_table_versions_recorded_and_transaction_built():
    from bloonsim.lab.store import thaw

    snap = _tables(answers=_SAFE, rushes=[_rush("r:yellow", 0.6, 0.4)])
    d = _decide(snap)
    assert d.tables_version == snap.version and d.table_versions == thaw(snap.table_versions)
    assert d.table_versions["rush"] == snap.version and d.table_versions["answer"] == snap.version
    out = d.to_dict()
    assert out["keys"]["rush"] == "r:yellow" and out["table_versions"] == thaw(snap.table_versions)
    assert len(out["actions"]) == 3 and out["token"] == d.token and len(d.token) == 12
    tx = d.transaction()
    assert tx is not None and len(tx.steps) == 3 and tx.source == "rush:r:yellow" and tx.token == d.token
