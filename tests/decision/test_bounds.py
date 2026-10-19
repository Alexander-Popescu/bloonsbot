"""Opponent cash model and leak tolerance (decision/bounds.py, decision/bounds.json; DESIGN.md section 9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bloonsim.decision.bounds import (BOUNDS_PATH, PRESETS, OpponentCashModel, leak_tolerance, live_cash, load_bounds,
                                      vuln_tolerance)
from bloonsim.decision.config import preset

ROUNDS = (4, 8, 13, 18)
_SNAPS: dict[str, list] = {}


def _native():
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")


def snapshots(gd, map_name: str = "park") -> list:
    """[(round, OpponentBelief copy, true opponent cash)] at the first decision of rounds 4, 8, 13, 18: the stored
    line of the map (else meta) as player 0 against meta, the belief fed with player 0's Observations."""
    import copy

    if map_name in _SNAPS:
        return _SNAPS[map_name]
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.lines import LinePlayer, stored_line, strategy_line
    from bloonsim.fast import Rollout
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info, new_state
    from bloonsim.match.observation import build_observation
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    line = stored_line(map_name) or strategy_line("meta", rushes=False)
    players = [LinePlayer(line, gd=gd), ScriptedPlayer(load_strategy("meta"), gd=gd)]
    cfg = MatchConfig(map_name=map_name, loadouts=tuple(Loadout(tuple(p.cfg.towers)) for p in players), seed=1,
                      max_round=max(ROUNDS) + 1, core="cpp_full")
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=True)
    slots = [PlayerSlot(p, decision_period_ticks=6) for p in players]
    st = r.state
    for i, s in enumerate(slots):
        s.player.reset(match_info(st, gd, i))
        s.next_decision_tick = max(s.next_decision_tick, st.tick)
        s.last_observed_tick = st.tick
    info = match_info(st, gd, 0)
    b = OpponentBelief(gd, 0, map_name=info.map_name, map_side=info.my_map_side)
    out = []
    want = list(ROUNDS)
    while not r.over and want:
        t = r.tick
        st = r.state
        if want and int(st.round.current) >= want[0] and b.last_tick > 0:
            out.append((want.pop(0), copy.deepcopy(b), float(st.players[1].cash)))
        for i, s in enumerate(slots):
            if t < s.next_decision_tick:
                continue
            obs = build_observation(st, gd, i, st.config.visibility[i], s.last_observed_tick)
            s.last_observed_tick = t
            if i == 0:
                b.update(obs)
            for a in s.player.act(obs) or ():
                r.submit(i, a, at_tick=t)
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        r.step(max(1, min(s.next_decision_tick for s in slots) - t))
    assert len(out) == len(ROUNDS)
    _SNAPS[map_name] = out
    return out


# ------------------------------------------------------------------------------------------------------------------
# configuration
# ------------------------------------------------------------------------------------------------------------------

def test_presets_and_config_defaults():
    d = load_bounds()
    assert set(PRESETS) <= set(d["presets"]) and d["default_preset"] == "lenient"
    assert load_bounds() is d  # loaded once
    on_disk = json.loads(Path(BOUNDS_PATH).read_text(encoding="utf-8"))
    assert on_disk["presets"].keys() == d["presets"].keys()
    lenient = OpponentCashModel.preset("lenient")
    assert lenient.name == "lenient" and lenient.mode == "estimate" and lenient.horizon_rounds == 0
    assert lenient.slack_frac == pytest.approx(0.15) and lenient.sends_seen_lower and lenient.powers == "certain"
    assert OpponentCashModel.preset() == lenient
    wc = OpponentCashModel.preset("worst_case")
    assert wc.mode == "bound" and wc.horizon_rounds == 2 and wc.reserve_cap_rounds is None
    assert OpponentCashModel.preset("exact_now").mode == "now"
    with pytest.raises(KeyError):
        OpponentCashModel.preset("nope")
    # tuning overrides in the preset name (SearchConfig.cash_bound / EvalConfig.cash_preset)
    from bloonsim.decision.bounds import model_for

    tuned = model_for("lenient:slack_frac=0.3:reserve_cap_rounds=none:sends_seen_lower=0")
    assert tuned.slack_frac == pytest.approx(0.3) and tuned.reserve_cap_rounds is None
    assert not tuned.sends_seen_lower and tuned.name.startswith("lenient:") and tuned.bank_frac == lenient.bank_frac
    with pytest.raises(KeyError):
        model_for("lenient:nope=1")
    # SearchConfig: the default is lenient with the per-round table; the legacy presets keep the old rules
    assert preset("default").cash_bound == "lenient" and preset("default").leak_tolerance_lives is None
    for name in ("legacy_kill", "legacy_threat", "worst_case"):
        assert preset(name).cash_bound == "worst_case" and preset(name).leak_tolerance_lives == ""
    from bloonsim.decision.planner import EvalConfig, eval_config_from_dict

    assert EvalConfig().cash_source == "model" and EvalConfig().cash_preset == "lenient"
    # an evaluation config recorded before the cash model keeps its meaning
    old = eval_config_from_dict({"bank_rounds": 0, "tolerance_frac": 0.1})
    assert old.cash_source == "belief" and old.leak_tolerance == "frac"


