"""Ninja Sabotage Supply Lines on a real match: swamp Battles TV trace, field 1, ticks 11700-11960.  [VERIFY][sim-a-audit]

Audit item E3 / test T3 (``docs/review/python_reference_audit_2026-10-18.md``): "Ninja Sabotage ability timer, one-tick
miss (swamp 11896)" was noted by the 2026-10-17 replay round without a test. Trace
``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`` (Arena + FreePowerups + Speed + Bananza), slot 1 (right
field, world x - 256 = sim x), Ninja 911 (0/4, First, slots 0 / 1 in ``FiringSequence [[0, 0, 0, 1]]``, slot 2 =
Sabotage Supply Lines, ManuallyFired, cooldown 60 s; slot 4 inactive). The ability is used at tick 11711 (slot 2
IDLE -> COOLDOWN, shots 1); the ``CBloonSpawnedEventWeaponTask`` lives 11711-12612. In the window: bloons spawned
while the task is live (Sabotage with the window's remaining time), the flash bomb of slot 1 at 11893 (Stun 1.8 s +
MultiLayerDamage on sabotaged Leads), the Leads' children at 11895 (Sabotage / Stun copied, frozen by the stun), and
11896, the first frame after those children are born.

Forced-bloon replay (pattern of ``test_dartling_park_empty_field`` and ``ice_replay``): the tower is created from
frame 11699 (position, upgrades, target mode, RNG, weapon states, sequence position counted from the shot history),
and every tick the sim's BLOONS phase is replaced by the trace's bloons (ids kept, health of the previous frame,
``round.active`` held at the game's 1). The sim's own statuses are carried per bloon id and ticked in vector order;
a popped parent (matched by path, distance and child type) is processed in its pop tick and ``status.on_pop`` copies
its statuses to the children; a regrow (same distance, one layer up) goes through ``status.on_regrow``. Bloons the
game spawns in tick t (first seen in frame t at distance 0) are added in the sim's ROUND_SPAWNING phase of tick t, the
game's ``CRoundManager::Process``, and go through ``engine.tasks.special.on_bloon_spawned``, so their Sabotage status
is the sim's. The ability is the sim's own ``UseAbility`` in tick 11711. Only Ninja 911 puts statuses on field-1
bloons in the window (the other Ninjas are 4/1, no power is used on field 1, slot 0's Bloon Boost comes at 11984).
Three inputs come from the trace because the replay simulates one tower: bloons the other towers pop within a tick
(health 0 in frame t) are marked popped after the sim's TASKS phase, before 911's TOWERS pass; the two tower-RNG
reseeds of the mirror (11812, 11932: ``SHostStartingARound`` arrivals) are copied; the replay match's own round flow
is off (its round 1 would reseed the tower after 241 ticks).

Checked every tick: weapon state / timer / shots of slots 0, 1 and 2 (the sabotage timer), the tower RNG, and the
Sabotage / Stun statuses (remaining time) of every bloon the sim's towers and tasks produced.

Verdict (2026-10-19): **matches the game**, no engine change. Slots 0-2 and the RNG equal the trace on all 261 ticks,
the Sabotage remaining on 5033 bloon-ticks, the Stun on all but two bloon-ticks (task order against an unsimulated
tower, see the Stun test). No sim-side miss at 11896. The one-tick miss reappears only as a replay artefact: without
the in-tick pops, slot 0 winds up at 11706, one tick early (control test).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"
SLOT, TID, OX = 1, 911, 256.0
T0, T1 = 11700, 11960
ABILITY_TICK = 11711
HIST_LO = 11500  # slot 1's 6th shot (11552) fixes the sequence position before T0


@pytest.fixture(scope="module")
def swamp(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import resolve_mode_ruleset

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(SLOT):
        if HIST_LO <= fr.tick <= T1:
            frames[fr.tick] = fr
        if fr.tick > T1:
            break
    su = tr.setup(SLOT)
    mode, ruleset, _ = resolve_mode_ruleset(su["game_mode_name"], su["rules"], game_data_root)
    return frames, load_game_data(game_data_root, mode, ruleset), (mode, ruleset)


def _tower(fr: Any) -> dict:
    return next(t for t in fr.towers if t["id"] == TID)


def sequence_pos(F: dict[int, Any], upto: int) -> int:
    """Position in ``[0, 0, 0, 1]`` after the frame ``upto``: slot 0 shots since slot 1's last shot."""
    pos, prev = None, None
    for t in range(HIST_LO, upto + 1):
        s = {w["slot"]: w["shots"] for w in _tower(F[t])["weapons"]}
        if prev is not None:
            if s[1] > prev[1]:
                pos = 0
            elif s[0] > prev[0] and pos is not None:
                pos += 1
        prev = s
    assert pos is not None
    return pos


