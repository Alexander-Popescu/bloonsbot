"""T5 (audit item E5): Strong-mode targets of the three Battles TV traces against the sim's rule.  [sim-a-audit]

``tools/trace/scan_strong_ties.py`` (read-only) checks every frame where a tower in Strong mode has a recorded weapon
target: the sim's pick (``engine.targeting.find_target`` Strong: maximum file RBE, then smaller distToEnd, among the
bloons in range that the weapon's TargetingFilter accepts) against the target the game's
``GetStrongestBloon(pos, r)`` grid scan found. An E5 case would be a recorded target of the pick's RBE in the pick's
grid cell but not the pick (two equal-RBE bloons whose distance order changed after the grid rebuild).

Verdict (2026-10-19): no tie case observed in 3 traces, 21685 Strong-mode target evaluations (254 shots) scanned, 5498
of them with an equal-RBE competitor in the pick's cell; every recorded target is the sim's pick. Only park field 1 has
Strong-mode towers (Glue Gunners 734 at 2/3 and 740 at 2/2); mine and swamp have none. E5 stays "probably wrong
(rare ties), unobserved"; the port waits for a real case.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.conftest import needs_trace, trace_path

TOOL = Path(__file__).resolve().parents[2] / "tools" / "trace" / "scan_strong_ties.py"
MINE, PARK, SWAMP = (trace_path(n) for n in ("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
                                             "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
                                             "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"))


def _tool():
    name = "_scan_strong_ties_tool"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve the module's annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.slow
@needs_trace(MINE)
@needs_trace(PARK)
@needs_trace(SWAMP)
def test_no_strong_mode_tie_case_in_the_battles_tv_traces(game_data_root):
    tool = _tool()
    res = {name: tool.scan_trace(p, game_data_root, label=name)
           for name, p in (("mine", MINE), ("park", PARK), ("swamp", SWAMP))}
    assert res["mine"].evaluations == res["swamp"].evaluations == 0  # no Strong-mode tower on either field
    park = res["park"]
    assert park.towers == {(1, 734): "GlueGunner 2/3", (1, 740): "GlueGunner 2/2"}
    assert (park.evaluations, park.shots, park.contested) == (21685, 254, 5498)
    assert park.counts == {"agree": 21685, "tie_same_cell": 0, "tie_other_cell": 0, "other": 0}
    assert park.rows == []


def test_filter_rule_matches_the_engine_filter():
    """The scanner's TargetingFilter check on a recorded bloon follows ``engine.targeting.filter_accepts``: Glue
    Gunner slot 0 (include the 11 non-MOAB types, exclude Glue / StrongGlueTop / StrongGlueBottom)."""
    from bloonsim.constants import STATUS_FLAGS

    tool = _tool()
    flt = {"Exclude": {"StatusEffect": ["Glue", "StrongGlueTop", "StrongGlueBottom"]},
           "Include": {"BloonType": ["Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra",
                                     "Rainbow", "Ceramic"]}}
    assert tool._filter_ok(flt, "Yellow", 0)
    assert not tool._filter_ok(flt, "Yellow", STATUS_FLAGS["Glue"])
    assert not tool._filter_ok(flt, "MOAB", 0)
    assert tool._filter_ok(None, "MOAB", STATUS_FLAGS["Glue"])
