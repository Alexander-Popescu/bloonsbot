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
    c = preset("default,kill_save_payouts=3,attack=0,fix_lead_ticks=6")
    assert c.kill_save_payouts == 3 and c.attack is False and c.fix_lead_ticks == 6
    assert preset("off").defence is False and preset("off").attack is False
    assert isinstance(preset("default"), SearchConfig)
    for gone in ("base_rushes", "kill_lives_margin", "threat_variants", "planner_replan"):  # removed 2026-10-19
        assert not hasattr(SearchConfig(), gone)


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


def _short_match(gd, p0, p1, max_round, bind=True):
    from bloonsim.decision.arena import loadout_towers
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round,
                      loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
    m = Match.new(cfg, gd)
    for i, p in enumerate((p0, p1)):
        if bind and hasattr(p, "bind_match"):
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
    # the interval belief (decision/belief.py): sends inferred from the bloons on our track, true upper bounds
    assert model.sends.waves and model.towers
    assert true.income <= model.income().hi + 1e-6
    assert true.cash <= model.cash().hi + 1e-6
    # the opponent's cash in the belief state is the cash model's (SearchConfig.cash_bound, decision/bounds.py):
    # worst_case = the upper bound with the margins (the expectation before 2026-10-19); the default (lenient) =
    # its estimate, inside the belief's interval and below the worst case
    from bloonsim.decision.bounds import live_cash

    worst = model.cash_hi(me.scfg.opp_cash_margin, me.scfg.opp_cash_abs)
    bw = build_belief(m.state, gd, 0, model, me.scfg.with_(cash_bound="worst_case"))
    assert bw.players[1].cash == pytest.approx(worst)
    b = build_belief(m.state, gd, 0, model, me.scfg)
    assert me.scfg.cash_bound == "lenient"
    assert b.players[1].cash == pytest.approx(live_cash(model, me.scfg))
    assert model.cash().lo - 1e-6 <= b.players[1].cash <= min(worst, model.wealth().hi) + 1e-6
    assert all(a.player == 0 for a in b.pending_actions)
    assert not any(x.sender == 1 and x.kind in ("sent_wave", "bloon_boost") for x in b.network)
    assert len(b.sides[0].spawner.send_queue) <= 1
    assert b.players[0].synced_opponent_cash is None
    assert m.state.players[1].cash == true.cash  # the true state is untouched


@pytest.mark.needs_game_data
def test_search_player_without_match_is_the_base_strategy(gd):
    """Unbound (no belief state: nothing threatens, nothing kills), the spend decision plays the line: the base
    strategy's build order and eco policy, exactly the scripted player's purchases with its reflexes off (no
    scheduled rushes, no power reflexes, no reactive-defence alert: those are not the decision player's)."""
    from dataclasses import replace

    from bloonsim.decision.player import SearchPlayer
    from bloonsim.players.scripted import DefencePolicy, PowerPolicy, ScriptedPlayer, load_strategy

    def run(p0):
        return _short_match(gd, p0, ScriptedPlayer(load_strategy("meta"), gd=gd), max_round=4, bind=False)

    sp = SearchPlayer(preset("default"), gd=gd)
    assert not sp.cfg.rushes and not sp.cfg.rush_schedule  # scripted rushes are off for the search player
    a = run(sp)
    line_only = replace(load_strategy("meta"), rushes=(), rush_schedule=(), defence=DefencePolicy(enabled=False),
                        tower_boost=PowerPolicy(enabled=False), red_hot_spikes=PowerPolicy(enabled=False))
    b = run(ScriptedPlayer(line_only, gd=gd))
    assert a.digest() == b.digest()
    assert sp.stats["by_kind"].get("place") and sp.stats["by_kind"].get("send")  # it built and sent eco
    assert not sp.stats["by_kind"].get("power")


