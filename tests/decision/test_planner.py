"""Planner: line format and converter, adversarial line evaluation, search, in-match use (decision/planner.py)."""

from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from bloonsim.decision.lines import (EcoWindow, Line, line_from_config, line_from_dict, line_to_dict, strategy_line,
                                     stored_line)
from bloonsim.decision.planner import EvalConfig, LineEval, SearchRng, evaluate_lines, mutate, normalize_windows
from bloonsim.players.scripted import load_strategy

#: small evaluation budgets for the tests (two early checkpoints, the adversary trajectory only)
EARLY = EvalConfig(checkpoints=(4, 8), probes=(8,), kinds=("adversary",), max_round=9)
#: the "now" threat: the adversary's real cash (no bank window), the plain line (no checkpoint reserve)
EARLY_NOW = EARLY.with_(bank_rounds=0, cash_source="true", respect_reserve=False)


def _native():
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")


def bad_line() -> Line:
    """Meta's opening chipper, everything else deferred by 20 rounds, eco from round 1: no defence to speak of."""
    line = strategy_line("meta", rushes=False)
    build = tuple(s if i == 0 else replace(s, min_round=s.min_round + 20, by_round=s.deadline() + 20)
                  for i, s in enumerate(line.build))
    eco = (replace(line.eco[0], policy=replace(line.eco[0].policy, start_round=1)),)
    return replace(line, name="bad", build=build, eco=eco)


# ---------------------------------------------------------------------------------------------------- format

@pytest.mark.parametrize("name", ["meta", "easy"])
def test_converter_round_trip(name):
    cfg = load_strategy(name)
    line = line_from_config(cfg)
    assert line.is_plain()
    assert line.to_config() == cfg  # the scripted plan is a line: meta is the search's initial point
    back = line_from_dict(json.loads(json.dumps(line_to_dict(line))))
    assert back == line and back.to_config() == cfg


def test_multi_window_line_json_and_validation():
    line = strategy_line("meta", rushes=False)
    w0 = line.eco[0]
    two = replace(line, eco=(w0, EcoWindow(12, replace(w0.policy, enabled=False), 300.0)))
    two = two.with_step(1, min_cash=200.0, book_slot=1)
    assert not two.is_plain()
    assert two.window(11) is w0 and two.window(12).reserve == 300.0
    assert line_from_dict(json.loads(json.dumps(line_to_dict(two)))) == two
    from bloonsim.decision.lines import line_diff

    d = line_diff(line, two)
    assert d[0].startswith("eco: ") and "keep $300" in d[0] and d[1].startswith("step 1 ") and len(d) == 2
    with pytest.raises(ValueError):
        replace(line, eco=(EcoWindow(3, w0.policy),))  # the first window must start at round 0


def test_mutation_is_deterministic_and_valid():
    base = strategy_line("meta", rushes=False)

    def run(seed):
        rng = SearchRng(seed)
        out, cur = [], base
        for _ in range(40):
            cur = mutate(cur, rng, n_steps=6, n_ops=2)
            cur.to_config()  # a valid build order
            assert cur.eco == normalize_windows(cur.eco)
            out.append(cur)
        return out

    a, b = run(7), run(7)
    assert a == b
    assert any(x != base for x in a)
    # mutations stay inside the searched parameters: same steps (kind/ref/path/tower) in the same order
    for x in a:
        assert [(s.kind, s.ref, s.path, s.tower) for s in x.build] == \
               [(s.kind, s.ref, s.path, s.tower) for s in base.build]


# ---------------------------------------------------------------------------------------------------- engine