def reseed_ticks(F: dict[int, Any]) -> set[int]:
    """Ticks of the mirror's tower-RNG reseeds (``SHostStartingARound`` arrivals): Ninja 906 (4/1, no RNG draw of its
    own) changes its RNG only there, together with every other tower of the field."""
    out = set()
    for t in range(T0, T1 + 1):
        a = next(x for x in F[t - 1].towers if x["id"] == 906)
        b = next(x for x in F[t].towers if x["id"] == 906)
        if a["rng"] != b["rng"]:
            out.add(t)
    return out


def _replay(swamp, *, external_pops: bool = True, t1: int = T1) -> dict[str, Any]:
    """Run the replay from ``T0`` to ``t1``. ``external_pops=False`` (control) leaves the bloons that unsimulated towers
    pop within a tick alive until the next frame."""
    import numpy as np

    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import status as STS
    from bloonsim.engine import phases as _phases
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.engine.tasks.special import on_bloon_spawned
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import UseAbility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    F, gd, (mode, ruleset) = swamp
    lo_ = Loadout(("NinjaMonkey", "BananaFarm", "SuperMonkey"))
    cfg = MatchConfig(map_name="swamp", loadouts=(lo_, lo_), map_sides=("left", "right"), mode=mode, ruleset=ruleset)
    tindex = eb.tables(gd).index
    children = {n: set(d.children) for n, d in gd.bloons.items()}
    column_bits = (STATUS_FLAGS["Camo"], STATUS_FLAGS["Regen"])  # columns in the sim, statuses in the game
    compare_bits = (STATUS_FLAGS["Sabotage"], STATUS_FLAGS["Stun"])
    st: dict[str, Any] = {"sim": None, "tick": None, "spawned": [], "fam": {}}

    def trace_statuses(b: dict) -> dict[int, Any]:
        out = {}
        for s in b["statuses"]:
            bit = int(s["type"])
            if bit in column_bits:
                continue
            out[bit] = STS.StatusInstance(bit=bit, remaining=f32(s["remaining"]), layers_left=int(s["layers"]),
                                          duration=f32(s["duration"]), permanent=float(s["duration"]) < 0)
        return out

    def row(b: dict, health: float, popped: bool = False) -> dict:
        ti = tindex[bloon_name(b["type"])]
        m = b["status_mask"]
        return dict(id=b["id"], alive=True, popped=popped, type_idx=ti, spawned_type_idx=ti, health=health,
                    max_health=b["max_health"], route=b["path_index"], distance=b["distance"], x=f32(b["x"] - OX),
                    y=f32(b["y"]), camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                    sent=False, natural=False)

    def make_tower(side, ctx) -> None:  # noqa: ANN001
        r0 = _tower(F[T0 - 1])
        t = T.create_tower(side, gd, ctx, "NinjaMonkey", f32(r0["x"] - OX), f32(r0["y"]), owner=SLOT,
                           price_paid=0.0)
        while (t.p1, t.p2) != (r0["ul0"], r0["ul1"]):
            T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < r0["ul0"] else 1, 0.0)
        t.targeting = MODE_BY_FLAG[r0["target_mode"]]
        t.rng_state = int(r0["rng"])
        for w in r0["weapons"]:
            ws = t.weapons[w["slot"]]
            ws.phase, ws.timer, ws.shots_this_round = WeaponPhase(w["state"]), f32(w["timer"]), w["shots"]
        t.flags["seq_groups"] = [(0, 0, 0, 1)]
        t.flags["seq_pos"] = [sequence_pos(F, T0 - 1)]
        st["sim"] = t.id

    def bloons_override(ms, gd_, ctx):  # noqa: ANN001, ANN202
        if ctx.slot != SLOT:
            return
        side = ms.sides[SLOT]
        if st["sim"] is None:
            make_tower(side, ctx)
        side.round.active = True
        t = st["tick"]
        fr, pf = F[t], F[t - 1]
        prev_b = {b["id"]: b for b in pf.bloons if not b["removed"]}
        cur = [b for b in fr.bloons if not b["removed"]]
        cur_ids = {b["id"] for b in cur}
        vanished = [pb for pid, pb in prev_b.items() if pid not in cur_ids]
        fam: dict[int, list[int]] = {}
        regrown: dict[int, int] = {}  # old id -> new id (UpgradeBloon: same distance, one layer up)
        spawned, orphans = [], []
        for b in cur:
            if b["id"] in prev_b:
                continue
            cname = bloon_name(b["type"])
            up = [pb for pb in vanished if pb["path_index"] == b["path_index"] and pb["id"] not in regrown
                  and abs(pb["distance"] - b["distance"]) < 1e-3 and bloon_name(pb["type"]) in children[cname]]
            if up:
                regrown[up[0]["id"]] = b["id"]
                continue
            if t > T0 and b["distance"] == 0.0:
                spawned.append(b)  # CRoundManager::Process of this tick: added in ROUND_SPAWNING below
                continue
            cand = [pb for pb in vanished if pb["path_index"] == b["path_index"] and pb["id"] not in regrown
                    and abs(pb["distance"] - b["distance"]) < 40 and cname in children[bloon_name(pb["type"])]]
            if cand:
                par = min(cand, key=lambda pb: abs(pb["distance"] - b["distance"]))
                fam.setdefault(par["id"], []).append(b["id"])
            else:
                orphans.append(b["id"])
        spawned_ids = {b["id"] for b in spawned}
        old = side.bloons
        rows = [row(b, prev_b[b["id"]]["health"] if b["id"] in prev_b else b["health"])
                for b in cur if b["id"] not in spawned_ids]
        for pid in fam:
            rows.append(row(prev_b[pid], 0.0, popped=True))
        for oid in regrown:
            rows.append(row(prev_b[oid], prev_b[oid]["health"]))
        rows.sort(key=lambda r: r["id"])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        for r in rows:
            if r["id"] in prev_b and r["id"] in old.statuses:
                nb.statuses[r["id"]] = old.statuses[r["id"]]
        side.bloons = nb
        new_ids = [r["id"] for r in rows if r["id"] not in prev_b]
        active = np.ones(nb.n, dtype=np.bool_)
        for bid in new_ids:
            active[nb.row_of(bid)] = False
            nb.alive[nb.row_of(bid)] = False
        cur_pos = {}
        for i in range(nb.n):  # statuses run before the move, bloon by bloon (CBloonManager::Process)
            bid = int(nb.id[i])
            if bid in prev_b:
                cur_pos[i] = (nb.x[i], nb.y[i], nb.distance[i])
                pb = prev_b[bid]
                nb.x[i], nb.y[i], nb.distance[i] = f32(pb["x"] - OX), f32(pb["y"]), f32(pb["distance"])
        eb._grid_hook(ms, side, gd, ctx)
        moved = 0
        for i in STS.iter_status_ids(nb, nb.n, active):
            for j in range(moved, i):
                if j in cur_pos:
                    nb.x[j], nb.y[j], nb.distance[j] = cur_pos[j]
            moved = max(moved, i)
            STS.tick_statuses(side, gd, ctx, i)
        for i, (x_, y_, d_) in cur_pos.items():
            nb.x[i], nb.y[i], nb.distance[i] = x_, y_, d_
        for bid in new_ids:
            nb.alive[nb.row_of(bid)] = True
        for pid in sorted(fam):
            if pid in nb.statuses:
                STS.on_pop(side, pid, sorted(fam[pid]), gd=gd, ctx=ctx)
            nb.alive[nb.row_of(pid)] = False
        for oid, nid in sorted(regrown.items()):
            STS.on_regrow(side, oid, nid, gd=gd, ctx=ctx)
            nb.alive[nb.row_of(oid)] = False
        for bid in orphans:
            s = trace_statuses(next(b for b in cur if b["id"] == bid))
            if s:
                nb.statuses[bid] = s
        st["spawned"], st["fam"] = spawned, fam
        st.setdefault("regrown", {}).update(regrown)
        st.setdefault("orphans", set()).update(orphans)
        eb._grid_hook(ms, side, gd, ctx)

    def spawning_override(ms, gd_, ctx):  # noqa: ANN001, ANN202
        if ctx.slot != SLOT or not st["spawned"]:
            return
        side = ms.sides[SLOT]
        for b in sorted(st["spawned"], key=lambda x: x["id"]):
            side.bloons.append_rows([row(b, b["health"])])
            on_bloon_spawned(side, gd, ctx, b["id"])
        st.setdefault("spawn_ticks", {}).update({b["id"]: st["tick"] for b in st["spawned"]})
        st["spawned"] = []
        eb._grid_hook(ms, side, gd, ctx)

    tasks_impl = _phases.PHASE_IMPL[Phase.TASKS]
    tasks_impl = _phases.resolve(tasks_impl) if isinstance(tasks_impl, str) else tasks_impl

    def tasks_override(ms, gd_, ctx):  # noqa: ANN001, ANN202
        tasks_impl(ms, gd_, ctx)
        if ctx.slot != SLOT or not external_pops:
            return
        # the other towers' projectiles (not simulated) pop bloons in this tick's TASKS too: a bloon at health 0 in
        # frame t is popped before Ninja 911's TOWERS pass (real 11706: bloon 5072, no target for slot 0)
        side = ms.sides[SLOT]
        for b in F[st["tick"]].bloons:
            if b["removed"] or b["health"] > 0:
                continue
            try:
                r = side.bloons.row_of(b["id"])
            except KeyError:
                continue
            if not bool(side.bloons.popped[r]):
                side.bloons.health[r] = 0.0
                side.bloons.popped[r] = True

    def no_round_flow(ms, gd_, ctx):  # noqa: ANN001, ANN202
        """The replay's own match would start its round 1 after 241 ticks and reseed the tower (RNG 16807); the
        trace's round flow is copied instead (reseeds at :func:`reseed_ticks`)."""

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override, Phase.TASKS: tasks_override,
                                                Phase.ROUND_SPAWNING: spawning_override,
                                                Phase.ROUND_START_TIMERS: no_round_flow})
    side = match.state.sides[SLOT]
    out: dict[str, Any] = {"weapons": {}, "rng": {}, "status": {}, "task": {}, "fam": {}, "targets": {}}
    reseeds = reseed_ticks(F)
    for tick in range(T0, t1 + 1):
        st["tick"] = tick
        if tick in reseeds and st["sim"] is not None:
            side.towers[st["sim"]].rng_state = int(_tower(F[tick])["rng"])  # SHostStartingARound reseed
        if tick == ABILITY_TICK:
            match.submit(SLOT, [UseAbility(st["sim"], 2)], at_tick=match.state.tick)
        match.step()
        tw = side.towers[st["sim"]]
        out["weapons"][tick] = {w.slot: (int(w.phase), float(w.timer), w.shots_this_round) for w in tw.weapons if w}
        out["targets"][tick] = {w.slot: w.target or 0 for w in tw.weapons if w}
        out["rng"][tick] = tw.rng_state & 0xFFFFFFFF
        ev = [k for k in side.tasks.values() if getattr(k, "kind", "") == "bloon_spawned_event" and k.alive]
        out["task"][tick] = float(ev[0].remaining) if ev else None
        if st["fam"]:
            out["fam"][tick] = dict(st["fam"])
        sb = side.bloons
        sts = {}
        for i in range(sb.n):
            bid = int(sb.id[i])
            if not bool(sb.alive[i]):
                continue
            sts[bid] = {bit: float(x.remaining) for bit, x in (sb.statuses.get(bid) or {}).items()
                        if bit in compare_bits}
        out["status"][tick] = sts
    out["orphans"] = st.get("orphans", set())
    out["regrown"] = st.get("regrown", {})
    out["spawn_ticks"] = st.get("spawn_ticks", {})
    return out


