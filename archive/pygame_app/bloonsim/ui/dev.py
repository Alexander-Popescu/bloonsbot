"""Development stand-ins: a fake Observation generator and a toy match driver.  [WS6]

**This is not the simulator.** It exists so the window can be built, tested and looked at before the engine
(WS2-WS5) lands, and it is used by ``tests/ws6``. Nothing here is faithful: bloons walk the path at their file
speed, towers "pop" the first bloon in range once per second, rounds are a simple ramp, and the economy numbers
are placeholders (marked ``DEV_*``). The window shows a "DEV PREVIEW" banner whenever this driver is used.

It reads only static files through ``UiCatalog`` and produces the same frozen ``Observation`` types the real
match builds, so the UI code path is identical.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Sequence

from bloonsim.constants import DT
from bloonsim.match.actions import (ActionResult, ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower,
                                    SendBloons, SetTargeting, UpgradeTower, WithdrawBank)
from bloonsim.match.observation import (BloonView, BoardView, CollectableView, Observation, PlayerView, PowerView,
                                        SendOption, SendView, TowerView)
from bloonsim.players.base import MatchInfo

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.players.base import Player
    from bloonsim.ui.catalog import UiCatalog

# Placeholders for the preview only (the real values come from GameData via the match).
DEV_START_CASH = 650.0
DEV_START_INCOME = 250.0
DEV_START_LIVES = 150
DEV_INCOME_PERIOD_S = 6.0
DEV_FIRST_ROUND_S = 6.0
DEV_BETWEEN_ROUNDS_S = 4.5
DEV_POWER_USES = 3
DEV_POWER_COOLDOWN_S = 30.0
DEV_BANANA_VALUE = 60.0
DEV_BANANA_LIFE_S = 15.0
DEV_TOWER_SHOT_S = 1.0
DEV_SELL_RATE = 0.8
DEV_DEFAULT_POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
DEV_BLOON_ORDER = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow",
                   "Ceramic", "MOAB", "BFB", "ZOMG")


@dataclass(slots=True)
class _Bloon:
    id: int
    type_name: str
    camo: bool
    regrow: bool
    route: int  # 0 natural, 1 sent
    distance: float
    speed: float
    natural: bool


@dataclass(slots=True)
class _Tower:
    id: int
    type_name: str
    x: float
    y: float
    p1: int = 0
    p2: int = 0
    targeting: str = "First"
    spent: float = 0.0
    timer: float = 0.0


@dataclass(slots=True)
class _Pickup:
    id: int
    x: float
    y: float
    value: float
    life: float


@dataclass(slots=True)
class _Side:
    map_side: str
    routes: list[list[tuple[float, float]]]
    cum: list[list[float]]
    bloons: list[_Bloon] = field(default_factory=list)
    towers: list[_Tower] = field(default_factory=list)
    pickups: list[_Pickup] = field(default_factory=list)
    queue: list[list] = field(default_factory=list)  # [bloonset, camo, regrow, remaining, timer, tick]
    to_spawn: list[str] = field(default_factory=list)
    spawn_timer: float = 0.0


@dataclass(slots=True)
class _Player:
    cash: float = DEV_START_CASH
    income: float = DEV_START_INCOME
    lives: int = DEV_START_LIVES
    income_timer: float = 0.0
    powers: dict[str, list[float]] = field(default_factory=dict)  # name -> [uses, ready_in]
    results: list[ActionResult] = field(default_factory=list)
    seq: int = 0


def _cumulative(pts: list[tuple[float, float]]) -> list[float]:
    out = [0.0]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        out.append(out[-1] + math.hypot(x1 - x0, y1 - y0))
    return out


def _point_at(pts: list[tuple[float, float]], cum: list[float], d: float) -> tuple[float, float]:
    if not pts:
        return 120.0, 160.0
    if d <= 0:
        return pts[0]
    for i in range(1, len(cum)):
        if cum[i] >= d:
            seg = cum[i] - cum[i - 1]
            t = (d - cum[i - 1]) / seg if seg > 0 else 0.0
            (x0, y0), (x1, y1) = pts[i - 1], pts[i]
            return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
    return pts[-1]


class FakeMatch:
    """A toy two-player match that produces real ``Observation`` objects (dev preview / tests only)."""

    def __init__(self, catalog: "UiCatalog", map_name: str, loadouts: tuple[tuple[str, ...], tuple[str, ...]],
                 map_sides: tuple[str, str] = ("left", "right"), powers: tuple[str, ...] = DEV_DEFAULT_POWERS) -> None:
        self.catalog = catalog
        self.map_name = map_name
        self.loadouts = loadouts
        self.map_sides = map_sides
        self.power_names = powers
        self.tick = 0
        self.round = 0
        self.next_round_in: float | None = DEV_FIRST_ROUND_S
        self.winner: int | None = None
        self.over = False
        self._next_id = 1
        self.sides = [self._make_side(s) for s in map_sides]
        self.players = [_Player(), _Player()]
        for p in self.players:
            for name in powers:
                pi = catalog.power(name)
                ready = (pi.max_cooldown * 0.5) if pi and pi.max_cooldown else 0.0
                p.powers[name] = [float(DEV_POWER_USES), ready]
        self._pending: list[tuple[int, Action]] = []

    # ---- setup ----
    def _make_side(self, map_side: str) -> _Side:
        cat = self.catalog
        spawn = cat.spawn_nodes(self.map_name, map_side)
        pd = cat.path(self.map_name, map_side)
        natural = cat.route_points(self.map_name, map_side, spawn[0] if spawn else 0)
        sent = cat.route_points(self.map_name, map_side, pd.bloon_send_path if pd else 0) or natural
        routes = [natural or [(120.0, -20.0), (120.0, 340.0)], sent or [(120.0, -20.0), (120.0, 340.0)]]
        return _Side(map_side=map_side, routes=routes, cum=[_cumulative(r) for r in routes])

    def new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def info(self, player: int) -> MatchInfo:
        return MatchInfo(player=player, map_name=self.map_name, my_map_side=self.map_sides[player],
                         opponent_map_side=self.map_sides[1 - player], my_towers=self.loadouts[player],
                         my_powers=self.power_names, opponent_towers=None, opponent_powers=None, mode="Assault",
                         ruleset="FreePowerups_BoostsOnly (dev preview)", dt=DT, is_host=player == 0,
                         data_fingerprint="dev")

    # ---- actions ----
    def submit(self, player: int, actions: Sequence["Action"]) -> None:
        for a in actions:
            self._pending.append((player, a))

    def _result(self, player: int, action: "Action", ok: bool, reason: RejectReason | None = None,
                **info: object) -> None:
        p = self.players[player]
        p.seq += 1
        p.results.append(ActionResult(self.tick, player, p.seq, action, ok, reason, dict(info)))

    def _apply(self, player: int, a: "Action") -> None:
        p, side, other = self.players[player], self.sides[player], self.sides[1 - player]
        cat = self.catalog
        if self.over:
            return self._result(player, a, False, RejectReason.MATCH_OVER)
        if isinstance(a, PlaceTower):
            ti = cat.tower(a.tower)
            if ti is None or a.tower not in self.loadouts[player]:
                return self._result(player, a, False, RejectReason.NOT_IN_LOADOUT)
            if p.cash < ti.cost:
                return self._result(player, a, False, RejectReason.INSUFFICIENT_CASH)
            if not (0 <= a.x < 240 and 0 <= a.y < 320):
                return self._result(player, a, False, RejectReason.INVALID_PLACEMENT)
            p.cash -= ti.cost
            t = _Tower(self.new_id(), a.tower, a.x, a.y, spent=ti.cost)
            side.towers.append(t)
            return self._result(player, a, True, tower_id=t.id)
        if isinstance(a, (UpgradeTower, SellTower, SetTargeting, WithdrawBank)):
            t = next((t for t in side.towers if t.id == a.tower_id), None)
            if t is None:
                return self._result(player, a, False, RejectReason.NO_SUCH_TOWER)
            if isinstance(a, UpgradeTower):
                nxt = cat.next_upgrade(t.type_name, t.p1, t.p2, a.path)
                if nxt is None:
                    return self._result(player, a, False, RejectReason.ILLEGAL_CROSSPATH)
                if p.cash < nxt[2]:
                    return self._result(player, a, False, RejectReason.INSUFFICIENT_CASH)
                p.cash -= nxt[2]
                t.spent += nxt[2]
                if a.path == 0:
                    t.p1 += 1
                else:
                    t.p2 += 1
                return self._result(player, a, True)
            if isinstance(a, SellTower):
                side.towers.remove(t)
                p.cash += t.spent * DEV_SELL_RATE
                return self._result(player, a, True)
            if isinstance(a, SetTargeting):
                t.targeting = a.mode
                return self._result(player, a, True)
            return self._result(player, a, False, RejectReason.UNSUPPORTED)
        if isinstance(a, SendBloons):
            raw = cat.raw(f"BloonSetDefinitions/{a.bloonset}.bloonset") or {}
            cost = float(raw.get("Cost", 0.0))
            if self.round < int(raw.get("UnlockRound", 0)) + 2:
                return self._result(player, a, False, RejectReason.SEND_LOCKED)
            if len(other.queue) >= 5:
                return self._result(player, a, False, RejectReason.QUEUE_FULL)
            if p.cash < cost:
                return self._result(player, a, False, RejectReason.INSUFFICIENT_CASH)
            p.cash -= cost
            p.income = max(0.0, p.income + float(raw.get("IncomeChange", 0.0)))
            other.queue.append([a.bloonset, a.camo, a.regrow, int(raw.get("Quantity", 1)),
                                float(raw.get("Interval", 0.1)), self.tick])
            return self._result(player, a, True, cost=cost)
        if isinstance(a, ActivatePower):
            st = p.powers.get(a.power)
            if st is None:
                return self._result(player, a, False, RejectReason.NOT_IN_LOADOUT)
            if st[0] <= 0:
                return self._result(player, a, False, RejectReason.POWER_NO_USES)
            if st[1] > 0:
                return self._result(player, a, False, RejectReason.POWER_NOT_READY)
            pi = cat.power(a.power)
            st[0] -= 1
            st[1] = pi.max_cooldown if pi and pi.max_cooldown else 0.0
            if pi and pi.placement_mode == "Tower" and a.x is not None and a.y is not None:
                side.towers.append(_Tower(self.new_id(), "TrackPower_RedHotSpikes", a.x, a.y, targeting="None"))
            return self._result(player, a, True)
        if isinstance(a, CollectAt):
            got = [c for c in side.pickups if (c.x - a.x) ** 2 + (c.y - a.y) ** 2 <= 12.0 ** 2]
            for c in got:
                side.pickups.remove(c)
                p.cash += c.value
            return self._result(player, a, bool(got), None if got else RejectReason.INVALID_PLACEMENT)
        return self._result(player, a, False, RejectReason.UNSUPPORTED)

    # ---- stepping ----
    def step(self) -> None:
        if self.over:
            self.tick += 1
            return
        dt = float(DT)
        for player, a in self._pending:
            self._apply(player, a)
        self._pending.clear()
        # round flow
        if self.next_round_in is not None:
            self.next_round_in -= dt
            if self.next_round_in <= 0:
                self._start_round()
        for i, (p, side) in enumerate(zip(self.players, self.sides)):
            self._step_side(i, p, side, dt)
            p.income_timer += dt
            if p.income_timer >= DEV_INCOME_PERIOD_S:
                p.income_timer -= DEV_INCOME_PERIOD_S
                p.cash += p.income
            for st in p.powers.values():
                st[1] = max(0.0, st[1] - dt)
        if (self.next_round_in is None and self.round > 0
                and not any(s.to_spawn or any(b.natural for b in s.bloons) for s in self.sides)):
            self.next_round_in = DEV_BETWEEN_ROUNDS_S
        dead = [i for i, p in enumerate(self.players) if p.lives <= 0]
        if dead:
            self.over = True
            self.winner = None if len(dead) == 2 else 1 - dead[0]
        self.tick += 1

    def _start_round(self) -> None:
        self.round += 1
        self.next_round_in = None
        n = 8 + 3 * self.round
        top = min(len(DEV_BLOON_ORDER) - 4, 1 + self.round // 3)
        types = [DEV_BLOON_ORDER[(k * 7 + self.round) % top] for k in range(n)]
        for side in self.sides:
            side.to_spawn = list(types)
            side.spawn_timer = 0.0
            for t in side.towers:
                if t.type_name == "BananaFarm":
                    for k in range(2):
                        ang = (self.round * 2 + k) * 2.4
                        side.pickups.append(_Pickup(self.new_id(), t.x + 18 * math.cos(ang),
                                                    t.y + 18 * math.sin(ang), DEV_BANANA_VALUE, DEV_BANANA_LIFE_S))

    def _bloon_speed(self, type_name: str) -> float:
        raw = self.catalog.raw(f"BloonDefinitions/{type_name}.bloon") or {}
        return float(raw.get("BaseSpeed", 70.0)) * float(raw.get("SpeedMultiplier", 1.0))

    def _rbe(self, type_name: str) -> int:
        raw = self.catalog.raw(f"BloonDefinitions/{type_name}.bloon") or {}
        return int(raw.get("RBE", 1))

    def _step_side(self, i: int, p: _Player, side: _Side, dt: float) -> None:
        # natural spawns
        if side.to_spawn:
            side.spawn_timer -= dt
            if side.spawn_timer <= 0:
                t = side.to_spawn.pop(0)
                side.bloons.append(_Bloon(self.new_id(), t, False, False, 0, 0.0, self._bloon_speed(t), True))
                side.spawn_timer = 0.55
        # sent waves (head of queue)
        if side.queue:
            head = side.queue[0]
            head[4] -= dt
            if head[4] <= 0:
                raw = self.catalog.raw(f"BloonSetDefinitions/{head[0]}.bloonset") or {}
                t = str(raw.get("BloonType", "Red"))
                side.bloons.append(_Bloon(self.new_id(), t, head[1], head[2], 1, 0.0, self._bloon_speed(t), False))
                head[3] -= 1
                head[4] = float(raw.get("Interval", 0.1))
                if head[3] <= 0:
                    side.queue.pop(0)
        # move + leak
        for b in list(side.bloons):
            b.distance += b.speed * dt
            if b.distance >= side.cum[b.route][-1]:
                side.bloons.remove(b)
                p.lives -= self._rbe(b.type_name)
        # toy towers: pop the furthest bloon in range once per second
        for t in side.towers:
            rng = self.catalog.tower_range(t.type_name, t.p1, t.p2)
            if not rng:
                continue
            t.timer -= dt
            if t.timer > 0:
                continue
            best = None
            for b in side.bloons:
                bx, by = _point_at(side.routes[b.route], side.cum[b.route], b.distance)
                if (bx - t.x) ** 2 + (by - t.y) ** 2 <= rng * rng and (best is None or b.distance > best.distance):
                    best = b
            if best is not None:
                side.bloons.remove(best)
                t.timer = DEV_TOWER_SHOT_S
        for c in list(side.pickups):
            c.life -= dt
            if c.life <= 0:
                side.pickups.remove(c)

    # ---- observation ----
    def observe(self, player: int) -> Observation:
        me, op = self.players[player], self.players[1 - player]
        cat = self.catalog
        menu = []
        names = [str(f).replace(".bloonset", "") for f in
                 (cat.raw("BloonSetDefinitions/CacheList.json") or {}).get("Files") or ()]
        for name in names:
            raw = cat.raw(f"BloonSetDefinitions/{name}.bloonset") or {}
            cost = float(raw.get("Cost", 0.0))
            unlock = int(raw.get("UnlockRound", 0)) + 2
            moab = str(raw.get("BloonType", "")) in ("MOAB", "BFB", "ZOMG")
            menu.append(SendOption(bloonset=name, cost=cost,
                                   camo_cost=None if moab or self.round < 12 else round(cost * 2.2, 2),
                                   regrow_cost=None if moab or self.round < 8 else round(cost * 1.8, 2),
                                   income_change=float(raw.get("IncomeChange", 0.0)), unlocked=self.round >= unlock))
        results = tuple(me.results)
        me.results.clear()
        return Observation(
            player=player, tick=self.tick, time=self.tick * float(DT), round=self.round,
            round_phase="PRE_GAME" if self.round == 0 else ("BETWEEN" if self.next_round_in is not None else "IN_ROUND"),
            next_round_in=self.next_round_in, next_income_in=DEV_INCOME_PERIOD_S - me.income_timer,
            me=PlayerView(player, me.cash, me.income, me.lives,
                          tuple(PowerView(n, int(st[0]), st[1]) for n, st in me.powers.items()),
                          self.loadouts[player]),
            opponent=PlayerView(1 - player, None, None, None, None, None),
            my_board=self._board(player, own=True), opponent_board=self._board(1 - player, own=False),
            send_menu=tuple(menu), events=(), action_results=results, match_over=self.over, winner=self.winner)

    def _board(self, i: int, own: bool) -> BoardView:
        side = self.sides[i]
        towers = tuple(TowerView(t.id, t.type_name, t.x, t.y, t.p1, t.p2, "tower",
                                 t.targeting if own else None, () if own else None,
                                 int(t.spent * DEV_SELL_RATE) if own else None) for t in side.towers)
        bloons = []
        for b in side.bloons:
            x, y = _point_at(side.routes[b.route], side.cum[b.route], b.distance)
            bloons.append(BloonView(b.id, b.type_name, b.camo, b.regrow, x, y, b.route, b.distance,
                                    side.cum[b.route][-1], None))
        pickups = tuple(CollectableView(c.id, c.x, c.y, c.value, c.life) for c in side.pickups) if own else None
        queue = tuple(SendView(q[0], q[1], q[2], q[5]) for q in side.queue) if own else None
        return BoardView(i, side.map_side, towers, tuple(bloons), pickups, queue)


class FakeDriver:
    """Drives ``FakeMatch`` with two players exactly like ``runner.drive`` (decision period 1, delay 0)."""

    dev_preview = True

    def __init__(self, catalog: "UiCatalog", map_name: str, players: tuple["Player", "Player"],
                 loadouts: tuple[tuple[str, ...], tuple[str, ...]], human_index: int = 0) -> None:
        self.match = FakeMatch(catalog, map_name, loadouts)
        self.players = players
        self.human_index = human_index
        self._obs = [self.match.observe(0), self.match.observe(1)]
        for i, pl in enumerate(players):
            pl.reset(self.match.info(i))

    @property
    def tick(self) -> int:
        return self.match.tick

    @property
    def over(self) -> bool:
        return self.match.over

    def info(self, player: int) -> MatchInfo:
        return self.match.info(player)

    def advance(self, n_ticks: int) -> None:
        for _ in range(n_ticks):
            if self.match.over:
                break
            for i, pl in enumerate(self.players):
                obs = self.match.observe(i)
                self._obs[i] = obs
                self.match.submit(i, pl.act(obs))
            self.match.step()

    def observation(self) -> Observation:
        if self.match.over:
            self._obs[self.human_index] = self.match.observe(self.human_index)
        return self._obs[self.human_index]


def sample_observation(catalog: "UiCatalog", map_name: str, loadout: tuple[str, ...] = ("DartMonkey", "BananaFarm",
                       "TackTower"), ticks: int = 1500) -> Observation:
    """A deterministic, busy observation for render tests: towers placed and upgraded, bloons of every type
    (camo / regrow included) on both sides, a banana, sends queued."""
    fm = FakeMatch(catalog, map_name, (loadout, loadout))
    for p in fm.players:
        p.cash = 1e6
    for i, side in enumerate(fm.sides):
        pts = side.routes[0]
        for k, t in enumerate(loadout):
            # next to the path, a quarter / half / three quarters along it
            d = side.cum[0][-1] * (k + 1) / (len(loadout) + 1)
            x, y = _point_at(pts, side.cum[0], d)
            fm.submit(i, [PlaceTower(t, min(230.0, max(10.0, x + 26.0)), min(310.0, max(10.0, y)))])
    fm.step()
    for i, side in enumerate(fm.sides):
        tid = side.towers[0].id if side.towers else 0
        fm.submit(i, [UpgradeTower(tid, 1), UpgradeTower(tid, 0), UpgradeTower(tid, 0)])
    fm.step()
    fm.round = 30
    for side in fm.sides:
        n = len(DEV_BLOON_ORDER)
        for k, t in enumerate(DEV_BLOON_ORDER):
            moab = t in ("MOAB", "BFB", "ZOMG")
            side.bloons.append(_Bloon(fm.new_id(), t, (k % 3 == 1) and not moab, (k % 3 == 2) and not moab, 0,
                                      side.cum[0][-1] * (k + 0.5) / (n + 1), 0.0, True))
        if side.towers:
            t0 = side.towers[0]
            side.pickups.append(_Pickup(fm.new_id(), t0.x + 14, t0.y + 10, DEV_BANANA_VALUE, DEV_BANANA_LIFE_S))
        side.queue.append(["PinkGroup1", True, False, 10, 1.0, fm.tick])
    fm.tick = ticks
    fm.next_round_in = None
    return fm.observe(0)
