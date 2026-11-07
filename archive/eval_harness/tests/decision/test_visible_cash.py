"""[archived 2026-11-07, last ran in bbeff39a] The harness-default test cut out of
``tests/decision/test_visible_cash.py`` (``eval.harness``, ``decision.arena``; its ``visibility_preset`` asserts
stayed live as ``test_visibility_presets``). Revive: put it back into that file with the harness."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data


def test_harness_default_is_the_memory_view(gd):
    from bloonsim.decision.arena import MatchJob
    from bloonsim.eval.harness import EvalConfig, _config_dict, build_jobs
    from bloonsim.match.config import VisibilityConfig, visibility_preset

    assert EvalConfig().visibility == "memory" and MatchJob("park", "meta", "meta").visibility == "memory"
    jobs, _ = build_jobs(EvalConfig(bot="meta", opponent="meta", maps=("park",)), gd, 0, 1)
    assert jobs[0].config.visibility == (VisibilityConfig.memory(), VisibilityConfig.memory())
    jobs, _ = build_jobs(EvalConfig(bot="meta", opponent="meta", maps=("park",), visibility="hidden"), gd, 0, 1)
    assert jobs[0].config.visibility == (VisibilityConfig(), VisibilityConfig())
    assert _config_dict(EvalConfig())["visibility"] == "memory"  # stamped in every summary
    assert visibility_preset("full")[0] == VisibilityConfig.full()
    with pytest.raises(ValueError):
        visibility_preset("nope")
