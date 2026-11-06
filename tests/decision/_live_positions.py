"""Named real positions of the E10 live matches (decision overhaul T0, ``docs/decision/OVERHAUL_PLAN_2026-11-05.md``).

``from tests.decision._live_positions import position, POSITIONS``: ``position("m6:t9804")`` is the
:class:`bloonsim.trace.position.Position` the live bot held at that engine tick (rebuilt from the session's trace,
cached per process); ``decision_at(name)`` the decision log's record at that tick. The sessions are git-ignored
(``game_data/live_sessions``): ``position`` / ``decision_at`` skip the calling test when the session is absent, and
``requires(name)`` is the matching ``skipif`` marker.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from tests.conftest import game_data_path

#: the first repository root's git-ignored sessions (a worktree under ``<main checkout>/wt/`` finds the main copy)
SESSIONS = game_data_path("live_sessions")

#: session key -> (session folder, trace file under its traces/validation)
SESSION_FILES: dict[str, tuple[str, str]] = {
    "m6": ("e10_match6", "btdb_20261104_224338_glacier_Arena_m1.btrace"),
    "m5": ("e10_match5", "btdb_20261104_220549_ying_yang_Arena_m1.btrace"),
    "m10b": ("e10_match10b", "btdb_20261105_015603_yellow_brick_Arena_m1.btrace"),
    "m11": ("e10_match11", "btdb_20261105_111911_mine_Arena_m1.btrace"),
    "m12": ("e10_match12", "btdb_20261105_131921_battle_sands_Arena_m1.btrace"),
    "m13": ("e10_match13_ceramic", "btdb_20261105_132955_swamp_Arena_m1.btrace"),
    # overhaul v2 replay set (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §6)
    "m14": ("e10_match14_ceramic", "btdb_20261105_145045_battle_sands_Arena_m1.btrace"),
    "m15": ("e10_match15_ceramic", "btdb_20261105_155657_battle_sands_Arena_m1.btrace"),
    "m16": ("e10_match16_ceramic", "btdb_20261105_172851_riverside_Arena_m1.btrace"),
    "m17": ("e10_match17_ceramic", "btdb_20261105_180624_cards_Arena_m1.btrace"),
    "m18": ("e10_match18_ceramic", "btdb_20261105_184417_wattle_resorts_Arena_m1.btrace"),
    "m19": ("e10_match19_moab", "btdb_20261105_185204_cards_Arena_m1.btrace"),
    "m20": ("e10_match20_ceramic", "btdb_20261105_192425_farmyard_Arena_m1.btrace"),
    "m21": ("e10_match21_ceramic", "btdb_20261105_203241_supermonkey_Arena_m1.btrace"),
}


@dataclass(frozen=True)
class NamedPosition:
    name: str
    session: str  # SESSION_FILES key
    tick: int  # engine tick (the decision log's state.tick)
    note: str

    @property
    def folder(self) -> Path:
        return SESSIONS / SESSION_FILES[self.session][0]

    @property
    def trace(self) -> Path:
        return self.folder / "traces" / "validation" / SESSION_FILES[self.session][1]

    @property
    def declog(self) -> Path:
        return self.folder / "dec.jsonl.gz"

    @property
    def available(self) -> bool:
        return self.trace.is_file() and self.declog.is_file()


def _p(session: str, tick: int, note: str) -> tuple[str, NamedPosition]:
    name = f"{session}:t{tick}"
    return name, NamedPosition(name, session, tick, note)


#: the plan's named positions (§1 findings, §3 tasks)
POSITIONS: dict[str, NamedPosition] = dict([
    _p("m6", 1583, "r2 farm sold by the sell_buy gate against BlueSpaced1 x9 (finding a)"),
    _p("m6", 9804, "r9 fork base of the 20xBlack+4xWhite kill order sent t10046 (finding c)"),
    _p("m6", 14576, "r14 before the 6xZebra+c+r kill order (finding c)"),
    _p("m6", 17834, "r17 $3,803, before the PinkGroup1 eco dump (findings c, d)"),
    _p("m6", 18537, "r18 lattice / reserve position (T5)"),
    _p("m6", 19209, "r18 his MOAB queued; scan forecasts death (finding e)"),
    _p("m6", 19838, "r18 our cash $1,745 before his MOAB leaks (finding e)"),
    _p("m5", 3419, "r4 farm sold by the same sell_buy gate (finding a, match 5)"),
    _p("m5", 22690, "late match 5 position (win r21)"),
    _p("m10b", 1704, "r2 threat plan 9xRedGroup1, his cash $950: the fix must be a reserve (no pre-empt)"),
    _p("m10b", 3216, "r3 threat plan 40xRedGroup1, his cash $250-750: the fix must be a reserve (no pre-empt)"),
    _p("m10b", 24442, "r21 rush-event think 'dead -> no fix' with lethal_fewest on (analysis verdict 4 / fix 7)"),
    _p("m10b", 21021, "r20 cash $883, scan wanted Ace 3-x $1,800; 70 + 59 lives leaked after (sell to defend)"),
    _p("m10b", 24714, "r21 threat think 'break:1xMOABGroup1|allout:dead -> no fix' (lethal candidate cap)"),
    _p("m10b", 25160, "r22 $4,527, the survival scan forked '0 purchases' of 13 candidates (scan forks)"),
    _p("m10b", 26390,"r23 cash $487, scan wanted Chipper up + new:Cobra $4,425; ~$18,000 non-farm sale (fix 4)"),
    # the economy planner (docs/decision/ECONOMY_PLANNER_2026-11-05.md §5 (a))
    _p("m11", 4080, "r4 farm 1-0, cash ~$950, threat reserve $600-850: wait 2-0 with the econ hold"),
    _p("m11", 7740, "r7 $812, income 423: wait 2-0 beats eco (the fork keeps the eco from the farm)"),
    _p("m12", 14100, "r13 $2,415, three 2-0 farms: wait 3-0 with an econ hold of $3,200"),
    _p("m13", 13860, "r13 $3,438, three 2-0 farms, no sends on the field: farm 3-0 now"),
    _p("m13", 17700, "r16 $5,015: farm 3-0 now"),
    _p("m13", 26000, "r19 $9,884, one 3-0: the next 3-0 or wait 4-0, never hold"),
    # the overhaul v2 acceptance list (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §6)
    _p("m14", 24072, "r20 $2,653, 1xBFB $2,500 'robust' taken down by his Buccaneer: not the BFB, the 3-0 farm"),
    _p("m14", 31475, "r23 $1,718, '0 of 103', 3 BFBs crossing: H = T_blimp, a surviving compound else latest death"),
    _p("m15", 36856, "r26 $14,264, 'dead' on natural rounds, 0 lost in truth: hold alive; 1xZOMG above the 4-0 farm"),
    _p("m15", 41110, "r28 $14,118, $25k idle: hold alive; 1xZOMG robust kill above the 4-0 farm"),
    _p("m18", 7801, "r7 $369, $450 Engineer need dropped on one frame: the Engineer tier, never eco"),
    _p("m18", 7861, "r7 eco $325 bought while the hold loses 25 > 10 (58 lost): the cheapest worst-branch holder"),
    _p("m19", 2686, "r2 Ace sold and re-placed ($340 burnt): (b) refuses the re-placement; the Ace's tier"),
    _p("m19", 2970, "r2 Ace sold and re-placed again: (b) refuses the re-placement; the Ace's tier"),
    _p("m19", 7227, "r6 $464, farm 1-0 $400 under a failing scan (loses 17): hold / free targeting, not the farm"),
    _p("m19", 8704, "r7 $484, sell Chipper #492 + new Ace over up:Bloonc#534 0->10 + tgt: (e) refuses the Ace"),
    _p("m21", 9759, "r8 farms 1/2 vs p50 2/3, Apprentice #3 from meta.json: (a) / (e) refuse; the farm"),
    _p("m21", 11881, "r10 farms 3/3 vs p50 2/4, Apprentice #4 from the schedule: (a) / (e) refuse; the farm tier"),
    _p("m21", 13735, "r13 farms 3/4 vs p50 1/6, non-farm 5 >= p75 5, Chipper #2: (a) / (e) refuse; the farm tier"),
    _p("m21", 25741, "r21 $3,151, new:Bloonchi $600 vs 2xLead+c+r: Dragon's Breath on #140 ($2,600): (e)"),
    _p("m21", 26570, "r22 ~$2,410, 2xBFBGroup1 on our field, 'no fix', 141 lost: farm sales + Dragon's Breath"),
])


def named(name: str) -> NamedPosition:
    return POSITIONS[name]


def available(name: str) -> bool:
    return POSITIONS[name].available


def requires(*names: str) -> Any:
    """``pytest.mark.skipif`` on any of ``names``'s session being absent."""
    import pytest

    missing = [n for n in names if not available(n)]
    return pytest.mark.skipif(bool(missing), reason=f"live session(s) absent (git-ignored): {missing}")


