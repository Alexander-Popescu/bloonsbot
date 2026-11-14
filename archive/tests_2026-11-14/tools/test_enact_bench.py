"""``tools/enact_bench.py`` (the enactment bench) on fakes: nothing launches, nothing reaches a game.

The schedule from a loadout and the ``--kinds`` filter; the bench core on a fake world (a scripted actuator whose
actions change the fake Observation the way memory would show them); the command on the practice navigator's fake
game (``tests/live/practice_fakes.py``): launch -> enter -> the bench -> leave -> quit, ``bench.json`` /
``bench.md`` written; an action whose verification never comes is failed and the bench goes on; the quit path runs
when an action or the whole bench raises. The last tests run the real chain (guard, calibration, ``ScreenActuator``)
on the planted offline Training trace of ``tests/live/test_run.py`` (game data needed).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "enact_bench.py"
_spec = importlib.util.spec_from_file_location("_t_enact_bench", _TOOL)
EB = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = EB  # the tool's dataclasses look their module up
_spec.loader.exec_module(EB)

_LIVE_TESTS = str(Path(__file__).resolve().parents[1] / "live")
if _LIVE_TESTS not in sys.path:
    sys.path.insert(0, _LIVE_TESTS)
from practice_fakes import HUD, MM, Clock, FakeGame, FakeTrace, Log, leave_route, practice_route, world  # noqa: E402

from bloonsim.live import practice as PR  # noqa: E402
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SellTower, SetTargeting,  # noqa: E402
                                    UpgradeTower, UseAbility)

LOADOUT = ("BananaFarm", "GlueGunner", "BombTower")
SENDS = {0: "RedGroup1", 1: "PinkGroup1"}


def _td(cost, prices, targeting):
    return SimpleNamespace(base_cost=cost, upgrade_prices=prices, targeting_mode=targeting, available_target_modes=())


GD = SimpleNamespace(
    rules=SimpleNamespace(price_modifier=1.0),
    towers={"BananaFarm": _td(1100.0, ((400.0, 1500.0), (250.0, 3500.0)), None),
            "GlueGunner": _td(325.0, ((150.0, 300.0), (120.0, 600.0)), "First"),
            "BombTower": _td(550.0, ((200.0, 300.0), (300.0, 400.0)), "First")},
    powers={"TowerPower_Boost": SimpleNamespace(placement_mode="InstantUse")})


# ------------------------------------------------------------------------------------------------------------------
# the schedule
# ------------------------------------------------------------------------------------------------------------------
PLANNED = ["place", "target", "upgrade", "power", "place", "place", "collect", "sell", "upgrade"] + [
    "boost"] * 4 + ["send"] * 2 + ["toggle"] * 2 + ["ability"]


def test_schedule_from_a_loadout_in_the_scripted_order():
    """bench_2: the farm-first serial cash waits starved the defence (round 5, lives 0, 15 rows never ran). The
    defence head (the cheapest popping tower, its targeting, its path-1 upgrade) leads, then the power, the farm,
    the other towers; then (bench_3: the +70 / +700 waits ran out the match before them) the collect fallback slot
    and the sell, then the second upgrade, the boosts, the sends."""
    items = EB.build_schedule(LOADOUT, offers=list(EB.INCOME_BOOSTS_BUILTIN), send_sets=SENDS, gd=GD)
    assert [i.kind for i in items] == PLANNED
    glue = next(k for k, i in enumerate(items) if i.params.get("tower") == "GlueGunner")
    assert [i.kind for i in items[glue + 1:glue + 3]] == ["collect", "sell"]
    assert glue + 2 < min(k for k, i in enumerate(items) if i.kind == "boost" and i.params["cost"] >= 1000.0)
    assert [i.params["tower"] for i in items if i.kind == "place"] == ["BombTower", "BananaFarm", "GlueGunner"]
    assert [i.defence for i in items[:4]] == [True, True, True, False] and not any(i.defence for i in items[4:])
    assert [i.params["path"] for i in items if i.kind == "upgrade"] == [0, 1]
    # without game data the same order (the first popping tower of the loadout)
    assert EB.build_schedule(LOADOUT, offers=list(EB.INCOME_BOOSTS_BUILTIN), send_sets=SENDS) == items
    boosts = [i.params for i in items if i.kind == "boost"]
    assert [(b["index"], b["cost"], b["boost"]) for b in boosts] == [(0, 50.0, 2.0), (1, 300.0, 15.0),
                                                                     (2, 1000.0, 70.0), (3, 7500.0, 700.0)]
    sends = [i.params for i in items if i.kind == "send"]
    assert sends == [{"bloonset": "RedGroup1", "page": 0}, {"bloonset": "PinkGroup1", "page": 1}]
    assert [i.params["key"] for i in items if i.kind == "toggle"] == ["camo", "regrow"]
    # the real send panel's pages (layout.send_page_table): page 0 starts with RedGroup1, page 1 with PinkGroup1
    assert EB.send_sets_by_page()[0] == "RedGroup1" and EB.send_sets_by_page()[1] == "PinkGroup1"
    # the panel's offers: the data file when present, else the built-in copy (same numbers)
    offers, _src = EB.income_boost_offers()
    assert [(o["cost"], o["boost"]) for o in offers] == [(50.0, 2.0), (300.0, 15.0), (1000.0, 70.0), (7500.0, 700.0)]


def test_defence_head_is_the_cheapest_popping_tower():
    gd = SimpleNamespace(rules=GD.rules, powers=GD.powers,
                         towers={**GD.towers, "DartMonkey": _td(200.0, ((90.0,), (100.0,)), "First")})
    lo = ("BananaFarm", "BombTower", "GlueGunner", "DartMonkey")
    assert EB.defence_tower(lo, gd) == "DartMonkey" and EB.defence_tower(lo) == "BombTower"
    assert EB.defence_tower(("BananaFarm", "GlueGunner")) is None
    items = EB.build_schedule(lo, kinds=("place",), offers=[], send_sets=SENDS, gd=gd)
    assert [i.params["tower"] for i in items] == ["DartMonkey", "BananaFarm", "BombTower", "GlueGunner"]
    # no popping tower: the placements first (farm first), then the rest of the order
    items = EB.build_schedule(("GlueGunner", "BananaFarm"), kinds=("place", "power", "target", "upgrade"),
                              offers=[], send_sets=SENDS, gd=gd)
    assert [(i.kind, i.params.get("tower")) for i in items] == [
        ("place", "BananaFarm"), ("place", "GlueGunner"), ("target", None), ("upgrade", None), ("power", None),
        ("upgrade", None)]
    assert not any(i.defence for i in items)


def test_kinds_filter_keeps_the_order_and_refuses_unknown_kinds():
    items = EB.build_schedule(("DartMonkey",), kinds=("target", "place", "sell"), offers=[], send_sets=SENDS)
    assert [i.kind for i in items] == ["place", "target", "sell"]
    with pytest.raises(ValueError, match="unknown kinds"):
        EB.build_schedule(LOADOUT, kinds=("place", "fly"), offers=[], send_sets=SENDS)
    import argparse

    assert EB.parse_kinds("place, boost") == ("place", "boost")
    with pytest.raises(argparse.ArgumentTypeError):
        EB.parse_kinds("place,teleport")


# ------------------------------------------------------------------------------------------------------------------
# a fake world: the Observation the scripted actuator changes as memory would show it
# ------------------------------------------------------------------------------------------------------------------
class FakeWorld:
    def __init__(self, cash=3000.0, income=100.0, banana_after=5, powers=(("TowerPower_Boost", 2, 0.0),),
                 cash_per_frame=0.0, lives=None, lives_plan=None):
        self.tick = 100
        self.cash, self.income = float(cash), float(income)
        self.towers: dict[int, SimpleNamespace] = {}
        self.next_id = 1
        self.powers = [list(p) for p in powers]
        self.bananas: list[EB.Pickup] = []
        self.banana_after = banana_after
        self._farm_frames = 0
        self.cash_per_frame = float(cash_per_frame)
        #: lives (None: the Observation has none); ``lives_plan``: frame -> lives from that frame on
        self.lives, self.lives_plan, self.frame = lives, dict(lives_plan or {}), 0

    def step(self):
        self.tick += 6
        self.frame += 1
        self.cash += self.cash_per_frame
        if self.frame in self.lives_plan:
            self.lives = self.lives_plan[self.frame]
        if any(t.type_name == "BananaFarm" for t in self.towers.values()):
            self._farm_frames += 1
            if self._farm_frames == self.banana_after and not self.bananas:
                self.bananas.append(EB.Pickup(0xBA7A, 60.0, 90.0, False, 0.5, 15.0))

    def obs(self):
        me = SimpleNamespace(cash=self.cash, income=self.income, loadout_towers=LOADOUT, lives=self.lives,
                             powers=tuple(SimpleNamespace(power=p, uses_left=u, ready_in=r) for p, u, r in self.powers))
        towers = tuple(SimpleNamespace(**vars(t)) for t in self.towers.values())
        return SimpleNamespace(tick=self.tick, round=3, player=0, me=me, my_board=SimpleNamespace(towers=towers),
                               events=())

    def pickups(self):
        return EB.PickupRead(tuple(self.bananas), 0)

    # the effects of a landed action; returns the memory evidence
    def apply(self, a):
        if isinstance(a, PlaceTower):
            tid = self.next_id
            self.next_id += 1
            cost = GD.towers[a.tower].base_cost
            self.cash -= cost
            self.towers[tid] = SimpleNamespace(id=tid, type_name=a.tower, x=a.x, y=a.y, p1=0, p2=0,
                                               targeting="First" if GD.towers[a.tower].targeting_mode else None,
                                               ability_ready=None, sell_value=int(cost * 0.7))
            return {"event": "tower_placed", "tower_id": tid, "type": a.tower, "x": a.x, "y": a.y, "cost": cost}
        if isinstance(a, UpgradeTower):
            t = self.towers[a.tower_id]
            tier = (t.p1, t.p2)[a.path]
            self.cash -= GD.towers[t.type_name].upgrade_prices[a.path][tier]
            if a.path == 0:
                t.p1 += 1
            else:
                t.p2 += 1
            return {"event": "tower_upgraded", "tower_id": a.tower_id, "path": a.path, "tier": tier + 1}
        if isinstance(a, SellTower):
            t = self.towers.pop(a.tower_id)
            self.cash += t.sell_value
            return {"event": "tower_sold", "tower_id": a.tower_id, "value": t.sell_value}
        if isinstance(a, CollectAt):
            b = self.bananas.pop(0)
            c0 = self.cash
            self.cash += 25.0
            return {"pickup_ptr": f"{b.ptr:#x}", "record": "gone", "cursor_pulls": 1, "cash_before": c0,
                    "cash_after": self.cash}
        if isinstance(a, EB.IncomeBoost):
            i0, c0 = self.income, self.cash
            self.income += a.boost
            self.cash -= a.cost
            return {"income_before": i0, "income_after": self.income, "cash_before": c0, "cash_after": self.cash}
        if isinstance(a, ActivatePower):
            self.powers[0][1] -= 1
            return {"event": "power_activated", "power": a.power}
        if isinstance(a, SetTargeting):
            self.towers[a.tower_id].targeting = a.mode
            return {"event": "targeting_changed", "tower_id": a.tower_id, "mode": a.mode}
        raise AssertionError(f"no effect for {a!r}")


KIND_OF = {PlaceTower: "place", UpgradeTower: "upgrade", SellTower: "sell", CollectAt: "collect",
           EB.IncomeBoost: "boost", ActivatePower: "power", SetTargeting: "target", UseAbility: "ability",
           EB.Deselect: "cleanup"}


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeFeed:
    """``RunFeed`` stand-in: 10 frames per second on the fake clock; ``done`` after ``frames`` frames (None: never)."""

    def __init__(self, w, clock, frames=None):
        self.w, self.clock, self.frames, self.n = w, clock, frames, 0
        self.ended = None

    @property
    def done(self):
        if self.frames is not None and self.n >= self.frames:
            self.ended = self.ended or f"no frame for 30 s (after {self.n} frames)"
            return True
        return False

    def step(self, timeout=5.0):
        self.clock.now += 0.1
        self.n += 1
        self.w.step()
        obs = self.w.obs()
        return SimpleNamespace(observation=obs, estimate=SimpleNamespace(observation=obs, snapshot=None),
                               t_capture_start=self.clock.now)


class _Inner:
    def click(self, x, y, button="left"):
        pass

    def move(self, x, y):
        pass

    def key(self, name):
        pass


class ScriptedActuator:
    """``ScreenActuator`` stand-in: ``script[kind]`` = "land" (default: the effect one frame later), "verify_failed"
    (a "verify failed" row after 10 frames), "never" (no row ever), "raise" (``submit`` raises); UseAbility is
    refused at submit as the tablet layout's pending ability button is."""

    def __init__(self, w, clock, rec, script=None, dry_run=False):
        self.w, self.clock, self.rec, self.script, self.dry_run = w, clock, rec, dict(script or {}), dry_run
        self.rows, self.seq, self.pending, self.submitted, self.closed = [], 0, [], [], False

    def submit(self, action, *, decision, tick, early):
        kind = KIND_OF[type(action)]
        self.submitted.append(action)
        how = self.script.get(kind, "land")
        if how == "raise":
            raise RuntimeError(f"scripted {kind} error")
        if isinstance(action, UseAbility):
            self.rows.append({"seq": None, "ok": False, "plan_error": False, "rejected": None, "dry_run": self.dry_run,
                              "t_submit": self.clock(), "effect": None,
                              "reason": "pending: layout 'tablet': button 'ability' is pending (not measured yet)"})
            return None
        self.seq += 1
        t = SimpleNamespace(seq=self.seq, action=action, done=threading.Event(), t0=self.clock(), frames=0, how=how)
        self.rec.click(100.0 + self.seq, 600.0)  # the clicks the gesture sends (window points: no window offset)
        self.pending.append(t)
        return t

    def observe(self, st):
        for t in list(self.pending):
            t.frames += 1
            row = {"seq": t.seq, "t_submit": t.t0, "t_first_input": t.t0 + 0.01, "plan_error": False,
                   "rejected": None, "dry_run": self.dry_run, "attempts": 1, "t_last_input": t.t0 + 0.01}
            if self.dry_run:
                row.update(ok=True, reason="", effect=None, verify_source_t=None, t_verified=None, verify_tick=None)
            elif isinstance(t.action, EB.Deselect):
                row.update(ok=True, reason="no memory predicate (not verified)", effect=None, verify_source_t=None,
                           t_verified=None, verify_tick=None)
            elif t.how == "land":
                row.update(ok=True, reason="", effect=self.w.apply(t.action), verify_source_t=st.t_capture_start,
                           t_verified=st.t_capture_start + 0.002, verify_tick=st.observation.tick)
            elif t.how == "verify_failed" and t.frames >= 10:
                row.update(ok=False, reason="verify failed: scripted", effect=None, verify_source_t=None,
                           t_verified=None, verify_tick=None)
            elif t.how == "unaffordable_once":  # the --ui panel's cash refusal (after input), then it lands
                self.script[KIND_OF[type(t.action)]] = "land"
                row.update(ok=False, reason="ui: upgrade path 1 unaffordable: cash 150 < 200 (box "
                           "upgrade_box_red_greyscale): widget FirstUpgrade disabled (the panel shows unaffordable) "
                           "in the panel; Escape pressed", effect=None, verify_source_t=None, t_verified=None,
                           verify_tick=None)
            else:
                continue
            self.pending.remove(t)
            t.done.set()
            self.rows.append(row)
        return []

    def idle(self):
        return not self.pending

    def disarm(self, why):
        pass

    def close(self):
        self.closed = True


