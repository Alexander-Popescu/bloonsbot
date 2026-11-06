"""W2 belief fixes (PLAN §3A, SPEC §2.7), pinned against the recorded live traces (skipped when a session is absent):

1. his board whole: both boards as the decision log writes them equal the trace frame's live towers at every round
   start (diff rows 0; ``tools/transaction_bench.py belief`` reports it for all sessions);
2. an AcePlane is never a tower row (``declog._board``, ``speculate.board_hash``);
3. his cash = the mirror corrected by his purchases / sends / sells since the last net tick and the fitted payout lag
   (``Importer.cash_estimate``, the Observation's ``opponent.cash`` live): within $100 of the next net-tick value far
   more often than the raw net-tick value the Observation showed before;
4. bank balances by model on import (``TowerState.bank.balance``, ``Importer._banks``);
5. ``ability_ready`` for his towers from their weapon state (``live.state.memory_observation``);
6. rush events from sends on OUR field only (``opponent_branches.rush_events_from`` / ``his_rush_on_our_field``);
7. our Ace's flight path on import equals the frame's aircraft record.
"""

from __future__ import annotations

import importlib.util
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tests.conftest import game_data_path

SESSIONS = game_data_path("live_sessions")
BENCH = Path(__file__).resolve().parents[2] / "tools" / "transaction_bench.py"


def _have(name: str) -> bool:
    d = SESSIONS / name / "traces" / "validation"
    return d.is_dir() and any(d.glob("*.btrace"))


def _skip(name: str):
    return pytest.mark.skipif(not _have(name), reason=f"{name} absent (git-ignored live session)")


@lru_cache(maxsize=None)
def _bench():
    spec = importlib.util.spec_from_file_location("transaction_bench", BENCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@lru_cache(maxsize=None)
def belief(name: str) -> dict:
    return _bench().belief_session(SESSIONS / name, every=100000)


# ------------------------------------------------------------------------------------------------------------------
# 1, 3, 5, 7 on the recorded traces
# ------------------------------------------------------------------------------------------------------------------
@_skip("e10_match17_ceramic")
def test_belief_m17_boards_cash_flight_abilities():
    r = belief("e10_match17_ceramic")
    assert r["checks"] >= 20
    assert r["diff_rows"] == 0, r["diffs"]  # before fix 2: 16 AcePlane rows (diff_rows_before)
    assert r["diff_rows_before"] > 0
    assert r["flight_n"] > 0 and r["flight_bad"] == 0
    assert r["cash_within_100_estimate"] >= 0.95  # PLAN §3A on this match (the old net-tick value: 0.45)
    assert r["cash_within_100_synced"] < 0.5
    ab = r["abilities"]  # every recorded UseAbility went out with the slot ready (IDLE) per the import
    assert ab["n"] == 15 and ab["ready_at_decision"] == ab["n"] and ab["unknown"] == 0


@_skip("e10_match5")
def test_belief_m5_boards_and_cash():
    r = belief("e10_match5")
    assert r["diff_rows"] == 0 and r["diff_rows_before"] == 28, r["diffs"]
    assert r["flight_bad"] == 0
    assert r["cash_within_100_estimate"] > r["cash_within_100_synced"] + 0.1  # 0.85 vs 0.69


@_skip("e10_match17_ceramic")
def test_his_towers_carry_ability_timers_and_his_cash_is_the_estimate():
    from bloonsim.trace.position import positions_at

    tr = next((SESSIONS / "e10_match17_ceramic" / "traces" / "validation").glob("*.btrace"))
    p = positions_at(tr, [15000])[15000]
    o = p.obs()
    assert o.opponent_board.towers and all(t.ability_ready is not None for t in o.opponent_board.towers)
    assert o.opponent.cash == pytest.approx(p.importer.cash_estimate(p.opponent))


# ------------------------------------------------------------------------------------------------------------------
# 4: bank balances on import
# ------------------------------------------------------------------------------------------------------------------
@_skip("e10_match15_ceramic")
def test_his_banks_have_a_modelled_balance_within_the_cap():
    from bloonsim.trace.position import positions_at

    tr = next((SESSIONS / "e10_match15_ceramic" / "traces" / "validation").glob("*.btrace"))
    p = positions_at(tr, [20000])[20000]
    banks = [t for t in p.state.sides[p.opponent].towers.values()
             if t.kind == "tower" and t.type_name == "BananaFarm" and t.p2 >= 3 and t.bank is not None]
    assert banks, "e10_match15: his 0-3 bank (r8) / 1-4 bank (r13) on the board at t20000"
    assert any(t.bank.balance > 0 for t in banks)
    assert all(0.0 <= t.bank.balance <= t.bank.max_money + 1e-6 for t in banks)


# ------------------------------------------------------------------------------------------------------------------
# 2: aircraft rows (unit)
# ------------------------------------------------------------------------------------------------------------------
def _view(kind: str, typ: str, x: float = 10.0):
    return NS(id=1, type_name=typ, x=x, y=20.0, p1=1, p2=2, kind=kind, targeting="First")


def test_aircraft_are_never_tower_rows():
    from bloonsim.decision.declog import _board
    from bloonsim.decision.speculate import board_hash

    bv = NS(towers=(_view("tower", "MonkeyAce"), _view("aircraft", "AcePlane")))
    assert [r[0] for r in _board(bv)] == ["MonkeyAce"]
    moved = NS(towers=(_view("tower", "MonkeyAce"), _view("aircraft", "AcePlane", x=99.0)))
    assert board_hash(bv.towers) == board_hash(moved.towers)  # a flying plane does not change the board


# ------------------------------------------------------------------------------------------------------------------
# 6: rush events from our field only (unit)
# ------------------------------------------------------------------------------------------------------------------
def _ctx(network=(), field=(), queue=()):
    from bloonsim.match.events import EventLog

    side = NS(spawner=NS(send_queue=list(queue)))
    st = NS(sides=[side, NS(spawner=NS(send_queue=[]))], network=list(network), events=EventLog())
    return NS(me=0, state=st, obs=NS(own_field_sends=tuple(field)), tick=1000)


def test_his_send_messages_are_not_a_rush_on_our_field():
    from bloonsim.decision.plan.opponent_branches import his_rush_on_our_field, rush_events_from

    msg = NS(kind="sent_wave", sender=1, bloonset="CeramicGroup1", camo=False, regrow=False)
    assert his_rush_on_our_field(_ctx(network=[msg])) is False  # in flight, not on our track: no event yet
    seen = (990, "CeramicGroup1", "Ceramic", 1, 4, True)
    assert his_rush_on_our_field(_ctx(field=[seen])) is True
    assert rush_events_from(NS(own_field_sends=(seen,))) == [(990, "CeramicGroup1", "Ceramic")]
    eco = (990, "RedGroup1", "Red", 1, 8, True)
    assert rush_events_from(NS(own_field_sends=(eco,))) == []