def _skip_absent(name: str) -> NamedPosition:
    np = POSITIONS[name]
    if not np.available:
        import pytest

        pytest.skip(f"{name}: live session absent (git-ignored): {np.trace}")
    return np


@lru_cache(maxsize=None)
def _position(name: str) -> Any:
    from bloonsim.trace.position import position_at

    np = POSITIONS[name]
    return position_at(np.trace, np.tick)


def position(name: str) -> Any:
    """The rebuilt :class:`bloonsim.trace.position.Position` (cached; fork it with ``.fork()``, never mutate
    ``.state`` in a test)."""
    _skip_absent(name)
    return _position(name)


@lru_cache(maxsize=None)
def _decisions(session: str) -> tuple[dict[str, Any], ...]:
    from bloonsim.decision.declog import read_log

    np = next(p for p in POSITIONS.values() if p.session == session)
    return tuple(r for r in read_log(np.declog) if r.get("type") == "decision")


def decisions(name: str) -> tuple[dict[str, Any], ...]:
    """Every decision record of ``name``'s session log."""
    np = _skip_absent(name)
    return _decisions(np.session)


def decision_at(name: str) -> dict[str, Any]:
    """The decision record whose ``state.tick`` equals the position's tick (the first one when several acts share
    the tick); KeyError when the log has none at that tick."""
    np = _skip_absent(name)
    for r in _decisions(np.session):
        if int((r.get("state") or {}).get("tick", -1)) == np.tick:
            return r
    raise KeyError(f"{name}: no decision record at tick {np.tick} in {np.declog}")