def make_bench(w, *, script=None, dry_run=False, loadout=LOADOUT, kinds=EB.KINDS, screen=None, frames=None,
               ui=False, **cfg):
    clock = FakeClock()
    rec = EB.InputRecorder(_Inner(), None, clock)
    act = ScriptedActuator(w, clock, rec, script, dry_run)
    cfg.setdefault("ticket_timeout_s", 2.0)
    sched = EB.build_schedule(loadout, kinds, offers=list(EB.INCOME_BOOSTS_BUILTIN), send_sets=SENDS, gd=GD)
    bench = EB.Bench(sched, act, gd=GD, slot=0, clock=clock, spot=lambda obs, t: (40.0 + 25.0 * len(w.towers), 120.0),
                     pickups=lambda st: w.pickups(), screen=screen, recorder=rec, cfg=EB.BenchConfig(**cfg), ui=ui)
    return bench, FakeFeed(w, clock, frames), act


def verdicts(rows):
    return [(r["kind"], r["verdict"]) for r in rows if r["kind"] != "cleanup"]


#: the planned order; the banana (5 frames after the farm) is collected in its own slot right after the glue (the +2
#: button runs inside that wait), then the sell, before the second upgrade and the slow boosts
EXPECTED = ([("place", "landed"), ("target", "landed"), ("upgrade", "landed"), ("power", "landed")]
            + [("place", "landed")] * 2 + [("boost", "landed"), ("collect", "landed"), ("sell", "landed")]
            + [("upgrade", "landed"), ("boost", "landed")] + [("boost", "unavailable")] * 2
            + [("send", "unavailable")] * 2 + [("toggle", "unavailable")] * 2 + [("ability", "skipped")])