SABOTAGE, STUN = 0x8000, 0x40  # constants.STATUS_FLAGS (pinned in test_trace_facts)


@pytest.fixture(scope="module")
def replay(swamp):
    return _replay(swamp)


def _real_status(b: dict, bit: int) -> dict:
    return next((s for s in b["statuses"] if int(s["type"]) == bit), None)


def test_trace_facts(swamp):
    """What the window shows in the real trace (the replay's inputs and the events it must reproduce)."""
    from bloonsim.constants import STATUS_FLAGS

    F, _, (mode, ruleset) = swamp
    assert (mode, ruleset) == ("Arena", "Speed_Bananza")
    assert (STATUS_FLAGS["Sabotage"], STATUS_FLAGS["Stun"]) == (SABOTAGE, STUN)
    r0 = _tower(F[T0 - 1])
    assert (r0["ul0"], r0["ul1"], r0["target_mode"]) == (0, 4, 1)
    assert sequence_pos(F, T0 - 1) == 2  # slot 0 shots 19 (11589) and 20 (11670) since slot 1's 6th (11552)
    s2 = {t: next(w for w in _tower(F[t])["weapons"] if w["slot"] == 2) for t in (11710, 11711, 11896, T1)}
    assert (s2[11710]["state"], s2[11710]["shots"]) == (2, 0)  # IDLE, ready
    assert (s2[11711]["state"], s2[11711]["timer"], s2[11711]["shots"]) == (1, 0.0, 1)  # the ability's tick
    assert s2[11896]["timer"] == pytest.approx(3.08333, abs=1e-5) and s2[T1]["timer"] == pytest.approx(4.15, abs=1e-5)
    assert reseed_ticks(F) == {11812, 11932}
    s1 = {t: next(w for w in _tower(F[t])["weapons"] if w["slot"] == 1)["shots"] for t in (11892, 11893)}
    assert s1 == {11892: 7, 11893: 8}  # the flash bomb
    lead = next(b for b in F[11894].bloons if b["id"] == 5257)
    assert lead["health"] == 0.0 and _real_status(lead, STUN)["remaining"] == pytest.approx(1.8)
    child = next(b for b in F[11895].bloons if b["id"] == 5364)  # the Lead's Black child, born in 11895
    assert _real_status(child, SABOTAGE)["remaining"] == pytest.approx(11.93338, abs=1e-5)
    assert _real_status(child, STUN)["remaining"] == pytest.approx(1.78333, abs=1e-5)


