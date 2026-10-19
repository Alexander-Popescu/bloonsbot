"""The visible-cash path (docs/decision/DESIGN.md section 9 "Visible cash", the design of record since 2026-10-19):
the live bot reads the opponent's cash, income and send queue from the client's memory (``VisibilityConfig.memory()``,
NET_SYNCED: the value of the last net tick, every 2 s), and the evaluation harness plays every match under that view.
The cash model then plans with the exact value (no slack, no caps, no banking regime) and projects it forward as
cash + income x payouts."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data


def _native():
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")


def test_harness_default_is_the_memory_view(gd):
    from bloonsim.decision.arena import MatchJob
    from bloonsim.eval.harness import EvalConfig, _config_dict, build_jobs
    from bloonsim.match.config import VisibilityConfig, visibility_preset

    assert EvalConfig().visibility == "memory" and MatchJob("park", "meta", "meta").visibility == "memory"
    jobs, _ = build_jobs(EvalConfig(bot="meta", opponent="meta", maps=("park",)), gd, 0, 1)
    assert jobs[0].config.visibility == (VisibilityConfig.memory(), VisibilityConfig.memory())
    jobs, _ = build_jobs(EvalConfig(bot="meta", opponent="meta", maps=("park",), visibility="hidden"), gd, 0, 1)
    assert jobs[0].config.visibility == (VisibilityConfig(), VisibilityConfig())
    assert _config_dict(EvalConfig())["visibility"] == "memory"  # stamped in every summary
    assert visibility_preset("full")[0] == VisibilityConfig.full()
    with pytest.raises(ValueError):
        visibility_preset("nope")


_RUN: dict[str, tuple] = {}


def _memory_match(gd):
    """Meta (player 0, the observer: its belief fed with every Observation under the memory view) against meta to
    round 10; per decision: (tick, true opponent cash, synced value the observer holds, planned cash, estimate),
    plus the belief at the end."""
    if "run" in _RUN:
        return _RUN["run"]
    import copy

    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.bounds import OpponentCashModel, live_cash
    from bloonsim.decision.config import preset
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    cfg = preset("default")
    rows: list[tuple] = []
    ref: list = [None]

    class Probe:
        name = "probe"

        def __init__(self):
            self.inner = make_player("meta", gd)

        def reset(self, info):
            self.inner.reset(info)
            self.b = OpponentBelief(gd, info.player, map_name=info.map_name, map_side=info.my_map_side)

        def act(self, obs):
            self.b.update(obs)
            st = ref[0].state
            rows.append((obs.tick, float(st.players[1].cash), obs.opponent.cash, live_cash(self.b, cfg),
                         OpponentCashModel.preset("lenient").estimate(self.b)))
            return self.inner.act(obs)

    me, opp = Probe(), make_player("meta", gd)
    mc = MatchConfig(map_name="park", seed=1, max_round=10, core="cpp_full", visibility=visibility_preset("memory"),
                     loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))))
    m = Match.new(mc, gd)
    ref[0] = m
    slots = (PlayerSlot(player=me, decision_period_ticks=6), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    _RUN["run"] = (rows, copy.deepcopy(me.b))
    return _RUN["run"]


def test_memory_view_gives_the_finders_the_exact_cash(gd):
    """Under the memory view the cash the finders plan with (``bounds.live_cash``, the default preset) is the
    synced value: exact at every decision where the sync is fresh (planned == the opponent's true cash), never below
    the synced value, at most one payout above it, from the measured source with no behaviour regime."""
    _native()
    from bloonsim.decision.belief import NET_SYNC_TICKS

    rows, b = _memory_match(gd)
    assert b.queue_visible  # the send queue on our field is part of the memory view
    fresh = 0
    for tick, true, synced, planned, e in rows:
        if synced is None:
            continue
        assert e.source == "measured" and e.regime == "exact", (tick, e.describe())
        assert planned >= synced - 1e-6 and planned == pytest.approx(e.cash)
        # at most the one payout that can fall between the last net tick (2 s) and now
        assert planned <= synced + dict(e.parts)["income"] + 1e-6, (tick, synced, planned)
        if synced == true and b._payouts_between(tick - NET_SYNC_TICKS, tick) == 0:
            fresh += 1
            assert planned == pytest.approx(true), (tick, true, planned, e.describe())
    assert fresh >= 0.25 * len(rows), (fresh, len(rows))


def test_projection_over_two_payouts(gd):
    """Ahead of now the measured path is the exact value plus income x payouts (plus the visible farms' bananas at
    a round start in between): no bank fraction, no rush cap, no slack."""
    _native()
    from bloonsim.decision.bounds import OpponentCashModel
    from bloonsim.decision.checkpoints import round_start_ticks

    _, b = _memory_match(gd)
    now = int(b.last_tick)
    pays = [p for p in b.payouts if p >= now][:2]
    end = pays[1] + 1  # two payouts in [now, end)
    assert b._payouts_between(now, end) == 2
    rnd = max(int(b.round), 0)
    starts = round_start_ticks(b.gd, now, rnd, b.sends.round_starts.get(rnd), rnd + 2)
    banana = sum(b.per_round_hi(r)[0] for r, (_, lt) in starts.items() if now < lt < end)
    e = OpponentCashModel.preset("lenient").estimate(b, end, starts)
    inc = b.income().hi
    assert e.source == "measured" and e.regime == "exact"
    assert e.cash == pytest.approx(min(b.wealth().hi + 2 * inc + banana, e.hi)), e.describe()
    assert dict(e.parts)["projected"] == pytest.approx(2 * inc + banana)
    assert "banked" not in dict(e.parts) and "rush_cap" not in dict(e.parts)
