"""``bloonsim.players.pro.ProReplayPlayer`` on a planted record and a tiny fake engine: the recorded inputs at their
ticks, placement-ordinal refs resolved to the sim ids of accepted placements (from the results, else the own board),
unaffordable purchases deferred then bought, dropped after the cap (and the refs to them), the queue-full retry,
powers outside the match's loadout dropped, the counters."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import pytest

from bloonsim.match import actions as A
from bloonsim.match.observation import BoardView, Observation, PlayerView, SendOption, TowerView
from bloonsim.players.base import MatchInfo
from bloonsim.players.pro import MAX_DEFER_TICKS, QUEUE_RETRY_TICKS, ProReplayPlayer
from bloonsim.trace.inputs import TimedAction, ordinal_ref

PRICES = {"DartMonkey": 200, "BananaFarm": 250, "TackShooter": 300, "NinjaMonkey": 500, "SuperMonkey": 3000}
UPGRADES = ((100, 200), (150,))
SENDS = {"RedGroup1": 25.0, "BlueGroup1": 30.0}
GD = SimpleNamespace(rules=SimpleNamespace(price_modifier=1.0, round_price_modifier=0.0),
                     towers={k: SimpleNamespace(base_cost=v, upgrade_prices=UPGRADES) for k, v in PRICES.items()})
INFO = MatchInfo(player=1, map_name="park", my_map_side="right", opponent_map_side="left",
                 my_towers=("DartMonkey", "BananaFarm", "TackShooter", "NinjaMonkey", "SuperMonkey"),
                 my_powers=("TowerPower_Boost",), opponent_towers=None, opponent_powers=None, mode="Arena",
                 ruleset="Default", dt=1 / 60, is_host=False, data_fingerprint="")


def _ta(tick: int, action: object, player: int = 0) -> TimedAction:
    return TimedAction(tick, player, action)  # type: ignore[arg-type]


def planted() -> list[TimedAction]:
    """Slot 0: 5 placements (ordinals 0-4), an upgrade on the 2nd tower (ref -2), 2 sends, a purchase it cannot
    afford until an income at tick 199 (Ninja) and one it never can (Super), upgrades on both of those, two powers;
    a mirror input, a banana pull and the other slot's input that are not played."""
    return [
        _ta(5, A.SetCash(1000.0)),
        _ta(10, A.PlaceTower("DartMonkey", 50.0, 60.0)),
        _ta(12, A.HoverCollect(10.0, 10.0)),
        _ta(15, A.PlaceTower("DartMonkey", 70.0, 60.0), player=1),
        _ta(20, A.PlaceTower("BananaFarm", 80.0, 120.0)),
        _ta(30, A.PlaceTower("TackShooter", 120.0, 90.0)),
        _ta(40, A.UpgradeTower(ordinal_ref(1), 0, rng_state=12345)),
        _ta(50, A.SendBloons("RedGroup1")),
        _ta(55, A.SendBloons("BlueGroup1")),
        _ta(60, A.PlaceTower("NinjaMonkey", 150.0, 200.0)),
        _ta(70, A.PlaceTower("SuperMonkey", 180.0, 250.0)),
        _ta(80, A.UpgradeTower(ordinal_ref(3), 1)),
        _ta(90, A.UpgradeTower(ordinal_ref(4), 0)),
        _ta(95, A.ActivatePower("BloonPower_Nope")),
        _ta(96, A.ActivatePower("TowerPower_Boost", target_tower_id=ordinal_ref(0))),
    ]


