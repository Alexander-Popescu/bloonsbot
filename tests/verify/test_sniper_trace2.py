"""Sniper Monkey against a real Sandbox trace, tick by tick.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Tower 609: placed 4660, 1/0..4/0 (4800-4823), 4/1, 4/2 (4916, 4928), sold 5288.
Tower 610: placed 5361, 0/1..0/4 (5419-5436), 1/4, 2/4 (5466, 5477), sold 5682. Each is the only tower of its field
in its lifetime.

Forced-bloon replay: every tick the sim's BLOONS phase is replaced by the trace's bloons of that tick (id, type,
route, distance, position, camo/regen; health = the previous frame's so the sim's own shot applies the delta), and
the tower is placed / upgraded on the trace's ticks. Every tick the sim's weapons (phase, timer, target, effective
cooldown and fire delay, enabled, incl. the Supply Drop slot 1 from 0/4) and the tower RNG (one MINSTD step per
upgrade) must equal the trace; on every fire tick the sim's Damage (amount, type) must leave the target at the
trace's health.
"""

from __future__ import annotations

import numpy as np
import pytest

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
LIFE = {609: (4660, 5287), 610: (5361, 5681)}


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / "validation" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    from bloonsim.data.gamedata import load_game_data

    tr = Trace.open(path)
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    frames = {}
    lo, hi = min(a for a, _ in LIFE.values()), max(b for _, b in LIFE.values())
    for fr in tr.frames(1):
        if lo <= fr.tick <= hi:
            frames[fr.tick] = fr
        if fr.tick > hi:
            break
    return st, frames


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _replay(trace, gd, tid):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import damage as DM
    from bloonsim.engine import towers as T
    from bloonsim.engine import weapons as W
    from bloonsim.engine.phases import Phase
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    st, F = trace
    lo, hi = LIFE[tid]
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("DartMonkey",)), Loadout(("SniperMonkey",))),
                      map_sides=st.map_sides, mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tindex = eb.tables(gd).index
    s = {"id": None, "prev_hp": {}, "dmg": []}

    def bloons_phase(ms, gd_, ctx):
        if ctx.slot != 1:
            return
        side, fr = ms.sides[1], F[s["t"]]
        rt = next(t for t in fr.towers if t["id"] == tid)
        if s["id"] is None:
            t = T.create_tower(side, gd, ctx, "SniperMonkey", f32(rt["x"] - OX), f32(rt["y"]), owner=1,
                               price_paid=350.0)
            t.rng_state = int(rt["rng"])
            s["id"] = t.id
        t = side.towers[s["id"]]
        while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
            T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
        t.targeting = MODE_BY_FLAG.get(rt["target_mode"], t.targeting)
        prev, rows = s["prev_hp"], []
        s["prev_hp"] = {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti, m = tindex[bloon_name(b["type"])], b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev.get(b["id"], b["health"]), max_health=b["max_health"],
                             route=b["path_index"], distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    orig = DM.apply_damage

    def logged(side, gd_, ctx, row, amount, dtype, **kw):
        if ctx.slot == 1:
            s["dmg"].append((s["t"], int(side.bloons.id[row]), float(amount), dtype))
        return orig(side, gd_, ctx, row, amount, dtype, **kw)

    m = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_phase})
    out = []
    DM.apply_damage = logged
    try:
        for t in range(lo, hi + 1):
            s["t"] = t
            m.step()
            side = m.state.sides[1]
            tw = side.towers[s["id"]]
            rs = T.spec(gd, tw)
            sim = tuple((w.slot, int(w.phase), round(float(w.timer), 4), w.target or 0,
                         round(float(W.effective_cooldown(tw, rs.weapons[w.slot], w)), 5),
                         round(float(W.effective_fire_delay(tw, rs.weapons[w.slot])), 5), int(w.enabled))
                        for w in tw.weapons if w is not None)
            rt = next(x for x in F[t].towers if x["id"] == tid)
            real = tuple((w["slot"], w["state"], round(w["timer"], 4), w["target_id"], round(w["cooldown"], 5),
                          round(w["fire_delay"], 5), w["enabled"]) for w in rt["weapons"])
            b = side.bloons
            hp = {int(i): float(h) for i, h in zip(b.id[:b.n], b.health[:b.n])}
            out.append((t, real, sim, int(rt["rng"]), tw.rng_state & 0xFFFFFFFF, rt["shots"], hp))
    finally:
        DM.apply_damage = orig
    return out, s["dmg"]


def _check(trace, sgd, tid):
    rows, dmg = _replay(trace, sgd, tid)
    for t, real, sim, rrng, srng, _, _ in rows:
        assert sim == real, t
        assert srng == rrng, t
    fires = [r[0] for r, p in zip(rows[1:], rows) if r[5] > p[5]]
    if rows[0][5]:
        fires.insert(0, rows[0][0])
    assert sorted({d[0] for d in dmg}) == fires
    by = {r[0]: r for r in rows}
    _, F = trace
    for t in fires:
        tgt = by[t - 1][1][0][3]  # the wind-up target (the weapon retargets after the shot)
        real_hp = next(b["health"] for b in F[t].bloons if b["id"] == tgt)
        assert [d[1] for d in dmg if d[0] == t] == [tgt]
        assert by[t][6][tgt] == real_hp, t
    return rows, dmg, fires


def test_sniper_609_path1_to_4_then_4_2(trace, sgd):
    """0/0 cycle 98 + 12 ticks (CD 1.618, FD 0.2); 4/0 Cripple MOAB Damage 45 Plasma; 4/1 CD 1.018 (62 + 12)."""
    rows, dmg, fires = _check(trace, sgd, 609)
    assert fires == [4672, 4782, 4892, 4966, 5040, 5114, 5188, 5262]
    assert [d[2:] for d in dmg[:3]] == [(2.0, "Piercing"), (2.0, "Piercing"), (45.0, "Plasma")]


def test_sniper_610_path2_to_4_then_2_4(trace, sgd):
    """0/3 CD 0.085 (Semi-Automatic, bought mid-cooldown: wind-up at once); 0/4 Supply Drop x0.5 multipliers:
    CD 0.0425 / FD 0.1 -> a shot every 3 + 6 ticks; the Supply Drop slot (CD 30, range 625) idles unused and tracks
    the same target; 1/4 Damage 4 Plasma, 2/4 Damage 7; idle once no bloon is left."""
    rows, dmg, fires = _check(trace, sgd, 610)
    assert fires[:3] == [5373, 5437, 5446] and np.all(np.diff(fires[1:]) == 9)
    assert {d[2:] for d in dmg if d[0] >= 5482} == {(7.0, "Plasma")}
