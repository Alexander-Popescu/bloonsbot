"""Reproduction (docs/decision/DIAG_BR_2026-10-19.md): a "robust kill" of the kill finder that one ordinary purchase
of the defender holds.

Game 3 of ``tools/evaluate.py --bot search --opponent br --seed 1`` (the_rift, the bot on side 1, br on side 0;
afd7465 defaults). At tick 19075 the bot's kill think calls ``1xZebraSpaced1+1xMOABSpaced1|allout|boost:first``
($1625) a robust kill: the kill finder's fork (``KillFinder.run``, br's Tower Boost / Red Hot Spikes /
sell-and-upgrade reactions) kills br at ~tick 20630, on the bot's belief and on the true state alike. In the match the
bot sends it (order at 19107) and br loses 0 lives: br holds $3399 at that round start and its scripted build buys one
upgrade (tower 2, path 0) at tick 19096, before the first rush bloon spawns. The true-state fork with that single
upgrade added loses 0 lives. The fork's defender model spends its cash only through ``sell_buy`` (eco towers sold,
then the *cheapest* legal upgrades first, at the first spawn), which spreads $3399 over cheap tiers and still dies.

The test asserts the discrepancy as it is today; a fix of the defender model (e.g. the defender's affordable
purchase that holds best, or its plan's next build steps, as a reaction) should flip the first assertion, and the
test should then be inverted. Slow: it replays the game to round 18 (about 30-60 s).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.needs_game_data, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[2]
KEY = "1xZebraSpaced1+1xMOABSpaced1|allout|boost:first"
TICK = 19075


class _Stop(Exception):
    pass


def test_repro_kill_finder_robust_kill_held_by_one_planned_upgrade() -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import argparse

    import diagnose_game as dg

    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.belief import build_belief
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.match.actions import ActivatePower, SendBloons, UpgradeTower
    from bloonsim.match.snapshot import clone_state

    gd = load_game_data()
    args = argparse.Namespace(index=3, seed=1, bot="search", opponent="br", variant=None,
                              maps="park,the_rift,offside,shipwreck,hydro_dam", max_minutes=40.0, from_round=99,
                              sample_s=1e9, oracle_plans=0, oracle_forks=0, replay_window_s=40.0)
    job, meta, _ = dg.make_job(args, gd)
    assert meta.map_name == "the_rift" and meta.bot_side == 1
    d = dg.Diag(args, gd, job, meta)
    got: dict = {}

    def hook(dd, i, t, obs):  # noqa: ANN001
        if i != 1 or t != TICK:
            return
        bot = dd.slots[1].player.inner
        cfg = bot.scfg
        true_ms = dd.r.state
        belief = build_belief(true_ms, gd, 1, bot.model, cfg)
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in bot._pending)
        lat = lattice_for_state(belief, 1, gd, cash=cash, income=float(obs.me.income or 0.0),
                                spacing_options=cfg.kill_finder_spacings, horizon_s=cfg.kill_horizon_s,
                                max_pairs=cfg.kill_finder_pairs)
        plan = next((q for p0 in lat.plans(4096) for q in [p0, *lat.siblings(p0)] if q.key == KEY), None)
        assert plan is not None
        reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
        for name, ms in (("belief", belief), ("true", clone_state(true_ms, drop_events=True))):
            kf = KillFinder(ms, 0, gd, sim_s=cfg.kill_sim_s, reactions=reactions)
            try:
                got[name] = kf.run(plan, kf.reactions).verdict
            finally:
                kf.close()
        # the plan on the true state plus br's one purchase of the match (UpgradeTower(2, path 0) at tick 19096)
        rr = dd.r.clone()
        l0 = rr.lives(0)
        acts = [(t_, 1, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                for so, t_ in zip(plan.sends, plan.purchase_ticks)]
        acts.append((plan.boost_tick, 1, ActivatePower(BLOON_BOOST)))
        acts.append((19096, 0, UpgradeTower(2, 0)))
        for t_, p, a in sorted(acts, key=lambda x: x[0]):
            rr.submit(p, a, at_tick=max(t_, rr.tick))
        end = max(plan.purchase_ticks) + 90 * 60
        while not rr.over and rr.tick < end:
            rr.step(min(600, end - rr.tick))
        got["with_upgrade_lost"] = l0 - rr.lives(0)
        raise _Stop

    d.hook = hook
    with pytest.raises(_Stop):
        d.play()
    # today: the finder's robust kill (belief and true state agree: not a belief error) ...
    assert got["belief"] == "kill" and got["true"] == "kill"
    # ... that one affordable upgrade the defender really bought holds completely
    assert got["with_upgrade_lost"] == 0
