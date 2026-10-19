"""Send inference from the screen (``bloonsim/screen/sends.py``): the opponent's waves on our track ->
``Observation.own_field_sends`` in the engine layout. Unit tests feed synthetic tracks built from the engine's own
spawn timing; the slow test runs the full synthetic pipeline (render -> estimator) against the engine's field."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

pytestmark = pytest.mark.needs_game_data

MAP = "the_rift"  # one entrance: natural bloons and sends share it
SIDE = "left"


def _side_model(gd, map_name=MAP, side=SIDE):
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig

    routes = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
    return SimpleNamespace(lookup=SimpleNamespace(routes=routes), occluded=np.zeros((320, 240), bool),
                           extra_occluders=None)


class Feeder:
    """Bloons spawned at known engine ticks on one route, seen as tracks once on screen (perfect perception)."""

    def __init__(self, gd, inf, rnd: int, route: int):
        from bloonsim.engine.bloons import bloon_speed

        self.gd, self.inf, self.rnd, self.route = gd, inf, rnd, route
        self.speed = lambda t: float(bloon_speed(gd, t, max(1, self.rnd)))
        self.bloons: list[tuple[int, str, int]] = []  # (id, type, spawn tick)
        self._id = 1

    def spawn(self, tick: int, bloon: str) -> None:
        self.bloons.append((self._id, bloon, int(tick)))
        self._id += 1

    def send(self, first_tick: int, bloonset: str) -> None:
        from bloonsim.screen.sends import send_families

        si = next(s for f in send_families(self.gd).values() for s in f if s.name == bloonset)
        for r in si.rel:
            self.spawn(first_tick + r, si.bloon)

    def tracks(self, tick: int) -> list:
        from bloonsim.constants import DT

        out = []
        entry = self.inf.entry_distance[self.route]
        for bid, b, st in self.bloons:
            d = self.speed(b) * float(DT) * (tick - 1 - st)
            if st < tick and entry <= d <= entry + 150:
                out.append(SimpleNamespace(id=bid, type_name=b, route=self.route, distance=d, camo=False,
                                           regrow=False, misses=0))
        return out

    def run(self, t0: int, t1: int, period: int = 6, round_at=None) -> list[tuple[int, tuple]]:
        obs = []
        for tick in range(t0, t1, period):
            rnd = round_at(tick) if round_at is not None else self.rnd
            obs.append((tick, self.inf.update(tick, rnd, self.tracks(tick), self.speed)))
        return obs


def _new(entries):
    return [e for _t, es in entries for e in es if e[5]]


def _inference(gd, **kw):
    from bloonsim.screen.sends import SendInference

    return SendInference(gd, _side_model(gd), MAP, SIDE, **kw)


def test_layout_grouping_and_new_exactly_once(gd):
    inf = _inference(gd)
    f = Feeder(gd, inf, 9, inf.send_node)
    # between rounds (round 9 read from the start, but no natural round started in the window: round 9 composition
    # is Yellow only, the sends below are other types)
    f.send(1000, "RedGroup1")
    f.send(1000 + 42 + 1 + 39, "BlueSpaced1")  # back to back
    f.send(1600, "BlueGroup1")
    f.send(2000, "CeramicSpaced1")
    out = f.run(900, 2400)
    new = _new(out)
    assert [e[1] for e in new] == ["RedGroup1", "BlueSpaced1", "BlueGroup1", "CeramicSpaced1"]
    truth = [1000, 1082, 1600, 2000]
    assert all(abs(e[0] - t) <= 1 for e, t in zip(new, truth)), new
    # the engine layout: (int, str, str, int, int, bool); quantity from the set; 1 <= spawned <= quantity
    qty = {d.name: int(d.quantity) for d in gd.sends}
    for _t, es in out:
        for e in es:
            assert len(e) == 6 and isinstance(e[0], int) and isinstance(e[1], str) and isinstance(e[2], str)
            assert isinstance(e[3], int) and isinstance(e[4], int) and isinstance(e[5], bool)
            assert e[4] == qty[e[1]] and 1 <= e[3] <= e[4] and e[2] == gd.send(e[1]).bloon
    # each wave listed new exactly once; re-listed (not new) only while it spawns, with spawned growing
    keys = [(e[0], e[1]) for e in new]
    assert len(keys) == len(set(keys))
    last: dict = {}
    for _t, es in out:
        assert sum(1 for e in es if not e[5]) <= 1
        for e in es:
            if not e[5]:
                assert (e[0], e[1]) in keys and e[3] < e[4]
            assert e[3] >= last.get((e[0], e[1]), 0)
            last[(e[0], e[1])] = e[3]


def test_spaced_and_grouped_sets_are_told_apart(gd):
    for bs in ("PinkSpaced1", "PinkGroup1", "BlackSpaced1", "BlackGroup1", "LeadSpaced1", "LeadGroup1",
               "RainbowSpaced1", "RainbowGroup1", "ZebraSpaced1", "ZebraGroup1", "WhiteGroup1", "WhiteSpaced1"):
        inf = _inference(gd)
        f = Feeder(gd, inf, 9, inf.send_node)
        f.send(1000, bs)
        new = _new(f.run(950, 1500))
        assert [e[1] for e in new] == [bs], (bs, new)
        assert abs(new[0][0] - 1000) <= 1


def test_duplicate_and_child_tracks_are_not_waves(gd):
    inf = _inference(gd)
    f = Feeder(gd, inf, 9, inf.send_node)
    f.send(1000, "PinkSpaced1")
    out = []
    for tick in range(950, 1300, 6):
        trs = f.tracks(tick)
        # a second (duplicate) detection of the first bloon, one unit behind it, for two frames
        dup = [SimpleNamespace(id=999, type_name="Pink", route=inf.send_node, distance=t.distance - 1.0, camo=False,
                               regrow=False, misses=0) for t in trs if t.id == 1 and tick < 1070]
        out.append((tick, inf.update(tick, 9, trs + dup, f.speed)))
    assert [e[1] for e in _new(out)] == ["PinkSpaced1"]


def test_tracks_that_do_not_move_like_their_type_are_not_spawns(gd):
    """Pieces of a half-visible blimp read as small bloons crawl at the blimp's speed; a bloon leaving through the
    send entrance (park) moves backwards along the send route; a track hopping between bloons zigzags."""
    inf = _inference(gd)
    f = Feeder(gd, inf, 9, inf.send_node)
    f.send(1000, "CeramicSpaced1")  # the one real wave
    entry = inf.entry_distance[inf.send_node]
    out = []
    for k, tick in enumerate(range(950, 1400, 6)):
        trs = f.tracks(tick)
        n = tick - 950
        fake = [  # crawling "Red" (BFB speed), a "Blue" moving backwards, a zigzagging "Pink"
            SimpleNamespace(id=900, type_name="Red", route=inf.send_node, distance=entry + 2 + 0.225 * n,
                            camo=False, regrow=False, misses=0),
            SimpleNamespace(id=901, type_name="Blue", route=inf.send_node, distance=entry + 40 - 1.0875 * n,
                            camo=False, regrow=False, misses=0),
            SimpleNamespace(id=902, type_name="Pink", route=inf.send_node,
                            distance=entry + 12 + 2.66 * n + (9.0 if k % 2 else -9.0), camo=False, regrow=False,
                            misses=0),
        ]
        out.append((tick, inf.update(tick, 9, trs + [t for t in fake if t.distance > entry - 5], f.speed)))
    assert [e[1] for e in _new(out)] == ["CeramicSpaced1"]


def test_natural_bloons_are_excluded_with_a_known_round_start(gd):
    from bloonsim.screen.sends import natural_schedule

    rnd, R = 4, 2000  # round 4: Blue, Green, Red naturals on the shared entrance
    inf = _inference(gd)
    f = Feeder(gd, inf, rnd, inf.send_node)
    for rel, b in natural_schedule(gd, rnd):
        f.spawn(R + rel, b)
    f.send(R + 400, "PinkSpaced1")  # not natural this round
    f.send(R + 1500, "RedGroup1")  # after the natural spawning ended
    end = R + max(rel for rel, _ in natural_schedule(gd, rnd)) + 300
    # the HUD reads round 3 until the first frame after the start tick
    out = f.run(R - 120, max(end, R + 1800), round_at=lambda t: rnd - 1 if t <= R else rnd)
    new = _new(out)
    assert [e[1] for e in new] == ["PinkSpaced1", "RedGroup1"], new
    assert inf.round_starts[rnd] is not None and abs(inf.round_starts[rnd] - R) <= 2
    nat = [s for s in inf.spawns if s.natural]
    assert len(nat) == len(natural_schedule(gd, rnd))


def test_unknown_round_start_holds_back_natural_types(gd):
    rnd = 4
    inf = _inference(gd)
    f = Feeder(gd, inf, rnd, inf.send_node)
    f.send(1000, "BlueGroup1")  # Blue is natural in round 4: uncertain while the round start is unknown
    f.send(1400, "PinkGroup1")  # Pink is not: emitted
    out = f.run(900, 1800)  # round 4 read from the first frame (attached mid-round)
    assert [e[1] for e in _new(out)] == ["PinkGroup1"]
    assert any(w.bloon == "Blue" and w.uncertain for w in inf.waves)


def test_separate_entrance_routes_naturals_out(gd):
    from bloonsim.screen.sends import SendInference, natural_schedule

    inf = SendInference(gd, _side_model(gd, "park", "left"), "park", "left")
    assert inf.send_node == 1 and not inf.shared_entrance(4)
    rnd, R = 4, 2000
    nat = Feeder(gd, inf, rnd, 0)
    for rel, b in natural_schedule(gd, rnd):
        nat.spawn(R + rel, b)
    snd = Feeder(gd, inf, rnd, 1)
    snd._id = 10_000
    snd.send(R + 200, "BlueGroup1")  # same type as naturals spawning at that time, other entrance
    out = []
    for tick in range(R - 60, R + 900, 6):
        out.append((tick, inf.update(tick, rnd if tick > R else rnd - 1, nat.tracks(tick) + snd.tracks(tick),
                                     nat.speed)))
    assert [e[1] for e in _new(out)] == ["BlueGroup1"]


def test_estimator_observation_carries_the_field(spg, gd, renderer):
    """The live Observation (``StateEstimator.update``) carries what the inference returns, and an emitted wave's
    price comes off the opponent's cash bounds (``OpponentEconomy`` hooks)."""
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.estimator import StateEstimator
    from bloonsim.screen.layout import sim_ui_layout
    from bloonsim.screen.synth import SIM_UI_OCCLUDERS, Degrade, embed, make_observation

    obs = make_observation(gd, my_side="left")
    frame, _geo = embed(renderer.render(obs), Degrade(1.0, (10, 10), (4, 4), noise=0.0, seed=1))
    cal = calibrate(frame, "park", sim_ui_layout(), my_map_side="left")
    est = StateEstimator(gd, cal, ("DartMonkey", "TackTower", "BananaFarm"), field_occluders=list(SIM_UI_OCCLUDERS),
                         parallel=False)
    try:
        assert est.sends is not None
        entry = (55, "CeramicSpaced1", "Ceramic", 1, 1, True)
        wave = SimpleNamespace(bloonset="CeramicSpaced1")

        def fake_update(tick, rnd, tracks, speed):
            est._book_send(wave)
            return (entry,)

        est.sends.update = fake_update
        lo0, hi0 = est.econ.cash_bounds
        e = est.update(frame, 1.0)
        assert e.observation.own_field_sends == (entry,)
        lo1, hi1 = e.opponent_cash_bounds
        price = next(o.cost for o in est._send_menu(int(est.round.value or 0)) if o.bloonset == "CeramicSpaced1")
        assert est.econ.payouts == 0  # t = 1 s: no payout yet
        assert hi1 == pytest.approx(hi0 - price) and lo1 == pytest.approx(max(0.0, lo0 - price))
        assert any("send CeramicSpaced1" in w for _t, w, _a in est.econ.log)
        # without inference the field stays empty (default)
        est2 = StateEstimator(gd, cal, ("DartMonkey",), field_occluders=list(SIM_UI_OCCLUDERS), parallel=False,
                              send_inference=False)
        assert est2.update(frame, 1.0).observation.own_field_sends == ()
        est2.close()
    finally:
        est.close()


