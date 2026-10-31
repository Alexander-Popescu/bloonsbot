"""``bloonsim.players.pro.ProReplayPlayer`` on a planted record and a tiny fake engine: the recorded inputs at their
ticks, placement-ordinal refs resolved to the sim ids of accepted placements (from the results, else the own board),
unaffordable purchases deferred then bought, dropped after the cap (and the refs to them), the queue-full retry,
powers outside the match's loadout dropped, the counters."""

from __future__ import annotations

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
                 "dropped_by": {"cash": 1, "power": 1, "ref": 1}, "refused": 0, "refused_by": {}, "retried": 1,
                 "skipped": 1, "unplayed": 0}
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
    assert p.stats()["submitted"] == 3
