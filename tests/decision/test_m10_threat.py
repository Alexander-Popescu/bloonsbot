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