def test_sabotage_timer_and_firing_sequence_match_every_tick(swamp, replay):
    """T3 verdict: slots 0, 1 and 2 of Ninja 911 (state, timer, shots) and the tower RNG equal the trace on all 261
    ticks; the sabotage cooldown runs from 11711 to 4.15 s at 11960 with no missed tick (11896 included)."""
    F = swamp[0]
    for tick in range(T0, T1 + 1):
        rt = _tower(F[tick])
        assert rt["rng"] == replay["rng"][tick], tick
        for w in rt["weapons"]:
            if w["slot"] > 2:
                continue
            s = replay["weapons"][tick][w["slot"]]
            assert (w["state"], w["shots"]) == (s[0], s[2]), (tick, w["slot"])
            assert abs(w["timer"] - s[1]) < 1e-5, (tick, w["slot"])
    assert replay["weapons"][11896][2][0] == 1 and replay["weapons"][11896][2][1] == pytest.approx(3.08333, abs=1e-5)


def test_sabotage_statuses_match_every_tick(swamp, replay):
    """The ability's AoE (11711), the BloonSpawnedEvent statuses of every bloon spawned in the window (duration = the
    task's remaining after this tick's TASKS, no countdown in the spawn tick), the pop copies (11895 children keep the
    remaining time: AllowTimeRemainingOverride) and the regrow copy (5361 -> 5469): Sabotage remaining equal on every
    bloon and tick."""
    F = swamp[0]
    assert replay["task"][ABILITY_TICK] == 15.0 and replay["task"][ABILITY_TICK - 1] is None
    assert replay["task"][11892] == pytest.approx(11.98338, abs=1e-5)
    assert replay["spawn_ticks"][5360] == 11892
    s5360 = _real_status(next(b for b in F[11892].bloons if b["id"] == 5360), SABOTAGE)
    assert s5360["duration"] == s5360["remaining"] == pytest.approx(replay["task"][11892], abs=1e-6)
    assert replay["regrown"] == {5361: 5469}
    assert len(replay["spawn_ticks"]) > 100 and len(replay["fam"]) > 30
    compared = 0
    for tick in range(T0, T1 + 1):
        sim = replay["status"][tick]
        for b in F[tick].bloons:
            if b["removed"] or b["id"] in replay["orphans"]:
                continue
            assert b["id"] in sim, (tick, b["id"])
            r = _real_status(b, SABOTAGE)
            s = sim[b["id"]].get(SABOTAGE)
            assert (r is None) == (s is None), (tick, b["id"])
            if r is not None:
                compared += 1
                assert abs(r["remaining"] - s) < 1e-5, (tick, b["id"], r["remaining"], s)
    assert compared > 5000


