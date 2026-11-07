"""Opponent belief (decision/belief.py, decision/sendinfer.py): true bounds from the Observation only.

The probe player decides with a scripted strategy and feeds every Observation (one per tick, the real-bot setting)
to an :class:`OpponentBelief`; the test alone reads the true match state to check the belief against it.
"""

from __future__ import annotations

import pytest

from bloonsim.analysis.eco import payout_ticks

PAYOUTS = set(payout_ticks(0.0, 0, 200_000))


class Probe:
    """Plays ``inner`` and keeps an OpponentBelief; samples (belief, truth) at every income tick and every 30
    ticks (test-only access to the match)."""

    name = "probe"

    def __init__(self, inner, gd, match_ref):
        self.inner, self.gd, self.ref = inner, gd, match_ref
        self.belief = None
        self.outside: list[tuple] = []
        self.power_checks = 0
        self.power_bad: list[tuple] = []

    def reset(self, info):
        from bloonsim.opponent.interval_belief import OpponentBelief

        self.inner.reset(info)
        self.belief = OpponentBelief(self.gd, info.player, map_name=info.map_name, map_side=info.my_map_side)

    def act(self, obs):
        b = self.belief
        b.update(obs)
        ms = self.ref[0].state
        if (obs.tick - 1) in PAYOUTS or obs.tick % 30 == 0:
            b.audit(ms)
            t, lo, hi, x = b.samples[-1]
            if not lo - 1e-6 <= x <= hi + 1e-6:
                self.outside.append((t, lo, hi, x, ms.round.current))
            self._check_powers(ms, obs.tick)
        return self.inner.act(obs)

    def _check_powers(self, ms, tick):
        from bloonsim.match import powers as mpowers

        opp = 1 - self.belief.me
        pb = {p.power: p for p in self.belief.powers(tick)}
        for t in ms.players[opp].powers:
            p = pb.get(t.power)
            cd = float(mpowers.cooldown_of(ms, self.gd, opp, t.power))
            ready = max(0.0, cd - float(t.elapsed))
            self.power_checks += 1
            if p is None or p.uses_left != t.max_uses - t.uses or not p.ready_in_lo - 1e-6 <= ready <= p.ready_in_hi + 1e-6:
                self.power_bad.append((tick, t.power, t.uses, ready, p))


def play_probe(gd, map_name, obs_spec, opp_spec, max_round):
    from tests.decision._players import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ref = [None]
    me = Probe(make_player(obs_spec, gd), gd, ref)
    opp = make_player(opp_spec, gd)
    cfg = MatchConfig(map_name=map_name, seed=1, max_round=max_round,
                      loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg, gd)
    ref[0] = m
    slots = (PlayerSlot(player=me, decision_period_ticks=1), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    return m, me


def _widths(probe):
    s = probe.belief.samples
    w = sorted(hi - lo for _, lo, hi, _ in s)
    over = sorted(hi - x for _, _, hi, x in s)
    return {"samples": len(s), "width_median": w[len(w) // 2], "width_max": w[-1],
            "hi_over_true_median": over[len(over) // 2], "hi_over_true_max": over[-1]}


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("map_name,obs_spec,opp_spec,max_round,source", [
    ("park", "meta", "bank_farmer", 19, "cash_bank"),  # Monkey Bank, withdrawn on 15 and 18
    ("offside", "easy", "pool:greedy_farm", 12, "cash_collectable"),  # six farms, bananas collected
    ("the_rift", "meta", "meta", 16, "send_eco"),  # pure send eco
])
def test_true_cash_inside_the_interval(gd, map_name, obs_spec, opp_spec, max_round, source):
    m, probe = play_probe(gd, map_name, obs_spec, opp_spec, max_round)
    st = m.state.players[1].stats
    assert st.get(source, 0) > 0, st  # the scenario really used that income source
    assert len(probe.belief.samples) > 200
    assert not probe.outside, probe.outside[:5]
    inc = probe.belief.income()
    assert inc.lo - 1e-6 <= m.state.players[1].income <= inc.hi + 1e-6
    print(map_name, opp_spec, _widths(probe))


@pytest.mark.needs_game_data
def test_send_inference_and_power_tracking(gd):
    """Every wave inferred from the bloons on our track is the send the opponent bought (FIFO order), its price
    inside the inferred range; the opponent's power uses and ready times match the true trackers."""
    m, probe = play_probe(gd, "park", "meta", "meta", 14)
    buys = [e for e in m.state.events.events if e.kind.value == "send_purchased" and e.player == 1]
    waves = [w for w in probe.belief.sends.waves if w.closed]
    assert len(waves) > 50 and len(buys) >= len(waves)
    for w, e in zip(waves, buys):
        assert w.certain and not w.fallback, w.describe()
        assert e.data["bloonset"] in w.names, (w.describe(), e.data)
        assert w.cost_lo - 1e-6 <= float(e.data["cost"]) <= w.cost_hi + 1e-6, (w.describe(), e.data)
        assert w.buy_lo <= e.tick <= w.buy_hi, (w.describe(), e.tick)
    ambiguous = sum(1 for w in waves if len(w.candidates) > 1)
    assert ambiguous <= len(waves) // 4
    assert probe.power_checks > 100 and not probe.power_bad, probe.power_bad[:3]
    assert any(p.used_ticks for p in probe.belief.powers())  # meta boosts its round-13 push


def test_price_bounds_and_econ(gd):
    from bloonsim.opponent.interval_belief import price_bounds, tower_econ

    lo, hi = price_bounds(gd, "BananaFarm", 0, 0, 0, 3, new=True)
    assert lo == hi == 1100 + 250 + 3500 + 2800
    lo, hi = price_bounds(gd, "BananaFarm", 0, 0, 0, 0, new=True, villages=1)
    assert lo == 990 and hi == 1100
    bank = tower_econ(gd, "BananaFarm", 0, 3)
    assert bank.bank_deposit_hi == 45 * 15 and bank.bank_cap == 5000 and bank.income_hi == 30
    farm = tower_econ(gd, "BananaFarm", 2, 0)
    assert farm.banana_round_hi == 7 * 60 and not farm.bank_deposit_hi


def test_send_timing_helpers():
    from bloonsim.opponent.sendinfer import first_delay_ticks, gaps, spawn_offsets

    offs = spawn_offsets(8, 0.1)  # RedGroup1
    assert len(offs) == 8 and set(gaps(8, 0.1)) <= {5, 6, 7}
    assert first_delay_ticks(1, 1.0) >= 119  # CeramicSpaced1: two intervals before the first bloon
    assert first_delay_ticks(1, 0.2) <= 25  # CeramicGroup1
