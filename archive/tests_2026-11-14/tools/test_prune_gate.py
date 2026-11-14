"""``tools/prune_gate.py``: the compare of two label directories and the even tick choice (synthetic, no game data)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "_test_prune_gate", Path(__file__).resolve().parents[2] / "tools" / "prune_gate.py")
G = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(G)


def _write(d: Path, session: str, ticks: dict, wall_s: float = 1.0) -> None:
    d.mkdir(parents=True, exist_ok=True)
    body = {"session": session, "forks": 48, "wall": 60.0, "ticks": ticks, "meta": {"wall_s": wall_s}}
    (d / f"{session}.json").write_text(json.dumps(body), encoding="utf-8")


def _tick(chosen: str = "hold", p_death: float = 0.01) -> dict:
    return {"chosen": chosen, "kind": "hold", "how": "p2", "commit": [], "p_death": p_death, "p3": False,
            "ranking": [chosen, "economy:farm.place"]}


def test_identical_labels_compare_clean(tmp_path: Path) -> None:
    for lab, wall in (("a", 1.0), ("b", 9.0)):  # the meta (timings) differs and is not compared
        _write(tmp_path / lab, "arena_x", {"10": _tick(), "20": {"error": "ValueError: no position"}}, wall)
    assert G.compare_dirs(tmp_path / "a", tmp_path / "b") == []
    assert G.compare("a", "b", tmp_path) == 0


def test_differences_are_listed(tmp_path: Path) -> None:
    _write(tmp_path / "a", "arena_x", {"10": _tick(), "20": _tick()})
    _write(tmp_path / "b", "arena_x", {"10": _tick("economy:farm.place"), "20": _tick(p_death=0.02),
                                       "30": _tick()})
    _write(tmp_path / "a", "arena_y", {"5": _tick()})
    diffs = G.compare_dirs(tmp_path / "a", tmp_path / "b")
    assert ("arena_x", "10", "chosen", "hold", "economy:farm.place") in diffs
    assert ("arena_x", "10", "ranking", ["hold", "economy:farm.place"],
            ["economy:farm.place", "economy:farm.place"]) in diffs
    assert ("arena_x", "20", "p_death", 0.01, 0.02) in diffs
    assert ("arena_x", "30", "tick", False, True) in diffs
    assert ("arena_y", "-", "session", True, False) in diffs
    assert G.compare("a", "b", tmp_path) == 1


def test_pick_ticks_even_and_deterministic() -> None:
    ts = list(range(0, 1000, 7))
    got = G.pick_ticks(ts, 10)
    assert len(got) == 10 and got[0] == 0 and got[-1] == ts[-1] and got == sorted(got)
    assert got == G.pick_ticks(list(reversed(ts)), 10)
    assert G.pick_ticks([3, 1, 2], 10) == [1, 2, 3]
