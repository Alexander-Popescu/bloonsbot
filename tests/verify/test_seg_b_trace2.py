"""Segment 30801..36005 of the wattle_resorts Sandbox trace: integration fixes.  [VERIFY] [seg-b]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (local slot 1 = right field, screen x - 256
= sim x). A segment run (sim field wiped to the real one at 29720, the Engineer's orphan tasks re-synced at 30801)
exposed, once Engineer 648 is sold (30703) and the Bloonchipper 661 / 662 work next to its leftover foam and trap:

* Cleansing Foam builds a ``CFoamStatusEffect`` of type 0x10000 (the SignalFlare type) with duration = remaining = 2.0
  that never counts down, and removes Camo and Regen on Apply;
* a ReturnToSender ``StartOnTarget`` grab (Bloonchipper 4/2 on a ZOMG) keeps its launch point as previous position;
* a Bloon Trap whose Engineer was sold still traps (the task's user-tower pointer stays set);
* MultiLayerDamage Kill applied to a live bloon keeps its Kill flag, so the trap's pop leaves no children.
Each test checks the real frames (skipped without the trace) and the sim behaviour.
"""

from __future__ import annotations

import types

import numpy as np
import pytest

from bloonsim.f32 import f32

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
FOAM_TYPE = 0x10000


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    want = {30931, 30993, 33125, 33605}
    return {fr.tick: fr for fr in Trace.open(path).frames(1) if fr.tick in want}


def _task(gd, tower, seq, pred):
    from bloonsim.engine.towers import TowerState, spec

    sp = spec(gd, TowerState(id=1, type_name=tower, owner=0, x=0, y=0, upgrade_seq=list(seq)), None)
    stack = [t for w in sp.weapons if w is not None for t in w.tasks]
    while stack:
        t = stack.pop()
        if pred(t):
            return t
        stack.extend(getattr(t, "children", ()) or ())
    raise AssertionError(f"no such task in {tower} {seq}")


def _row(side, bid):
    return side.bloons.id.tolist().index(bid)


# ---------------------------------------------------------------------------------------------- Cleansing Foam


def test_real_foam_status_type(frames):
    """Tick 30931: the ZOMG in Engineer 648's foam puddle carries one status: type 0x10000, vtable CFoamStatusEffect
    (0x100bff3b8 + 0x10), duration = remaining = 2.0."""
    z = next(b for b in frames[30931].bloons if int(b["id"]) == 3558)
    (s,) = z["statuses"]
    assert int(s["type"]) == FOAM_TYPE and int(s["vtable"]) == 0x100BFF3C8
    assert float(s["duration"]) == 2.0 and float(s["remaining"]) == 2.0


def test_foam_status_type_timer_and_apply(gd, vsim):
    """CApplyStatusEffectTask::Apply @0x100395c39 -> CFoamStatusEffect(): GetType @0x1001bd31c = 0x10000, base
    duration/remaining 2.0 (@0x100b10790), empty Process; Apply @0x1001bd29c removes Camo and Regen."""
    from bloonsim.engine.status import apply_status

    foam = _task(gd, "MonkeyEngineer", (0, 0, 0, 0, 1, 1),
                 lambda t: t.type == "StatusEffect" and t.params.get("Status") == "Foam")
    s = vsim()
    bid = s.bloon("ZOMG", 120.0, 100.0, camo=True)
    s.side.bloons.regrow[_row(s.side, bid)] = True
    assert apply_status(s.side, s.gd, s.ctx(), _row(s.side, bid), foam, source_tower=None, source_player=0)
    sts = s.side.bloons.statuses[bid]
    assert list(sts) == [FOAM_TYPE]
    st = sts[FOAM_TYPE]
    assert (float(st.duration), float(st.remaining)) == (2.0, 2.0)
    row = _row(s.side, bid)
    assert not bool(s.side.bloons.camo[row]) and not bool(s.side.bloons.regrow[row])
    s.step(120)
    assert float(s.side.bloons.statuses[bid][FOAM_TYPE].remaining) == 2.0


# ------------------------------------------------------------------------------------ Bloonchipper StartOnTarget


def test_real_start_on_target_keeps_launch_point(frames):
    """Tick 30993: Bloonchipper 661's grab 4282 sits on the ZOMG; its previous position is 25 u out from the
    chipper along the aim (the launch point)."""
    fr = frames[30993]
    p = next(k for k in fr.tasks if int(k["id"]) == 4282)
    z = next(b for b in fr.bloons if int(b["id"]) == 3558)
    ch = next(t for t in fr.towers if int(t["id"]) == 661)
    assert (float(p["x"]), float(p["y"])) == pytest.approx((float(z["x"]), float(z["y"])), abs=0.5)
    d = np.hypot(float(p["px"]) - float(ch["x"]), float(p["py"]) - float(ch["y"]))
    assert d == pytest.approx(25.0, abs=0.05)


def test_start_on_target_keeps_prev_position(gd, vsim):
    """OnWeaponFired @0x100403918: StartOnTarget moves the grab with SetPosition @0x100079e9c (+0xb0 only)."""
    s = vsim()
    s.place("Bloonchipper", 100.0, 160.0, (0, 0, 0, 0, 1, 1))
    bid = s.bloon("MOAB", 150.0, 160.0, health=100000.0)
    for _ in range(300):
        s.step()
        grabs = [p for p in s.projectiles() if p.private.get("mv", {}).get("start_on_target")]
        if grabs:
            break
    assert grabs, "no StartOnTarget grab fired"
    p = grabs[0]
    row = _row(s.side, bid)
    sx, sy = s.spawn_state[p.id][:2]
    assert (sx, sy) == (f32(float(s.side.bloons.x[row])), f32(float(s.side.bloons.y[row])))
    assert (p.prev_x, p.prev_y) == p.private["mv"]["origin"]
    assert (p.prev_x, p.prev_y) != (sx, sy)