def test_bench_core_runs_every_kind_and_judges_by_memory():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, screen=lambda: PR.ScreenRead("UNKNOWN", HUD))
    rows = bench.run(feed)
    assert verdicts(rows) == EXPECTED, rows
    assert bench.ended == "schedule done"
    assert [r["n"] for r in rows] == list(range(1, len(rows) + 1))
    by = {r["item"]: r for r in rows}
    bomb = by["PlaceTower BombTower"]
    assert bomb["evidence"]["event"] == "tower_placed" and bomb["field"].startswith("event tower_placed")
    assert bomb["clicks"] == [{"t": bomb["clicks"][0]["t"], "kind": "click", "x": 101.0, "y": 600.0}]
    assert bomb["t_submit"] <= bomb["t_first_input"] <= bomb["t_effect"]
    assert bench.placed == [(1, "BombTower"), (2, "BananaFarm"), (3, "GlueGunner")]
    # the defence head (the bomb) is retargeted and upgraded on both paths, the last tower (the glue gunner) sold
    assert by["UpgradeTower path 1 on the first tower"]["target"].startswith("BombTower #1 path 1")
    assert by["UpgradeTower path 2 on the first tower"]["target"].startswith("BombTower #1 path 2")
    assert by["SellTower on the last tower"]["evidence"] == {"event": "tower_sold", "tower_id": 3, "value": 227}
    assert by["SetTargeting next mode on the first tower that targets"]["target"] == "BombTower #1 First -> Last"
    col = by["CollectAt the first banana of our field"]
    assert col["target"].startswith("banana 0xba7a")
    assert col["during"] is None and by["IncomeBoost +2 for $50 (income_boost:0)"]["during"] == col["item"]
    # cash 3000 - 1975 (towers) - 500 (upgrades) - 350 (+2, +15) + 25 (banana) + 227 (sale) = 427 < 1000
    b70 = by["IncomeBoost +70 for $1000 (income_boost:2)"]
    assert b70["reason"].startswith("cash 427") and "waited 30 s" in b70["reason"]
    assert all("unavailable in practice" in r["reason"] for r in rows if r["kind"] in ("send", "toggle"))
    assert "CIncomeBoostScreen_Tablet" in by["SendBloons RedGroup1 (send panel page 0)"]["reason"]
    assert by["UseAbility on the first tower with an ability"]["reason"] == "no own tower with an ability"
    assert w.income == 117.0 and act.closed is False
    assert bench.planned_order()[0] == "1. PlaceTower BombTower [defence head]"
    assert bench.planned_order()[-1].startswith("lives guard") and bench.guards == 0  # no lives in this world