@pytest.mark.slow
def test_end_to_end_against_the_engine_field(spg, gd):
    """Render -> estimator -> inference on a short match with known sends, compared with the engine's own
    ``own_field_sends``; the live Observation feeds the decision layer's RushDetector as is."""
    from bloonsim.decision.reactions import RushDetector, send_rbe
    from bloonsim.screen.sendbench import run_send_bench

    det = RushDetector(gd)
    events, rbe = [], []

    def on_frame(_engine_obs, es, _est):
        o = es.observation
        rbe.extend(send_rbe(gd, e[1]) for e in o.own_field_sends if e[5])  # ReactionPolicy.observe's read
        det.observe(o, income=250.0)
        ev = det.take(int(o.tick), round_=int(o.round))
        if ev is not None:
            events.append(ev)

    # round 9 starts 150 ticks in (yellows), round 10 later (greens, yellows, pinks): sends of other types
    sends = [(240, "CeramicGroup1", False, False), (430, "BlackSpaced1", False, False),
             (640, "RainbowGroup1", False, False), (840, "MOABGroup1", False, False),
             (1040, "ZebraSpaced1", False, False), (1240, "WhiteGroup1", False, False)]
    res = run_send_bench(gd, MAP, start_round=9, frames=260, ticks_per_frame=6, seed=21, schedule=sends,
                         on_frame=on_frame)
    assert not res["layout_errors"], res["layout_errors"]
    assert len(rbe) == res["emitted_waves"] and all(r > 0 for r in rbe)
    if any(r["cost"] >= 250 and r["detected"] for r in res["rows"]):
        assert events, "a wave of 250+ seen on our track is a rush event"
    assert res["scored_waves"] >= 5
    a = res["all"]
    assert a["detected"] >= 0.8 and a["set_acc_eq"] >= 0.8
    assert a["abs_err_p90"] <= 6
    assert res["false_waves"] <= 1
