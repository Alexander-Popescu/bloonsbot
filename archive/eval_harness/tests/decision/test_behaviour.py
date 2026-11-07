"""[archived 2026-11-07, last ran in bbeff39a] The harness-ablation half of
``tests/decision/test_behaviour.py::test_preset_overrides_and_b_params_reach_the_behaviour`` (``eval.harness``).
Revive: put the assertions back into that test with the harness."""

from __future__ import annotations

from bloonsim.decision.behaviour import behaviour_for
from bloonsim.decision.config import preset


def test_the_harness_ablation_goes_through_preset():
    from bloonsim.eval.harness import variant_spec

    b = behaviour_for(preset("default,kill_save_payouts=0"))
    # the harness ablation goes through preset(): the same path
    assert variant_spec("search:default", "kill_save_payouts=0") == "search:default,kill_save_payouts=0"
    bb = behaviour_for(preset(variant_spec("search:default", "kill_save_payouts=0").split(":", 1)[1]))
    assert bb.hash == b.hash