def test_collect_and_a_cheap_boost_run_inside_a_cash_wait():
    """The cash wait is a loop: while the Glue Gunner waits for 325, the +2 button (affordable at once), the banana
    (5 frames after the farm) and the +15 button run; the +70 button only in its own slot."""
    w = FakeWorld(cash=1700.0, cash_per_frame=5.0)
    bench, feed, act = make_bench(w, kinds=("place", "boost", "collect"))
    rows = bench.run(feed)
    assert [(r["kind"], r["item"].split(" (")[0]) for r in rows] == [
        ("place", "PlaceTower BombTower"), ("place", "PlaceTower BananaFarm"), ("boost", "IncomeBoost +2 for $50"),
        ("collect", "CollectAt the first banana of our field"), ("boost", "IncomeBoost +15 for $300"),
        ("place", "PlaceTower GlueGunner"), ("boost", "IncomeBoost +70 for $1000"),
        ("boost", "IncomeBoost +700 for $7500")]
    assert [r["verdict"] for r in rows] == ["landed"] * 7 + ["unavailable"]
    glue = rows[5]
    assert all(r["during"] == "PlaceTower GlueGunner" for r in rows[2:5]) and glue["during"] is None
    # the collect fired mid-wait: before the glue's input, well inside its 120 s window
    assert rows[3]["t_effect"] < glue["t_submit"] and rows[3]["t_submit"] - rows[1]["t_effect"] < 1.0
    assert rows[6]["during"] is None and rows[7]["reason"].startswith("cash")


def _cash_at_submit(act, w):
    seen = []
    inner = act.submit

    def submit(action, **kw):
        seen.append((type(action).__name__, w.cash))
        return inner(action, **kw)

    act.submit = submit
    return seen


def test_ui_mode_waits_for_the_cash_before_an_upgrade():
    """bench_ui_3 row 3 on the ``--ui`` path: the upgrade is submitted only once the frame's memory cash covers the
    price (the layout path's cash wait, ``Bench.resolve``), the cash rising 2 per frame from 50 after the placement."""
    w = FakeWorld(cash=600.0, cash_per_frame=2.0)
    bench, feed, act = make_bench(w, loadout=("BombTower",), kinds=("place", "upgrade"), ui=True)
    seen = _cash_at_submit(act, w)
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "landed"), ("upgrade", "landed"), ("upgrade", "landed")], rows
    assert [k for k, _c in seen] == ["PlaceTower", "UpgradeTower", "UpgradeTower"]
    (_, c1), (_, c2) = seen[1], seen[2]
    assert 200.0 <= c1 < 204.0 and 300.0 <= c2 < 304.0, seen  # the price, not before
    assert rows[1]["target"] == "BombTower #1 path 1 -> tier 1" and rows[1]["waited_s"] >= 7.0
    assert rows[2]["waited_s"] >= 14.0 and rows[1]["cash_refusals"] == []
    assert (w.towers[1].p1, w.towers[1].p2) == (1, 1)


def test_a_cash_refusal_from_the_ui_panel_sends_the_item_back_to_its_cash_wait():
    """The ``--ui`` panel's ``... unaffordable ...`` after the memory said the cash covered the price: no verdict yet,
    the item waits again and lands on its next try; the row lists the refusal."""
    w = FakeWorld(cash=760.0, cash_per_frame=1.0)
    bench, feed, act = make_bench(w, loadout=("BombTower",), kinds=("place", "upgrade"), ui=True,
                                  script={"upgrade": "unaffordable_once"}, cash_wait_s=5.0)
    seen = _cash_at_submit(act, w)
    rows = bench.run(feed)
    assert verdicts(rows)[:2] == [("place", "landed"), ("upgrade", "landed")], rows
    assert [k for k, _c in seen][:3] == ["PlaceTower", "UpgradeTower", "UpgradeTower"]
    up = rows[1]
    assert len(up["cash_refusals"]) == 1 and "unaffordable: cash 150 < 200" in up["cash_refusals"][0]
    assert w.towers[1].p1 == 1
    # path 2 (300) never covered within its 5 s window: unavailable with the cash text, no refusal involved
    assert rows[2]["verdict"] == "unavailable" and rows[2]["reason"].startswith("cash ")


def test_cash_refusals_are_bounded_and_the_last_one_is_the_verdict():
    w = FakeWorld(cash=760.0)
    bench, feed, act = make_bench(w, loadout=("BombTower",), kinds=("place", "upgrade"), ui=True,
                                  script={"upgrade": "unaffordable_once"}, cash_wait_s=5.0)
    orig = act.observe

    def observe(st):  # the panel refuses every time
        out = orig(st)
        act.script["upgrade"] = "unaffordable_once"
        return out

    act.observe = observe
    rows = bench.run(feed)
    up = rows[1]
    assert up["kind"] == "upgrade" and up["verdict"] == "failed" and "unaffordable" in up["reason"], up
    assert len(up["cash_refusals"]) == EB.BenchConfig().cash_refusal_retries


def test_collect_waits_in_its_slot_when_no_wait_came_first():
    w = FakeWorld(cash=3000.0, banana_after=30)
    bench, feed, act = make_bench(w, kinds=("place", "collect", "sell"))
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "landed")] * 3 + [("collect", "landed"), ("sell", "landed")]
    assert rows[3]["during"] is None and rows[3]["waited_s"] > 1.0


def test_lives_guard_places_a_second_defence_at_most_twice():
    """Lives below 60 while rows remain: one more defence-head tower (the next spot) before going on; again only
    when the lives fell further; never a third."""
    w = FakeWorld(cash=600.0, cash_per_frame=5.0, lives=150, lives_plan={10: 55, 200: 40, 400: 30, 600: 20})
    bench, feed, act = make_bench(w, kinds=("place", "upgrade"))
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "landed"), ("defence", "landed"), ("upgrade", "landed"),
                              ("defence", "landed"), ("place", "landed"), ("place", "landed"), ("upgrade", "landed")]
    g1, g2 = rows[1], rows[3]
    assert g1["item"] == "PlaceTower BombTower (lives guard 1: lives 55 < 60)" and g1["target"] != rows[0]["target"]
    assert g2["item"].startswith("PlaceTower BombTower (lives guard 2: lives 40")
    assert g1["field"] == rows[0]["field"] and g1["evidence"]["type"] == "BombTower"
    assert bench.guards == 2 and [t for _, t in bench.guard_placed] == ["BombTower"] * 2
    # guard towers are not the schedule's: the upgrades stay on the first bomb
    assert bench.placed[0] == (1, "BombTower") and w.towers[1].p1 == 1 and w.towers[1].p2 == 1
    assert EB.counts(rows) == {"landed": 7}
    md = EB.render_md({"rows": rows, "t0": bench.t0, "planned_order": bench.planned_order()})
    assert "- planned order" in md and "lives guard: below 60 lives one more BombTower" in md
    assert "| defence |" in md


def test_ability_refused_by_the_pending_layout_button_is_unavailable():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, loadout=("GlueGunner",), kinds=("place", "ability"))
    w.towers[99] = SimpleNamespace(id=99, type_name="GlueGunner", x=1.0, y=1.0, p1=0, p2=0, targeting="First",
                                   ability_ready=((0, 0.0),), sell_value=1)
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "landed"), ("ability", "unavailable")]
    assert "button 'ability' is pending" in rows[1]["reason"]