def test_leak_tolerance_table_and_live_finder_agree():
    assert [leak_tolerance(r, 150) for r in (2, 9, 10, 12, 13, 21, 22, 30)] == [35, 35, 15, 15, 5, 5, 0, 0]
    assert leak_tolerance(4, 20) == 19  # never a death
    cfg = preset("default")
    assert all(vuln_tolerance(cfg, r, 150) == leak_tolerance(r, 150) for r in range(1, 31))
    legacy = preset("legacy_threat")
    assert vuln_tolerance(legacy, 5, 150) == 15 and vuln_tolerance(legacy, 25, 150) == 15
    # a config string overrides the bounds.json table, through the same parser (config.leak_tolerance)
    over = cfg.with_(leak_tolerance_lives="0:25,10:10,13:4,22:0")
    assert [vuln_tolerance(over, r, 150) for r in (5, 10, 13, 22)] == [25, 10, 4, 0]
    assert leak_tolerance(5, 150, table="0:25,10:10") == 25
    from bloonsim.decision.planner import EvalConfig, _tolerance

    assert _tolerance(150, EvalConfig(), 8) == 35 and _tolerance(150, EvalConfig(), 22) == 0
    assert _tolerance(150, EvalConfig(leak_tolerance="frac"), 22) == 15


def test_from_priors_sets_the_parameters():
    """The real-match priors (game_data/datasets/real_matches/priors.json when built, else a synthetic group with
    the documented shape) fill rush_income_mult (p75 of rush cost / income) and bank_frac (median / payouts per
    round)."""
    from bloonsim.trace.dataset import default_dataset_dir
    from bloonsim.trace.dataset_tables import OpponentPriors

    path = default_dataset_dir() / "priors.json"
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        g = sorted(raw["groups"])[0]
        pri = OpponentPriors(raw["groups"][g], g)
    else:
        pri = OpponentPriors({"rush_size": {"cost_over_income": {"p10": 1.1, "p25": 1.6, "p50": 2.4, "p75": 3.5,
                                                                 "p90": 6.0, "mean": 2.9, "n": 28},
                                            "cost_over_cash": None}}, "Arena/Default")
    coi = pri.data["rush_size"]["cost_over_income"]
    m = OpponentCashModel.from_priors(pri)
    assert m.rush_income_mult == pytest.approx(round(coi["p75"], 3))
    ref = load_bounds()["fit"]["round_payouts_ref"]
    assert m.bank_frac == pytest.approx(round(min(1.0, max(0.1, coi["p50"] / ref)), 3))
    assert m.name == "lenient+priors" and m.slack_frac == OpponentCashModel.preset("lenient").slack_frac
    # no rush data: the base parameters stay
    assert OpponentCashModel.from_priors({"rush_size": {}}) == OpponentCashModel.preset("lenient")


