"""The scripted AI against a minimal fake referee (no engine, no bloons).  [WS7]

The referee validates every action the way the match would (cash, mask + overlap on the synthetic field,
21-combo upgrade rule, 5-slot send queue, power readiness) and feeds results back through Observations. It is a
test harness only: rounds, income and bananas follow simple fixed timings, so it checks the AI's bookkeeping
(budget, pending actions, queue estimate, refs, rush flow), not game behaviour.
"""

from __future__ import annotations

import math

import pytest

import ws7_helpers as h
from bloonsim.constants import DT
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower, SendBloons,
                                    SetTargeting, UpgradeTower)
from bloonsim.match.events import Event, EventKind
from bloonsim.players.scripted import ScriptedPlayer, load_strategy

ROUND_TICKS = 1800  # fake: 20 s in round, then 10 s between rounds
IN_ROUND_TICKS = 1200
FIRST_ROUND_TICK = 360


class FakeReferee:
    def __init__(self, player: ScriptedPlayer, towers, queue_slowdown: float = 1.25, leak_rounds=()):
        self.p = player
        self.k = h.knowledge()
        self.loadout = tuple(towers)
        self.tick = 0
        self.cash = 650.0
        self.income = 250.0
        self.towers: dict[int, dict] = {}
        self.next_id = 1
        self.queue: list[int] = []
        self.slow = queue_slowdown
        self.power_uses = {"TowerPower_Boost": 0, "BloonPower_Boost": 0, "TrackPower_RedHotSpikes": 0}
        self.power_elapsed = {"TowerPower_Boost": 15.0, "BloonPower_Boost": 15.0, "TrackPower_RedHotSpikes": 30.0}
        self.results = []
        self.events = []
        self.bananas: dict[int, dict] = {}
        self.leak_rounds = set(leak_rounds)
        self.collected = 0.0
        self.min_cash = 650.0
        self.max_queue = 0
        self.actions = 0

    # ---- clock ----
    def round_and_phase(self):
        if self.tick < FIRST_ROUND_TICK:
            return 0, "pre_game"
        r = 1 + (self.tick - FIRST_ROUND_TICK) // ROUND_TICKS
        into = (self.tick - FIRST_ROUND_TICK) % ROUND_TICKS
        return r, ("in_round" if into < IN_ROUND_TICKS else "between")

    def advance(self, n: int):
        for _ in range(n):
            self.tick += 1
            if self.tick % 360 == 0:
                self.cash += self.income
            for k in self.power_elapsed:
                self.power_elapsed[k] += DT
            r, _ = self.round_and_phase()
            into = (self.tick - FIRST_ROUND_TICK) % ROUND_TICKS
            if r >= 1 and into == 300:
                for t in self.towers.values():
                    if t["type"] == "BananaFarm":
                        for j in range(2):
                            bid = self.next_id
                            self.next_id += 1
                            self.bananas[bid] = {"x": t["x"] + 25.0 + 10 * j, "y": t["y"], "born": self.tick}
            if r in self.leak_rounds and into == 600:
                self.events.append(Event(EventKind.LIVES_LOST, tick=self.tick, player=0, side=0, data={"amount": 3}))
            for bid in [b for b, v in self.bananas.items() if self.tick - v["born"] > 15 * 60]:
                del self.bananas[bid]

    # ---- observation ----
    def observe(self):
        r, phase = self.round_and_phase()
        towers = [h.tower(i, t["type"], t["x"], t["y"], t["p1"], t["p2"], targeting=t["targeting"])
                  for i, t in self.towers.items()]
        cols = []
        for bid, b in self.bananas.items():
            age = self.tick - b["born"]
            drift = max(0.0, 30 - age) * 0.5  # moves for 30 ticks, then rests
            cols.append(h.collectable(bid, b["x"] + drift, b["y"], expires_in=15.0 - age * DT))
        pv = tuple(h.PowerView(name, 3 - self.power_uses[name], max(0.0, 30.0 - self.power_elapsed[name]))
                   for name in self.power_uses)
        o = h.obs(tick=self.tick, round_=r, phase=phase, cash=self.cash, income=self.income, towers=towers,
                  collectables=cols, power_views=pv, events=self.events, results=self.results)
        self.results, self.events = [], []
        return o

    # ---- referee ----
    def reject(self, a, reason):
        self.results.append(h.rejected(a, self.tick, reason))

    def ok(self, a, **info):
        self.results.append(h.accepted(a, self.tick, **info))

    def apply(self, a):
        self.actions += 1
        r, _ = self.round_and_phase()
        menu = {o.bloonset: o for o in h.send_menu(r)}
        if isinstance(a, PlaceTower):
            cost = self.k.tower_cost[a.tower]
            if a.tower not in self.loadout:
                return self.reject(a, RejectReason.NOT_IN_LOADOUT)
            if cost > self.cash:
                return self.reject(a, RejectReason.INSUFFICIENT_CASH)
            fp = h.FOOTPRINTS[a.tower]
            if not h.fake_allows(a.tower, a.x, a.y) or any(
                    h.fake_overlaps(fp, (a.x, a.y), h.FOOTPRINTS[t["type"]], (t["x"], t["y"]))
                    for t in self.towers.values()):
                return self.reject(a, RejectReason.INVALID_PLACEMENT)
            tid = self.next_id
            self.next_id += 1
            self.towers[tid] = {"type": a.tower, "x": a.x, "y": a.y, "p1": 0, "p2": 0, "spent": cost,
                                "targeting": "First"}
            self.cash -= cost
            return self.ok(a, tower_id=tid)
        if isinstance(a, UpgradeTower):
            t = self.towers.get(a.tower_id)
            if t is None:
                return self.reject(a, RejectReason.NO_SUCH_TOWER)
            tiers = [t["p1"], t["p2"]]
            if tiers[a.path] >= 4:
                return self.reject(a, RejectReason.MAX_TIER)
            tiers[a.path] += 1
            if min(tiers) > 2:
                return self.reject(a, RejectReason.ILLEGAL_CROSSPATH)
            cost = self.k.upgrade_prices[t["type"]][a.path][tiers[a.path] - 1]
            if cost > self.cash:
                return self.reject(a, RejectReason.INSUFFICIENT_CASH)
            self.cash -= cost
            t["spent"] += cost
            t["p1"], t["p2"] = tiers
            return self.ok(a)
        if isinstance(a, SellTower):
            t = self.towers.pop(a.tower_id, None)
            if t is None:
                return self.reject(a, RejectReason.NO_SUCH_TOWER)
            self.cash += 0.8 * t["spent"]
            return self.ok(a)
        if isinstance(a, SetTargeting):
            t = self.towers.get(a.tower_id)
            if t is None:
                return self.reject(a, RejectReason.NO_SUCH_TOWER)
            t["targeting"] = a.mode
            return self.ok(a)
        if isinstance(a, SendBloons):
            o = menu[a.bloonset]
            if not o.unlocked:
                return self.reject(a, RejectReason.SEND_LOCKED)
            cost = o.cost * (2.2 if a.camo else 1.0) * (1.8 if a.regrow else 1.0)
            if (a.camo and o.camo_cost is None) or (a.regrow and o.regrow_cost is None):
                return self.reject(a, RejectReason.MODIFIER_LOCKED)
            self.queue = [e for e in self.queue if e > self.tick]
            if len(self.queue) >= 5:
                return self.reject(a, RejectReason.QUEUE_FULL)
            if cost > self.cash + 1e-9:
                return self.reject(a, RejectReason.INSUFFICIENT_CASH)
            q, iv = h.SENDS[a.bloonset][:2]
            start = max([self.tick] + self.queue)
            self.queue.append(start + math.ceil((q + 1) * iv * self.slow / DT) + 1)
            self.max_queue = max(self.max_queue, len(self.queue))
            self.cash -= cost
            self.income = max(0.0, self.income + o.income_change)
            return self.ok(a, cost=cost)
        if isinstance(a, ActivatePower):
            if self.power_uses[a.power] >= 3:
                return self.reject(a, RejectReason.POWER_NO_USES)
            if self.power_elapsed[a.power] < 30.0:
                return self.reject(a, RejectReason.POWER_NOT_READY)
            if a.power == "TrackPower_RedHotSpikes" and not h.fake_on_path(a.x, a.y):
                return self.reject(a, RejectReason.POWER_INVALID_TARGET)
            self.power_uses[a.power] += 1
            self.power_elapsed[a.power] = 0.0
            return self.ok(a)
        if isinstance(a, CollectAt):
            got = [b for b, v in self.bananas.items()
                   if math.hypot(v["x"] + max(0.0, 30 - (self.tick - v["born"])) * 0.5 - a.x, v["y"] - a.y) <= 50]
            for b in got:
                del self.bananas[b]
                self.cash += 60.0
                self.collected += 60.0
            return self.ok(a, collected=60.0 * len(got))
        return self.reject(a, RejectReason.UNSUPPORTED)

    def run(self, rounds: int, period: int = 6):
        end = FIRST_ROUND_TICK + rounds * ROUND_TICKS
        while self.tick < end:
            for a in self.p.act(self.observe()):
                self.apply(a)
                self.min_cash = min(self.min_cash, self.cash)
            self.advance(period)


