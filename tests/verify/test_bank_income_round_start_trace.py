"""[fix-weapons2] The Monkey Bank income weapon (``MonkeyBankIncome``: FiresOnRoundEnd, CooldownTime 1.0) cools down
after its round-start shot.

``CWeapon::HandleEvent(CRoundStartedEvent)`` @0x10036c9b4 (0x10036ca53-0x10036caa3): an enabled IDLE FiresOnRoundEnd
weapon runs BeginFiring(null), then Fire (vtable+0x70) and ``CWeapon::EnterCooldown`` @0x10036cb88 (phase 1, timer 0).
``CWeapon::Process`` @0x10036cfd8 then counts the cooldown like any weapon; at its end it calls BeginFiring but goes
IDLE (``BecomeIdle`` @0x10036d1e4) because +0x160 is set (0x10036d1d7); IDLE never begins firing it (0x10036d0ab).

Real trace ``battles_tv/btdb_20261017_170603_park_Arena_m1.btrace`` (spectating), slot 1: farm 731 (0/3, Monkey Bank)
weapon slot 1 is IDLE before the round start of tick 12501, COOLDOWN timer 1/60 in that frame, and IDLE again 60 ticks
later without a second shot. Before the fix the sim kept it IDLE (state 2, timer 0) through those 60 ticks.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.engine.towers import WeaponPhase, WeaponState
from bloonsim.f32 import f32
from tests.conftest import needs_trace, trace_path

PARK = trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace")
TID, SLOT, T0, T1, START = 731, 2, 12500, 12562, 12501  # slot 2 = MonkeyBankIncome (slot 1: the MonkeyBank deposits)


def _bank_weapon(cooldown=1.0):  # noqa: ANN001, ANN202
    from bloonsim.engine.towers import TowerState

    tower = TowerState(id=1, type_name="Bank", x=0.0, y=0.0, weapons=[WeaponState(slot=0)])
    spec = SimpleNamespace(params={"RequiresTargetToFire": False, "FiresOnRoundEnd": True, "CooldownTime": cooldown},
                           tasks=())
    return tower, tower.weapons[0], spec


def test_round_start_shot_enters_cooldown_then_idle(monkeypatch):
    from bloonsim.engine import weapons as W

    fired = []
    monkeypatch.setattr(W, "fire", lambda *a, **k: fired.append(1))
    monkeypatch.setattr(W, "find_weapon_target", lambda *a, **k: None)
    side = SimpleNamespace(round=SimpleNamespace(active=True))
    ctx = SimpleNamespace(dt=f32(1.0 / 60.0), ms=None)
    tower, ws, spec = _bank_weapon()
    W._fire_on_round_start(side, None, ctx, tower, ws, spec)
    assert fired == [1] and ws.phase == WeaponPhase.COOLDOWN and ws.timer == 0.0
    W._fire_on_round_start(side, None, ctx, tower, ws, spec)  # still cooling down: no shot (0x10036ca62)
    assert fired == [1]
    phases = []
    for _ in range(62):
        W._process_weapon(side, None, ctx, tower, ws, spec)
        phases.append(ws.phase)
    # 60 float32 steps of 1/60 stay below 1.0: IDLE on the 61st Process, as in the trace (START + 60)
    assert phases[:60] == [WeaponPhase.COOLDOWN] * 60 and phases[60:] == [WeaponPhase.IDLE] * 2
    assert fired == [1] and ws.timer == 0.0  # the cooldown end never fires it, nor does IDLE


def _frames() -> dict[int, dict]:
    from bloonsim.trace.reader import Trace

    out = {}
    for fr in Trace.open(PARK).frames(1):
        if fr.tick < T0:
            continue
        if fr.tick > T1:
            break
        t = next(t for t in fr.towers if t["id"] == TID and not t["removed"])
        out[fr.tick] = dict(ul=(t["ul0"], t["ul1"]), round=fr.round["round"],
                            w={w["slot"]: (w["state"], round(w["timer"], 5), w["shots"], w["timer"])
                               for w in t["weapons"]})
    return out


@pytest.mark.slow
@needs_trace(PARK)
def test_park_bank_731_income_weapon_matches_the_trace(vsim):
    from bloonsim.engine import weapons as W

    fr = _frames()
    assert fr[T0]["ul"] == (0, 3) and fr[START]["round"] == fr[T0]["round"] + 1
    assert fr[T0]["w"][SLOT][:2] == (2, 0.0)  # IDLE before the round start
    assert fr[START]["w"][SLOT][:2] == (1, 0.01667) and fr[START]["w"][SLOT][2] == fr[T0]["w"][SLOT][2] + 1
    assert fr[START + 59]["w"][SLOT][0] == 1 and fr[START + 60]["w"][SLOT][:2] == (2, 0.0)

    sim = vsim()
    sim.ms.tick = T0 - 1
    tw = sim.place("BananaFarm", 60.0, 160.0, seq=(1, 1, 1))
    ws = tw.weapons[SLOT]
    state, _, shots, timer = fr[T0]["w"][SLOT]
    ws.phase, ws.timer, ws.shots_this_round = WeaponPhase(state), f32(timer), shots
    sim.ms.tick = T0

    def round_start(s, ctx):  # noqa: ANN001, ANN202 - ROUND_START_HOOKS run before TOWERS
        if s.ms.tick == START:
            W._fire_on_round_start(s.side, s.gd, ctx, tw, ws, sim.gd.resolved("BananaFarm", (1, 1, 1)).weapons[SLOT])

    sim.hooks_before_towers.append(round_start)
    bad = []
    for t in range(T0 + 1, T1 + 1):
        sim.step(1)
        got = (int(ws.phase), round(float(ws.timer), 5))
        if got != fr[t]["w"][SLOT][:2]:
            bad.append((t, fr[t]["w"][SLOT][:2], got))
    assert bad == []
