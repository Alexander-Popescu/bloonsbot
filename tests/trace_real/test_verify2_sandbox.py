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


def test_set_cursor_is_derived_for_the_local_slot_only():
    from bloonsim.match.actions import SetCursor
    from bloonsim.trace.inputs import derive_actions
    from bloonsim.trace.reader import Frame

    def fr(slot, t, x, y):
        return Frame(slot=slot, tick=t, frame={}, player={"cursor_x": x, "cursor_y": y})

    nan = float("nan")
    frames = [fr(1, 1, nan, nan), fr(0, 2, 5.0, 5.0), fr(1, 2, 300.0, 100.0), fr(1, 3, 300.0, 100.0),
              fr(1, 4, 310.0, 90.0)]
    acts, _ = derive_actions(frames, lambda: None, None, local_slot=1, xform=lambda s, x, y: (x - 256.0, y))
    got = [(a.tick, a.player, a.action) for a in acts if isinstance(a.action, SetCursor)]
    assert got == [(2, 1, SetCursor(44.0, 100.0)), (4, 1, SetCursor(54.0, 90.0))]


def test_follow_player_aircraft_flies_to_the_cursor(gd_sandbox):
    from bloonsim.engine import aircraft as air
    from bloonsim.match.actions import PlaceTower, SetCursor
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("HeliPilot",))),
                      mode="Sandbox", ruleset="Sandbox", sandbox=True)
    m = Match.new(cfg, gd_sandbox)
    side = m.state.sides[1]
    m.submit(1, [PlaceTower("HeliPilot", 459.3636 - 256.0, 242.3614)], at_tick=m.state.tick)  # trace 2 heli 644
    m.step(2)
    assert m.state.action_results[-1].accepted, m.state.action_results[-1]
    planes = [t for t in side.towers.values() if t.kind == "aircraft"]
    assert planes, [t.kind for t in side.towers.values()]
    st = air.state(planes[0])
    air.set_flight_mode(planes[0], st, air.FOLLOW_PLAYER)
    m.submit(1, [SetCursor(100.0, 150.0)], at_tick=m.state.tick)
    m.step()
    assert st.move_target == (100.0, 150.0)
    air.set_flight_mode(planes[0], st, air.LOCK_IN_PLACE)  # other modes ignore the cursor (mode +0x340 == 4 only)
    m.submit(1, [SetCursor(10.0, 20.0)], at_tick=m.state.tick)
    m.step()
    assert st.move_target == (100.0, 150.0)


@needs_trace
def test_real_trace2_matches_through_both_sandbox_rounds_and_the_glaive_lord():
    from bloonsim.trace import diff

    assert diff.main([str(TRACE2), "--pos-tol", "0.01", "--max-ticks", "8600"]) == 0


# ---- MultiLayerDamage carries through every layer of one pop (PopBloon @0x10010b13c) ---------------------------------
def test_multilayer_overflow_reaches_the_grandchildren_and_survivors_drop_it(gd_sandbox):
    """ClearStatusEffects(true) keeps the MLD effect (1000 layers), PopBloon damages each child and then copies it;
    the copy stays live on a child the overflow killed, so RecursivePop carries the rest down. A Zebra at -4:
    Black/White -3, Pink -2, Yellow -1, Green 0 -> four full-health Blues, and RemoveOnPop strips the survivors."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.bloons import tables
    from bloonsim.match.actions import SandboxSpawn
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))),
                      mode="Sandbox", ruleset="Sandbox", sandbox=True)
    m = Match.new(cfg, gd_sandbox)
    side = m.state.sides[1]
    b = side.bloons
    m.submit(1, [SandboxSpawn(bloon="Zebra")], at_tick=m.state.tick)
    for _ in range(30):
        m.step()
        if b.alive.any():
            break
    order = tables(gd_sandbox).order
    rows = [i for i in range(len(b.id)) if b.alive[i]]
    assert [order[int(b.type_idx[i])] for i in rows] == ["Zebra"]
    row = rows[0]
    b.health[row] = -4.0  # a 5-damage Plasma hit on the 1-health Zebra
    b.popped[row] = True
    bit = status_mod.STATUS_FLAGS["MultiLayerDamage"]
    assert status_mod._apply_overkill(side, int(b.id[row]), row, bit, {"Status": "MultiLayerDamage"}, None, 1)
    m.step()
    alive = [i for i in range(len(b.id)) if b.alive[i]]
    assert sorted(order[int(b.type_idx[i])] for i in alive) == ["Blue"] * 4
    assert all(float(b.health[i]) == 1.0 and not b.popped[i] for i in alive)
    assert all(bit not in (b.statuses.get(int(b.id[i])) or {}) for i in alive)
