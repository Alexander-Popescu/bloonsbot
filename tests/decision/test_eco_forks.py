"""The opponent's eco stream in the vulnerability forks (docs/decision/DESIGN.md "Eco stream in forks", branch
``dec-powers``; DIAG_BR_2026-10-19 fix 2).

Before this branch a fork judged a rush on a field without the opponent's concurrent eco sends, so an armed set's
trigger fired on the rush's first wave in the fork and on an eco wave in the match (the powers were spent there).
Board: the B3 round-10 Park board of ``test_vulnfinder`` (defender player 1); the attacker sends a scripted eco
stream (GreenGroup1 every 3 s) and then 16 x PinkGroup1 boosted (held only with Tower Boost).

Checked:

* ``eco_stream`` replays the eco waves the policy saw on our track in the last ``eco_window_s`` at that period: the
  fork's eco purchases are the scripted sender's ticks exactly; a window whose plain cost exceeds the opponent's
  income (a rush paid from the bank) is not an eco stream; non-eco bloonsets are left out;
* the rules before this branch (no eco in the fork, no power gate): the fork fires Tower Boost on the rush, the match
  on an eco wave (fork != match);
* this branch (eco in the fork, power gate): fork == match (verdict, lives, first leak, every reaction tick), and
  Tower Boost goes out on the rush, not on the eco stream.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from bloonsim.decision.reactions import (ReactionConfig, ReactionPolicy, make_trigger, reaction_catalogue,
                                         reaction_set_key, rush_classes)

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6
ECO = "GreenGroup1"
ECO_EVERY = 180  # ticks (3 s): four sends per 12 s window
PHASE_A = 15 * 60  # eco only, the defender observing, before the fork point


class EcoPlanSender:
    """The attacker: ``ECO`` at ``start + k * ECO_EVERY`` (every tick checked) plus, once given, a ``PlanSender``."""

    name = "eco_plan"

    def __init__(self, start: int) -> None:
        self.start = int(start)
        self.plan_sender = None
        self.sent: list[int] = []

    def reset(self, info):
        pass

    def act(self, obs):
        from bloonsim.match.actions import SendBloons

        out = self.plan_sender.act(obs) if self.plan_sender is not None else []
        t = int(obs.tick)
        if t >= self.start and (t - self.start) % ECO_EVERY == 0:
            out.append(SendBloons(ECO))
            self.sent.append(t)
        return out


def _scenario(gd, cfg):
    """(state at the fork point T0, the live match, slots, the attacker, the live policy) after PHASE_A of eco."""
    import test_vulnfinder as tv
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    ms = clone_state(tv.board(gd, "base"), drop_events=True)
    ms.players[1 - ME].cash = 100000.0
    m = Match.from_state(ms, gd)
    att = EcoPlanSender(int(ms.tick) + 1)
    pol = ReactionPolicy(gd, ME, cfg)
    dp = tv.PolicyPlayer(pol)
    slots = (PlayerSlot(player=att, decision_period_ticks=1), PlayerSlot(player=dp, decision_period_ticks=PERIOD))
    start_players(m, slots)
    t_start = int(m.state.tick)
    while int(m.state.tick) < t_start + PHASE_A:
        drive(m, slots, PERIOD)
    # the fork point: a decision with no wave left in the trigger window (the next eco wave comes in the fork)
    span = int(round(cfg.window_s * 60.0))
    while pol.window and any(int(m.state.tick) - w[0] <= span for w in pol.window) or pol._pending:
        drive(m, slots, PERIOD)
    return m, slots, att, pol, dp


def _plan(gd, ms):
    """16 x PinkGroup1 boosted, all-out from 5 s after the fork point (the B3 Tower Boost rush; an eco wave comes
    first)."""
    from bloonsim.decision.rushes import SpacingOption, lattice_for_state

    lat = lattice_for_state(ms, 1 - ME, gd, cash=1500.0, spacing_options="delay:5")
    v = lat.by_key["PinkGroup1"]
    plans = lat._build((v,), (16,), (1.0,), 1.0, 0, [(0, SpacingOption("delay:5", start_delay_s=5.0))], ["first"])
    assert plans, "Bloon Boost not ready"
    return plans[0]


def _run(gd, cfg, gated: bool):
    """Fork at T0 and play on: (fork outcome, (lives lost, first leak, issued from T0), plan, eco schedule)."""
    from bloonsim.decision.vulnfinder import PlanSender, VulnForker, eco_stream, plain_prices
    from bloonsim.match.runner import drive
    from bloonsim.match.snapshot import clone_state

    m, slots, att, pol, dp = _scenario(gd, cfg)
    t0 = int(m.state.tick)
    st = clone_state(m.state)
    plan = _plan(gd, st)
    cat = {r.key: r for r in reaction_catalogue(st, gd, ME, cfg)}
    rs = (cat["Boost"],)
    trig = make_trigger("rbe", 10.0)
    if gated:
        eco_cls = pol.recent_classes(t0, 120 * 60)
        trig = replace(trig, power_price=max(250.0, 0.5 * plan.cost),
                       power_classes=frozenset(rush_classes(gd, plan)) - eco_cls, prices=plain_prices(st, 1 - ME, gd))
    sched = eco_stream(pol, st, ME, gd)
    vf = VulnForker(st, ME, gd, attacker_cash=100000.0, tolerance=0, next_decision=t0, period=PERIOD)
    if cfg.eco_forks:
        vf.set_eco_stream(sched)
    o = vf.run_vuln(plan, pol.fork_copy(rs, t0, trig), set_key=reaction_set_key(rs))
    vf.close()
    assert o.verdict != "error", o.note
    # the match: the same policy, armed at T0 with the same set and trigger; the plan from T0
    pol.arm(rs, t0, trig)
    att.plan_sender = PlanSender(plan)
    att.plan_sender.reset(None)
    lives0 = m.state.players[ME].lives
    n0 = len(dp.issued)
    first = None
    while m.state.tick < o.end_tick and m.result is None:
        drive(m, slots, 1)
        if first is None and m.state.players[ME].lives < lives0:
            first = m.state.tick - 1
    return o, (lives0 - m.state.players[ME].lives, first, tuple(dp.issued[n0:])), plan, sched, att


def test_eco_stream_schedule(gd):
    from bloonsim.decision.vulnfinder import eco_stream

    cfg = ReactionConfig(min_rbe=10.0, delay_ticks=0, window_s=2.0, eco_forks=True, eco_window_s=12.0)
    m, slots, att, pol, dp = _scenario(gd, cfg)
    t0 = int(m.state.tick)
    sched = eco_stream(pol, m.state, ME, gd, horizon_s=20.0)
    future = [t for t in range(att.start, t0 + 20 * 60, ECO_EVERY) if t >= t0]
    assert sched and all(bs == ECO for _, bs in sched), sched
    # the replayed purchases are the scripted sender's own ticks (those still to come at T0, within the horizon)
    assert [t for t, _ in sched] == [t for t in future if t <= sched[-1][0]], (sched, future)
    assert len(sched) >= len(future) - 4
    # off: nothing; a rush-priced window (cost above the income) is not an eco stream
    assert eco_stream(ReactionPolicy(gd, ME, replace(cfg, eco_forks=False)), m.state, ME, gd) == []
    rich = ReactionPolicy(gd, ME, cfg)
    rich.stream = [(t0 - 60 - 6 * i, ECO) for i in range(60)]  # $3600 of Green groups within 6 s
    assert eco_stream(rich, m.state, ME, gd) == []
    mixed = ReactionPolicy(gd, ME, cfg)
    mixed.stream = [(t0 - 100, "CeramicSpaced1"), (t0 - 50, ECO)]  # a Ceramic is not an eco send
    assert {bs for _, bs in eco_stream(mixed, m.state, ME, gd)} == {ECO}


def test_old_fork_fired_the_power_off_the_match(gd):
    """Before this branch: no eco in the fork, no power gate: the fork's Tower Boost goes out on the rush, the
    match's on an eco wave."""
    cfg = ReactionConfig(min_rbe=10.0, delay_ticks=0, window_s=2.0, eco_forks=False)
    o, (lost, leak, issued), plan, _, _ = _run(gd, cfg, gated=False)
    assert o.reactions and issued, (o.as_dict(), issued)
    t_fork, t_live = o.reactions[0][0], issued[0][0]
    assert t_fork >= plan.first_spawn_tick, (t_fork, plan.first_spawn_tick)
    assert t_live < plan.first_spawn_tick, (t_live, plan.first_spawn_tick)  # spent on the eco stream
    assert (t_fork, (o.lives_lost, o.leak_tick)) != (t_live, (lost, leak))


def test_eco_fork_equals_match_and_power_on_the_rush(gd):
    """This branch: the eco stream in the fork and the power gate: fork == match, Tower Boost on the rush."""
    cfg = ReactionConfig(min_rbe=10.0, delay_ticks=0, window_s=2.0, eco_forks=True, eco_window_s=12.0)
    o, (lost, leak, issued), plan, sched, att = _run(gd, cfg, gated=True)
    assert sched
    assert (lost, leak) == (o.lives_lost, o.leak_tick), (o.as_dict(), lost, leak)
    assert issued == o.reactions, (issued, o.reactions)
    boost = [t for t, a in o.reactions if "TowerPower_Boost" in a]
    assert boost and boost[0] >= plan.first_spawn_tick, (boost, plan.first_spawn_tick)
    assert o.eco > 0, o.as_dict()
