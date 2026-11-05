"""[m9] e10_match9b t32252 (round 25): the kill gate called 1xZOMGSpaced1|human|boost:first ($9,000) a robust kill of his
78 lives; the game took 0. kill_truth: frozen fork kill 78/78 (leak t35074), his recorded inputs replayed held (5/78),
saving input Super 2-2 -> 2-3 (he kept his cash and sold a Dartling for it). The ``save`` reaction set (cash kept for
his dearest reachable next tier) must hold the ZOMG there, so the plan is no longer a robust kill."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

SESSION = game_data_path("live_sessions") / "e10_match9b"
TRACE = SESSION / "traces" / "validation" / "btdb_20261105_005539_park_Arena_m1.btrace"
GATE = 32252


def test_m9_recheck_failed_order_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """kill.recheck: an order whose send-time re-check fails is dropped before its first send (fake finder)."""
    from types import SimpleNamespace

    from bloonsim.decision import killfinder
    from bloonsim.decision.actions import KillOrder
    from bloonsim.decision.player import SearchPlayer

    monkeypatch.setattr(killfinder, "recheck_order", lambda *a, **k: (False, "save+tower_boost", 0, 78))

    class Act:
        out: list = []

        def emit(self, obs, a):  # noqa: ANN001
            raise AssertionError("a send went out after a failed re-check")

    k = KillOrder(sends=[("ZOMGSpaced1", False, False)], boost=True, created=100, expires=10_000,
                  label="1xZOMGSpaced1|human|boost:first", cost=9000.0)
    rows: list = []
    me = SimpleNamespace(
        _kill=k, _kill_cancelled={}, kill_gate_stats={}, spend_stats={}, orders=[], behaviour={"kill.recheck": True},
        scfg=SimpleNamespace(kill_sim_s=60.0, kill_finder_margin=0.0, kill_finder_assume_ready=False, strip_other=False),
        _locked_sets=lambda: set(), _kill_reactions=lambda: ("income",), _defender_model=lambda obs: {},
        _belief=lambda c="vuln": None, _gd_=lambda: None, _option_row=lambda *a: rows.append(a),
        _kill_sig=None, _next_kill=0, spec=None)  # [speculate] no speculator: the re-check path reads self.spec
    obs = SimpleNamespace(tick=150, round=25, player=0)
    assert SearchPlayer._kill_orders(me, obs, Act()) is False
    assert me._kill is None and me.spend_stats["kill_recheck_dropped"] == 1
    assert any("kill re-check failed at t150: save+tower_boost 0/78" in o for o in me.orders)


@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match9b absent (git-ignored)")
@pytest.mark.xfail(strict=False, reason="open: save (+sell, +powers) buys one tier (t34234, leak t35074 -> t36104), "
                   "up1 leaks at t34965; the pro's hold also needed the Sniper 2-3 he built in the 840-tick "
                   "gate-to-send delay (the send-time re-check, not done yet)")
def test_m9_zomg_save_holds() -> None:
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.trace.position import position_at
    from tools.kill_truth import plan_from_dict

    pos = position_at(TRACE, GATE)
    plan = plan_from_dict({"key": "1xZOMGSpaced1|human|boost:first", "composition": [["ZOMGSpaced1", 1]],
                           "purchase_ticks": [GATE], "boost_tick": GATE, "first_spawn_tick": GATE,
                           "boost": "first", "spacing": "human", "tick0": GATE, "cost": 9000.0})
    kf = KillFinder(pos.fork(), pos.opponent, pos.gd, sim_s=60.0, reactions=("income", "tower_boost", "powers"),
                    attacker_cash=10294.2, robust_mode="single")
    try:
        sets = kf.save_sets()
        assert sets and all(s in kf.robust_sets() for s in sets)
        frozen = kf.run(plan, ())
        runs = {s[0]: kf.run(plan, s) for s in sets}
    finally:
        kf.close()
    assert frozen.verdict == "kill"  # the shipped frozen fork: the ZOMG leaks
    # robust = every set kills; one held set is enough for "not a robust kill"
    assert any(f.verdict != "kill" for f in runs.values()), \
        {k: (f.verdict, f.lives_taken, f.leak_tick, f.choices) for k, f in runs.items()}