def test_an_action_whose_verify_never_comes_is_failed_and_the_bench_goes_on():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, script={"upgrade": "never", "sell": "verify_failed"},
                                  kinds=("place", "upgrade", "sell", "power", "target"))
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "landed"), ("target", "landed"), ("upgrade", "failed"), ("power", "landed"),
                              ("place", "landed"), ("place", "landed"), ("sell", "failed"), ("upgrade", "failed")]
    up = rows[2]
    assert up["reason"] == "the actuator gave no result within 2 s" and up["evidence"] is None
    assert rows[6]["reason"] == "verify failed: scripted"
    # the failed sale changed nothing: the glue gunner (the last tower) is still the bench's and on the board
    assert bench.sold == set() and 3 in w.towers


def test_a_raising_action_is_failed_and_the_bench_goes_on():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, script={"place": "raise"}, kinds=("place", "upgrade", "power"))
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "failed"), ("upgrade", "skipped"), ("power", "landed"), ("place", "failed"),
                              ("place", "failed"), ("upgrade", "skipped")]
    assert rows[0]["reason"] == "error: submit raised RuntimeError: scripted place error"


def test_dry_run_rows_are_dry_run_and_the_dependent_items_skip():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, dry_run=True, kinds=("place", "upgrade", "sell", "boost"))
    rows = bench.run(feed)
    assert verdicts(rows)[:6] == [("place", "dry-run"), ("upgrade", "skipped"), ("place", "dry-run"),
                                  ("place", "dry-run"), ("sell", "skipped"), ("upgrade", "skipped")]
    # the boosts the cash covers (no effect in a dry run: the cash stays 3000), not the 7500 one
    assert verdicts(rows)[6:] == [("boost", "dry-run")] * 3 + [("boost", "unavailable")]


def test_the_feed_ending_leaves_the_rest_not_run():
    w = FakeWorld(cash=0.0, income=0.0)
    bench, feed, act = make_bench(w, kinds=("place", "target"), frames=20)
    rows = bench.run(feed)
    assert verdicts(rows) == [("place", "not run"), ("target", "not run"), ("place", "not run"), ("place", "not run")]
    assert "no frame for 30 s" in rows[0]["reason"] and bench.ended.startswith("no frame")


class QuietFeed(FakeFeed):
    """Frames until ``quiet_after`` frames, then only timeouts (the clock still moves) until ``frames``."""

    def __init__(self, w, clock, frames, quiet_after):
        super().__init__(w, clock, frames)
        self.quiet_after = quiet_after

    def step(self, timeout=5.0):
        if self.n >= self.quiet_after:
            self.clock.now += timeout
            self.n += 1
            raise TimeoutError
        return super().step(timeout)


def test_a_quiet_feed_still_ends_a_detached_verification_by_poll():
    """Detached verification (``live.actuate.ScreenActuator``): a window that passes without a frame is closed by
    ``poll``; the bench polls on a feed timeout and before calling the open item failed at the end."""
    w = FakeWorld(cash=3000.0)
    bench, _, act = make_bench(w, script={"place": "never"}, loadout=("BananaFarm",), kinds=("place",),
                               ticket_timeout_s=60.0)
    polls = []

    def poll():
        polls.append(act.clock())
        for t in list(act.pending):
            if act.clock() - t.t0 > 3.0:
                act.pending.remove(t)
                act.rows.append({"seq": t.seq, "t_submit": t.t0, "t_first_input": t.t0 + 0.01, "ok": False,
                                 "plan_error": False, "rejected": None, "dry_run": False, "effect": None,
                                 "reason": "verify failed: scripted window"})
        return []

    act.poll = poll
    rows = bench.run(QuietFeed(w, act.clock, frames=40, quiet_after=3))
    assert verdicts(rows) == [("place", "failed")]
    assert rows[0]["reason"] == "verify failed: scripted window" and polls


def test_a_tower_panel_left_open_is_closed_before_the_next_action():
    w = FakeWorld(cash=3000.0)
    panel = [HUD + (EB.TOWER_PANEL,)]

    def screen():
        return PR.ScreenRead("UNKNOWN", panel[0])

    bench, feed, act = make_bench(w, kinds=("place",), loadout=("GlueGunner",), screen=screen)

    def observe(st, inner=act.observe):
        if any(isinstance(t.action, EB.Deselect) for t in act.pending):
            panel[0] = HUD
        return inner(st)

    act.observe = observe
    rows = bench.run(feed)
    assert [r["kind"] for r in rows] == ["cleanup", "place"]
    assert isinstance(act.submitted[0], EB.Deselect) and isinstance(act.submitted[1], PlaceTower)
    assert rows[1]["verdict"] == "landed" and rows[1]["screen_before"] == list(HUD)


def test_collect_check_is_the_pickup_record_gone_or_expired():
    from bloonsim.screen.actuator import PlanError

    p = EB.BenchPlanner.__new__(EB.BenchPlanner)  # only memory_check / pickups are used
    reads = {"r": EB.PickupRead((EB.Pickup(7, 50.0, 50.0, False, 1.0, 15.0),), 0)}
    p.pickups = lambda est: reads["r"]
    obs = SimpleNamespace(tick=10, me=SimpleNamespace(cash=100.0, income=5.0))
    est = SimpleNamespace(observation=obs)
    with pytest.raises(PlanError, match="no banana within 20"):
        p.memory_check(CollectAt(150.0, 150.0), est)
    chk = p.memory_check(CollectAt(52.0, 49.0), est)
    later = SimpleNamespace(observation=SimpleNamespace(tick=12, me=SimpleNamespace(cash=125.0, income=5.0)))
    assert not chk(later)  # still there
    reads["r"] = EB.PickupRead((), 1)
    assert chk(later) and chk.effect()["record"] == "gone" and chk.effect()["cursor_pulls"] == 1
    # a pickup that ran out of time with no cursor pull is an expiry, not a collection
    reads["r"] = EB.PickupRead((EB.Pickup(7, 50.0, 50.0, False, 14.9, 15.0),), 0)
    chk = p.memory_check(CollectAt(50.0, 50.0), est)
    reads["r"] = EB.PickupRead((EB.Pickup(7, 50.0, 50.0, True, 15.0, 15.0),), 0)
    assert chk(later) and "expired" in chk.effect()["mismatch"]
    boost = p.memory_check(EB.IncomeBoost(1, 300.0, 15.0), est)
    assert not boost(SimpleNamespace(observation=SimpleNamespace(tick=12, me=SimpleNamespace(cash=90.0, income=5.0))))
    assert boost(SimpleNamespace(observation=SimpleNamespace(tick=12, me=SimpleNamespace(cash=-200.0, income=20.0))))
    assert boost.effect()["income_after"] == 20.0


