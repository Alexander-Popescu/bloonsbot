"""Decision layer: opponent model, belief scrubbing, executors, searches, SearchPlayer fallback, arena."""

from __future__ import annotations

import pytest

from bloonsim.behaviour.config import SearchConfig, preset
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
    from bloonsim.fork.inline import InlineExecutor, PoolExecutor, Rollout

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
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from tests.decision._players import loadout_towers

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


# ---------------------------------------------------------------------------------------------------------------
# B4a: no decision module reads the match outside the Observation (static audit + runtime guard)
# ---------------------------------------------------------------------------------------------------------------

# The decision code the audit scans (the former ``bloonsim/decision/`` package, dissolved 2026-11-07): the belief and
# its privileged gateways, the opponent cash model, the instant reaction policy, the forkers, the search, the lab.
_AUDITED = ("opponent/interval_belief.py", "opponent/cash_model.py", "opponent/instant.py",
            "fork/vulnfinder.py", "fork/killfinder.py", "search/*.py", "lab/*.py")


def _decision_sources():
    import pathlib

    import bloonsim as pkg

    root = pathlib.Path(pkg.__file__).parent
    return sorted({p for pat in _AUDITED for p in root.glob(pat)})


def test_b4a_static_audit():
    """No ``x._match.<attr>`` anywhere, no ``.events.since`` (the match's EventLog API: decisions read
    ``Observation.events``), and ``match.state`` only inside the privileged gateways of
    :mod:`bloonsim.opponent.interval_belief`. Not vacuous: the scope holds the belief and the gateways' own reads are
    seen."""
    import ast

    from bloonsim.opponent.interval_belief import PRIVILEGED_READERS

    sources = _decision_sources()
    names = {f"{p.parent.name}/{p.name}" for p in sources}
    assert {"opponent/interval_belief.py", "fork/vulnfinder.py", "search/player.py"} <= names, names
    bad, gateway_reads = [], 0
    for path in sources:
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
            if n.attr == "state" and isinstance(v, ast.Name) and v.id in ("match", "_match"):
                if func_of.get(id(n)) in PRIVILEGED_READERS:
                    gateway_reads += 1
                else:
                    bad.append(f"{where}: {v.id}.state outside {PRIVILEGED_READERS}")
    assert not bad, bad
    assert gateway_reads >= len(PRIVILEGED_READERS), gateway_reads  # the gateways were scanned


class _GuardedMatch:
    """The bound match of a headless game: any attribute read from a frame under a decision package (search,
    opponent, loadout, fork, economy, rush, behaviour, lab) other than the privileged gateways
    (``interval_belief.PRIVILEGED_READERS``) is recorded (the player swallows exceptions in its search,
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

        from bloonsim.opponent.interval_belief import PRIVILEGED_READERS

        f = sys._getframe(1)
        code = f.f_code
        dirs = [os.sep + os.path.join("bloonsim", d) + os.sep
                for d in ("search", "opponent", "loadout", "fork", "economy", "rush", "behaviour", "lab")]
        if any(d in code.co_filename for d in dirs):
            # the gateways: the belief's privileged readers, the root player's fork base (search/player.py)
            if (code.co_name in PRIVILEGED_READERS and
                    code.co_filename.endswith(os.path.join("opponent", "interval_belief.py"))) or \
                    (code.co_name == "_fork_state" and code.co_filename.endswith(os.path.join("search", "player.py"))):
                object.__setattr__(self, "reads", object.__getattribute__(self, "reads") + 1)
            else:
                object.__getattribute__(self, "violations").append(
                    f"{os.path.basename(code.co_filename)}:{f.f_lineno} {code.co_name} read match.{name}")
                raise AssertionError(f"B4a: privileged read of match.{name} from {code.co_name}")
        return getattr(object.__getattribute__(self, "_m"), name)


@pytest.mark.needs_game_data
def test_b4a_headless_match_reads_only_observations(gd):
    """A headless match ([W10] the root player, against the meta strategy) with a guarded match handle: nothing under
    a decision package (``bloonsim/search``, ``opponent``, ``fork``, ...) reads the match but the root player's fork
    base (``RootPlayer._fork_state``); the root decided, without an error, from Observations."""
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from tests.decision._players import loadout_towers, make_player

    ps = [make_player("search", gd), make_player("meta", gd)]
    cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    guard = _GuardedMatch(m)
    ps[0].bind_match(guard, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < 3:
        drive(m, slots, 600)
    p = ps[0]
    assert not guard.violations, guard.violations[:5]
    assert not [n for n in p.notes if "error" in n], p.notes
    assert guard.reads > 0 and p.decisions > 0  # the fork base was read: the root forked and decided
