"""The lobby's random-roll ("lottery") 4th tower: LobbyRules.SelectableTowerCount (3) + 1 rolled slot when the merged
LobbyRules.CanRollLottery is true. First seen in the Battles TV trace btdb_20261017_163720_mine_Arena_m1 (Arena,
rules Default/Medium/Arena/FreePowerups, two 4-tower loadouts)."""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import validate_config
from bloonsim.trace import format as F
from bloonsim.trace.reader import Trace
from bloonsim.trace.setup import trace_setup
from bloonsim.trace.writer import TraceWriter

ARENA_RULES = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Arena.mode", "Modes/FreePowerups.mode"]
FOUR = ("MonkeyApprentice", "BananaFarm", "GlueGunner", "HeliPilot")
POWERS = ("TowerPower_Boost", "TrackPower_RedHotSpikes", "BloonPower_Boost")


def _cfg(mode: str, ruleset: str, towers: tuple[str, ...] = FOUR, powers: tuple[str, ...] = (), **kw) -> MatchConfig:
    lo = Loadout(towers, powers)
    return MatchConfig(map_name="mine", loadouts=(lo, Loadout(("DartMonkey",), powers)), mode=mode, ruleset=ruleset,
                       **kw)


@pytest.mark.parametrize("mode, ruleset, allowed, source", [
    ("Arena", "Default", True, "Modes/FreePowerups.mode"),
    ("Assault", "ClassicRules", True, "Modes/ClassicRules.mode"),
    # BoostsOnly.mode only forces the powers: CanRollLottery stays true (FreePowerups.mode). The 4th slot the wiki
    # says is off in the top (Boosts Only) arenas must come from Modes/DisableLotteryTower.mode, which no ruleset lists.
    ("Assault", "FreePowerups_BoostsOnly", True, "Modes/FreePowerups.mode"),
    ("Assault", "ClassicNoPowers", False, "Modes/ClassicNoPowers.mode"),
    ("Assault", "RandomTrio", False, "Modes/RandomTrio.mode"),
])
def test_lottery_rule_in_data(game_data_root, mode, ruleset, allowed, source):
    from bloonsim.data.rules import compose_rules

    r = compose_rules(game_data_root, mode, ruleset)
    assert r.selectable_tower_count == 3 and r.source("selectable_tower_count") == "Default/Default.mode"
    assert r.can_roll_lottery is allowed and r.source("can_roll_lottery") == source


def test_four_towers_accepted_with_lottery_under_arena_rules(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data(game_data_root, "Arena", "Default")
    validate_config(_cfg("Arena", "Default", powers=POWERS, lottery_tower=True), gd)
    with pytest.raises(ValueError, match="4 towers > 3 allowed"):  # the roll must be explicit
        validate_config(_cfg("Arena", "Default", powers=POWERS), gd)
    with pytest.raises(ValueError, match="5 towers > 4 allowed"):  # one rolled slot, not more
        validate_config(_cfg("Arena", "Default", FOUR + ("DartMonkey",), POWERS, lottery_tower=True), gd)


def test_four_towers_rejected_where_lottery_is_disabled(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data(game_data_root, "Assault", "ClassicNoPowers")
    with pytest.raises(ValueError, match="CanRollLottery is false"):
        validate_config(_cfg("Assault", "ClassicNoPowers", lottery_tower=True), gd)
    with pytest.raises(ValueError, match="4 towers > 3 allowed"):
        validate_config(_cfg("Assault", "ClassicNoPowers"), gd)
    validate_config(_cfg("Assault", "ClassicNoPowers", FOUR[:3]), gd)


def _write(path: Path, rules: list[str], towers: list[str]) -> None:
    with TraceWriter(path, chunk_bytes=128) as w:
        w.record(F.R_MATCH, {"match_index": 1, "local_slot": -1})
        w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": ["DartMonkey"]})
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "side": s, "game_mode": F.GAME_MODES.index("Arena"), "game_type": 0,
                                 "difficulty": 1, "map": "mine", "rules": rules, "towers": towers,
                                 "powers": list(POWERS)})
        for s in (0, 1):
            w.records([(F.R_FRAME, {"slot": s, "tick": 0, "recorded_every": 1}), (F.R_PLAYER, {"cash": 650.0}),
                       (F.R_ROUND, {"round": 0}), (F.R_FRAME_END, {"slot": s, "tick": 0})])


def test_trace_setup_sets_lottery_from_recorded_loadout(gd, tmp_path):
    p = tmp_path / "arena.btrace"
    _write(p, ARENA_RULES, list(FOUR))
    st = trace_setup(Trace.open(p), gd, fit_map=False)
    assert (st.mode, st.ruleset) == ("Arena", "Default") and st.towers[0] == list(FOUR)
    assert st.lottery_tower and any("CanRollLottery true, Modes/FreePowerups.mode" in n for n in st.notes)
    p3 = tmp_path / "three.btrace"
    _write(p3, ARENA_RULES, list(FOUR[:3]))
    assert not trace_setup(Trace.open(p3), gd, fit_map=False).lottery_tower
    # a lobby-only DisableLotteryTower among the recorded rules forbids the roll (no ruleset lists it)
    pd = tmp_path / "disabled.btrace"
    _write(pd, ARENA_RULES + ["Modes/DisableLotteryTower.mode"], list(FOUR))
    st = trace_setup(Trace.open(pd), gd, fit_map=False)
    assert st.ruleset == "Default" and not st.lottery_tower
    assert any("CanRollLottery is false (Modes/DisableLotteryTower.mode" in n for n in st.notes)
