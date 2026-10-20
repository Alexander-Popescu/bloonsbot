"""The verdict flip-rate tool (tools/bench_flips.py; DESIGN.md "Verdict flip rate across seeds and start offsets").

* ``perturb_rng`` re-draws every tower's RNG state and the match's non-game streams from the seed (deterministic per
  seed, different across seeds) and changes no input;
* on a small planted board (Park, early round 1, no tower on either field: the engine has no tower randomness) with
  2 seeds and 2 offsets, the hold and the kill reports run, their schema holds, the reference sample reproduces the
  finder's verdict, and every plan's verdict is unanimous across the seeds (nothing random to flip).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import bench_flips as bf  # noqa: E402

pytestmark = pytest.mark.needs_game_data

_BOARD: dict[str, object] = {}


def _board(gd):
    """Park, both players with the meta loadout, no towers, 300 ticks into round 4, 150 lives each (built once; the
    lives are raised while the natural rounds leak through the empty fields)."""
    if "b" not in _BOARD:
        from bloonsim.decision.arena import loadout_towers, make_player
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.snapshot import clone_state

        lo = Loadout(loadout_towers(make_player("meta", gd)))
        m = Match.new(MatchConfig(map_name="park", seed=1, core="cpp_full", loadouts=(lo, lo)), gd)
        for p in m.state.players:
            p.lives = 100000
        while m.state.round.current < 4 and m.result is None:
            m.step(60)
        m.step(300)
        assert m.result is None
        st = clone_state(m.state, drop_events=True)
        for p in st.players:
            p.lives = 150
        _BOARD["b"] = st
    from bloonsim.match.snapshot import clone_state

    return clone_state(_BOARD["b"], drop_events=True)


def _plans(gd, ms, cash, n=3):
    from bloonsim.decision.rushes import lattice_for_state

    plans = lattice_for_state(ms, 0, gd, cash=cash, max_variants=3, max_pairs=1, spacing_options="allout").plans(n)
    assert plans, "no affordable plan on the small board"
    return plans


def test_perturb_rng_redraws_randomness_only(gd):
    from bloonsim.engine.towers import TowerState

    ms = _board(gd)
    for i, side in enumerate(ms.sides):  # two tower objects per field (no simulation: the knob is a state edit)
        for j in range(2):
            tid = 9000 + 10 * i + j
            side.towers[tid] = TowerState(id=tid, type_name="BananaFarm", x=0.0, y=0.0, owner=i, rng_state=1)
    a, a2, b = bf.perturb_rng(ms, 1), bf.perturb_rng(ms, 1), bf.perturb_rng(ms, 2)

    def rngs(st):
        return [t.rng_state for s in st.sides for _, t in sorted(s.towers.items())]

    assert rngs(a) == rngs(a2) and rngs(a) != rngs(b)  # deterministic per seed, different across seeds
    assert all(x != 1 and 1 <= x < 2 ** 31 - 1 for x in rngs(a))
    assert a.rng.seed != ms.rng.seed and a.rng.seed == a2.rng.seed and a.rng.seed != b.rng.seed
    assert rngs(ms) == [1, 1, 1, 1]  # the input state is not touched
    for st in (a, b):  # every input identical
        assert st.tick == ms.tick and st.round.current == ms.round.current
        assert [(p.cash, p.lives, p.income) for p in st.players] == [(p.cash, p.lives, p.income) for p in ms.players]
        assert [sorted(s.towers) for s in st.sides] == [sorted(s.towers) for s in ms.sides]
        assert [s.bloons.n for s in st.sides] == [s.bloons.n for s in ms.sides]


def _check_schema(r, side, plans, n_states, offsets):
    assert r["side"] == side and r["plans"] == len(plans)
    assert r["samples"] == {"seeds": n_states, "offsets": len(offsets), "both": n_states * len(offsets)}
    assert set(r["flip_rate"]) == {"seeds", "offsets", "both"} and all(0 <= x <= 1 for x in r["flip_rate"].values())
    assert set(r["margins"]) == {"seeds", "offsets", "both"}
    for m in r["margins"].values():
        assert {"agreement_share_min", "agreement_share_hist", "lives_margin"} <= set(m)
        assert {"plans", "flipped", "m_needed", "kept_at_m"} <= set(m["lives_margin"])
        if side == "kill":
            assert "kill_lives_needed" in m
    assert r["ref_mismatch"] == [], r["ref_mismatch"]  # the reference sample is the finder's own verdict
    for key, p in r["per_plan"].items():
        for ax in ("seeds", "offsets", "both"):
            q = p[ax]
            assert sum(q["counts"].values()) == q["n"] == r["samples"][ax]
            assert q["lives"][0] <= q["lives"][1] <= q["lives"][2]
            assert q["unanimous"] == (len(q["counts"]) == 1) and 0 < q["majority_share"] <= 1
        # no tower anywhere: nothing random in the fork, so the seeds never flip a verdict
        assert p["seeds"]["unanimous"], (key, p["seeds"])
    assert r["flip_rate"]["seeds"] == 0.0


def test_hold_and_kill_reports_on_a_small_board(gd):
    ms = _board(gd)
    assert not any(s.towers for s in ms.sides)
    seeds, offsets = (1, 2), (0, 6)
    lines: list[str] = []
    plans = _plans(gd, ms, 600.0)
    r = bf.hold_flips(gd, ms, plans, seeds=seeds, offsets=offsets, cash=600.0, tolerance=0, label="small",
                      log=lines.append)
    _check_schema(r, "hold", plans, 3, offsets)
    assert r["states"] == ["ref", "s1", "s2"]
    k = bf.kill_flips(gd, ms, plans[:2], seeds=seeds, offsets=offsets, cash=600.0, label="small", log=lines.append)
    _check_schema(k, "kill", plans[:2], 3, offsets)
    assert len(lines) == 2 and lines[0].startswith("hold small") and lines[1].startswith("kill small")
    md = bf.markdown({"date": "d", "commit": "c", "seeds": 2, "offsets": list(offsets), "workers": 0, "wall_s": 0.0,
                      "boards": [r, k]})
    assert "| hold | small |" in md and "| kill | small |" in md