@pytest.mark.needs_game_data
def test_bench1_row1_farm_spot_is_moved_off_the_side_rect_edge(gd):
    """bench_1 row 1 (game_data/live_sessions/bench_1): ``PlaceTower BananaFarm at (220, 300)`` on bloon_circles
    failed verify: the spot leaves 0.05 units to the side rect's edges for the 40 x 40 footprint and the click
    landed at (220.09, 300.35). The bench's planner (``MemoryActionPlanner.place_point`` through ``BenchPlanner``)
    clicks a point with a margin and its check names the asked spot."""
    from bloonsim.engine.placement import can_place
    from bloonsim.engine.state import SideState
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.geometry import sim_ui_geometry
    from bloonsim.screen.layout import sim_ui_layout

    side = SideState(index=0, map_name="bloon_circles", map_side="left")
    imp = SimpleNamespace(ms=SimpleNamespace(sides=[side, SideState(index=1, map_name="bloon_circles",
                                                                     map_side="right")]),
                          ctx=SimpleNamespace(config=SimpleNamespace(map_name="bloon_circles")))
    cal = Calibration(sim_ui_geometry(), sim_ui_layout(), "bloon_circles", "left")
    # the edge move alone (the placement jitter on top of it is random per click: tests/live/test_actuate.py)
    p = EB.BenchPlanner(cal, gd, ("BombTower", "BananaFarm", "GlueGunner", "DartMonkey"), (), importer=imp,
                        place_jitter=False)
    est = SimpleNamespace(observation=SimpleNamespace(player=0, tick=2187, me=SimpleNamespace(cash=1100.0),
                                                      events=()))
    steps = p.plan(PlaceTower("BananaFarm", 220.0, 300.0), est)
    x, y = p.place_point(PlaceTower("BananaFarm", 220.0, 300.0), est)
    assert (x, y) != (220.0, 300.0)
    assert [s.pt for s in steps if s.kind == "click"][-1] == p.field_pt(x, y)
    assert can_place(side, gd, "bloon_circles", "BananaFarm", x + 0.09, y + 0.35).ok
    chk = next(s.check for s in steps if s.kind == "verify")
    assert "moved from the edge spot 220.0,300.0" in chk.note
    ev = SimpleNamespace(kind="tower_placed", player=0, side=0, tick=2200,
                         data={"type": "BananaFarm", "x": x + 0.09, "y": y + 0.35, "tower_id": 61, "cost": 1100.0})
    assert chk(SimpleNamespace(observation=SimpleNamespace(tick=2210, events=[ev])))
    assert (chk.effect()["asked_x"], chk.effect()["asked_y"]) == (220.0, 300.0)


def test_read_pickups_from_task_records():
    vt_pick, vt_pull, vt_other = 1, 2, 3
    tasks = [{"vtable": vt_pick, "ptr": 0x10, "x": 10.0, "y": 20.0, "dead": 0, "elapsed": 1.0, "lifetime": 15.0,
              "owner_tower_id": 0},
             {"vtable": vt_pull, "ptr": 0x20, "x": 0.0, "y": 0.0, "dead": 0, "owner_tower_id": 0},
             {"vtable": vt_other, "ptr": 0x30, "x": 0.0, "y": 0.0, "dead": 0, "owner_tower_id": 5}]
    snap = SimpleNamespace(frame=lambda s: SimpleNamespace(tasks=tasks) if s == 0 else None)
    names = {vt_pick: "CCollectableTask", vt_pull: "CCollectCollectableTask", vt_other: "CProjectile"}
    r = EB.read_pickups(snap, 0, names, xy=lambda s, x, y: (x / 2.0, y / 2.0))
    assert r.pulls == 1 and r.pickups == (EB.Pickup(0x10, 5.0, 10.0, False, 1.0, 15.0),)
    assert EB.read_pickups(snap, 1, names) == EB.PickupRead()
    table = EB.ClassTable({vt_pick: "CCollectableTask"})  # no trace path: unknown vtables stay unknown
    assert EB.read_pickups(snap, 0, table).pulls == 0


def test_report_markdown_has_one_row_per_action():
    w = FakeWorld(cash=3000.0)
    bench, feed, act = make_bench(w, kinds=("place", "boost", "send"))
    rows = bench.run(feed)
    rep = {"session": "s1", "rows": rows, "t0": bench.t0, "income_boost_offers": list(EB.INCOME_BOOSTS_BUILTIN),
           "income_boost_source": "built-in"}
    md = EB.render_md(rep)
    table = [ln for ln in md.splitlines() if ln.startswith("| ") and "---" not in ln]
    assert len(table) == 1 + len(rows) + 1 + 4  # header + rows, the boost table's header + 4 buttons
    assert "| income_boost:3 | 7500 | 700 | 180 | unavailable |" in md
    assert "## Unavailable / skipped in this mode" in md


# ------------------------------------------------------------------------------------------------------------------
# the command on the fake game
# ------------------------------------------------------------------------------------------------------------------
class Recorded(PR.PracticeGame):
    order: list = []

    def enter_practice(self, loadout=PR.DEFAULT_LOADOUT):
        Recorded.order.append("enter")
        return super().enter_practice(loadout)

    def leave_match(self, **kw):
        Recorded.order.append("leave")
        return super().leave_match(**kw)

    def quit(self):
        if self.quit_how is None:
            Recorded.order.append("quit")
        return super().quit()


def _picker_clicks(loadout):
    picks = PR.loadout_picks(loadout)
    return len(picks) + max(p[1] for p in picks)


def factory_for(store, loadout=LOADOUT):
    def factory(nav_dir, **kw):
        Recorded.order.append("launch")
        store["kw"] = kw
        fake = FakeGame(practice_route(_picker_clicks(loadout)) + leave_route())
        g = Recorded(world(fake, Clock(), FakeTrace(fake, list(loadout) + ["DartMonkey"], place_after=999)), nav_dir,
                     Log(), echo=None)
        store["fake"], store["game"] = fake, g
        return g

    return factory


def fake_session(store, *, script=None, raise_after=None, interrupt=False):
    def session(a, game, out, report, *, opener=None, window_finder=None, on_row=None):
        if interrupt:
            raise KeyboardInterrupt
        w = FakeWorld(cash=3000.0)
        bench, feed, act = make_bench(w, script=script, loadout=a.loadout, kinds=a.kinds,
                                      screen=game.world.read_screen)
        bench.on_row = on_row
        report["bench"], report["mode"] = bench, "Training"
        store["act"] = act
        if raise_after is not None:
            inner = bench.tick

            def tick(st):
                if len(bench.rows) >= raise_after:
                    raise RuntimeError("the bench broke")
                inner(st)

            bench.tick = tick
        bench.run(feed)
        return 0

    return session


def _args(tmp_path, *extra):
    return ["--session-dir", str(tmp_path / "s"), "--quiet", *extra]