class FakeEngine:
    """Applies the player's actions at the tick they are submitted (no reaction delay); results show in the next
    observation. Cash 1000, +600 after tick 199; the first BlueGroup1 is refused as queue_full."""

    def __init__(self, tower_id_in_info: bool = True) -> None:
        self.cash = 1000.0
        self.towers: dict[int, list] = {}  # id -> [type, x, y, p1, p2]
        self.next_id = 100
        self.results: list[A.ActionResult] = []
        self.log: list[tuple[int, object]] = []
        self.blue_refused = False
        self.info_ids = tower_id_in_info
        self.seq = 0

    def obs(self, tick: int) -> Observation:
        res, self.results = tuple(self.results), []
        tv = tuple(TowerView(id=i, type_name=t[0], x=t[1], y=t[2], p1=t[3], p2=t[4], kind="tower", targeting=None,
                             ability_ready=(), sell_value=None) for i, t in self.towers.items())
        me = PlayerView(index=1, cash=self.cash, income=0.0, lives=200, powers=(), loadout_towers=None)
        opp = PlayerView(index=0, cash=None, income=None, lives=200, powers=None, loadout_towers=None)
        menu = tuple(SendOption(bloonset=k, cost=v, camo_cost=None, regrow_cost=None, income_change=1.0,
                                unlocked=True) for k, v in SENDS.items())
        return Observation(player=1, tick=tick, time=tick / 60, round=1, round_phase="ROUND", next_round_in=None,
                           next_income_in=1.0, me=me, opponent=opp,
                           my_board=BoardView(side=1, map_side="right", towers=tv, bloons=(), collectables=(),
                                              incoming_sends=()),
                           opponent_board=BoardView(side=0, map_side="left", towers=None, bloons=None,
                                                    collectables=None, incoming_sends=()),
                           send_menu=menu, events=(), action_results=res, match_over=False, winner=None)

    def _result(self, tick: int, a: object, ok: bool, reason: A.RejectReason | None = None, **info: object) -> None:
        self.seq += 1
        self.results.append(A.ActionResult(tick=tick, player=1, seq=self.seq, action=a, accepted=ok,  # type: ignore
                                           reason=reason, info=dict(info)))

    def apply(self, tick: int, acts: tuple) -> None:
        for a in acts:
            self.log.append((tick, a))
            if isinstance(a, A.PlaceTower):
                c = PRICES[a.tower]
                if c > self.cash:
                    self._result(tick, a, False, A.RejectReason.INSUFFICIENT_CASH)
                    continue
                self.cash -= c
                tid = self.next_id
                self.next_id += 1
                self.towers[tid] = [a.tower, a.x, a.y, 0, 0]
                self._result(tick, a, True, **({"tower_id": tid} if self.info_ids else {}))
            elif isinstance(a, A.UpgradeTower):
                t = self.towers.get(a.tower_id)
                if t is None:
                    self._result(tick, a, False, A.RejectReason.NO_SUCH_TOWER)
                    continue
                c = UPGRADES[a.path][t[3 + a.path]]
                assert c <= self.cash
                self.cash -= c
                t[3 + a.path] += 1
                self._result(tick, a, True)
            elif isinstance(a, A.SellTower):
                if self.towers.pop(a.tower_id, None) is None:
                    self._result(tick, a, False, A.RejectReason.NO_SUCH_TOWER)
                    continue
                self._result(tick, a, True)
            elif isinstance(a, A.SendBloons):
                if a.bloonset == "BlueGroup1" and not self.blue_refused:
                    self.blue_refused = True
                    self._result(tick, a, False, A.RejectReason.QUEUE_FULL)
                    continue
                self.cash -= SENDS[a.bloonset]
                self._result(tick, a, True, cost=SENDS[a.bloonset])
            else:
                self._result(tick, a, True)
        if tick == 199:
            self.cash += 600.0


def run(engine: FakeEngine, until: int = 500, **kw: object) -> ProReplayPlayer:
    p = ProReplayPlayer(planted(), 0, gd=GD, max_defer_ticks=300, match_id="PLANTED", player_name="A Pro", **kw)
    p.reset(INFO)
    for t in range(until):
        engine.apply(t, tuple(p.act(engine.obs(t))))
    return p


