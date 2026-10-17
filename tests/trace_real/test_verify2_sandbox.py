"""Regression tests for the fixes found by diffing the second real Sandbox trace (wattle_resorts, branch verify2).

The end-to-end checks skip when the (git-ignored) trace file is absent."""

from __future__ import annotations

from pathlib import Path

import pytest

TRACE2 = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/"
              "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
needs_trace = pytest.mark.skipif(not TRACE2.exists(), reason="real Sandbox trace 2 not present (git-ignored)")


@pytest.fixture(scope="module")
def gd_sandbox():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "Sandbox")


# ---- mode / ruleset from the recorded rule names ---------------------------------------------------------------------
def test_private_lobby_rule_is_ignored_when_matching_the_ruleset(gd_sandbox):
    from bloonsim.trace.setup import resolve_mode_ruleset

    rules = ['Default/Default.mode', 'Difficulty/Medium.mode', 'Modes/Sandbox.mode', 'Modes/Defense.mode',
             'Modes/Sandbox.mode', 'Modes/Private.mode']
    mode, ruleset, notes = resolve_mode_ruleset("Sandbox", rules, gd_sandbox.root)
    assert (mode, ruleset) == ("Sandbox", "Sandbox")
    assert any("Private" in n for n in notes)


# ---- disabled weapon slots still find a target (CBaseTower::ProcessWeapon @0x1002b2d96) ------------------------------
def test_disabled_slot_holds_a_target(gd_sandbox):
    from bloonsim.match.actions import PlaceTower, SandboxSpawn
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))),
                      mode="Sandbox", ruleset="Sandbox", sandbox=True)
    m = Match.new(cfg, gd_sandbox)
    side = m.state.sides[1]
    # the trace's first Dart Monkey (real tower 605, world (326.3977, 216.8977) = side-local x - 256)
    m.submit(1, [PlaceTower("DartMonkey", 326.3977 - 256.0, 216.8977)], at_tick=m.state.tick)
    m.step()
    assert len(side.towers) == 1
    tower = next(iter(side.towers.values()))
    m.submit(1, [SandboxSpawn(bloon="Red")], at_tick=m.state.tick)
    seen = False
    for _ in range(1200):
        m.step()
        ws = [w for w in tower.weapons if w is not None]
        assert len(ws) >= 2 and not ws[1].enabled
        if ws[1].target is not None:
            seen = True
            break
    assert seen  # the disabled FanClubDart (range 87.5) picks the bloon up like the active slot would


@needs_trace
def test_real_trace2_matches_past_the_first_fanclub_target():
    from bloonsim.trace import diff

    assert diff.main([str(TRACE2), "--pos-tol", "0.01", "--max-ticks", "2400"]) == 0
