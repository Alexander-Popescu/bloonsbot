"""E10 match 10b threat-think regressions on the real rebuilt positions (game_data/live_sessions/e10_match10b,
git-ignored: skipped when absent): the rush-event think at t24442 ('dead -> no fix' with threat.lethal_fewest on)
now buys the fewest-lives candidate; the r2 / r3 threat fixes (t1704, t3216) end as a reserve under
threat.buy_preemptive false (state react, nothing bought)."""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

from tests.decision._live_positions import position, requires

sys.path.insert(0, str(Path(__file__).resolve().parent))

SPEC = "default,behaviour=pro,think_mode=deferred"


def _think(name: str, event=None):  # noqa: ANN001, ANN202
    import test_queries as tq

    from bloonsim.decision import thinks

    pos = position(name)
    p, _m, obs = tq._bound_player(pos.gd, pos.fork(), spec=SPEC, me=pos.player)
    _tk, inp = p._prep_threat(obs, event, False)
    out = thinks.run_threat(inp, None, thinks.ThinkContext(gd=pos.gd, behaviour=p.behaviour, forks=None))
    p._finish_threat(obs, inp, out, None)
    return p, obs, inp, out


@requires("m10b:t24442")
def test_m10b_t24442_event_think_buys_the_fewest_lives():
    from bloonsim.decision.reactions import RushEvent

    ev = RushEvent(tick=24442, first_tick=22799, wave_tick=22799, waves=("BlackSpaced1",) * 3, cost=720.0,
                   threshold=500.0, rbe=33, reason="rush", round=21)
    p, _obs, inp, out = _think("m10b:t24442", ev)
    assert inp.extra["lethal_fewest"] is True
    fix = out.extra["fix"]
    assert fix is not None and fix.choice is not None, (fix and fix.table)
    lines = [o for o in p.orders if "lethal_fewest:" in o]
    # on the rebuilt position the FIX search itself picks the fewest-lives row (new:Ace $850, 10162 vs 20168 lost);
    # the knob's line is written only when it makes the pick
    assert fix.choice.label.startswith("new:MonkeyAc"), fix.table
    picked = out.extra.get("lethal_fewest") is not None
    assert len(lines) == int(picked) and p.spend_stats.get("lethal_fewest", 0) == int(picked)


@requires("m10b:t24442")
def test_m10b_t24442_starved_classes_still_buy(monkeypatch):
    """The live 'dead -> no fix' conditions (threat@24714 / 24991 logged classes 'hold_by:1 preempt:1 react:3
    watch:11' where the rebuild classifies 'preempt:3 react:8 watch:6', complete, not time-stopped): the class
    decision leaves the dying MOAB plan out of the fix targets and the cycle grant leaves the FIX search 0 forks.
    The absolute lethal rule puts every dead plan back, forks each candidate once and buys the fewest-lives row."""
    import test_queries as tq

    from bloonsim.decision import thinks, threats

    real = threats.decide

    def starved(rows):  # noqa: ANN001, ANN202 - the live class split: no dead plan among the targets
        d = real(rows)
        return dataclasses.replace(d, targets=tuple(r.plan for r in rows if r.action == "react")[:1])

    monkeypatch.setattr(threats, "decide", starved)
    pos = position("m10b:t24442")
    p, _m, obs = tq._bound_player(pos.gd, pos.fork(), spec=SPEC, me=pos.player)
    _tk, inp = p._prep_threat(obs, None, False)
    inp.extra["fix_forks"] = 0
    out = thinks.run_threat(inp, None, thinks.ThinkContext(gd=pos.gd, behaviour=p.behaviour, forks=None))
    dead = [v.plan.key for v in out.answer.failing if v.verdict == "dead"]
    assert dead, [(v.plan.key, v.verdict) for v in out.answer.failing]
    assert set(dead) <= {v.plan.key for v in out.extra["fix_rep"].failing}
    fix = out.extra["fix"]
    assert fix is not None and fix.choice is not None, (fix and fix.table)
    p._finish_threat(obs, inp, out, None)
    assert not any("-> no fix" in o for o in p.orders), p.orders[-4:]


def test_lethal_fewest_time_stopped_partial_table():
    """A time-stopped FIX search returns the rows it forked (here 2 of 4 candidates, no choice): a lethal forecast
    buys the fewest-lives row of that partial table (alive before dead, a later death first)."""
    from types import SimpleNamespace

    from bloonsim.decision.search import DEATH_PENALTY, FixReport
    from bloonsim.decision.thinks import lethal_fewest

    cands = [SimpleNamespace(label=k, cost=c) for k, c in (("a", 400.0), ("b", 900.0), ("c", 1500.0), ("d", 3000.0))]
    fix = FixReport(choice=None, held_all=False, lives_lost=0, baseline_lost=DEATH_PENALTY + 84,
                    table=[("a", 400.0, False, DEATH_PENALTY + 84), ("b", 900.0, False, DEATH_PENALTY + 84)])
    fix.deaths = {"-": 25000, "a": 25000, "b": 25400}
    got = lethal_fewest(fix, cands)
    assert got.choice is not None and got.choice.label == "b"
    fix.deaths = {"-": 25000, "a": 25000}  # b survives (no death): alive before dead
    fix.table[1] = ("b", 900.0, False, 60)
    assert lethal_fewest(fix, cands).choice.label == "b"


def test_lethal_fewest_event_baseline_is_the_allowance():
    """An event think's FIX baseline is the periodic allowance (here 4): without ``dead`` the knob stays silent
    (the match-10b event-think path), with the failing plan's 'dead' verdict it buys the fewest-lives row."""
    from types import SimpleNamespace

    from bloonsim.decision.search import FixReport
    from bloonsim.decision.thinks import lethal_fewest

    cands = [SimpleNamespace(label="a", cost=600.0), SimpleNamespace(label="b", cost=850.0)]
    fix = FixReport(choice=None, held_all=False, lives_lost=0, baseline_lost=4,
                    table=[("a", 600.0, False, 80), ("b", 850.0, False, 30)])
    assert lethal_fewest(fix, cands).choice is None
    assert lethal_fewest(fix, cands, dead=True).choice.label == "b"


def _reserve(name: str) -> None:
    p, obs, _inp, _out = _think(name)
    assert p.behaviour.get("threat.buy_preemptive") is False
    p._due = [dataclasses.replace(d, ready=int(obs.tick)) for d in p._due]
    p._apply_due(obs)
    need = p._need
    assert need is not None, p.orders[-6:]
    assert need.state == "react" and not need.spent, (need, p.orders[-6:])
    assert any("no pre-emptive buy" in o or "fix need" in o for o in p.orders)


@requires("m10b:t1704")
def test_m10b_t1704_fix_is_a_reserve():
    _reserve("m10b:t1704")


@requires("m10b:t3216")
def test_m10b_t3216_fix_is_a_reserve():
    _reserve("m10b:t3216")