@pytest.mark.parametrize("strategy,towers", [("meta", ("Bloonchipper", "BananaFarm", "MonkeyApprentice")),
                                             ("easy", ("DartMonkey", "TackTower", "BananaFarm"))])
def test_preset_plays_32_fake_rounds_cleanly(strategy, towers):
    p = ScriptedPlayer(load_strategy(strategy), knowledge=h.knowledge())
    p.reset(h.match_info(towers))
    ref = FakeReferee(p, towers, leak_rounds=(6, 14, 23))
    ref.run(32)
    s = p.stats
    assert s["issued"] == ref.actions and s["accepted"] + s["rejected"] >= ref.actions - 10
    assert s["rejected"] / max(1, s["issued"]) < 0.01, s
    assert ref.min_cash >= -1e-6  # the AI never spends money it does not have
    assert ref.max_queue <= 5
    assert ref.collected > 0  # bananas are collected
    kinds = s["by_kind"]
    assert kinds.get("send", 0) > 50 and kinds.get("place", 0) >= 5 and kinds.get("upgrade", 0) >= 15
    assert kinds.get("power", 0) >= 1  # boosts / spikes on the injected leaks
    farms = [t for t in ref.towers.values() if t["type"] == "BananaFarm"]
    assert farms
    skipped = [m for m in p.log if "skipped" in m]
    assert not skipped, skipped


