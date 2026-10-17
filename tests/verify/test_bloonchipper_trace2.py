"""[tv2-chipper] Bloonchipper vs the real Sandbox trace (wattle_resorts, slot 1 = right field).

Tower 661 (4/0 Omni-Shredder then 4/2: ZOMG / BFB grabs, MOAB-class store block, 6-layer shred, MoveOnCurve
spit-out, sold mid-shred at tick 32061) and tower 662 (0/4 Supa-Vac then 2/4: Ceramic store cap 36, grabs still
returning when it is sold at 33221, which shred at the sold tower's position and spit their children out with the
sold tower's RNG). Each run builds the chipper at its trace state and steps the real engine; every tick, after the
BLOONS phase, each bloon the chipper does not hold is set to its real end-of-tick state (tower-local isolation).
Compared every tick: weapon phase / timer / target per slot, tower RNG, every grab projectile's position and death,
and every held bloon's position, path distance, health and chipper statuses (remaining time).

Excluded (not chipper-local): bloons the Bloon Trap power takes (health < -1000, ticks 33125-33142); bloons other
towers pop are popped in the sim at the same tick. Skipped when the trace file is absent."""

from __future__ import annotations

import importlib
import math
from pathlib import Path

import pytest

TRACE = Path(__file__).resolve().parents[2] / "game_data" / "traces" / "validation" / \
    "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
if not TRACE.exists():  # worktrees: the trace lives in the main checkout
    TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation") / TRACE.name
OX = 256.0  # right field world origin (CMap rect1)
TIDS = (661, 662)

pytestmark = pytest.mark.skipif(not TRACE.exists(), reason="real trace not available")


@pytest.fixture(scope="module")
def frames():
    from bloonsim.trace.reader import Trace

    tr = Trace.open(TRACE)
    out = {}
    for fr in tr.frames(1):
        if fr.tick < 30850:
            continue
        if fr.tick > 33480:
            break
        out[fr.tick] = {"towers": {t["id"]: t for t in fr.towers if t["id"] in TIDS},
                        "tasks": [k for k in fr.tasks if k["owner_tower_id"] in TIDS],
                        "bloons": fr.bloons, "round": fr.round}
    return out, tr.classes


@pytest.fixture(scope="module")
def gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "ClassicRules")


CHIP_ST = {"CBloonChipperSuckStatusEffect": "BloonChipperSuck", "CShredBloon": "ShredBloon",
           "CMoveOnCurveStatusEffect": "MoveOnCurve"}