@pytest.mark.parametrize("info_ids", [True, False])
def test_planted_record_ticks_refs_deferral_and_counters(info_ids: bool) -> None:
    eng = FakeEngine(tower_id_in_info=info_ids)
    p = run(eng)
    log = eng.log
    by_tick = {}
    for t, a in log:
        by_tick.setdefault(t, []).append(a)
    farm_id = next(i for i, tw in eng.towers.items() if tw[0] == "BananaFarm")
    dart_id = next(i for i, tw in eng.towers.items() if tw[0] == "DartMonkey")
    ninja_id = next(i for i, tw in eng.towers.items() if tw[0] == "NinjaMonkey")
    # the recorded ticks (every tick, no delay); the other slot's input, the mirror input and the banana pull: never
    assert by_tick[10] == [A.PlaceTower("DartMonkey", 50.0, 60.0)]
    assert by_tick[20] == [A.PlaceTower("BananaFarm", 80.0, 120.0)]
    assert by_tick[30] == [A.PlaceTower("TackShooter", 120.0, 90.0)]
    # (a) the ordinal ref -2 is the farm's sim id; the mirror RNG copy is cleared
    assert by_tick[40] == [A.UpgradeTower(farm_id, 0)]
    assert by_tick[50] == [A.SendBloons("RedGroup1")]
    # (c) queue_full at 55, submitted again on the next tick
    assert by_tick[55] == [A.SendBloons("BlueGroup1")] and by_tick[56] == [A.SendBloons("BlueGroup1")]
    # (d) the power outside the loadout is dropped, the other passes with its target resolved
    assert by_tick[96] == [A.ActivatePower("TowerPower_Boost", target_tower_id=dart_id)]
    # (b) the Ninja waits for the income (cash 95 < 500) and is bought at the first tick it fits; its upgrade (ref
    # to it) follows when the placement's id is known
    assert by_tick[200] == [A.PlaceTower("NinjaMonkey", 150.0, 200.0)]
    assert by_tick[201] == [A.UpgradeTower(ninja_id, 1)]
    # the Super never fits: dropped after the cap (70 + 300), and so is the upgrade that refers to it
    assert not any(isinstance(a, A.PlaceTower) and a.tower == "SuperMonkey" for _, a in log)
    assert not any(t > 201 for t, _ in log)
    assert all(not isinstance(a, (A.HoverCollect, A.SetCash)) for _, a in log)
    s = p.stats()
    assert s == {"actions": 12, "submitted": 10, "accepted": 9, "deferred": 4, "deferred_done": 2, "dropped": 3,
                 "dropped_by": {"cash": 1, "power": 1, "ref": 1}, "refused": 0, "refused_by": {},
                 "refused_by_kind": {}, "retried": 1, "skipped": 1, "unplayed": 0, "phase_locked": 0,
                 "phase_fallback": 0}
    rep = p.eval_report()["pro"]
    assert rep["match_id"] == "PLANTED" and rep["slot"] == 0 and rep["name"] == "A Pro" and rep["dropped"] == 3


def test_drop_timing_and_reset() -> None:
    eng = FakeEngine()
    p = run(eng, until=371)
    assert p.stats()["dropped_by"] == {"power": 1}  # tick 370: the Super has waited exactly 300 ticks
    p.act(eng.obs(371))
    assert p.stats()["dropped_by"] == {"cash": 1, "power": 1, "ref": 1}
    p.reset(INFO)  # a new match: counters and refs start again
    assert p.stats()["submitted"] == 0 and p.stats()["unplayed"] == 12


def test_engine_refusal_and_open_loop() -> None:
    eng = FakeEngine()
    p = run(eng, until=40)
    # the defaults: 10 s of ticks, the queue-race limit of trace.propos.replay_record
    assert MAX_DEFER_TICKS == 600
    from bloonsim.trace.propos import QUEUE_RETRY_TICKS as PROPOS_RETRY

    assert QUEUE_RETRY_TICKS == PROPOS_RETRY
    # a final refusal (not cash / lock / queue) kills the placement's ordinal: the refs to it are dropped
    o = eng.obs(40)
    bad = A.ActionResult(tick=39, player=1, seq=999, action=A.PlaceTower("TackShooter", 1.0, 1.0), accepted=False,
                         reason=A.RejectReason.INVALID_PLACEMENT)
    p2 = ProReplayPlayer([_ta(1, A.PlaceTower("TackShooter", 1.0, 1.0)), _ta(3, A.SellTower(ordinal_ref(0)))], 0,
                         gd=GD)
    p2.reset(INFO)
    assert p2.act(FakeEngine().obs(1)) == (A.PlaceTower("TackShooter", 1.0, 1.0),)
    import dataclasses

    p2.act(dataclasses.replace(o, tick=2, action_results=(bad,)))
    assert p2.act(dataclasses.replace(o, tick=3, action_results=())) == ()
    assert p2.stats()["refused_by"] == {"invalid_placement": 1} and p2.stats()["dropped_by"] == {"ref": 1}
    assert p2.stats()["refused_by_kind"] == {"invalid_placement:place": 1}
    assert p.stats()["submitted"] == 3


# ------------------------------------------------------------------------------------- fidelity (2026-10-31)

def _drive(inputs: list[TimedAction], until: int, eng: FakeEngine | None = None) -> tuple[ProReplayPlayer, dict]:
    eng = eng or FakeEngine()
    p = ProReplayPlayer(inputs, 0, gd=GD, max_defer_ticks=300)
    p.reset(INFO)
    for t in range(until):
        eng.apply(t, tuple(p.act(eng.obs(t))))
    by_tick: dict[int, list] = {}
    for t, a in eng.log:
        by_tick.setdefault(t, []).append(a)
    return p, by_tick