@pytest.mark.needs_game_data
def test_meta_line_reproduces_the_scripted_player(gd):
    """The converted meta line, played by LinePlayer (also with a behaviour-neutral split of its eco window),
    issues exactly the scripted meta player's actions in a headless match on the C++ engine."""
    _native()
    from bloonsim.match.pool import PlayerSpec, meta_jobs, play_match

    job = replace(meta_jobs(1, maps=("park",), max_round=8, seed=3)[0], record_actions=True)
    ref = play_match(job, gd)
    line_spec = PlayerSpec(strategy="meta", factory="bloonsim.decision.lines:line_player_factory")
    got = play_match(replace(job, players=(line_spec, job.players[1])), gd)
    assert ref.action_log and got.action_log == ref.action_log
    assert got.state_hash == ref.state_hash

    from bloonsim.decision.planner import play_trajectory

    meta = strategy_line("meta")
    split = replace(meta, eco=(meta.eco[0], replace(meta.eco[0], from_round=5)))  # identical policy in both
    a: list = []
    b: list = []
    ecfg = EvalConfig(checkpoints=(), probes=(6,), kinds=("mirror",), max_round=7)
    ta = play_trajectory(meta, "park", "mirror", ecfg, gd, record=a)
    tb = play_trajectory(split, "park", "mirror", ecfg, gd, record=b)
    assert a == b and ta.probes == tb.probes


@pytest.mark.needs_game_data
def test_adversary_finds_the_weakness_of_a_bad_line(gd):
    """The checkpoint adversary (rush lattice, kill-finder forks, the opponent's real cash: no bank window) breaks a
    line without defence; the meta line holds the same checkpoints. (Against the default two-round bank of the
    belief's bound nothing holds round 8 yet: see DESIGN §8.)"""
    _native()
    bad, good = evaluate_lines([(bad_line(), "park"), (strategy_line("meta", rushes=False), "park")],
                               EARLY_NOW, workers=0, gd=gd)
    assert not bad.feasible and bad.first_break is not None and bad.first_break <= 8
    worst = next(c for c in bad.checkpoints if not c.held)
    assert worst.worst and (worst.worst_dead or worst.worst_lost > worst.tolerance or worst.worst_unresolved)
    assert all(c.held for c in good.checkpoints), good.summary()
    assert good.key() < bad.key()


@pytest.mark.needs_game_data
def test_incomplete_checkpoint_is_not_held(gd):
    """B1 (REVIEW_CORRECTNESS_2026-10-19): a checkpoint whose vulnerability report did not judge every enumerated
    plan (``evaluated < plans_total``: the finder's budget ran out) is not held, whatever the judged plans say."""
    _native()
    tight = EARLY_NOW.with_(vuln_forks=2)
    (ev,) = evaluate_lines([(strategy_line("meta", rushes=False), "park")], tight, workers=0, gd=gd)
    cut = [c for c in ev.checkpoints if c.plans_total and c.evaluated < c.plans_total]
    assert cut, ev.summary()
    for c in ev.checkpoints:
        if c.evaluated < c.plans_total:
            assert not c.held and not c.complete, c
        if c.held:
            assert c.complete, c


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_stored_lines_pass_the_regression_gate(gd):
    """decision/plans/: each stored line re-evaluated under its recorded evaluation config breaks no checkpoint
    that the recorded evaluation held (``gate``; ``strict=True`` is the D2 criterion, see ROADMAP)."""
    _native()
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.decision.planner import gate

    maps = sorted(p.stem for p in PLANS_DIR.glob("*.json"))
    if not maps:
        pytest.skip("no stored lines")
    evs = gate(maps, workers=8, gd=gd)
    for m in maps:
        rec = stored_line(m).meta["eval"]["best"]
        assert evs[m].broken == rec["broken"] and round(evs[m].eco_adv, 1) == rec["eco_adv"]  # deterministic
        # B1: every checkpoint judged completely under the recorded budget (an exhausted report is never held)
        cut = [(c.round, c.evaluated, c.plans_total) for c in evs[m].checkpoints if not c.complete]
        assert not cut, (m, cut)
        assert [c.round for c in evs[m].checkpoints if c.held] == \
               [int(w[0]) for w in rec["worst"] if w[3] == "held"], m


def test_stored_lines_record_the_default_budget():
    """The stored lines were evaluated with the planner's default vulnerability-finder budget, and their recorded
    evaluation is complete at every checkpoint (DESIGN §9.5: 128 forks complete every checkpoint, 32 did not)."""
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.decision.planner import eval_config_from_dict

    maps = sorted(p.stem for p in PLANS_DIR.glob("*.json"))
    if not maps:
        pytest.skip("no stored lines")
    for m in maps:
        meta = stored_line(m).meta
        assert eval_config_from_dict(meta["eval_config"]).vuln_forks == EvalConfig().vuln_forks, m
        cps = meta["eval"]["best"]["checkpoints"]
        assert cps and all(c.get("complete") is True for c in cps), (m, cps)


