"""[archived 2026-11-07, last ran in bbeff39a] The arena test cut out of ``tests/decision/test_decision.py`` with
``decision/arena.py``. Revive: append it back to that file with the module."""

from __future__ import annotations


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