def _spent() -> list[TimedAction]:
    """Three placements that spend the fake engine's 1000 (ordinal 0 = the Tack), cash 0 until the income at 199."""
    return [_ta(1, A.PlaceTower("TackShooter", 10.0, 10.0)), _ta(2, A.PlaceTower("NinjaMonkey", 20.0, 20.0)),
            _ta(3, A.PlaceTower("DartMonkey", 30.0, 30.0))]


def test_refused_counter_is_keyed_by_reason_and_input_kind() -> None:
    from bloonsim.players.pro import input_kind

    assert [input_kind(a) for a in (A.PlaceTower("X", 0, 0), A.UpgradeTower(1, 0), A.SetTargeting(1, "First"),
                                    A.UseAbility(1), A.TowerCommand(1, "flight_mode"), A.ActivatePower("P"),
                                    A.SendBloons("RedGroup1"), A.SetAimPoint(1, 0, 0), A.SellTower(1))] == [
        "place", "upgrade", "targeting", "ability", "command", "power", "send", "aim", "sell"]
    o = FakeEngine().obs(0)
    p = ProReplayPlayer([_ta(1, A.PlaceTower("TackShooter", 1.0, 1.0)), _ta(1, A.UseAbility(77, 2)),
                         _ta(1, A.TowerCommand(77, "flight_mode", ("Patrol",)))], 0, gd=GD)
    p.reset(INFO)
    sent = p.act(dataclasses.replace(o, tick=1))
    assert len(sent) == 3
    rs = tuple(A.ActionResult(tick=1, player=1, seq=i, action=a, accepted=False, reason=A.RejectReason.INVALID_ARGUMENT
                              if i else A.RejectReason.INVALID_PLACEMENT) for i, a in enumerate(sent))
    p.act(dataclasses.replace(o, tick=2, action_results=rs))
    s = p.stats()
    assert s["refused_by_kind"] == {"invalid_argument:ability": 1, "invalid_argument:command": 1,
                                    "invalid_placement:place": 1}
    assert s["refused_by"] == {"invalid_argument": 2, "invalid_placement": 1} and s["refused"] == 3


def test_sale_supersedes_an_upgrade_still_waiting_for_cash() -> None:
    # (g) DUDODGR slot 0: an upgrade recorded 100 ticks before the sale of the same tower, unaffordable here; before,
    # it was bought after the sale and refused no_such_tower (and an input after the accepted sale too)
    tack = ordinal_ref(0)
    p, by_tick = _drive(_spent() + [_ta(10, A.UpgradeTower(tack, 0)), _ta(20, A.SellTower(tack)),
                                    _ta(30, A.UpgradeTower(tack, 1))], 260)
    assert by_tick[20] == [A.SellTower(100)]
    assert not any(isinstance(a, A.UpgradeTower) for v in by_tick.values() for a in v)
    s = p.stats()
    assert s["dropped_by"] == {"sold": 2} and s["refused"] == 0 and s["accepted"] == 4


def test_upgrade_granted_inputs_wait_for_the_earlier_upgrade_of_their_tower() -> None:
    # (f) DUEKFTC slot 1: an ability recorded right after the upgrades that grant it, the upgrades waiting for cash;
    # before, the ability went at its recorded tick and was refused no_ability
    tack = ordinal_ref(0)
    p, by_tick = _drive(_spent() + [_ta(10, A.UpgradeTower(tack, 0)), _ta(12, A.UseAbility(tack, 2)),
                                    _ta(13, A.SetTargeting(tack, "First")), _ta(14, A.SetTargeting(tack, "Submerged")),
                                    _ta(15, A.TowerCommand(tack, "move_target", (5.0, 5.0))),
                                    _ta(16, A.TowerCommand(tack, "flight_mode", ("Pursuit",))),
                                    _ta(17, A.SetAimPoint(tack, 1.0, 1.0))], 260)
    # tier-0 inputs keep their recorded ticks
    assert by_tick[13] == [A.SetTargeting(100, "First")]
    assert by_tick[15] == [A.TowerCommand(100, "move_target", (5.0, 5.0))]
    assert by_tick[17] == [A.SetAimPoint(100, 1.0, 1.0)]
    # the upgrade fits after the income (tick 200); the inputs it may grant follow once its result is in
    assert by_tick[200] == [A.UpgradeTower(100, 0)]
    assert by_tick[201] == [A.UseAbility(100, 2), A.SetTargeting(100, "Submerged"),
                            A.TowerCommand(100, "flight_mode", ("Pursuit",))]
    s = p.stats()
    assert s["refused"] == 0 and s["dropped"] == 0 and s["accepted"] == 10


