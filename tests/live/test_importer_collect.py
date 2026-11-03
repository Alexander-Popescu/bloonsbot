"""[live-collect] Pickups in the live Observation, and the live player's collection decision on them.

In real arena match 2 the Banana Farm was placed and never collected: the importer did not import the frame's
``CCollectableTask`` records, so ``Observation.my_board.collectables`` was always empty live and the decision layer's
``collect`` candidate (``ScriptedPlayer._bananas``) had nothing to click. These tests pin the importer's pickups
against the sim's own Observation of the same farm (the State contract is the engine's ``CollectableView``), the
lifecycle of an imported pickup (id, death, a reused pointer, an unknown class, the opponent's field, the fork) and
the live player's ``CollectAt`` on it.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

from bloonsim.live.importer import PICKUP_ID_BASE, PICKUP_VTABLES, Importer, LiveContext
from bloonsim.match.actions import CollectAt, PlaceTower

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tests.conftest import game_data_path, require_trace  # noqa: E402

pytestmark = pytest.mark.needs_game_data

LOADOUT = ("BananaFarm", "Bloonchipper", "MonkeyAce")
OTHER = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
PICKUP_VT = next(v for v, n in PICKUP_VTABLES.items() if n.endswith("CCollectableTask")
                 and not n.endswith("CollectCollectableTask"))
#: the thinks off (tests/live/test_loop_loadout.py QUIET): the decision is the spend arbiter's candidates only
QUIET = dict(think_mode="inline", kill_finder=False, attack=False, defence=False, counter_rush=False)


class FarmWorld:
    """A sim match on patch with our Banana Farm, every tick exported (``sim_frames``, the recorder's encoding) and
    imported; the sim's pickups get the recorder's ``CCollectableTask`` vtable (a sim export writes none), the rest
    of the frame is the export's. ``plant(slot, rec)`` adds a hand-made task record to the next frames."""

    def __init__(self, gd, *, classes=None):
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
        from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
        from bloonsim.trace.view import Names

        cfg = MatchConfig(map_name="patch", loadouts=(Loadout(LOADOUT), Loadout(OTHER)), seed=1)
        sc = Scenario(config=cfg, round=1, time_into_round=1.0,
                      players=(PlayerSpec(cash=5000.0, income=250.0, lives=150),
                               PlayerSpec(cash=650.0, income=250.0, lives=150)))
        self.gd = gd
        self.m = Match.from_state(build_state(sc, gd), gd)
        self.ex = SimExporter(gd, dead=install_dead_task_recorder(self.m))
        names = Names(self.ex.tower_names, self.ex.power_names, 0, 1)
        if classes is not None:
            names.classes = dict(classes)
        self.imp = Importer(LiveContext(gd=gd, config=self.m.state.config, names=names, local_slot=0, offset=0,
                                        rects=None, path_index_is_route=True))
        self.planted: dict[int, list[dict]] = {0: [], 1: []}
        self.tag_sim = True
        self.step()

    def step(self, n=1, a0=()):
        from bloonsim.live.memstate import LiveSnapshot
        from bloonsim.trace.sim_export import sim_frames

        if a0:
            self.m.submit(0, list(a0), at_tick=self.m.state.tick)
        for _ in range(n):
            self.m.step()
            frs = sim_frames(self.ex, self.m.state)
            for f in frs:
                ids = {t.id for t in self.m.state.sides[f.slot].tasks.values()
                       if getattr(t, "kind", None) == "collectable"}
                for rec in f.tasks:
                    if self.tag_sim and int(rec["ptr"]) in ids:
                        rec["vtable"] = PICKUP_VT
                f.tasks.extend(dict(r) for r in self.planted[f.slot])
            self.imp.update(LiveSnapshot(tick=int(frs[0].tick), frames={f.slot: f for f in frs}))

    def live_obs(self, player=0):
        from bloonsim.live.memobs import memory_visibility
        from bloonsim.match.observation import build_observation

        return build_observation(self.imp.ms, self.gd, player, memory_visibility(), max(0, self.imp.ms.tick - 1))

    def sim_obs(self, player=0):
        from bloonsim.live.memobs import memory_visibility
        from bloonsim.match.observation import build_observation

        return build_observation(self.m.state, self.gd, player, memory_visibility(), max(0, self.m.state.tick - 1))

    def place_farm(self):
        from bloonsim.engine.placement import can_place

        side = self.m.state.sides[0]
        for y in range(40, 300, 10):
            for x in range(20, 230, 10):
                if can_place(side, self.gd, "patch", "BananaFarm", float(x), float(y)).ok:
                    self.step(a0=[PlaceTower("BananaFarm", float(x), float(y))])
                    return next(t for t in side.towers.values() if t.type_name == "BananaFarm")
        raise AssertionError("no legal farm spot")

    def until_pickup(self, ticks=3000):
        for _ in range(ticks):
            self.step()
            if self.sim_obs().my_board.collectables:
                return
        raise AssertionError("the farm made no pickup")


@pytest.fixture(scope="module")
def farm(gd):
    w = FarmWorld(gd)
    w.place_farm()
    w.until_pickup()
    return w


def _views(obs):
    return [(round(c.x, 3), round(c.y, 3), c.value, round(c.expires_in, 3)) for c in obs.my_board.collectables]


def test_live_pickups_are_the_sims_collectable_views(farm):
    """The farm's pickup in the live Observation is the sim's ``CollectableView`` (same type, same field): position,
    value and expiry, from its first frame on while it flies and once it settled; one id for its whole life."""
    from bloonsim.match.observation import CollectableView

    first = farm.live_obs().my_board.collectables
    assert len(first) == 1 and type(first[0]) is CollectableView
    assert first[0].id >= PICKUP_ID_BASE
    assert _views(farm.live_obs()) == _views(farm.sim_obs())
    pid = first[0].id
    for _ in range(4):
        farm.step(30)
        live, sim = farm.live_obs().my_board.collectables, farm.sim_obs().my_board.collectables
        assert [c.id for c in live] == [pid] * len(sim)
        for a, b in zip(live, sim):
            assert (a.x, a.y, a.value) == (b.x, b.y, b.value)
            assert a.expires_in == pytest.approx(b.expires_in, abs=1e-3)
    t = farm.imp.ms.sides[0].tasks[pid]
    assert t.owner_player == 0 and t.owner_tower == next(
        i for i, tv in farm.imp.ms.sides[0].towers.items() if tv.type_name == "BananaFarm")
    # the importer's fork leaves the pickups out (no task-tree reference for the fast core)
    fork = farm.imp.fork()
    assert not [x for x in fork.sides[0].tasks.values() if getattr(x, "kind", None) == "collectable"]
    assert farm.live_obs().my_board.collectables, "the fork does not touch the imported state"


def test_pickup_lifecycle_dead_reused_unknown_and_the_opponent_field(gd):
    """A planted record: listed while alive, gone once its record is dead or absent; the same pointer alive again
    is a new pickup (new id, fresh expiry); an unknown vtable is not a pickup; the class table's name counts as the
    fallback's; the opponent's field goes to ``opponent_board.collectables`` with the opponent as owner."""
    w = FarmWorld(gd)
    w.tag_sim = False
    rec = {"vtable": PICKUP_VT, "owner_tower_id": 0, "dead": 0, "ptr": 0xBEEF, "x": 50.0, "y": 60.0}
    w.planted[0] = [rec]
    w.step()
    (c,) = w.live_obs().my_board.collectables
    assert (c.x, c.y, c.value, c.expires_in) == (50.0, 60.0, 0.0, 15.0)  # no owner tower: value 0, the 15 s default
    w.step(60)
    (c2,) = w.live_obs().my_board.collectables
    assert c2.id == c.id and c2.expires_in == pytest.approx(14.0, abs=1e-4)
    w.planted[0] = [dict(rec, dead=1)]
    w.step()
    assert w.live_obs().my_board.collectables == ()
    w.planted[0] = [rec]  # the pointer alive again: another pickup
    w.step()
    (c3,) = w.live_obs().my_board.collectables
    assert c3.id != c.id and c3.expires_in == 15.0
    w.planted[0] = []
    w.step()
    assert w.live_obs().my_board.collectables == ()
    w.planted[0] = [dict(rec, vtable=0x1234, ptr=0xF00D)]
    w.step()
    assert w.live_obs().my_board.collectables == ()
    w.planted[0], w.planted[1] = [], [dict(rec, ptr=0xCAFE, x=30.0, y=40.0)]
    w.step()
    assert w.live_obs().my_board.collectables == ()
    (o,) = w.live_obs().opponent_board.collectables
    assert (o.x, o.y) == (30.0, 40.0) and w.imp.ms.sides[1].tasks[o.id].owner_player == 1
    # the trace's class table names the class: an unknown vtable with that name is a pickup too
    w2 = FarmWorld(gd, classes={0x77: "16CCollectableTask"})
    w2.tag_sim = False
    w2.planted[0] = [dict(rec, vtable=0x77)]
    w2.step()
    assert len(w2.live_obs().my_board.collectables) == 1


def test_live_player_collects_the_settled_pickup_once(farm, gd):
    """The live player (``make_search_player``, the live preset) on the live Observation: the settled pickup gets
    one ``CollectAt`` at its position (the sim policy, ``ScriptedPlayer._bananas``), not again within the policy's
    reclick window; before this branch the live Observation had no pickup, so no ``CollectAt`` was ever made."""
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.loop import DecisionRequest, make_search_player
    from bloonsim.match.match import match_info

    lp = make_search_player(gd, 0, match_info(farm.m.state, gd, 0), workers=0, overrides=dict(QUIET),
                            log_sink=MemorySink(), match_id="t", think_mode="inline")

    def decide(seq):
        obs = farm.live_obs()
        tick = int(obs.tick)
        req = DecisionRequest(seq=seq, kind="periodic", obs=obs, fork=farm.m.state, since=max(0, tick - 1),
                              deadline=None, t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)
        acts, _info = lp.decide(req)
        return obs, [a for a in acts if isinstance(a, CollectAt)]

    try:
        farm.step(200)  # settled (SpeedDecay 0.95 per tick)
        got = []
        for seq in range(1, 4):
            obs, col = decide(seq)
            got += col
            farm.step(6)
        assert len(got) == 1, got
        (c,) = [c for c in obs.my_board.collectables if math.hypot(c.x - got[0].x, c.y - got[0].y) < 1e-3]
        _obs, again = decide(9)
        assert not again, "inside the reclick window (30 ticks)"
    finally:
        if lp.forks is not None:
            lp.forks.close()


def test_match2_trace_farm_pickup_is_imported(gd):
    """Real arena match 2 (frozen_river, slot 0 local): the class table names the pickup class at the vtable the
    importer's fallback holds, and the farm placed at about trace tick 1170 shows its first banana in the live
    Observation (value 60, 15 s) at its spawn point."""
    from bloonsim.live.importer import snapshots_of
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.observation import build_observation
    from bloonsim.trace import dataset as DS

    p = require_trace(game_data_path(
        "live_sessions/e10_match2/traces/validation/btdb_20261103_153445_frozen_river_Arena_m1.btrace"))
    tc = DS.open_context(p)
    for vt, name in PICKUP_VTABLES.items():
        assert tc.trace.classes.get(vt) == name
    ctx = LiveContext.from_trace_context(tc)
    ctx.names.classes = {}  # as live: the class record of the first pickup comes after the context was read
    imp = Importer(ctx)
    seen = None
    for snap in snapshots_of(tc.trace.frames()):
        if snap.tick > 1300:
            break
        imp.update(snap)
        cols = build_observation(imp.ms, gd, 0, memory_visibility(), imp.ms.tick - 1).my_board.collectables
        if cols and seen is None:
            seen = (snap.tick, cols[0], imp.ms.sides[0].tasks[cols[0].id].owner_tower)
            farm = imp.ms.sides[0].towers.get(seen[2])
            assert farm is not None and farm.type_name == "BananaFarm"
        if seen is not None and snap.tick == seen[0] + 2:
            # trace tick 1177: the bot's cursor, resting where it placed the farm, pulled the banana (cash +60)
            assert not build_observation(imp.ms, gd, 0, memory_visibility(), imp.ms.tick - 1).my_board.collectables
    assert seen is not None
    tick, c, _owner = seen
    assert 1170 <= tick <= 1180 and c.value == 60.0 and c.expires_in == pytest.approx(15.0, abs=0.02)