# ------------------------------------------------------------------------------------------------------------------
# the estimate on played boards
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_lenient_inside_the_interval_and_below_the_worst_case(gd):
    _native()
    lenient = OpponentCashModel.preset("lenient")
    wc = OpponentCashModel.preset("worst_case")
    for rnd, b, true in snapshots(gd):
        c = b.cash()
        e = lenient.estimate(b)
        assert e.preset == "lenient" and e.tick == b.last_tick
        assert c.lo - 1e-6 <= e.cash <= c.hi + 1e-6, (rnd, e.describe(), c)
        w = wc.estimate(b)
        assert w.preset == "worst_case" and e.cash <= w.cash + 1e-6
        for ahead in (1, 2, 4):
            ea, wa = lenient.estimate_at_round(b, rnd + ahead), wc.estimate_at_round(b, rnd + ahead)
            assert c.lo - 1e-6 <= ea.cash <= wa.cash + 1e-6, (rnd, ahead, ea.describe(), wa.cash)
            assert ea.hi == pytest.approx(wa.cash) and ea.tick > b.last_tick
        print(f"r{rnd}: true {true:.0f} | lenient {e.describe()} | worst {w.cash:.0f} | "
              f"+2 rounds lenient {lenient.estimate_at_round(b, rnd + 2).cash:.0f} "
              f"worst {wc.estimate_at_round(b, rnd + 2).cash:.0f}")


@pytest.mark.needs_game_data
def test_worst_case_reproduces_the_old_numbers(gd):
    """worst_case = planner._belief_bound / checkpoints.opponent_bound_at exactly; exact_now = the cash upper bound
    now; the live worst case = cash_hi with the SearchConfig margins; the reserve schedule without a model is the
    worst case."""
    _native()
    from bloonsim.decision.checkpoints import BotPlan, reserve_schedule
    from bloonsim.decision.planner import _belief_bound

    wc = OpponentCashModel.preset("worst_case")
    now = OpponentCashModel.preset("exact_now")
    cfg = preset("worst_case")
    for rnd, b, _ in snapshots(gd):
        cur = max(int(b.round), 0)
        for target in (cur, cur + 1, cur + 2):
            assert wc.estimate_at_round(b, target).cash == _belief_bound(b, gd, target)
        assert now.estimate_at_round(b, cur + 2).cash == b.cash().hi
        assert live_cash(b, cfg) == b.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
        plan = BotPlan(cash=0.0, income=0.0)
        old = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6)
        new = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6, cash_model=wc)
        assert [(c.round, c.opp_cash_hi, c.opp_income_hi) for c in old] == \
               [(c.round, c.opp_cash_hi, c.opp_income_hi) for c in new]
        low = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6,
                               cash_model=OpponentCashModel.preset("lenient"))
        assert all(c.cash_model == "lenient" for c in low)
        hi_by_round = {c.round: c.opp_cash_hi for c in old}
        assert all(c.opp_cash_hi <= hi_by_round.get(c.round, float("inf")) + 1e-6 for c in low)


@pytest.mark.needs_game_data
def test_planner_worst_case_preset_equals_the_old_belief_bound(gd):
    """A planner trajectory with cash_source="model", cash_preset="worst_case" judges every checkpoint against the
    same cash as cash_source="belief", bank_rounds=2 (the old default) and reaches the same verdicts."""
    _native()
    from bloonsim.decision.lines import strategy_line
    from bloonsim.decision.planner import EvalConfig, play_trajectory

    base = EvalConfig(checkpoints=(4, 8), probes=(8,), kinds=("adversary",), max_round=9, respect_reserve=False)
    line = strategy_line("meta", rushes=False)
    old = play_trajectory(line, "park", "adversary", base.with_(cash_source="belief", bank_rounds=2), gd)
    new = play_trajectory(line, "park", "adversary", base.with_(cash_source="model", cash_preset="worst_case"), gd)
    assert [(c.round, c.cash_bound, c.held, c.worst, c.worst_lost) for c in old.checkpoints] == \
           [(c.round, c.cash_bound, c.held, c.worst, c.worst_lost) for c in new.checkpoints]
    assert all(c.cash_preset == "worst_case" for c in new.checkpoints)
    len_ = play_trajectory(line, "park", "adversary", base, gd)  # the default: lenient, judged at the checkpoint
    assert all(c.cash_preset == "lenient" for c in len_.checkpoints)
    assert all(a.cash_bound <= b.cash_bound + 1e-6 for a, b in zip(len_.checkpoints, old.checkpoints))