def test_upgrade_granted_input_after_the_upgrade_does_not_wait() -> None:
    # an ability recorded before a later upgrade of its tower is not held by that upgrade
    tack = ordinal_ref(0)
    _, by_tick = _drive(_spent() + [_ta(10, A.UseAbility(tack, 2)), _ta(12, A.UpgradeTower(tack, 0))], 210)
    assert by_tick[10] == [A.UseAbility(100, 2)] and by_tick[200] == [A.UpgradeTower(100, 0)]


def test_sentry_refs_bind_to_own_subtowers_in_recorded_id_order() -> None:
    # (h) [sub-ids] DUEKFFT slot 1: targeting on recorded sentry ids 11386, 11390, 11384, 11388 (in that order), the
    # sentries never announced on the wire. Before: SetTargeting(11386, ...) refused no_such_tower. Each binds to a
    # standing own sub-tower between the ones bound to its recorded neighbours, the newest of them; a ref with none
    # waits, and is dropped at the cap; a ref whose sentry is gone is dropped
    from bloonsim.trace.inputs import subtower_ref

    eng = FakeEngine()
    subs: dict[int, tuple[int, int]] = {500: (0, 400), 502: (0, 400), 504: (40, 400), 506: (40, 400), 508: (40, 60)}

    def obs(t: int) -> Observation:
        o = eng.obs(t)
        tv = tuple(TowerView(id=i, type_name="Sentry", x=0.0, y=0.0, p1=0, p2=0, kind="subtower", targeting=None,
                             ability_ready=(), sell_value=None) for i, (a, b) in subs.items() if a <= t < b)
        return dataclasses.replace(o, my_board=dataclasses.replace(o.my_board, towers=tv))

    s = subtower_ref
    inputs = [_ta(10, A.SetTargeting(s(11386), "Strong")), _ta(50, A.SetTargeting(s(11390), "Strong")),
              _ta(60, A.SetTargeting(s(11384), "Strong")), _ta(70, A.SetTargeting(s(11388), "First")),
              _ta(80, A.SetTargeting(s(11392), "First")), _ta(100, A.SetTargeting(s(11386), "Last"))]
    p = ProReplayPlayer(inputs, slot=0, gd=GD)  # type: ignore[arg-type]
    p.reset(INFO)
    by_tick: dict[int, list] = {}
    for t in range(0, 1000):
        if t == 90:
            subs[502] = (0, 90)  # the sentry bound to 11386 expires
        acts = p.act(obs(t))
        if acts:
            by_tick[t] = list(acts)
    assert by_tick[10] == [A.SetTargeting(502, "Strong")]  # the newest standing at tick 10
    assert by_tick[50] == [A.SetTargeting(508, "Strong")]  # the newest, after 502
    assert by_tick[60] == [A.SetTargeting(500, "Strong")]  # below 11386: before 502
    assert by_tick[70] == [A.SetTargeting(506, "First")]  # between 502 and 508: the newest of 504 / 506
    assert 80 not in by_tick and 100 not in by_tick  # 11392: none after 508 (508 gone at 60); 11386: 502 gone
    assert p.stats()["dropped_by"] == {"subtower": 2}


