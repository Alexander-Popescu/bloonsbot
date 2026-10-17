"""Decision layer: opponent model, belief scrubbing, executors, searches, SearchPlayer fallback, arena."""

from __future__ import annotations

import pytest

from bloonsim.decision.config import SearchConfig, preset
from bloonsim.match.config import Loadout, MatchConfig

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _scenario_state(gd, *, my_cash=650.0, opp_cash=650.0, opp_lives=150, my_towers=(), opp_towers=(), rnd=6):
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=my_cash, income=300.0, lives=150, towers=tuple(my_towers)),
                           PlayerSpec(cash=opp_cash, income=300.0, lives=opp_lives, towers=tuple(opp_towers))),
                  natural_waves="none")
    return build_state(sc, gd)


def _book_spot(side: str, tower: str, k: int = 0):
    from bloonsim.maps_ai.book import load_book, side_spots

    return side_spots(load_book(), "park", side)[tower][k]


def test_preset_overrides():
    c = preset("default,kill_lives_margin=0.5,attack=0,threat_variants=3")
    assert c.kill_lives_margin == 0.5 and c.attack is False and c.threat_variants == 3
    assert preset("off").defence is False and preset("off").attack is False
    assert isinstance(preset("default"), SearchConfig)


@pytest.mark.needs_game_data
def test_kill_check_finds_lethal_rush_on_weak_board(gd):
    from bloonsim.decision.executor import InlineExecutor
    from bloonsim.decision.search import kill_check
    from bloonsim.match.scenario import TowerSpec

    x, y = _book_spot("right", "Bloonchipper")
    # base Bloonchipper (was 0/1): BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3) -- the slower
    # rushes spend longer in range and a 0/1 chipper pops every affordable one
    ms = _scenario_state(gd, my_cash=1500.0, opp_lives=20, rnd=2,
                         opp_towers=(TowerSpec("Bloonchipper", x, y, ()),))
    cfg = SearchConfig(kill_variants=3, kill_boosted=0, kill_refine=2, kill_sim_s=20.0)
    rep = kill_check(ms, gd, 0, cfg, InlineExecutor(), cash=1500.0, income=300.0)
    assert not rep.already
    assert rep.lethal and rep.option is not None
    assert rep.option.cost <= 1200.0
    # the refined rush is no more expensive than the largest lethal one evaluated
    assert rep.option.cost <= min(e.option.cost for e in rep.evaluated if e.result.dead[1])


@pytest.mark.needs_game_data
def test_threat_check_and_fix_on_empty_board(gd):
    from bloonsim.decision.executor import InlineExecutor
    from bloonsim.decision.search import DefenceCandidate, fix_search, threat_check
    from bloonsim.match.actions import PlaceTower

    ms = _scenario_state(gd, my_cash=2000.0, opp_cash=400.0)
    cfg = SearchConfig(threat_variants=3, threat_boosted=0, threat_sim_s=12.0, fix_threats=1)
    ex = InlineExecutor()
    rep = threat_check(ms, gd, 0, cfg, ex, opp_cash=400.0, opp_income=300.0)
    assert not rep.safe and rep.failing
    x, y = _book_spot("left", "Bloonchipper")
    wx, wy = _book_spot("left", "MonkeyApprentice")
    cands = [DefenceCandidate((PlaceTower("Bloonchipper", x, y),), 600.0, "chip"),
             DefenceCandidate((PlaceTower("Bloonchipper", x, y), PlaceTower("MonkeyApprentice", wx, wy)), 1100.0,
                              "chip+wiz")]
    fix = fix_search(ms, gd, 0, cfg, ex, rep, cands)
    assert fix.choice is not None
    assert fix.lives_lost < fix.baseline_lost
    assert ex.stats.jobs == len(rep.evaluated) + 2 * min(len(rep.failing), cfg.fix_threats)


@pytest.mark.needs_game_data
def test_inline_and_pool_executors_agree(gd):
    from bloonsim.analysis.coverage import rush_job
    from bloonsim.analysis.sends import Rush
    from bloonsim.decision.executor import InlineExecutor, PoolExecutor, Rollout

    ms = _scenario_state(gd)
    jobs = [Rollout(rush_job(Rush.homogeneous("RedGroup1", n), 0, gd, sim_s=6.0)) for n in (1, 3)]
    a = InlineExecutor().run(ms, gd, jobs)
    pool = PoolExecutor(gd, workers=2)
    try:
        b = pool.run(ms, gd, jobs)
    finally:
        pool.close()
    assert [(r.lives_lost, r.end_tick, r.reason) for r in a] == [(r.lives_lost, r.end_tick, r.reason) for r in b]


def _short_match(gd, p0, p1, max_round):
    from bloonsim.decision.arena import loadout_towers
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round,
                      loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
    m = Match.new(cfg, gd)
    for i, p in enumerate((p0, p1)):
        if hasattr(p, "bind_match"):
            p.bind_match(m, i)
    slots = (PlayerSlot(p0, 6), PlayerSlot(p1, 6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 300)
    return m


@pytest.mark.needs_game_data
def test_opponent_model_and_belief(gd):
    from bloonsim.decision.belief import build_belief
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    me = SearchPlayer(preset("off"), gd=gd)
    opp = ScriptedPlayer(load_strategy("meta"), gd=gd)
    m = _short_match(gd, me, opp, max_round=4)
    true = m.state.players[1]
    model = me.model
    assert model.sends_seen > 0 and model.towers
    # sends still queued or in flight are invisible: the estimate may be above the truth by their cost only
    assert abs(model.income_est - true.income) <= 40.0
    assert model.cash_est >= true.cash - 150.0
    b = build_belief(m.state, gd, 0, model, me.scfg)
    assert b.players[1].cash == pytest.approx(model.cash_hi(me.scfg.opp_cash_margin, me.scfg.opp_cash_abs))
    assert all(a.player == 0 for a in b.pending_actions)
    assert not any(x.sender == 1 and x.kind in ("sent_wave", "bloon_boost") for x in b.network)
    assert len(b.sides[0].spawner.send_queue) <= 1
    assert b.players[0].synced_opponent_cash is None
    assert m.state.players[1].cash == true.cash  # the true state is untouched


@pytest.mark.needs_game_data
def test_search_player_without_match_is_the_base_strategy(gd):
    """Unbound (no belief state available), SearchPlayer plays exactly its scripted base plan."""
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    def run(p0):
        return _short_match(gd, p0, ScriptedPlayer(load_strategy("meta"), gd=gd), max_round=3)

    a = run(SearchPlayer(preset("default"), gd=gd))
    b = run(ScriptedPlayer(load_strategy("meta"), gd=gd))
    assert a.digest() == b.digest()


def test_arena_summary():
    from bloonsim.decision.arena import format_summary, head_to_head_jobs, summarize

    jobs = head_to_head_jobs("search", ("meta",), maps=("park",), seeds=(1,))
    assert [(j.p0, j.p1) for j in jobs] == [("search", "meta"), ("meta", "search")]
    recs = [{"map": "park", "p0": "search", "p1": "meta", "seed": 1, "winner": 0},
            {"map": "park", "p0": "meta", "p1": "search", "seed": 1, "winner": None},
            {"map": "park", "p0": "meta", "p1": "search", "seed": 1, "error": "x"}]
    s = summarize(recs, "search")
    assert s["by_opponent"]["meta"] == [1, 0, 1] and s["errors"] == 1
    assert "75%" in format_summary(s)