@pytest.mark.needs_game_data
@pytest.mark.parametrize("cash_preset", ["lenient", "worst_case"])
def test_planner_gate_runs_under_both_presets(gd, cash_preset):
    """``planner.gate(..., cash_preset=)`` re-checks the stored line under either preset (small budget: two early
    checkpoints, the adversary trajectory; another preset than the recorded one is a report, not a regression)."""
    _native()
    from bloonsim.decision.planner import EvalConfig, gate

    small = EvalConfig(checkpoints=(4, 8), probes=(8,), kinds=("adversary",), max_round=9, respect_reserve=False)
    evs = gate(["park"], ecfg=small, cash_preset=cash_preset, workers=0, gd=gd)
    cps = evs["park"].checkpoints
    assert [c.round for c in cps] == [4, 8] and all(c.cash_preset == cash_preset for c in cps)


# ------------------------------------------------------------------------------------------------------------------
# the reserve cap
# ------------------------------------------------------------------------------------------------------------------

def test_reserve_at_is_capped_by_the_model():
    from bloonsim.decision.checkpoints import Checkpoint, reserve_at

    cp = Checkpoint(round=13, tick=50_000, earliest_tick=40_000, reasons=("unlock:x",), opp_cash_hi=5000.0,
                    opp_income_hi=600.0, rush=None, held=False, needs=3, reserve=4000.0, buy_by_tick=40_000,
                    plan_cost=5000.0, round_payouts=7.0)
    pays = list(range(0, 100_000, 360))
    tick = 40_000 - 360 * 3 - 1  # 3 payouts before the deadline
    n = sum(1 for p in pays if tick <= p < 40_000)
    assert reserve_at([cp], tick, 200.0, pays) == pytest.approx(4000.0 - 200.0 * n)  # no model: uncapped
    lenient = OpponentCashModel.preset("lenient")
    cap = min(0.5 * 5000.0, 1.0 * 200.0 * 7.0)
    assert reserve_at([cp], tick, 200.0, pays, cash_model=lenient) == pytest.approx(cap - 200.0 * n)
    assert reserve_at([cp], tick, 200.0, pays, cash_model=OpponentCashModel.preset("worst_case")) == \
           pytest.approx(4000.0 - 200.0 * n)


@pytest.mark.needs_game_data
def test_capped_reserve_never_freezes_eco_for_more_than_a_round(gd):
    """The meta line with R(t) (checkpoint reserve) against the eco-greedy opponent to round 16: with the lenient
    model eco is never held below the reserve for longer than one round; the worst case holds it far longer."""
    _native()
    from bloonsim.decision.lines import LinePlayer, eco_greedy_line, strategy_line
    from bloonsim.decision.planner import EvalConfig, line_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    def run(cash_preset):
        ecfg = EvalConfig(cash_source="model", cash_preset=cash_preset, respect_reserve=True)
        p = line_player(strategy_line("meta", rushes=False), ecfg, gd)
        rec: list[tuple[int, int, float, float]] = []
        orig = p._checkpoint_reserve

        def spy(obs):
            r = orig(obs)
            rec.append((obs.tick, obs.round, float(obs.me.cash or 0.0), r))
            return r

        p._checkpoint_reserve = spy
        other = LinePlayer(eco_greedy_line(), gd=gd)
        cfg = MatchConfig(map_name="park", seed=1, max_round=16, core="cpp_full",
                          loadouts=(Loadout(tuple(p.cfg.towers)), Loadout(tuple(other.cfg.towers))))
        m = Match.new(cfg, gd)
        p.bind_match(m, 0)
        slots = (PlayerSlot(p, 6), PlayerSlot(other, 6))
        start_players(m, slots)
        while m.result is None:
            drive(m, slots, 600)
        starts: dict[int, int] = {}
        for t, rnd, _, _ in rec:
            starts.setdefault(rnd, t)
        rounds = sorted(starts)
        longest_round = max(b - a for a, b in zip([starts[r] for r in rounds], [starts[r] for r in rounds[1:]]))
        frozen, run0, best = False, 0, 0
        for t, _, cash, r in rec:
            f = r > 0 and cash <= r
            if f and not frozen:
                run0 = t
            if f:
                best = max(best, t - run0)
            frozen = f
        return best, longest_round, float(m.state.players[0].income)

    lenient, round_len, inc_l = run("lenient")
    worst, _, inc_w = run("worst_case")
    print(f"longest eco freeze: lenient {lenient} ticks, worst case {worst} ticks (longest round {round_len}); "
          f"income at the end {inc_l:.0f} vs {inc_w:.0f}")
    assert lenient <= round_len
    assert inc_l >= inc_w
