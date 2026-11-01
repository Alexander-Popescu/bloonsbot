"""Dartling Gun firing on an empty field: park Battles TV trace, ticks 5296-5340.  [VERIFY][fix-manual]

Trace ``battles_tv/btdb_20261017_170603_park_Arena_m1.btrace``, slot 1 (right field, world x - 256 = sim x), tower 717
(DartlingGun 0/1, ManualPassive, manual target recorded). Between rounds 4 and 5 the field is empty from tick 5298 on,
yet the game's weapon keeps its 13-tick cycle (state 0 / 1, shots 204 -> 207, tower RNG drawn by every dart's spread):
``CWeapon::BeginFiring`` @0x10036d284 accepts a missing target when ``CanFireWithNoTargetsAndRoundInProgress``
(+0x12d, set in ``DartlingGun.weapon``) and ``CRoundManager+0x40`` is set (0x10036d2b9-0x10036d2c8), which outside
Sandbox stays 1 from round 1 on (``CGame::HandleEvent(CRoundEndedEvent)`` 0x100217994-0x1002179a0). No rule is
specific to the manual modes: ``CWeapon::Process`` @0x10036cfd8 and ``CBaseTower::ProcessWeapon`` @0x1002b2d96 have no
ManualActive / ManualPassive branch, and ``CBaseTower::FindTarget`` @0x1002b338c gives those modes the global
``GetFirstBloon()``, null on an empty field.

Forced-bloon replay (pattern of ``test_dartling_trace2``): the tower is created from frame 5295 (position, upgrades,
manual target, RNG, weapon states), the trace's bloons replace the sim's every tick, ``round.active`` is held at the
game's value 1 (the sim still clears it at a round end outside Sandbox: ROADMAP, ES "Battles TV trace" notes), and the
one tower-RNG reseed of the window (tick 5314, an ``SHostStartingARound`` arrival) is copied from the trace. Checked
every tick: weapon state / timer / shots of both slots and the tower RNG; every dart's spawn tick and path. A control
run with the flag clear shows the old divergence (IDLE at 5308).
"""

from __future__ import annotations

import math
from collections import Counter

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace"
SLOT, TID, OX = 1, 717, 256.0
LO, HI = 5296, 5340


