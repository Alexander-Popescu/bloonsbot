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


# ---- Sandbox start-round button (CRoundManager::StartRound @0x100157070 on the own field only) -----------------------
def test_sandbox_start_round_runs_one_round_on_the_own_field_and_schedules_nothing(gd_sandbox):
    from bloonsim.match.actions import SandboxStartRound
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))),
                      mode="Sandbox", ruleset="Sandbox", sandbox=True)
    m = Match.new(cfg, gd_sandbox)
    m.step(10)
    m.submit(1, [SandboxStartRound(1)], at_tick=m.state.tick)
    m.step()
    s1, s0 = m.state.sides[1].round, m.state.sides[0].round
    assert s1.round == 1 and s1.active and s1.spawn_window == pytest.approx(11.674988746643066, abs=1e-6)
    assert s0.round == 0 and not s0.active
    assert not m.state.round.timers  # no fail-safe timer
    for _ in range(60 * 60):  # 20 Reds leak; the round ends and nothing starts round 2
        m.step()
        if not s1.active:
            break
    assert not s1.active
    m.step(60 * 15)
    assert s1.round == 1 and not s1.active and not m.state.round.timers


def test_sandbox_start_round_is_derived_from_the_round_record():
    from bloonsim.match.actions import SandboxStartRound
    from bloonsim.trace.inputs import derive_actions
    from bloonsim.trace.reader import Frame

    def fr(t, rnd, active):
        return Frame(slot=1, tick=t, frame={}, round={"round": rnd, "active": active})

    frames = [fr(1, 0, 0), fr(2, 1, 1), fr(3, 1, 1), fr(4, 1, 0), fr(5, 2, 1), fr(6, 2, 0), fr(7, 2, 1)]
    acts, _ = derive_actions(frames, lambda: None, None, sandbox=True)
    got = [(a.tick, a.action) for a in acts if isinstance(a.action, SandboxStartRound)]
    assert got == [(2, SandboxStartRound(1)), (5, SandboxStartRound(2)), (7, SandboxStartRound(2))]


@needs_trace
def test_real_trace2_matches_through_both_sandbox_rounds_and_the_glaive_lord():
    from bloonsim.trace import diff

    assert diff.main([str(TRACE2), "--pos-tol", "0.01", "--max-ticks", "8600"]) == 0