def test_command_launch_enter_bench_leave_quit_writes_the_report(tmp_path):
    Recorded.order = []
    store = {}
    lines = []
    rc = EB.main(_args(tmp_path, "--armed", "--loadout", ",".join(LOADOUT)), out=lines.append,
                 practice_game=factory_for(store), session=fake_session(store))
    assert rc == 0, lines
    assert Recorded.order == ["launch", "enter", "leave", "quit"] and store["fake"].quit_calls == 1
    assert store["fake"].cur["classes"] == MM  # left through SURRENDER? and the end screen to the menu
    sdir = tmp_path / "s"
    assert store["kw"]["trace_dir"] == str(sdir / "traces") and store["kw"]["stop_file"] == sdir / "traces" / "STOP"
    rep = json.loads((sdir / "bench.json").read_text())
    assert [(r["kind"], r["verdict"]) for r in rep["rows"]] == EXPECTED
    assert rep["armed"] is True and rep["loadout"] == list(LOADOUT) and rep["practice"]["left"] == "ok"
    assert rep["practice"]["quit"] == "term" and rep["ended"] == "schedule done"
    assert "CIncomeBoostScreen_Tablet" in rep["screen_at_start"]
    assert rep["counts"] == {"landed": 11, "unavailable": 6, "skipped": 1}
    md = (sdir / "bench.md").read_text()
    assert md.split("## Unavailable")[0].count("| landed |") == 11
    assert "PlaceTower" not in md.split("## Unavailable")[1].split("## Income")[0]
    summ = json.loads((sdir / "summary.json").read_text())
    assert summ["counts"] == rep["counts"] and summ["practice"]["entered"] is True


def test_command_kinds_filter(tmp_path):
    Recorded.order = []
    store = {}
    rc = EB.main(_args(tmp_path, "--armed", "--kinds", "target,place"), out=lambda s: None,
                 practice_game=factory_for(store), session=fake_session(store))
    assert rc == 0
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert [(r["kind"], r["verdict"]) for r in rep["rows"]] == [("place", "landed"), ("target", "landed")] + [
        ("place", "landed")] * 2
    assert rep["kinds"] == ["target", "place"]
    assert rep["planned_order"][:2] == ["1. PlaceTower BombTower [defence head]",
                                        "2. SetTargeting next mode on the first tower that targets [defence head]"]
    md = (tmp_path / "s" / "bench.md").read_text()
    assert "- planned order" in md and "  - 3. PlaceTower BananaFarm" in md


def test_command_a_verify_that_never_comes_is_recorded_failed(tmp_path):
    Recorded.order = []
    store = {}
    rc = EB.main(_args(tmp_path, "--armed", "--kinds", "place,collect,power"), out=lambda s: None,
                 practice_game=factory_for(store), session=fake_session(store, script={"collect": "never"}))
    assert rc == 0
    rows = json.loads((tmp_path / "s" / "bench.json").read_text())["rows"]
    assert [(r["kind"], r["verdict"]) for r in rows] == [("place", "landed"), ("power", "landed")] + [
        ("place", "landed")] * 2 + [("collect", "failed")]


@pytest.mark.parametrize("how", ["action", "bench", "interrupt"])
def test_the_quit_path_runs_when_the_bench_raises(tmp_path, how):
    Recorded.order = []
    store = {}
    kw = {"action": dict(script={"place": "raise"}), "bench": dict(raise_after=2),
          "interrupt": dict(interrupt=True)}[how]
    lines = []
    rc = EB.main(_args(tmp_path, "--armed", "--kinds", "place,power"), out=lines.append,
                 practice_game=factory_for(store), session=fake_session(store, **kw))
    assert store["fake"].quit_calls == 1 and Recorded.order[-1] == "quit"
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    if how == "interrupt":  # Ctrl-C / SIGTERM: straight to the quit, as live.run practice
        assert Recorded.order == ["launch", "enter", "quit"] and rep["practice"]["stop"] == "interrupted"
        return
    assert Recorded.order == ["launch", "enter", "leave", "quit"] and rep["practice"]["left"] == "ok"
    if how == "action":
        assert rc == 0
        assert [(r["kind"], r["verdict"]) for r in rep["rows"]] == [("place", "failed"), ("power", "landed")] + [
            ("place", "failed")] * 2
    else:
        assert rc == EB.EXIT_NAV and rep["error"] == "RuntimeError: the bench broke"
        assert [r["verdict"] for r in rep["rows"]] == ["landed", "landed", "not run", "not run"]
        assert any("the bench broke" in s for s in lines)


def test_command_refuses_a_present_stop_file_before_launching(tmp_path):
    Recorded.order = []
    (tmp_path / "s" / "traces").mkdir(parents=True)
    (tmp_path / "s" / "traces" / "STOP").write_text("")
    assert EB.main(_args(tmp_path, "--armed"), out=lambda s: None, practice_game=factory_for({}),
                   session=fake_session({})) == EB.EXIT_REFUSED
    assert Recorded.order == []
    with pytest.raises(SystemExit):
        EB.main(_args(tmp_path, "--kinds", "place,warp"), out=lambda s: None)


def test_navigation_stop_quits_and_writes_the_report(tmp_path):
    Recorded.order = []
    store = {}

    def factory(nav_dir, **kw):
        Recorded.order.append("launch")
        fake = FakeGame([{"state": "MAIN_MENU", "classes": MM, "detect": "MAIN_MENU",
                          "finds": {"lobby_screen/play_icon": (340.9, 387.7, 0.9)}},
                         {"state": "UNKNOWN", "classes": ("CSomethingNewScreen",)}])
        g = Recorded(world(fake, Clock(), FakeTrace(fake, list(LOADOUT), place_after=999)), nav_dir, Log(), echo=None)
        store["fake"] = fake
        return g

    def session(*a, **kw):
        raise AssertionError("the bench ran without a match")

    rc = EB.main(_args(tmp_path, "--armed"), out=lambda s: None, practice_game=factory, session=session)
    assert rc == EB.EXIT_NAV and Recorded.order == ["launch", "enter", "quit"] and store["fake"].quit_calls == 1
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep["practice"]["entered"] is False and "before the match" in rep["practice"]["stop"]


# ------------------------------------------------------------------------------------------------------------------
# the real chain on the planted offline Training trace (tests/live/test_run.py)
# ------------------------------------------------------------------------------------------------------------------
from test_run import WINDOW, FakeQuartz, _save_calib, _training_opener, training  # noqa: E402,F401