# ---------------------------------------------------------------------------------------- Bloon Trap, sold tower


def test_real_trap_of_sold_engineer_kills(frames):
    """Tick 33125: Engineer 648 is long sold (30703) but its trap 4222 traps Rainbow 5055: MultiLayerDamage (type
    0x1000, expired) and health 1 - 47 * 2000."""
    b = next(b for b in frames[33125].bloons if int(b["id"]) == 5055)
    assert float(b["health"]) == -93999.0
    assert 0x1000 in [int(s["type"]) for s in b["statuses"]]
    assert 648 not in [int(t["id"]) for t in frames[33125].towers if not t["removed"]]


def test_trap_with_gone_tower_and_kill_flag(gd, vsim):
    """CTrapBloonTask::FireAt @0x10037e754 tests the user-tower pointer, which outlives a sale (GoneTower);
    MultiLayerDamage Kill on a live bloon keeps +0x74 (PopBloon @0x10010b1e1 has no expired test)."""
    from bloonsim.engine.status import GoneTower, apply_status
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.tasks.special import trap_bloon

    def child(name):
        return _task(gd, "MonkeyEngineer", (0, 0, 0, 0, 1, 1),
                     lambda t: (t.type == name if name == "TrapBloon" else
                                t.type == "StatusEffect" and t.params.get("Status") == name))

    s = vsim()
    bid = s.bloon("Rainbow", 120.0, 100.0, health=1.0)
    row = _row(s.side, bid)
    assert not apply_status(s.side, s.gd, s.ctx(), row, child("MultiLayerDamage"), source_tower=None,
                            source_player=0)
    ml = s.side.bloons.statuses[bid][0x1000]
    assert ml.params["flag_0x74"] is True and float(ml.remaining) == 0.0
    gone = GoneTower(id=999, x=0.0, y=0.0, rng_state=1, rotation_deg=0.0)
    tctx = TaskContext(side=s.side, gd=s.gd, ctx=s.ctx(), owner_player=0, tower=None, hit_row=row,
                       projectile=types.SimpleNamespace(private={"gone_tower": gone}))
    trap_bloon(child("TrapBloon"), tctx)
    assert float(s.side.bloons.health[row]) == 1.0 - 47 * 2000.0


# ------------------------------------------------------------------------- MultiLayerDamage copy, RecursivePop


def test_real_first_strike_cascade(frames, game_data_root):
    """Tick 33605 (First Strike 33604): Zebras at -5 leave 4 Reds each, the MOAB at -50 and the ZOMG at -3672
    leave nothing (57 Reds, no MOAB-class or Ceramic/Rainbow children)."""
    from collections import Counter

    from bloonsim.trace.view import bloon_name

    c = Counter(bloon_name(b["type"]) for b in frames[33605].bloons if not b["removed"])
    assert c == Counter({"Red": 57, "Zebra": 15, "Blue": 3, "Black": 2, "White": 1})


@pytest.fixture(scope="module")
def sgd():
    from bloonsim.constants import DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data

    try:
        return load_game_data(None, "Sandbox", DEFAULT_RULESET)
    except Exception as e:  # pragma: no cover - game data absent
        pytest.skip(f"game data not available: {e}")


def test_multilayer_copy_cascades_and_kills(sgd):
    """MultiLayerDamage has 1000 layers (@0x1006eb914), so the children get a copy (GetCopy @0x1001e932c): the
    overflow passes down every layer the same RecursivePop pops (PopBloon @0x10010b5f0) and Kill (+0x74) is tested
    at each level; survivors drop the copy (CBloonManager::Process @0x10010bb69)."""
    from collections import Counter

    from bloonsim.constants import DEFAULT_RULESET, STATUS_FLAGS
    from bloonsim.engine import status as S
    from bloonsim.engine.bloons import tables
    from bloonsim.engine.damage import apply_damage
    from bloonsim.engine.phases import StepContext
    from bloonsim.match import actions as A
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", ruleset=DEFAULT_RULESET, sandbox=True)
    m = Match.new(cfg, sgd)
    for name in ("Zebra", "MOAB"):
        m.submit(1, [A.SandboxSpawn(name, False, False)], at_tick=m.state.tick)
        m.step()
    for _ in range(90):
        m.step()
    side = m.state.sides[1]
    b = side.bloons
    order = tables(sgd).order
    rows = {order[int(b.type_idx[i])]: i for i in range(b.n) if bool(b.alive[i])}
    assert set(rows) == {"Zebra", "MOAB"}
    ctx = StepContext(ms=m.state, gd=sgd, tick=m.state.tick, slot=1)
    mld = STATUS_FLAGS["MultiLayerDamage"]
    for name, over in (("Zebra", 5.0), ("MOAB", 50.0)):
        r = rows[name]
        apply_damage(side, sgd, ctx, r, float(b.health[r]) + over, "Plasma", can_pop_all=True)
        assert float(b.health[r]) == -over
        assert S._apply_overkill(side, int(b.id[r]), r, mld, {"Kill": True}, None, 1)
    m.step()
    b = side.bloons
    alive = [i for i in range(b.n) if bool(b.alive[i])]
    assert Counter(order[int(b.type_idx[i])] for i in alive) == Counter({"Red": 4})
    assert all(mld not in (b.statuses.get(int(b.id[i])) or {}) for i in alive)