@pytest.mark.needs_game_data
def test_evaluation_is_deterministic_across_workers(gd):
    _native()
    ecfg = EvalConfig(checkpoints=(4,), probes=(5,), kinds=("adversary", "eco"), max_round=5)
    items = [(strategy_line("meta", rushes=False), "park"), (bad_line(), "park")]

    def strip(evs: list[LineEval]):
        return [(e.key(), [(t.kind, t.winner, t.lives, t.probes, t.checkpoints) for t in e.trajs]) for e in evs]

    inline = strip(evaluate_lines(items, ecfg, workers=0, gd=gd))
    assert strip(evaluate_lines(items, ecfg, workers=0, gd=gd)) == inline
    assert strip(evaluate_lines(items, ecfg, workers=2, gd=gd)) == inline


@pytest.mark.needs_game_data
def test_search_player_uses_the_planner(gd):
    """SearchConfig.planner: the player plays the map's line and logs plan changes; off, it is the scripted path."""
    _native()
    from bloonsim.decision.arena import MatchJob, play

    rec = play(MatchJob("park", "search:planner", "meta", seed=1, max_round=9), gd)
    plan = rec["p0_report"]["plan"]
    assert plan[0].startswith("line ")
    assert rec["lives"][0] > 0
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    assert SearchPlayer(preset("default"), gd=gd).line_planner is None


@pytest.mark.needs_game_data
def test_planner_on_unsafe_edits_the_line(gd):
    """A plan-prefix fix becomes pulled deadlines of the line; no fix becomes an eco hold until the next checkpoint."""
    from types import SimpleNamespace

    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.observation import build_observation

    tw = tuple(load_strategy("meta").towers)
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(tw), Loadout(tw)), seed=1), gd)
    p = SearchPlayer(preset("planner"), gd=gd)
    p.reset(m.info(0))
    obs = build_observation(m.state, gd, 0, m.state.config.visibility[0], 0)
    p.act(obs)
    obs = replace(obs, round=5)
    first = p.line_planner._open_steps(p, obs)[0]
    fix = SimpleNamespace(choice=DefenceCandidate(actions=(), cost=100.0, label="plan:x", kind="plan",
                                                  steps=(first,)))
    assert p.line_planner.on_unsafe(p, obs, None, fix)
    assert p.line.build[first].by_round == 5 and p.cfg.build[first].by_round == 5
    before = p.line
    assert p.line_planner.on_unsafe(p, obs, None, None)  # no fix: hold eco until the next checkpoint
    w = p.line.window(5)
    w8, b8 = p.line.window(8), before.window(8)  # from the next checkpoint on, the line is unchanged
    assert w.reserve > before.window(5).reserve and (w8.policy, w8.reserve) == (b8.policy, b8.reserve)
    assert any("hold eco" in c for c in p.line_planner.changes) and any("pull steps" in c for c in p.orders)


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_lines_per_minute_on_the_pool(gd):
    """Throughput of the full evaluation (3 trajectories to round 30, 9 checkpoints) with 8 workers, under the
    search's config (plain line, belief bound at the checkpoint; R(t) runs ~5x slower: DESIGN.md 8.2)."""
    _native()
    rng = SearchRng(3)
    base = strategy_line("meta", rushes=False)
    lines = [base] + [mutate(base, rng, n_ops=2) for _ in range(7)]
    t0 = time.perf_counter()
    ecfg = EvalConfig(bank_rounds=0, respect_reserve=False)
    evs = evaluate_lines([(ln, "park") for ln in lines], ecfg, workers=8, gd=gd)
    per_min = len(evs) / ((time.perf_counter() - t0) / 60.0)
    print(f"lines evaluated per minute (8 workers): {per_min:.1f}")
    assert len(evs) == 8 and per_min > 2.0
