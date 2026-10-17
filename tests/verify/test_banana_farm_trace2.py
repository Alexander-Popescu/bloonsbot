"""[tv2-farm] Banana Farm vs the real Sandbox trace btdb_20261017_030424_wattle_resorts (field 1).

Farm 634: placed tick 20888 between rounds, 0/0 -> 4/0 -> 4/2, sold 21240. Farm 635: 21341, 0/0 -> 0/4 (Monkey
Bank) -> 2/4, sold 21608. Pinned fixes:
* a RandomFire pending when its farm is sold still fires from the sold tower (CWeaponTask::SetUserTower
  @0x100498c14 keeps a counted reference): crates at 21240 and 21256 with owner 634 (engine.towers.remove_tower);
* KeepOnScreen bounds: top + 30, inner edge 10 inward (CForwardMovement::Process 0x1003f4fd8 / 0x1003f501b);
* pickup direction = the normalised vector the parent passed (RandomFire: its random offset, 0x10041c4be);
* click collection radius = 50 (CGameHudScreen::CollectableInput 0x10056b96e), not the pickup's CollectionRadius.
The trace's collections are cursor-hover ones (CCollectCollectableTask, not modelled): the trace test collects the
matching sim pickup directly at the real collection tick.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.f32 import f32

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/"
             "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
OX = 256.0


@pytest.fixture(scope="module")
def gd():  # noqa: ANN201 - Sandbox game data (the trace's mode), overriding the Assault conftest fixture
    from bloonsim.constants import DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", DEFAULT_RULESET)


def _match(gd, x, y, seq=(), rng=None, slot=1, spent=None):  # noqa: ANN001, ANN202
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("BananaFarm",), ()), Loadout(("BananaFarm",), ())),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", sandbox=True)
    tw = (TowerSpec("BananaFarm", x, y, tuple(seq), rng_state=rng, total_spent=spent),)
    players = [PlayerSpec(1e6, 0, 100), PlayerSpec(1e6, 0, 100)]
    players[slot] = PlayerSpec(1e6, 0, 100, towers=tw)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0, players=tuple(players), natural_waves="none",
                  trust_positions=True)
    ms = build_state(sc, gd)
    return Match.from_state(ms, gd), next(iter(ms.sides[slot].towers.values()))


def _kind(side, kind):  # noqa: ANN001, ANN202
    return [t for t in list(side.tasks.values()) + list(side.pending_tasks) if getattr(t, "kind", "") == kind]


# ---------------------------------------------------------------------------------------------------------------
# unit tests (no trace needed)
# ---------------------------------------------------------------------------------------------------------------


def test_pending_random_fire_of_a_sold_farm_still_drops_its_pickup(gd):
    from bloonsim.match.actions import SellTower

    m, farm = _match(gd, 120.0, 160.0, rng=91960420)
    side = m.state.sides[1]
    while not _kind(side, "randomfire"):
        m.step()
    rf = _kind(side, "randomfire")[0]
    rng_before = farm.rng_state
    m.submit(1, [SellTower(farm.id)], at_tick=m.state.tick)
    m.step()
    assert farm.id not in side.towers and rf.user_tower is farm
    for _ in range(130):
        m.step()
    pickups = _kind(side, "collectable")
    assert len(pickups) == 1 and pickups[0].owner_tower == farm.id
    assert pickups[0].value == 60.0 and (pickups[0].x, pickups[0].y) != (0.0, 0.0)
    assert farm.rng_state != rng_before  # the two value draws come from the sold tower's RNG
    assert not any("Collectable without tower" in str(r) for r in getattr(m.state, "unimplemented", ()) or ())


def test_keep_on_screen_bounds_per_field():
    from bloonsim.engine import collectables as col

    assert col.screen_bounds(0) == (0.0, 230.0, 30.0, 320.0)
    assert col.screen_bounds(1) == (10.0, 240.0, 30.0, 320.0)
    assert col._reflect(9.0, -1.0, 240.0, 10.0) == (10.0, 1.0)


def test_pickup_clamps_at_the_inner_edge_and_top_of_field_1(gd):
    from bloonsim.engine import collectables as col
    from bloonsim.engine.phases import StepContext

    m, farm = _match(gd, 120.0, 160.0)
    side = m.state.sides[1]
    ctx = StepContext(ms=m.state, gd=gd, tick=0)
    c = col.CollectableState(id=999, owner_tower=farm.id, owner_player=1, x=f32(11.0), y=f32(31.0), value=60.0,
                             speed=f32(156.25), dir_x=f32(-0.6), dir_y=f32(-0.8), keep_on_screen=True,
                             speed_decay=f32(0.95))
    col.process_collectable(side, gd, ctx, c)
    assert (c.x, c.y) == (10.0, 30.0) and (c.dir_x, c.dir_y) == (f32(0.6), f32(0.8))


def test_click_collects_within_50_whatever_the_pickup_radius(gd):
    from bloonsim.engine import collectables as col
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.tasks import add_live_task

    m, farm = _match(gd, 120.0, 160.0)
    side = m.state.sides[1]
    ctx = StepContext(ms=m.state, gd=gd, tick=0)
    c = col.CollectableState(id=998, owner_tower=farm.id, owner_player=1, x=f32(100.0), y=f32(100.0), value=60.0,
                             collection_radius=f32(5.0))
    add_live_task(side, ctx, c)
    assert col.collect_at(m.state, gd, ctx, 1, 100.0, 149.0) == 60.0 and not c.alive


# ---------------------------------------------------------------------------------------------------------------
# the real trace
# ---------------------------------------------------------------------------------------------------------------

_CACHE: dict = {}


def _frames():  # noqa: ANN202
    if "f" not in _CACHE:
        from bloonsim.trace.reader import Trace

        tr = Trace.open(TRACE)
        cls = dict(tr.classes)
        keep = ("CCollectableTask", "CRandomFireTask", "CTextEffectTask")
        out = {}
        for fr in tr.frames(1):
            if fr.tick < 20887:
                continue
            if fr.tick > 21620:
                break
            out[fr.tick] = dict(
                cash=fr.player["cash"],
                towers={t["id"]: t for t in fr.towers if t["id"] in (634, 635)},
                tasks=[dict(k, cls=cls.get(k["vtable"], "")[2:]) for k in fr.tasks
                       if any(cls.get(k["vtable"], "").endswith(n) for n in keep)])
        _CACHE["f"] = out
    return _CACHE["f"]


def _replay(gd, tid, S, E, seq):  # noqa: ANN001, ANN202
    """Replay farm ``tid`` from frame S: upgrades/sell as actions, hover collections as direct collects."""
    from bloonsim.engine import collectables as col
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.match.actions import SellTower, UpgradeTower

    F = _frames()
    tw0 = F[S]["towers"][tid]
    m, st = _match(gd, tw0["x"] - OX, tw0["y"], seq[: tw0["ul0"] + tw0["ul1"]], rng=tw0["rng"], spent=tw0["spent"])
    for w in tw0["weapons"]:
        ws = st.weapons[w["slot"]]
        ws.phase, ws.timer, ws.shots_this_round = WeaponPhase(w["state"]), f32(w["timer"]), w["shots"]
    side = m.state.sides[1]
    out = dict(weapon_mismatch=[], real_c=[], sim_c=[], real_rf=[], sim_rf=[], ydiff=[], cash=[])
    seen_r, seen_s = {"CollectableTask": {}, "RandomFireTask": {}}, {"collectable": set(), "randomfire": set()}
    track = {}
    for t in range(S + 1, E + 1):
        a, c = F[t - 1]["towers"].get(tid), F[t]["towers"].get(tid)
        acts = []
        if a is not None and c is not None:
            for path, key in ((0, "ul0"), (1, "ul1")):
                acts += [UpgradeTower(st.id, path)] * (c[key] - a[key])
        if a is not None and c is None:
            acts.append(SellTower(st.id))
        cash0 = m.state.players[1].cash
        texts = any(k["cls"] == "CTextEffectTask" and k["ptr"] not in {x["ptr"] for x in F[t - 1]["tasks"]}
                    for k in F[t]["tasks"])
        for k in F[t]["tasks"]:
            pk = next((x for x in F[t - 1]["tasks"] if x["ptr"] == k["ptr"] and x["cls"] == k["cls"]), None)
            if k["cls"] == "CCollectableTask" and k["dead"] and pk is not None and not pk["dead"] and texts:
                i = next((i for i, (_, p) in enumerate(out["real_c"]) if p == k["ptr"]), None)
                if i is not None and i < len(out["sim_c"]):
                    sc = next(x for x in _kind(side, "collectable") if x.id == out["sim_c"][i][1])
                    col._collect(m.state, gd, StepContext(ms=m.state, gd=gd, tick=m.state.tick), side, sc)
        if acts:
            m.submit(1, acts, at_tick=m.state.tick)
        m.step()
        rc = F[t]["cash"] - F[t - 1]["cash"]
        if m.state.players[1].cash != cash0:
            out["cash"].append((t, rc, m.state.players[1].cash - cash0))
        stw = side.towers.get(st.id)
        if c is not None and stw is not None:
            rws = [(w["slot"], w["state"], round(w["timer"], 5), w["shots"]) for w in c["weapons"]]
            sws = [(w.slot, int(w.phase), round(float(w.timer), 5), w.shots_this_round) for w in stw.weapons
                   if w is not None]
            if rws != sws or c["rng"] != stw.rng_state:
                out["weapon_mismatch"].append(t)
        for kind, rname in (("collectable", "CollectableTask"), ("randomfire", "RandomFireTask")):
            for x in _kind(side, kind):
                if x.owner_tower == st.id and x.id not in seen_s[kind]:
                    seen_s[kind].add(x.id)
                    out["sim_c" if kind == "collectable" else "sim_rf"].append((t, x.id))
            prev = {k["ptr"] for k in F[t - 1]["tasks"] if k["cls"].endswith(rname)}  # (pointers are reused)
            for k in F[t]["tasks"]:
                if k["cls"].endswith(rname) and k["owner_tower_id"] == tid and k["ptr"] not in prev:
                    seen_r[rname][k["ptr"]] = t
                    out["real_c" if kind == "collectable" else "real_rf"].append((t, k["ptr"]))
        # y of every pickup while it drifts (x differs by the world-frame float32 rounding: game x = side x + 256)
        sims = {x.id: x for x in _kind(side, "collectable")}
        for i, (_, p) in enumerate(out["real_c"]):
            k = next((x for x in F[t]["tasks"] if x["ptr"] == p and x["cls"] == "CCollectableTask"), None)
            nxt = next((x for x in F.get(t + 1, {"tasks": []})["tasks"] if x["ptr"] == p), None) if t < E else k
            if k is None or k["dead"] or nxt is None or nxt["dead"] or i >= len(out["sim_c"]):
                continue  # the tick before a collection is the cursor pull (not modelled)
            sc = sims.get(out["sim_c"][i][1])
            if sc is not None and sc.alive and float(sc.y) != k["y"]:
                out["ydiff"].append((t, i, k["y"], float(sc.y)))
            if sc is not None and sc.alive:
                track.setdefault(i, []).append(abs(float(sc.x) - (k["x"] - OX)))
    out["xerr"] = max((max(v) for v in track.values()), default=0.0)
    return out


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real Sandbox trace not present (git-ignored)")
def test_farm_634_upgrades_crates_and_sale_match_the_trace(gd):
    r = _replay(gd, 634, 20888, 21480, (0, 0, 0, 0, 1, 1))
    assert r["weapon_mismatch"] == []  # weapon state/timer/shots + tower RNG every tick (incl. 6 upgrades)
    assert [t for t, _ in r["sim_rf"]] == [t for t, _ in r["real_rf"]] == [20889, 20951, 21013, 21075, 21137, 21199]
    assert [t for t, _ in r["sim_c"]] == [t for t, _ in r["real_c"]] == [20964, 20997, 21111, 21177, 21240, 21256]
    assert r["ydiff"] == [] and r["xerr"] < 5e-4
    # bunches from RandomFires started at 0/0 pay 60 although the farm is 4/x by then; crates x1.5 = 900; sale 17960
    # (+250 eco income in the same tick of the trace)
    assert [(t, d) for t, _, d in r["cash"] if d > 0] == [(21036, 60.0), (21041, 60.0), (21163, 900.0),
                                                          (21178, 900.0), (21240, 17960.0), (21459, 900.0),
                                                          (21467, 900.0)]


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real Sandbox trace not present (git-ignored)")
def test_farm_635_bank_path_matches_the_trace(gd):
    r = _replay(gd, 635, 21341, 21615, (1, 1, 1, 1, 0, 0))
    assert r["weapon_mismatch"] == []  # incl. the bank slots from 0/3 (MaxShots 45/100/104/118)
    # the 0/0 bunch outlives the 0/3 upgrade (the trace shows it with owner 0: its weapon was deleted)
    assert [t for t, _ in r["sim_c"]] == [21388] and r["ydiff"] == []
    assert r["cash"][-1] == (21608, 12200.0, 12200.0)  # the bank balance is not paid out on sale
