"""[archived 2026-11-07, last ran in bbeff39a] The planner halves of ``tests/decision/test_bounds.py`` (cut out with
``decision/planner.py``). Revive: put the fragments back into the tests they were cut from
(``test_presets_and_config_defaults``, ``test_leak_tolerance_table_and_live_finder_agree``,
``test_worst_case_reproduces_the_old_numbers``) and the two whole tests after the latter."""

from __future__ import annotations

import pytest

from bloonsim.decision.bounds import OpponentCashModel
from tests.decision.test_bounds import _native, snapshots


def test_presets_and_config_defaults_planner_half():
    from bloonsim.decision.planner import EvalConfig, eval_config_from_dict

    assert EvalConfig().cash_source == "model" and EvalConfig().cash_preset == "lenient"
    # an evaluation config recorded before the cash model keeps its meaning
    old = eval_config_from_dict({"bank_rounds": 0, "tolerance_frac": 0.1})
    assert old.cash_source == "belief" and old.leak_tolerance == "frac"


def test_leak_tolerance_planner_half():
    from bloonsim.decision.planner import EvalConfig, _tolerance

    assert _tolerance(150, EvalConfig(), 8) == 35 and _tolerance(150, EvalConfig(), 22) == 0
    assert _tolerance(150, EvalConfig(leak_tolerance="frac"), 22) == 15


@pytest.mark.needs_game_data
def test_worst_case_reproduces_the_old_numbers_planner_half(gd):
    """worst_case = planner._belief_bound / checkpoints.opponent_bound_at exactly."""
    _native()
    from bloonsim.decision.planner import _belief_bound

    wc = OpponentCashModel.preset("worst_case")
    for rnd, b, _ in snapshots(gd):
        cur = max(int(b.round), 0)
        for target in (cur, cur + 1, cur + 2):
            assert wc.estimate_at_round(b, target).cash == _belief_bound(b, gd, target)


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