def test_flash_bomb_stun_matches_but_for_two_bloons_popped_earlier_in_the_tick(swamp, replay):
    """Stun (flash bomb, 1.8 s) equal on every bloon and tick but two: 5135 and 5137 at 11746, popped earlier in that
    tick's task list by another tower's projectile (health 0 in frame 11746), so the game's AoE skips them. The replay
    applies those pops after its own TASKS phase (it simulates only Ninja 911), so the sim's flash bomb still stuns
    them; both are gone in 11747. Clean from 11800 (the 11893 flash bomb, the 11895 children, 11896)."""
    F = swamp[0]
    bad, late = set(), 0
    for tick in range(T0, T1 + 1):
        sim = replay["status"][tick]
        for b in F[tick].bloons:
            if b["removed"] or b["id"] in replay["orphans"]:
                continue
            r = _real_status(b, STUN)
            s = sim[b["id"]].get(STUN)
            if tick >= 11800 and r is not None:
                late += 1
            if (r is None) != (s is None) or (r is not None and abs(r["remaining"] - s) >= 1e-5):
                bad.add((tick, b["id"]))
    assert bad == {(11746, 5135), (11746, 5137)}
    assert all(next(b for b in F[11746].bloons if b["id"] == i)["health"] == 0.0 for i in (5135, 5137))
    assert late > 1500


def test_control_without_external_pops_winds_up_one_tick_early(swamp):
    """Control: with bloon 5072 (popped by another tower within 11706, health 0 in frame 11706) left alive, the sim's
    slot 0 finds it at its cooldown end and winds up in 11706, one tick before the game (IDLE in 11706, WINDUP 11707,
    shot 21 in 11708): a one-tick miss of the kind the 2026-10-17 note recorded, produced by the replay, not the
    engine."""
    F = swamp[0]
    out = _replay(swamp, external_pops=False, t1=11708)
    w0 = {t: next(w for w in _tower(F[t])["weapons"] if w["slot"] == 0) for t in (11706, 11707, 11708)}
    assert [(w0[t]["state"], w0[t]["shots"]) for t in (11706, 11707, 11708)] == [(2, 20), (0, 20), (1, 21)]
    assert out["targets"][11706][0] == 5072
    assert [(out["weapons"][t][0][0], out["weapons"][t][0][2]) for t in (11706, 11707)] == [(0, 20), (1, 21)]
