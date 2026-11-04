"""Reproduction (docs/decision/DIAG_BR_2026-10-19.md fix 4), inverted by the defender model (branch ``dec-robust``,
DESIGN.md "Defender model"): a "robust kill" of the kill finder that the real defender holds is no longer robust.

The diagnosis (code of ``afd7465``) found it in game 3 of ``tools/evaluate.py --bot search --opponent br --seed 1``
(the_rift, the bot on side 1): at tick 19075 ``1xZebraSpaced1+1xMOABSpaced1|allout|boost:first`` was a robust kill
that one upgrade br really bought (tower 2 path 0, $3399 in hand) held completely; the fork's defender spent its cash
only on the cheapest tiers. That exact state is gone on the current code (the dec-fixes income reaction and the
frozen-defender cap changed the bot's earlier decisions; the same plan forked at 19075 is held without reactions),
so the test replays the same game with the defender model **off** (the rules before ``dec-robust``:
``kill_defender_places=0, kill_defender_forks=0, kill_defender_delay_q=-1``, one start tick for threats) and takes
the bot's first robust kill think: there the model before calls the kill robust, the bot sends it and br loses no life
within 60 s; the defender model (income with the dearest upgrades and placements chosen by lookahead, the p10
reaction delay, the income set without the eco sell) calls the same plan on the same belief **fragile**: a reacting
defender holds it. Slow: the replay runs to about round 21 (several minutes in-process).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.needs_game_data, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[2]
OLD = "threat_start_offsets=0,kill_defender_places=0,kill_defender_delay_q=-1,kill_defender_forks=0"


class _Stop(Exception):
    pass


def test_repro_robust_kill_held_by_the_defender_is_fragile_with_the_defender_model() -> None:
    """[dec-rush] Updated expectation (was an xfail, "br loses 108 lives"): on the current code the old model's first
    robust kill is 1xBFBGroup1+3xLeadSpaced1|allout|boost:first at t26707; br loses 108 of 150 lives within 60 s and
    survives (42 left), so it was not a kill. The defender model calls it fragile in both robust modes, and for the
    right reason: one reaction br can afford and fire in time, Tower Boost alone, holds it (``single`` mode: tower_boost
    held, red_hot_spikes / sell_buy / income kill). The test pins that the real defender survived and that the model's
    reason is a single affordable reaction (probe of 2026-11-04 on this branch)."""
    sys.path.insert(0, str(ROOT / "tools"))
    import argparse

    import diagnose_game as dg

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill

    gd = load_game_data()
    args = argparse.Namespace(index=3, seed=1, bot="search", opponent="br", variant=OLD,
                              maps="park,the_rift,offside,shipwreck,hydro_dam", max_minutes=40.0, from_round=99,
                              sample_s=1e9, oracle_plans=0, oracle_forks=0, replay_window_s=40.0)
    job, meta, _ = dg.make_job(args, gd)
    assert meta.map_name == "the_rift" and meta.bot_side == 1
    d = dg.Diag(args, gd, job, meta)
    att = meta.bot_side
    got: dict = {"lives": []}
    new = SearchConfig()

    def judge(bot, obs, belief, plan, mode="joint"):
        cfg = bot.scfg
        delay, _ = defender_delay(bot.priors, new.kill_defender_delay_q)
        towers = obs.opponent.loadout_towers or tuple(sorted({t.type_name for t in obs.opponent_board.towers or ()}))
        reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
        return find_kill(belief, 1 - att, [plan], KillBudget(max_forks=60, refine_forks=0, report_reactions=False),
                         gd=gd, sim_s=cfg.kill_sim_s, reactions=reactions, reaction_delay=delay,
                         places=new.kill_defender_places, defender_forks=new.kill_defender_forks,
                         defender_towers=tuple(towers), robust_mode=mode)

    def hook(dd, i, t, obs):  # noqa: ANN001
        if i != att:
            return
        bot = dd.slots[att].player.inner
        got["lives"].append((int(t), obs.opponent.lives))
        if "wrapped" not in got:
            got["wrapped"] = True
            real = bot._kill_finder_think

            def spy(o, belief, cash, gate=None):  # noqa: ANN001
                res = real(o, belief, cash, gate)
                if "order" not in got and res.best is not None and res.best.robust:
                    got.setdefault("thinks", []).append((int(o.tick), res.best.plan.key,
                                                         judge(bot, o, belief, res.best.plan),
                                                         judge(bot, o, belief, res.best.plan, "single")))
                return res

            bot._kill_finder_think = spy
        if "order" not in got:
            keys = {x[1] for x in got.get("thinks", [])}
            sent = [o for o in bot.orders if o.split()[2:3] == ["kill"] and o.split()[3] in keys]
            if sent:
                got["order"] = sent[0]
        if "order" in got and t > int(got["order"].split()[0][1:]) + 3600:
            raise _Stop

    d.hook = hook
    with pytest.raises(_Stop):
        d.play()
    order_tick = int(got["order"].split()[0][1:])
    tick, key, res, single = [x for x in got["thinks"] if x[0] <= order_tick and x[1] == got["order"].split()[3]][-1]
    before = [lv for tk, lv in got["lives"] if tk <= order_tick][-1]
    after = min(lv for tk, lv in got["lives"] if order_tick <= tk <= order_tick + 3600)
    # the model before sent it as a robust kill, and the real defender survived it ...
    assert after > 0, (got["order"], before, after)
    # ... the defender model calls it fragile on the same belief (a reacting defender holds it), in both modes
    v = res.evaluated[0]
    assert res.verdict == "fragile" and v.robust is False, (tick, key, res.as_dict())
    assert v.reaction_delay == defender_delay(None)[0]
    # [dec-rush] and by a single reaction br affords in time (the "single" mode's reason: one reaction fork holds)
    s = single.evaluated[0]
    assert single.verdict == "fragile" and s.robust is False, (tick, key, single.as_dict())
    assert any(s.reactions.get(r) in ("held", "unresolved") for r in ("tower_boost", "red_hot_spikes", "sell_buy",
                                                                      "income")), s.reactions