def _ace_run(ace_phase: bool) -> tuple[ProReplayPlayer, dict[int, list]]:
    """(i) [ace-phase] a tower (ordinal 0, sim id 100 at (100, 100)) whose plane (id 101) circles it, radius 50, one
    lap every 250 ticks (counter-clockwise, at its reference point at ticks 300 + 250 n); a decoy aircraft id 99 (an
    older tower's plane). The plane is out of sight over ticks 900-1199. Re-path bursts (3 presses, 15 ticks apart)
    recorded at 300 (the series head), 590 (+40 on the plane's pass), 740 (-60), 1050 (plane hidden), 1290 (-10),
    and 4000 (after a 2.7k-tick gap: a new series head)."""
    eng = FakeEngine()
    period, r = 250, 50.0

    def obs(t: int) -> Observation:
        o = eng.obs(t)
        tv = list(o.my_board.towers or ())
        if 100 in eng.towers and not 900 <= t < 1200:
            a = 2.0 * math.pi * (t - 300) / period
            tv.append(TowerView(id=101, type_name="Plane", x=100.0 + r * math.cos(a), y=100.0 + r * math.sin(a),
                                p1=0, p2=0, kind="aircraft", targeting=None, ability_ready=(), sell_value=None))
        tv.append(TowerView(id=99, type_name="Plane", x=150.0, y=100.0, p1=0, p2=0, kind="aircraft", targeting=None,
                            ability_ready=(), sell_value=None))
        return dataclasses.replace(o, my_board=dataclasses.replace(o.my_board, towers=tuple(tv)))

    ace = ordinal_ref(0)
    inputs = [_ta(10, A.PlaceTower("NinjaMonkey", 100.0, 100.0))]
    for rec in (300, 590, 740, 1050, 1290, 4000):
        inputs += [_ta(rec + d, A.TowerCommand(ace, "flight_path", (1,))) for d in (0, 15, 30)]
    p = ProReplayPlayer(inputs, 0, gd=GD, ace_phase=ace_phase)
    p.reset(INFO)
    for t in range(4100):
        eng.apply(t, tuple(p.act(obs(t))))
    by_tick: dict[int, list] = {}
    for t, a in eng.log:
        if isinstance(a, A.TowerCommand):
            by_tick.setdefault(t, []).append(a)
    return p, by_tick


def test_ace_repath_bursts_fire_on_their_planes_phase() -> None:
    # (i) DUDOAVB slot 1: the bursts follow the plane's loop, not a clock; replayed at the recorded ticks they drift out
    # of phase. Each later burst of a series fires (presses keep their spacing) when its own plane passes the point
    # it was at on the series' first burst, within +-120 ticks of its recorded tick
    p, by_tick = _ace_run(True)
    starts = sorted(t for t in by_tick if t - 15 not in by_tick)
    assert starts == [300, 550, 800, 1050, 1300, 4000], starts
    for s in starts:
        assert by_tick[s] == by_tick[s + 15] == by_tick[s + 30] == [A.TowerCommand(100, "flight_path", (1,))]
    st = p.stats()
    # 550 / 800 / 1300 on the pass (the decoy plane 99 is not the tower's); 1050: no plane in sight, recorded tick
    assert st["phase_locked"] == 3 and st["phase_fallback"] == 1, st
    assert st["actions"] == 19 and st["accepted"] == 19 and st["unplayed"] == 0 and st["refused"] == 0


def test_ace_phase_off_keeps_the_recorded_ticks() -> None:
    p, by_tick = _ace_run(False)
    assert sorted(t for t in by_tick if t - 15 not in by_tick) == [300, 590, 740, 1050, 1290, 4000]
    assert p.stats()["phase_locked"] == p.stats()["phase_fallback"] == 0


def test_ace_burst_without_a_pass_in_its_window_fires_at_the_window_end() -> None:
    # the plane parked away from the reference point after the head: the later burst waits its window out
    eng = FakeEngine()

    def obs(t: int) -> Observation:
        o = eng.obs(t)
        tv = list(o.my_board.towers or ())
        if 100 in eng.towers:
            x = 100.0 + (t - 300) * (1.0 if t <= 300 else -0.2)  # flies right, then turns back for good
            tv.append(TowerView(id=101, type_name="Plane", x=x, y=60.0, p1=0, p2=0, kind="aircraft", targeting=None,
                                ability_ready=(), sell_value=None))
        return dataclasses.replace(o, my_board=dataclasses.replace(o.my_board, towers=tuple(tv)))

    ace = ordinal_ref(0)
    inputs = [_ta(10, A.PlaceTower("NinjaMonkey", 100.0, 100.0)), _ta(300, A.TowerCommand(ace, "flight_path", (1,))),
              _ta(600, A.TowerCommand(ace, "flight_path", (2,)))]
    p = ProReplayPlayer(inputs, 0, gd=GD)
    p.reset(INFO)
    fired = []
    for t in range(800):
        acts = tuple(p.act(obs(t)))
        fired += [t for a in acts if isinstance(a, A.TowerCommand)]
        eng.apply(t, acts)
    assert fired == [300, 720] and p.stats()["phase_fallback"] == 1