def test_meta_fake_match_hits_build_milestones_and_rushes():
    towers = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    p = ScriptedPlayer(load_strategy("meta"), knowledge=h.knowledge())
    p.reset(h.match_info(towers))
    ref = FakeReferee(p, towers)
    ref.run(14)
    chips = sorted((t["p1"], t["p2"]) for t in ref.towers.values() if t["type"] == "Bloonchipper")
    assert chips and chips[-1] >= (2, 1)  # lead (2/x) and camo (x/1) before round 13
    wiz = [(t["p1"], t["p2"]) for t in ref.towers.values() if t["type"] == "MonkeyApprentice"]
    assert wiz and wiz[0][1] >= 2  # Monkey Sense (camo) by round 11
    assert len(wiz) >= 4 and all(w >= (1, 1) for w in wiz)  # Fireball + Intense Magic wizards vs grouped sends
    ref.run(16)
    chips = sorted((t["p1"], t["p2"]) for t in ref.towers.values() if t["type"] == "Bloonchipper")
    assert chips[-1][0] >= 3  # Super Wide Funnel (MOAB answer) before the round-18 MOAB
    r13 = p._rush_state[0]
    assert r13.phase in ("firing", "done") and r13.fired_at is not None
    assert p.stats["by_kind"].get("send", 0) > 0
