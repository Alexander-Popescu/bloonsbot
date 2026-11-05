"""T1 (``docs/decision/OVERHAUL_PLAN_2026-11-05.md``): the kill truth harness ``tools/kill_truth.py``. The E10 match-6
r9 kill order (``20xBlackSpaced1+4xWhiteSpaced1|human|boost:first``, gate fork kill@9804) is a kill on the frozen
board and held with 0 lives once his recorded inputs are replayed, Bloonchipper 2-2 -> 2-3 the saving purchase.
The session test is skipped when the git-ignored session is absent."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.decision._live_positions import POSITIONS, requires

ROOT = Path(__file__).resolve().parents[2]
R9_PLAN = "20xBlackSpaced1+4xWhiteSpaced1|human|boost:first"


def _tool():
    if "kill_truth" in sys.modules:
        return sys.modules["kill_truth"]
    spec = importlib.util.spec_from_file_location("kill_truth", ROOT / "tools" / "kill_truth.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kill_truth"] = mod  # dataclasses resolve their annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


def test_plan_from_dict_rebuilds_the_logged_plan():
    kt = _tool()
    pl = {"key": "2xBlackSpaced1+1xZebraSpaced1+c+r|human|boost:first", "boost": "first", "boost_tick": 100,
          "composition": [["BlackSpaced1", 2], ["ZebraSpaced1+c+r", 1]], "cost": 300.0, "first_spawn_tick": 150,
          "fraction": 1.0, "level": 0, "purchase_ticks": [101, 112, 123], "rbe": 99, "spacing": "human",
          "tick0": 100}
    p = kt.plan_from_dict(pl)
    assert p.key == pl["key"]
    assert [s.key for s in p.sends] == ["BlackSpaced1", "BlackSpaced1", "ZebraSpaced1+c+r"]
    assert p.purchase_ticks == (101, 112, 123) and p.boost_tick == 100 and p.tick0 == 100
    with pytest.raises(ValueError):
        kt.plan_from_dict({**pl, "purchase_ticks": [101]})


@requires("m6:t9804")
def test_m6_r9_kill_is_frozen_kill_and_held_by_his_recorded_inputs():
    kt = _tool()
    rows = kt.session_truth(POSITIONS["m6:t9804"].folder, plan=R9_PLAN)
    assert len(rows) == 1
    r = rows[0]
    assert r.gate_tick == 9804
    assert r.logged["verdict"] == "kill" and r.logged["robust"]
    # (a) the shipped frozen fork and the harness's own loop without inputs agree: kill
    assert r.frozen_shipped["verdict"] == "kill" and r.frozen_shipped["lives_taken"] == 111
    assert r.frozen.verdict == "kill"
    # (b) his recorded inputs replayed: held, 0 lives, as the match recorded
    assert r.replayed.verdict == "held" and r.replayed.lives_taken == 0
    assert r.recorded_lives_taken == 0
    assert r.saving_input == "Bloonchipper 2-2 -> 2-3"
    assert r.first_divergence is not None
    assert any("Bloonchipper 2-2 -> 2-3" in a for a in r.replayed.applied)