def _run(frames, gd, tid: int, t0: int, t1: int) -> tuple[list[str], dict[str, int]]:
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import status as es
    from bloonsim.engine.phases import PHASE_IMPL, Phase
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import SellTower, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name, status_names

    F, C = frames
    chip_bits = STATUS_FLAGS["BloonChipperSuck"] | STATUS_FLAGS["ShredBloon"] | STATUS_FLAGS["MoveOnCurve"]

    def cname(v):
        return C.get(v, "?").lstrip("0123456789")

    def real_st(rb):
        return {CHIP_ST[cname(s["vtable"])]: s["remaining"] for s in rb["statuses"] if cname(s["vtable"]) in CHIP_ST}

    seq, last = [], (0, 0)
    for t in sorted(F):
        if t > t0:
            break
        T = F[t]["towers"].get(tid)
        if T is not None:
            for path, k in ((0, "ul0"), (1, "ul1")):
                seq += [path] * (T[k] - last[path])
            last = (T["ul0"], T["ul1"])
    T = F[t0]["towers"][tid]
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("Bloonchipper",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tw = TowerSpec("Bloonchipper", T["x"] - OX, T["y"], tuple(seq), targeting=MODE_BY_FLAG.get(T["target_mode"]),
                   rng_state=int(T["rng"]))
    sc = Scenario(config=cfg, round=int(F[t0]["round"]["round"]), time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(1e9, 0.0, 100, towers=(tw,))),
                  natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    for s_ in ms.sides:
        s_.round.active = bool(F[t0]["round"]["active"])  # Sandbox between rounds
    side = ms.sides[1]
    st = list(side.towers.values())[0]
    for w in T["weapons"]:
        st.weapons[w["slot"]].phase = WeaponPhase(w["state"])
        st.weapons[w["slot"]].timer = float(w["timer"])
    r2s, s2r = {}, {}
    cur = {}

    def held(sid):
        b = side.bloons
        if b.engine_flags.get(sid) or any(bit & chip_bits for bit in (b.statuses.get(sid) or {})):
            return True
        return any(ws is not None and sid in (ws.private.get("bloon_store") or ()) for ws in st.weapons)

    def sync(ms_, gd_, ctx):
        b = side.bloons
        fr = F[cur["t"]]
        rows = {int(b.id[j]): j for j in range(b.n) if b.alive[j]}
        real = {rb["id"]: rb for rb in fr["bloons"] if not rb["removed"]}
        unm = [sid for sid in rows if sid not in s2r]
        for rid, rb in real.items():  # the sim's own children (of held bloons) <-> new real ids
            if rid in r2s:
                continue
            for sid in unm:
                j = rows[sid]
                if (gd.bloon_order[int(b.type_idx[j])] == bloon_name(rb["type"])
                        and abs(float(b.x[j]) - (rb["x"] - OX)) < 0.5 and abs(float(b.y[j]) - rb["y"]) < 0.5):
                    r2s[rid], s2r[sid] = sid, rid
                    unm.remove(sid)
                    break
        for rid, rb in real.items():
            sid, popped = r2s.get(rid), bool(rb["flags"][4])
            if sid is not None and sid in rows:
                j = rows[sid]
                if held(sid):
                    if popped and not b.popped[j]:
                        if rb["health"] < -1000:  # the Bloon Trap power took it
                            eb.remove_bloon(side, j, counts_as_popped=True)
                            es._bloon_left_store(side, sid)
                        else:  # popped by another tower: resolved by the sim (children, status copies)
                            b.health[j] = f32(rb["health"])
                            b.popped[j] = True
                    continue
                if popped:
                    eb.remove_bloon(side, j, counts_as_popped=False)
                    continue
                b.type_idx[j] = eb.tables(gd).index[bloon_name(rb["type"])]
                b.x[j], b.y[j], b.distance[j] = f32(rb["x"] - OX), f32(rb["y"]), f32(rb["distance"])
                b.health[j], b.route[j] = f32(rb["health"]), int(rb["path_index"])
            elif sid is None and not popped:
                names = status_names(rb["status_mask"])
                nsid = eb.add_bloon(side, gd_, ctx, bloon_name(rb["type"]), sent=False, camo="Camo" in names,
                                    regrow="Regen" in names)
                j = b.row_of(nsid)
                b.route[j] = int(rb["path_index"])
                b.x[j], b.y[j], b.distance[j] = f32(rb["x"] - OX), f32(rb["y"]), f32(rb["distance"])
                b.health[j], b.max_health[j] = f32(rb["health"]), f32(rb["max_health"])
                r2s[rid], s2r[nsid] = nsid, rid
                rows[nsid] = j
        for sid, j in list(rows.items()):
            if not held(sid) and s2r.get(sid) not in real and b.alive[j]:
                eb.remove_bloon(side, j, counts_as_popped=False)
        eb._grid_hook(ms_, side, gd_, ctx)

    mod, fn = PHASE_IMPL[Phase.BLOONS].split(":")
    orig = getattr(importlib.import_module(mod), fn)

    def bloons_then_sync(ms_, gd_, ctx):
        orig(ms_, gd_, ctx)
        if ctx.slot == 1:
            sync(ms_, gd_, ctx)

    m = Match.from_state(ms, gd, phase_overrides={Phase.BLOONS: bloons_then_sync})
    diffs: list[str] = []
    n = {"weapon": 0, "proj": 0, "held": 0}
    sim_p, real_p, seen = [], [], set()
    for t in range(t0 + 1, t1 + 1):
        a, c = F[t - 1]["towers"].get(tid), F[t]["towers"].get(tid)
        if a is not None and c is not None:
            for path, k in ((0, "ul0"), (1, "ul1")):
                for _ in range(c[k] - a[k]):
                    m.submit(1, [UpgradeTower(st.id, path)], at_tick=m.state.tick)
        if a is not None and c is None:
            m.submit(1, [SellTower(st.id)], at_tick=m.state.tick)
        cur["t"] = t
        m.step()
        fr = F[t]
        if c is not None:
            n["weapon"] += 1
            sw = [(int(ws.phase), round(float(ws.timer), 4), s2r.get(ws.target, -1) if ws.target is not None else 0)
                  for ws in st.weapons]
            rw = [(w["state"], round(w["timer"], 4), w["target_id"]) for w in c["weapons"]]
            if sw != rw or c["rng"] != st.rng_state:
                diffs.append(f"{t} weapons real {rw} rng {c['rng']} / sim {sw} rng {st.rng_state}")
        for k in fr["tasks"]:
            if k["owner_tower_id"] == tid and k["is_projectile"] and k["id"] not in seen:
                seen.add(k["id"])
                real_p.append(k["id"])
        sim_p += [k for k in side.tasks.values() if getattr(k, "kind", "") == "projectile" and k not in sim_p]
        rk = {k["id"]: k for k in fr["tasks"] if k["owner_tower_id"] == tid and k["is_projectile"]}
        for i, pid in enumerate(real_p):
            k = rk.get(pid)
            if k is None:
                continue
            n["proj"] += 1
            p = sim_p[i] if i < len(sim_p) else None
            if p is None or int(not p.alive) != k["dead"] or (
                    not k["dead"] and math.hypot(float(p.x) - (k["x"] - OX), float(p.y) - k["y"]) > 1e-3):
                diffs.append(f"{t} projectile {pid}")
        rby = {rb["id"]: rb for rb in fr["bloons"]}
        cand = {rid for rid, rb in rby.items() if not rb["removed"] and rb["health"] >= -1000
                and (real_st(rb) or rb["flags"][0] or rb["flags"][2])}
        cand |= {s2r[sid] for sid in list(s2r) if held(sid) and rby.get(s2r[sid], {}).get("health", 0) >= -1000}
        for rid in sorted(cand):
            n["held"] += 1
            rb, sid = rby.get(rid), r2s.get(rid)
            b = side.bloons
            try:
                j = b.row_of(sid) if sid is not None else None
            except KeyError:
                j = None
            alive = j is not None and bool(b.alive[j]) and not bool(b.popped[j])
            if rb is None or rb["removed"]:
                if alive:
                    diffs.append(f"{t} held {rid}: real gone, sim alive")
                continue
            if j is None or not bool(b.alive[j]):
                diffs.append(f"{t} held {rid}: sim gone")
                continue
            sst = {es.status_name(bit): float(s.remaining) for bit, s in (b.statuses.get(sid) or {}).items()
                   if es.status_name(bit) in CHIP_ST.values()}
            rst = real_st(rb)
            ok = (math.hypot(float(b.x[j]) - (rb["x"] - OX), float(b.y[j]) - rb["y"]) < 1e-3
                  and abs(float(b.distance[j]) - rb["distance"]) < 1e-3 and abs(float(b.health[j]) - rb["health"]) < 1e-3
                  and set(sst) == set(rst)
                  and all(k == "BloonChipperSuck" or abs(sst[k] - rst[k]) < 2e-4 for k in sst))
            fl = b.engine_flags.get(sid, 0)
            ok = ok and [int(bool(fl & 1)), int(not fl & 2), int(bool(fl & 4))] == [int(x) for x in rb["flags"][:3]]
            if not ok:
                diffs.append(f"{t} held {rid} real ({rb['x'] - OX:.4f},{rb['y']:.4f}) {rst} / sim "
                             f"({float(b.x[j]):.4f},{float(b.y[j]):.4f}) {sst} fl{fl}")
    return diffs, n


def test_661_omni_shredder_grabs_shred_spit_out_and_sell(frames, gd):
    """4/0 -> 4/2: every wind-up / cooldown tick and fire tick, the BeginFiring / MoveOnCurve RNG draws, the 5000/420
    grab path, ZOMG / BFB 6-layer shreds that block the store, the spit-out curves; sold at 32061 while a BFB
    shreds: the removal comes after that tick's bloon phase (shred expired, remaining 0) and the spit-out from
    the sold tower starts on the next tick (CTowerManager::Process @0x10016de4c)."""
    diffs, n = _run(frames, gd, 661, 30860, 32150)
    assert n["weapon"] == 1200 and n["proj"] > 30 and n["held"] > 1300
    assert diffs == []


def test_662_store_cap_and_grabs_outliving_the_sale(frames, gd):
    """0/4 -> 2/4: Triple Barrel / Suckier compounding cooldown, Ceramic store cap 36 (stall at 12 Ceramics), the
    Supa-Vac slot's target (never used); sold at 33221 with two grabs still returning: they shred at the sold
    tower's position (33222, 33230) and the Ceramics' Rainbow children spit out with the sold tower's RNG (33439)."""
    diffs, n = _run(frames, gd, 662, 32182, 33456)
    assert n["weapon"] == 1038 and n["proj"] > 300 and n["held"] > 5000
    assert diffs == []


def test_sell_leaves_in_the_towers_phase(gd):
    """The SellTower action only flags the tower (sell button @0x1006cb064): it is still on the field during the
    sell tick's BLOONS / TASKS phases, leaves after its own Process in TOWERS, and the cash is paid at once."""
    from bloonsim.engine.phases import PHASE_IMPL, Phase
    from bloonsim.match.actions import SellTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("Bloonchipper",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    sc = Scenario(config=cfg, round=2, time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100,
                                                                  towers=(TowerSpec("Bloonchipper", 63.0, 229.0),))),
                  natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    seen = []
    mod, fn = PHASE_IMPL[Phase.TASKS].split(":")
    orig = getattr(importlib.import_module(mod), fn)

    def tasks(ms_, gd_, ctx):
        orig(ms_, gd_, ctx)
        if ctx.slot == 1:
            seen.append(len(ms_.sides[1].towers))

    m = Match.from_state(ms, gd, phase_overrides={Phase.TASKS: tasks})
    tid = next(iter(ms.sides[1].towers))
    m.submit(1, [SellTower(tid), SellTower(tid)], at_tick=m.state.tick)
    m.step()
    assert seen == [1]
    assert tid not in m.state.sides[1].towers
    assert m.state.players[1].cash == 480.0
    accepted = [r.accepted for r in m.state.action_results]
    assert accepted == [True, False]  # a sold tower cannot be sold again in its sell tick
