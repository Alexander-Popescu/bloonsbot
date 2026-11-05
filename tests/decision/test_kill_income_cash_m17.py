"""[kill.observed_profile cash] E10 match 17 t7565 (e10_match17_ceramic, r6): the kill scan's best
``11xBlackSpaced1+5xPinkSpaced1|human|boost:exit`` ($870, frozen 150/150) was "fragile" with ``income`` held, his
measured cash $17.1. The affordability rule (``KillFinder.unaffordable``) is right not to drop the ``income`` set:
the live fork's defender cash was his measured cash (``cash_est`` regime exact, hi = cash), and his income is $460.2
a payout (every 6 s), so the income model's upgrade + Dart placements ($3,120 on the real position) are paid from the
payouts inside the rush. Owner doctrine: an answer he can afford is never ignored. (That think's fragile verdict was
decided by ``tower_boost`` alone, 146 of 150 lives; the ``income: held`` label is the report loop's single fork.)
The session is git-ignored: the real-position test skips when it is absent."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import game_data_path

ROOT = Path(__file__).resolve().parents[2]
SESSION = game_data_path("live_sessions") / "e10_match17_ceramic"
TRACE = SESSION / "traces" / "validation" / "btdb_20261105_180624_cards_Arena_m1.btrace"
TICK = 7565
PLAN = "11xBlackSpaced1+5xPinkSpaced1|human|boost:exit"
MEASURED = 17.1  # dec.jsonl.gz kill_scan.opp_cash at t7565 (state.them.cash; cash_est measured:exact)

pytestmark = pytest.mark.skipif(not (TRACE.is_file() and (SESSION / "dec.jsonl.gz").is_file()),
                                reason="e10_match17_ceramic session absent (git-ignored)")


def _tool():
    if "kill_truth" in sys.modules:
        return sys.modules["kill_truth"]
    spec = importlib.util.spec_from_file_location("kill_truth", ROOT / "tools" / "kill_truth.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kill_truth"] = mod  # dataclasses resolve their annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m17():
    from bloonsim.decision.declog import read_log, typed
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.trace.position import positions_at

    kt = _tool()
    ks, pd = kt.best_plan_at(typed(read_log(SESSION / "dec.jsonl.gz")), TICK)
    assert ks["best"] == PLAN and abs(float(ks["opp_cash"]) - MEASURED) < 0.1
    pos = positions_at(TRACE, [int(pd["tick0"])])[int(pd["tick0"])]
    plan = kt.plan_from_dict(pd)
    kf = KillFinder(pos.fork(), pos.opponent, pos.gd, sim_s=60.0, reactions=("income",), reaction_delay=72,
                    robust_mode="single", observed_profile={"cash": MEASURED})
    frozen = kf.run(plan, ())
    income = kf.run(plan, ("income",), leak_hint=frozen.leak_tick)
    yield kf, plan, frozen, income
    kf.close()


def test_income_answer_paid_from_payouts_is_kept(m17):
    kf, plan, frozen, income = m17
    assert frozen.verdict == "kill" and frozen.lives_taken == 150
    assert income.verdict == "held"
    # he spends far more than his measured cash, but within it plus the $460 payouts inside the rush
    assert income.spent > 10 * MEASURED
    assert kf.unaffordable(income, plan) == ""


def test_answer_beyond_cash_and_payouts_is_dropped(m17):
    kf, plan, _, income = m17
    over = SimpleNamespace(spent=50_000.0, sold=0.0, verdict="held")
    why = kf.unaffordable(over, plan)
    assert why.startswith("his purchases $50000 > his cash $17 + ")
    assert "payouts x $460" in why
    # no measured cash fed: the rule is off (the rule before)
    prof = kf.observed_profile
    try:
        kf.set_profile({})
        assert kf.unaffordable(over, plan) == ""
    finally:
        kf.set_profile(prof)