# ---------------------------------------------------------------------------------------------------------------
# B4a: nothing under bloonsim/decision/ reads the match outside the Observation (static audit + runtime guard)
# ---------------------------------------------------------------------------------------------------------------

def _decision_sources():
    import pathlib

    import bloonsim.decision as pkg

    root = pathlib.Path(pkg.__file__).parent
    return sorted(root.glob("*.py"))


def test_b4a_static_audit():
    """No ``x._match.<attr>`` anywhere, no ``.events.since`` (the match's EventLog API: decisions read
    ``Observation.events``), and ``match.state`` only inside the privileged gateways of :mod:`.belief`."""
    import ast

    from bloonsim.decision.belief import PRIVILEGED_READERS

    bad = []
    for path in _decision_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        func_of: dict[int, str] = {}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    func_of.setdefault(id(n), fn.name)  # outermost first; nested defs keep the outer name
        for n in ast.walk(tree):
            if not isinstance(n, ast.Attribute):
                continue
            v = n.value
            where = f"{path.name}:{n.lineno}"
            if isinstance(v, ast.Attribute) and v.attr == "_match":
                bad.append(f"{where}: ._match.{n.attr}")
            if n.attr == "since" and isinstance(v, ast.Attribute) and v.attr == "events":
                bad.append(f"{where}: .events.since")
            if n.attr == "state" and isinstance(v, ast.Name) and v.id in ("match", "_match") and \
                    func_of.get(id(n)) not in PRIVILEGED_READERS:
                bad.append(f"{where}: {v.id}.state outside {PRIVILEGED_READERS}")
    assert not bad, bad


class _GuardedMatch:
    """The bound match of a headless game: any attribute read from a frame under ``bloonsim/decision/`` other than
    the privileged gateways (``belief.PRIVILEGED_READERS``) is recorded (the player swallows exceptions in its search,
    so the guard records instead of only raising)."""

    def __init__(self, match):
        object.__setattr__(self, "_m", match)
        object.__setattr__(self, "violations", [])
        object.__setattr__(self, "reads", 0)

    def __getattribute__(self, name):
        if name in ("_m", "violations", "reads", "__class__"):
            return object.__getattribute__(self, name)
        import os
        import sys

        from bloonsim.decision.belief import PRIVILEGED_READERS

        f = sys._getframe(1)
        code = f.f_code
        dec = os.sep + os.path.join("bloonsim", "decision") + os.sep
        if dec in code.co_filename:
            if code.co_name in PRIVILEGED_READERS and code.co_filename.endswith("belief.py"):
                object.__setattr__(self, "reads", object.__getattribute__(self, "reads") + 1)
            else:
                object.__getattribute__(self, "violations").append(
                    f"{os.path.basename(code.co_filename)}:{f.f_lineno} {code.co_name} read match.{name}")
                raise AssertionError(f"B4a: privileged read of match.{name} from {code.co_name}")
        return getattr(object.__getattribute__(self, "_m"), name)


@pytest.mark.needs_game_data
@pytest.mark.parametrize("spec", ["search:default,attack=0", "search:default,attack=0,belief=ledger"])
def test_b4a_headless_match_reads_only_observations(gd, spec):
    """A headless match (SearchPlayer with the vulnerability finder and its reaction policy, against the meta
    strategy's rushes) with a guarded match handle: the only reads are the belief / audit gateways, the policy saw
    the opponent's sends through ``Observation.own_field_sends``."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ps = [make_player(spec, gd), make_player("meta", gd)]
    cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    guard = _GuardedMatch(m)
    ps[0].bind_match(guard, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < 7:
        drive(m, slots, 600)
    p = ps[0]
    assert not guard.violations, guard.violations[:5]
    assert not [o for o in p.orders if "error" in o], p.orders
    assert guard.reads > 0  # the belief gateway ran (the forks need a state)
    assert p.reactions is not None and p.reactions._rbe, "no opponent send seen through own_field_sends"
    if "ledger" in spec:
        assert p.model.sends_seen > 0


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