@pytest.mark.needs_game_data
@pytest.mark.parametrize("armed", [False, True], ids=["dry_run", "armed"])
def test_real_chain_on_the_planted_training_trace(monkeypatch, gd, training, tmp_path, armed):
    """The guard (offline Training), the calibration (``{map}`` filled), the backend (armed: the fake in-process
    ring, after the guard), ``ScreenActuator`` + ``BenchPlanner``, the bench on the trace's frames, leave, quit.
    The trace is a recording: nothing the bench does changes it, so an armed action cannot land."""
    import bloonsim.live.run as R

    FakeQuartz.made, FakeQuartz.order = [], []
    monkeypatch.setattr(R, "InProcBackend", FakeQuartz)
    _save_calib(tmp_path / "calib_park.json")
    Recorded.order = []
    store = {}
    lines = []
    loadout = ("BananaFarm",)
    rc = EB.main(_args(tmp_path, "--armed" if armed else "--dry-run", "--calib", str(tmp_path / "calib_{map}.json"),
                       "--loadout", ",".join(loadout), "--kinds", "place,boost,send,power", "--cash-wait-s", "0.5",
                       "--boost-wait-s", "0.2", "--power-wait-s", "0.2", "--idle-s", "1", "--verify-bound", "1"),
                 opener=_training_opener(gd, training, []), out=lines.append, window_finder=lambda: dict(WINDOW),
                 practice_game=factory_for(store, loadout))
    assert rc == 0, lines
    # the trace's frames last a few seconds: one 1 s detached window for every kind (live's: placements 3 s)
    rep0 = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep0["verify_bounds"] == {"SendBloons": 1.0, "PlaceTower": 1.0, "*": 1.0}
    assert Recorded.order == ["launch", "enter", "leave", "quit"]
    assert FakeQuartz.made == ([True] if armed else [])
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep["guard"]["ok"] and rep["mode"] == "Training" and rep["map"] == "park"
    assert rep["calibration"] == str(tmp_path / "calib_park.json") and rep["calibration_problems"] == []
    kinds = [r["kind"] for r in rep["rows"]]
    # a farm only: no defence head; the cheap boosts may run inside a cash wait (rows in finishing order)
    assert sorted(kinds) == sorted(["place", "power"] + ["boost"] * 4 + ["send"] * 2), rep["rows"]
    inside = [r["item"] for r in rep["rows"] if r["during"] is not None]
    planned = [s.split(". ", 1)[1].split(" [")[0] for s in rep["planned_order"] if s[0].isdigit()]
    assert [r["item"] for r in rep["rows"] if r["during"] is None] == [s for s in planned if s not in inside]
    assert all("+2 " in s or "+15 " in s for s in inside), inside
    place = rep["rows"][0]
    allowed = {"unavailable", "not run"} | ({"failed"} if armed else {"dry-run"})
    assert place["verdict"] in allowed, place
    assert all(r["verdict"] == "unavailable" and "unavailable in practice" in r["reason"]
               for r in rep["rows"] if r["kind"] == "send")
    if armed and place["verdict"] == "failed":  # clicked through the fake ring in window points, never verified
        assert place["clicks"] and place["reason"].startswith("verify failed")
    assert (tmp_path / "s" / "act.jsonl").exists() or not any(r["action"] for r in rep["rows"])


def _ui_factory(store):
    """A PracticeGame on the REAL main-menu ui tree record (bench_ui_0): no capture path may run."""
    import test_navigator2 as N2T

    from bloonsim.live.ui_tree import RecordTree

    def no_capture(*a, **k):
        raise AssertionError("a capture on the --ui path")

    def factory(nav_dir, **kw):
        clock = N2T.Clock()
        tree, inp = RecordTree.load(N2T.REAL_MENU), N2T.Input()
        proc = FakeGame([{"state": "MAIN_MENU", "classes": MM}])
        w = world(proc, clock, FakeTrace(proc, ["BananaFarm"], place_after=999))
        w.grab = no_capture
        g = PR.PracticeGame(w, nav_dir, Log(), echo=None)
        for name in ("grab", "save", "keep", "find", "main_menu"):
            setattr(g.nav, name, no_capture)
        g.ui_tree, g.ui_input = tree, inp
        store.update(tree=tree, inp=inp, proc=proc, game=g)
        return g

    return factory


def test_ui_bench_dry_run_on_the_real_main_menu_stops_before_the_match(tmp_path):
    """``--ui --dry-run`` on the real main-menu record of bench_ui_0 (the walker published no button there): the
    navigation stops on the main menu with the dump, no input, no window lookup, the game quit, the report says so
    (the run that looped Escape -> quit prompt -> Escape for a minute)."""
    store = {}

    def no_window():
        raise AssertionError("--ui never lists windows")

    lines = []
    rc = EB.main(_args(tmp_path, "--dry-run", "--ui", "--loadout", "BananaFarm"), out=lines.append,
                 window_finder=no_window, practice_game=_ui_factory(store),
                 session=lambda *a, **k: pytest.fail("no bench without a match"))
    assert rc == EB.EXIT_NAV, lines
    assert store["inp"].clicks == [] and store["proc"].inputs == [] and store["proc"].quit_calls == 1
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep["practice"]["entered"] is False and "no button-like widget" in rep["practice"]["stop"]
    assert rep["ended"] == "navigation stopped" and rep["practice"]["quit"] == "term"


def test_ui_observe_writes_the_real_records_and_quits(tmp_path):
    store = {}
    lines = []
    rc = EB.main(_args(tmp_path, "--ui", "--observe"), out=lines.append, practice_game=_ui_factory(store),
                 session=lambda *a, **k: pytest.fail("observe runs no bench"))
    assert rc == EB.EXIT_NAV, lines  # the real main menu has no button: the walk stops after its record
    rec = tmp_path / "s" / "ui" / "CMainMenuScreen.json"
    assert json.loads(rec.read_text())["real"] is True
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep["ended"] == "observe" and rep["observe"]["ok"] is False and str(rec) in rep["observe"]["records"]
    assert store["inp"].clicks == [] and store["proc"].quit_calls == 1
    assert rep["observe"]["route"] == "training"
    assert [r["args"] for r in store["game"].log.kinds("nav_goal")] == [["training"]]
    with pytest.raises(SystemExit):
        EB.main(_args(tmp_path, "--observe"), out=lambda s: None)  # --observe needs --ui
    with pytest.raises(SystemExit):
        EB.main(_args(tmp_path, "--ui", "--observe", "--armed"), out=lambda s: None)  # read-only


def test_ui_observe_route_arena_walks_the_arena_route_and_quits(tmp_path):
    """``--observe-route arena``: the navigator walks the arena route (on the real bench_ui_0 main menu it stops
    after the menu's record, before any click); the report names the route; the game is quit."""
    store = {}
    lines = []
    rc = EB.main(_args(tmp_path, "--ui", "--observe", "--observe-route", "arena"), out=lines.append,
                 practice_game=_ui_factory(store), session=lambda *a, **k: pytest.fail("observe runs no bench"))
    assert rc == EB.EXIT_NAV, lines
    rep = json.loads((tmp_path / "s" / "bench.json").read_text())
    assert rep["observe"]["route"] == "arena" and rep["ended"] == "observe"
    assert str(tmp_path / "s" / "ui" / "CMainMenuScreen.json") in rep["observe"]["records"]
    log = store["game"].log
    assert [r["route"] for r in log.kinds("bench_observe")] == ["arena"]
    assert [r["args"] for r in log.kinds("nav_goal")] == [["arena"]]  # the navigator walked the arena route
    assert store["inp"].clicks == [] and store["proc"].quit_calls == 1
    with pytest.raises(SystemExit):
        EB.main(_args(tmp_path, "--ui", "--observe-route", "arena"), out=lambda s: None)  # needs --observe
    with pytest.raises(SystemExit):
        EB.main(_args(tmp_path, "--ui", "--observe", "--observe-route", "rooms"), out=lambda s: None)
    a = EB.parse_args(_args(tmp_path, "--ui", "--observe"))
    assert a.observe_route == "training"
