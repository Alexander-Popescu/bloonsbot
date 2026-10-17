"""Regression tests for the seg-a segment of the second real Sandbox trace (wattle_resorts, ticks 26900-30992):
Engineer sentries are not player placements, the Overclock tap / pick, and the Foam status type.

The trace-derived checks skip when the (git-ignored) trace file is absent."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TRACE2 = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/"
              "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
needs_trace = pytest.mark.skipif(not TRACE2.exists(), reason="real Sandbox trace 2 not present (git-ignored)")


@pytest.fixture(scope="module")
def gd_sandbox():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "Sandbox")


@pytest.fixture(scope="module")
def derived(gd_sandbox):
    if not TRACE2.exists():
        pytest.skip("real Sandbox trace 2 not present (git-ignored)")
    from bloonsim.trace import inputs as I
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.trace.view import Names

    tr = Trace.open(str(TRACE2))
    st = trace_setup(tr, gd_sandbox, fit_map=False)
    acts, _notes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd_sandbox, tick_offset=1,
                                    loadouts=(tuple(st.towers[0]), tuple(st.towers[1])), sandbox=True)
    return acts


# ---- CreateTower sub-towers are not placements (CCreateTowerTask::FireAt @0x1003b8a63 / 0x1003b8b46) -----------------
@needs_trace
def test_engineer_sentries_are_not_derived_as_placements(derived):
    from bloonsim.match import actions as A

    placed = [a.action.tower for a in derived if isinstance(a.action, A.PlaceTower)]
    assert "MonkeyEngineerSentry" not in placed and "MonkeyEngineerSentryTier4" not in placed
    assert placed.count("MonkeyEngineer") == 2


# ---- Overclock: tap opens the target screen, the pick enters cooldown (CTowerTargetScreen::Input @0x1004a1c40) --------
@needs_trace
def test_overclock_tap_and_pick_are_derived(derived):
    from bloonsim.match import actions as A
    from bloonsim.trace import inputs as I

    placed = [a for a in derived if isinstance(a.action, A.PlaceTower)]
    eng = [I.ordinal_ref(i) for i, a in enumerate(placed) if a.action.tower == "MonkeyEngineer"]
    ab = [(a.tick, a.action.tower_id, a.action.slot, a.action.target_tower_id) for a in derived
          if isinstance(a.action, A.UseAbility) and a.action.tower_id in eng]
    # 651 (2nd engineer) taps slot 4 at frame 30351 and picks 648 (1st engineer) at the end of 30417
    assert ab == [(30350, eng[1], 4, None), (30417, eng[1], 4, eng[0])]


def _ws9_fakes():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws3"))
    import ws3_fakes as F

    return F


def test_overclock_tap_idles_next_tick_and_pick_counts_no_shot(monkeypatch):
    F = _ws9_fakes()
    from bloonsim.engine import abilities, bloons, paths
    from bloonsim.engine import towers as T
    from bloonsim.engine import weapons as W
    from bloonsim.engine.towers import WeaponPhase

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    fgd = F.FakeGD()
    oc = {"TargetRange": 195.0, "CooldownTime": 45.0, "FireDelayTime": 0.0, "ManuallyFired": True,
          "RequiresTargetToFire": False,
          "Tasks": [{"Type": "OverclockTask", "Tasks": [
              {"Type": "TowerModifier", "Range": 20, "PriorityLevel": 3, "ReplacesPriorityLevel": True,
               "Duration": 60, "Modifier": {"Cooldown": [0.5, 0]}}]}]}
    F.simple_tower(fgd, "Eng", oc)
    F.simple_tower(fgd, "Dart", {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    eng = T.create_tower(sim.side, fgd, sim.ctx(), "Eng", 50.0, 50.0, owner=0, price_paid=0.0)
    dart = T.create_tower(sim.side, fgd, sim.ctx(), "Dart", 400.0, 250.0, owner=0, price_paid=0.0)
    ws = eng.weapons[0]
    ws.phase = WeaponPhase.IDLE
    sim.side.round.active = True
    spec = fgd.resolved("Eng", eng.upgrade_seq).weapons[0]

    def process():
        W.process_weapon(sim.side, fgd, sim.ctx(), eng, ws, spec)

    # tap (UseAbility without a target, the button's BeginFiring): fires like any ability, no modifier
    assert abilities.use_ability(sim.ms, fgd, sim.ctx(), 0, eng.id, 0, begin=True) is None
    process()
    assert (ws.phase, ws.timer, ws.shots_this_round) == (WeaponPhase.COOLDOWN, 0.0, 1)
    assert not [m for m in dart.modifiers if "Cooldown" in m.values]
    process()  # next tick: IDLE again while the screen is open (trace: 30351 cooldown, 30352 idle)
    assert (ws.phase, ws.timer) == (WeaponPhase.IDLE, 0.0)
    # pick: EnterCooldown without a Fire (shots stay 1), the modifiers reach the picked tower
    assert abilities.use_ability(sim.ms, fgd, sim.ctx(), 0, eng.id, 0, target_tower_id=dart.id, begin=True) is None
    assert (ws.phase, ws.timer, ws.shots_this_round) == (WeaponPhase.COOLDOWN, 0.0, 1)
    assert [m for m in dart.modifiers if "Cooldown" in m.values]
    process()
    assert ws.phase == WeaponPhase.COOLDOWN  # the full 45 s now


# ---- Foam status: GetType 0x10000 (= SignalFlare) and Apply removes Camo + Regen -------------------------------------
def test_foam_status_type_and_decamo(gd_sandbox):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import status as S
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("MonkeyEngineer",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset="Sandbox", sandbox=True)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100)),
                  bloons=((), (BloonSpec("Red", 0, 50.0, camo=True, regrow=True),)), natural_waves="none",
                  trust_positions=True)
    ms = build_state(sc, gd_sandbox)
    side = ms.sides[1]
    spec = gd_sandbox.resolved("MonkeyEngineer", (0, 0, 0, 0, 1, 1)).weapons[2]  # CleansingFoam at 4/2

    def find(tk):
        if tk.type == "StatusEffect" and tk.params.get("Status") == "Foam":
            return tk
        for c in tk.children or ():
            r = find(c)
            if r is not None:
                return r
        return None

    foam = next(r for tk in spec.tasks if (r := find(tk)) is not None)
    ctx = StepContext(ms=ms, gd=gd_sandbox, tick=0, slot=1)
    assert S.apply_status(side, gd_sandbox, ctx, 0, foam, source_tower=None, source_player=1)
    bid = int(side.bloons.id[0])
    assert set(side.bloons.statuses[bid]) == {STATUS_FLAGS["SignalFlare"]}  # CFoamStatusEffect::GetType @0x1001bd31c
    assert not bool(side.bloons.camo[0]) and not bool(side.bloons.regrow[0])  # Apply @0x1001bd29c