@pytest.fixture(scope="module")
def park(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import resolve_mode_ruleset

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(SLOT):
        if LO - 1 <= fr.tick <= HI:
            frames[fr.tick] = fr
        if fr.tick > HI:
            break
    su = tr.setup(SLOT)
    mode, ruleset, _ = resolve_mode_ruleset(su["game_mode_name"], su["rules"], game_data_root)
    return frames, dict(tr.classes), load_game_data(game_data_root, mode, ruleset), (mode, ruleset)


def _replay(park, round_active: bool):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import bloon_name

    F, _, gd, (mode, ruleset) = park
    lo_ = Loadout(("GlueGunner", "BananaFarm", "DartlingGun"))
    cfg = MatchConfig(map_name="park", loadouts=(lo_, lo_), map_sides=("left", "right"), mode=mode, ruleset=ruleset,
                      hand_aim="off")  # [dec-aim] a real trace: recorded aims only
    tindex = eb.tables(gd).index
    st = {"sim": None, "tick": None}

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != SLOT:
            return
        side = ms.sides[SLOT]
        if st["sim"] is None:
            r0 = next(t for t in F[LO - 1].towers if t["id"] == TID)
            t = T.create_tower(side, gd, ctx, "DartlingGun", f32(r0["x"] - OX), f32(r0["y"]), owner=SLOT,
                               price_paid=0.0)
            while (t.p1, t.p2) != (r0["ul0"], r0["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < r0["ul0"] else 1, 0.0)
            assert t.targeting == "ManualPassive" and r0["target_mode"] == 0x80
            T.set_manual_target(t, f32(r0["manual_x"] - OX), f32(r0["manual_y"]))
            t.rng_state = int(r0["rng"])
            for w in r0["weapons"]:
                ws = t.weapons[w["slot"]]
                ws.phase, ws.timer, ws.shots_this_round = WeaponPhase(w["state"]), f32(w["timer"]), w["shots"]
            st["sim"] = t.id
        side.round.active = round_active
        rows = []
        for b in F[st["tick"]].bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            m = b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=b["health"], max_health=b["max_health"], route=b["path_index"],
                             distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    side = match.state.sides[SLOT]
    ticks, proj = [], {}
    for tick in range(LO, HI + 1):
        st["tick"] = tick
        rt = next(t for t in F[tick].towers if t["id"] == TID)
        rp = next(t for t in F[tick - 1].towers if t["id"] == TID)
        if st["sim"] is not None and rt["rng"] != rp["rng"] and rt["shots"] == rp["shots"]:
            side.towers[st["sim"]].rng_state = int(rt["rng"])  # SHostStartingARound reseed (no shot this tick)
        match.step()
        tw = side.towers[st["sim"]]
        ticks.append((tick, tw.rng_state & 0xFFFFFFFF,
                      {w.slot: (int(w.phase), float(w.timer), w.shots_this_round) for w in tw.weapons if w}))
        for k in side.tasks.values():
            if getattr(k, "kind", "") == "projectile" and k.owner_tower == tw.id:
                proj.setdefault(k.id, []).append((tick, float(k.x) + OX, float(k.y), bool(k.alive)))
    return ticks, proj


def test_dartling_fires_on_empty_field_with_round_flag(park):
    F, cls, _, _ = park
    assert all(not any(not b["removed"] for b in F[t].bloons) for t in range(5298, HI + 1))  # empty field
    assert all(F[t].round["active"] == 1 for t in range(LO, HI + 1))
    ticks, sim_proj = _replay(park, round_active=True)
    shots = set()
    for tick, rng, ws in ticks:
        rt = next(t for t in F[tick].towers if t["id"] == TID)
        assert rt["rng"] == rng, tick
        for w in rt["weapons"]:
            s = ws[w["slot"]]
            assert (w["state"], w["shots"]) == (s[0], s[2]), (tick, w["slot"])
            assert abs(w["timer"] - s[1]) < 1e-5, (tick, w["slot"])
        shots.add(ws[0][2])
    assert shots == {204, 205, 206, 207}
    # darts born in the window: same spawn ticks, same paths (world coordinates, float32 drift < 2e-3)
    real, seen = {}, set()
    for t in range(LO, HI + 1):
        for k in F[t].tasks:
            key = (k["vtable"], k["id"], k["ptr"])
            if cls.get(k["vtable"]) != "11CProjectile" or k["owner_tower_id"] != TID:
                continue
            if t == LO and key not in seen and any(
                    (kk["vtable"], kk["id"], kk["ptr"]) == key for kk in F[LO - 1].tasks):
                seen.add(key)  # born before the window
            if key in seen:
                continue
            real.setdefault(key, []).append((t, k["x"], k["y"], not k["dead"]))
    born_real = Counter(tr[0][0] for tr in real.values())
    born_sim = Counter(tr[0][0] for tr in sim_proj.values())
    assert born_real == born_sim == Counter({5296: 1, 5309: 1, 5322: 1, 5335: 1})
    by_tick = {tr[0][0]: tr for tr in sim_proj.values()}
    for rtr in real.values():
        sd = {r[0]: r for r in by_tick[rtr[0][0]]}
        for t, x, y, alive in rtr:
            if not alive:
                break
            assert t in sd and sd[t][3] and math.hypot(x - sd[t][1], y - sd[t][2]) < 2e-3, (rtr[0][0], t)


def test_without_round_flag_the_weapon_goes_idle(park):
    """Control: with ``round.active`` clear (what the sim does at a round end outside Sandbox) BeginFiring refuses
    at the cooldown end of tick 5308 and the weapon goes IDLE, the survey's ``state real 0 / sim 2``."""
    F, _, _, _ = park
    ticks, _ = _replay(park, round_active=False)
    got = {tick: ws[0] for tick, _, ws in ticks}
    assert got[5307][0] == 1 and got[5308] == (2, 0.0, 204) and got[HI] == (2, 0.0, 204)
    assert next(w for w in next(t for t in F[5308].towers if t["id"] == TID)["weapons"] if w["slot"] == 0)[
        "state"] == 0
