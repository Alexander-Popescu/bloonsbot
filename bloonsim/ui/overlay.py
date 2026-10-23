"""Spectator overlays: the status line and the bots' cursors and clicks.  Display only: nothing here reaches the
match.

:class:`StatusOverlay` draws one line over the fields while programme players play (``--bot``, ``--replay``): who
plays which side, the sim speed, the tick and round, which player is thinking and for how long, and the sim
thread's error when it died.

:class:`CursorOverlay` (docs/backlog/FEATURE_QUEUE.md §1, simulator part) gives every programme player a cursor
(:class:`CursorModel`: where its mouse is, moving between targets at :data:`CURSOR_SPEED` canvas px per sim second)
driven by the actions it emits (``bloonsim/match/actions.py``, published by the driver with their apply tick), and
marks every click with a short-lived ring and its label (place / upgrade / sell / target / send / power / collect /
aim, plus ability / bank / command). :class:`TargetResolver` maps an action to the point a mouse would click: the
field point of a placement, an aim, a pickup or a placed power; the tower of an upgrade, sell, targeting change,
ability or tower-targeted power; the send button of a send and the power button of an instant power (the HUD
layout of ``hud.py``). The cursor is a model of what live play would look like, not a record of a real mouse: it
leaves when it must to click at the action's tick when the action is known early (a replay), else as soon as the
action is seen (it then clicks up to the travel time late), and it jumps when it falls more than
:data:`MAX_LAG_S` behind. Times are sim seconds, so pausing freezes the rings and speed scales the motion.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from bloonsim.constants import DT
from bloonsim.match.actions import (ActivatePower, CollectAt, HoverCollect, PlaceTower, SellTower, SendBloons,
                                    SetAimPoint, SetCursor, SetTargeting, TowerCommand, UpgradeTower, UseAbility,
                                    WithdrawBank)

#: cursor speed, canvas px (2 per map px) per sim second
CURSOR_SPEED = 1500.0
#: pause on a target after a click (sim s)
DWELL_S = 0.05
#: ring lifetime (sim s)
RING_S = 0.8
#: a target more than this far behind the clock is clicked where it is (the cursor jumps)
MAX_LAG_S = 1.0
#: targets kept in a cursor's queue; older ones are clicked at once
MAX_QUEUE = 12
#: cursor trail length (sim s)
TRAIL_S = 0.4

#: action type -> click label (None: not a mouse action of the player, e.g. the spectator-only mirror actions)
LABELS: dict[type, str] = {PlaceTower: "place", UpgradeTower: "upgrade", SellTower: "sell", SetTargeting: "target",
                           SetAimPoint: "aim", UseAbility: "ability", TowerCommand: "command", SendBloons: "send",
                           ActivatePower: "power", CollectAt: "collect", HoverCollect: "collect",
                           WithdrawBank: "bank", SetCursor: "move"}
#: labels that move the cursor without a click ring
NO_CLICK = frozenset({"move"})
LABEL_COLOURS: dict[str, tuple[int, int, int]] = {
    "place": (120, 235, 110), "upgrade": (90, 200, 255), "sell": (255, 90, 80), "target": (230, 230, 120),
    "aim": (255, 160, 220), "ability": (190, 140, 255), "command": (190, 140, 255), "send": (255, 190, 60),
    "power": (255, 120, 40), "collect": (255, 230, 80), "bank": (255, 230, 80), "move": (200, 200, 200)}
#: cursor colour per player (the viewed side first)
CURSOR_COLOURS = ((0, 230, 255), (255, 150, 40))

_FONTS: dict[int, Any] = {}
_TEXT: dict[tuple, Any] = {}

WHITE = (240, 240, 240)
GREY = (170, 170, 170)
RED = (255, 90, 80)
AMBER = (255, 190, 60)
GREEN = (120, 235, 110)


def font(size: int) -> Any:
    import pygame

    f = _FONTS.get(size)
    if f is None:
        if not pygame.font.get_init():
            pygame.font.init()
        f = _FONTS[size] = pygame.font.Font(None, size)
    return f


def small_text(surface: Any, text: str, pos: tuple[float, float], colour: tuple[int, int, int] = WHITE, *,
               size: int = 16, anchor: str = "topleft") -> tuple[int, int, int, int]:
    """Compact text (pygame's default font; the game's bitmap fonts are too wide for tables). Returns the rect."""
    key = (text, colour, size)
    img = _TEXT.get(key)
    if img is None:
        img = font(size).render(text, True, colour)
        if len(_TEXT) > 4000:
            _TEXT.clear()
        _TEXT[key] = img
    rect = img.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
    surface.blit(img, rect)
    return rect.x, rect.y, rect.w, rect.h


def fit(text: str, width_px: int, size: int = 16) -> str:
    """``text`` cut (with ``~``) to fit ``width_px`` in the compact font."""
    f = font(size)
    if f.size(text)[0] <= width_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if f.size(text[:mid] + "~")[0] <= width_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "~"


def box(surface: Any, rect: tuple[int, int, int, int], colour: tuple[int, int, int, int], radius: int = 6) -> None:
    import pygame

    x, y, w, h = rect
    s = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
    pygame.draw.rect(s, colour, s.get_rect(), border_radius=radius)
    surface.blit(s, (x, y))


class StatusOverlay:
    """The spectator's status line (top of the viewed field)."""

    def __init__(self, title: str = "") -> None:
        self.title = title

    def line(self, app: Any) -> tuple[str, tuple[int, int, int]]:
        d = app.driver
        ui = app.ui
        obs = d.observation()
        speed = "paused" if ui.paused else f"{ui.speed:g}x"
        parts = [self.title] if self.title else []
        parts.append(f"{speed}  t {obs.tick * DT:.1f}s  r{obs.round}")
        colour = WHITE
        err = getattr(d, "error", None)
        if err:
            last = [ln for ln in str(err).strip().splitlines() if ln.strip()][-1:]
            return "sim stopped: " + (last[0].strip() if last else "error"), RED
        if not getattr(d, "ready", True):
            parts.append("starting players (fork pool) ...")
            colour = AMBER
        busy = getattr(d, "busy", None)
        if busy is not None and busy[1] >= 0.05:
            names = getattr(d, "names", None)
            who = names[busy[0]] if names else f"p{busy[0]}"
            parts.append(f"{who} thinking {busy[1]:.1f}s")
            colour = AMBER
        if getattr(d, "over", False):
            parts.append("match over")
        return "  |  ".join(parts), colour

    def draw(self, surface: Any, app: Any) -> None:
        text, colour = self.line(app)
        g = app.hud.geo
        x, y, w, _h = g.left_field
        span = g.right_field[0] + g.right_field[2] - x
        text = fit(text, span - 16)
        box(surface, (x + 4, 34, span - 8, 20), (0, 0, 0, 150))
        small_text(surface, text, (x + 10, 37), colour)

    def key(self, name: str, app: Any) -> bool:
        return False


# --------------------------------------------------------------------------------------------------
# the cursor model
# --------------------------------------------------------------------------------------------------

def action_label(action: Any) -> str | None:
    """The click label of an action (:data:`LABELS`), None for an action no mouse makes."""
    return LABELS.get(type(action))


def action_detail(action: Any) -> str:
    """A few words on what the click does (shown next to the ring)."""
    a = action
    if isinstance(a, PlaceTower):
        return a.tower
    if isinstance(a, UpgradeTower):
        return f"#{a.tower_id} path {a.path + 1}"
    if isinstance(a, SetTargeting):
        return f"#{a.tower_id} {a.mode}"
    if isinstance(a, SendBloons):
        return a.bloonset + (" camo" if a.camo else "") + (" regrow" if a.regrow else "")
    if isinstance(a, ActivatePower):
        name = a.power.split("_", 1)[-1]
        return {"Boost": "Tower Boost" if a.power.startswith("Tower") else "Bloon Boost"}.get(name, name)
    if isinstance(a, (SellTower, UseAbility, WithdrawBank)):
        return f"#{a.tower_id}"
    if isinstance(a, TowerCommand):
        return f"#{a.tower_id} {a.command}"
    return ""


@dataclass(slots=True)
class Target:
    t: float  # sim seconds: the action's apply time (the click should land then)
    x: float
    y: float
    label: str
    detail: str = ""
    click: bool = True
    seq: int = 0


@dataclass(slots=True)
class Click:
    t: float  # sim seconds the click landed
    x: float
    y: float
    label: str
    detail: str = ""
    late_s: float = 0.0  # how long after the action's apply time
    jumped: bool = False  # clicked without travelling (queue full / too far behind)


@dataclass
class CursorModel:
    """One player's mouse (canvas px, sim seconds). :meth:`push` queues a target (kept in apply-time order),
    :meth:`update` advances the clock: the cursor leaves for the next target at the latest moment that still lands
    the click at the target's time (or now, when that moment has passed), travels at ``speed``, clicks, dwells
    ``dwell_s``, goes on. Pure Python (no pygame)."""

    x: float = 0.0
    y: float = 0.0
    speed: float = CURSOR_SPEED
    dwell_s: float = DWELL_S
    max_queue: int = MAX_QUEUE
    max_lag_s: float = MAX_LAG_S
    trail_s: float = TRAIL_S
    t: float = 0.0
    queue: list[Target] = field(default_factory=list)
    clicks: deque = field(default_factory=lambda: deque(maxlen=64))
    trail: deque = field(default_factory=lambda: deque(maxlen=120))
    _seq: int = 0

    @property
    def pos(self) -> tuple[float, float]:
        return self.x, self.y

    def reset(self, x: float, y: float, t: float = 0.0) -> None:
        self.x, self.y, self.t = float(x), float(y), float(t)
        self.queue.clear()
        self.clicks.clear()
        self.trail.clear()

    def push(self, t: float, point: tuple[float, float], label: str, detail: str = "", *, click: bool = True) -> None:
        self._seq += 1
        tg = Target(float(t), float(point[0]), float(point[1]), label, detail, click, self._seq)
        i = len(self.queue)
        while i > 0 and (self.queue[i - 1].t, self.queue[i - 1].seq) > (tg.t, tg.seq):
            i -= 1
        self.queue.insert(i, tg)
        while len(self.queue) > self.max_queue:
            old = self.queue.pop(0)
            self._jump(old, max(self.t, old.t))

    def _jump(self, tg: Target, now: float) -> None:
        self.x, self.y = tg.x, tg.y
        if tg.click:
            self.clicks.append(Click(now, tg.x, tg.y, tg.label, tg.detail, max(0.0, now - tg.t), jumped=True))

    def update(self, now: float) -> None:
        now = float(now)
        while self.queue:
            tg = self.queue[0]
            if tg.t < self.t - self.max_lag_s and self.t <= now:  # too far behind: click where it is, now
                self.queue.pop(0)
                self._jump(tg, self.t)
                continue
            dx, dy = tg.x - self.x, tg.y - self.y
            dist = math.hypot(dx, dy)
            travel = dist / self.speed if self.speed > 0 else 0.0
            depart = max(self.t, tg.t - travel)
            if depart > now or (depart == now and travel > 0):
                break
            arrive = depart + travel
            if arrive > now:  # in flight
                f = (now - depart) / travel if travel > 0 else 1.0
                self.x, self.y = self.x + dx * f, self.y + dy * f
                self.t = now
                self._trail(now)
                return
            self.x, self.y = tg.x, tg.y
            self.queue.pop(0)
            if tg.click:
                self.clicks.append(Click(arrive, tg.x, tg.y, tg.label, tg.detail, max(0.0, arrive - tg.t)))
            self.t = arrive + (self.dwell_s if tg.click else 0.0)
            self._trail(arrive)
        self.t = max(self.t, now)
        self._trail(now)

    def _trail(self, t: float) -> None:
        tr = self.trail
        if not tr or tr[-1][1:] != (self.x, self.y):
            tr.append((t, self.x, self.y))
        while tr and tr[0][0] < t - self.trail_s:
            tr.popleft()

    def rings(self, now: float, ring_s: float = RING_S) -> list[tuple[Click, float]]:
        """The clicks still shown at ``now``: ``(click, age in [0, 1))`` (age = fraction of ``ring_s``)."""
        out = []
        for c in self.clicks:
            age = (now - c.t) / ring_s if ring_s > 0 else 1.0
            if 0.0 <= age < 1.0:
                out.append((c, age))
        return out


# --------------------------------------------------------------------------------------------------
# where a click lands
# --------------------------------------------------------------------------------------------------

class TargetResolver:
    """Action -> canvas point of the click (module docstring). ``hud``: the ``Hud`` whose layout places the send
    and power buttons (every player's own screen has the same HUD)."""

    def __init__(self, hud: Any) -> None:
        self.hud = hud
        self.geo = hud.geo
        self.transform = hud.transform

    def field_centre(self, side: str) -> tuple[float, float]:
        x, y, w, h = self.geo.field_rect(side)
        return x + w / 2.0, y + h / 2.0

    def point(self, action: Any, side: str, *, towers: dict[int, tuple[float, float]] | None = None,
              obs: Any = None, powers: Iterable[str] = ()) -> tuple[float, float] | None:
        a = action
        towers = towers or {}
        if isinstance(a, (PlaceTower, SetAimPoint, CollectAt, HoverCollect, SetCursor)):
            return self.transform.to_screen_f(side, a.x, a.y)
        if isinstance(a, ActivatePower):
            if a.x is not None and a.y is not None:
                return self.transform.to_screen_f(side, a.x, a.y)
            if a.target_tower_id is not None:
                return self._tower(side, a.target_tower_id, towers)
            plist = list(powers)
            i = plist.index(a.power) if a.power in plist else 0
            rx = self.geo.right_panel[0]
            return rx + 6 + 35.0, 206 + i * 74 + 35.0  # hud.Hud.buttons: the power button's icon square
        if isinstance(a, (UpgradeTower, SellTower, SetTargeting, UseAbility, WithdrawBank, TowerCommand)):
            return self._tower(side, a.tower_id, towers)
        if isinstance(a, SendBloons):
            if obs is not None:
                for name, (x, y, w, h) in self.hud._send_cells(obs):
                    if name == a.bloonset:
                        return x + w / 2.0, y + h / 2.0
            lx, ly, lw, lh = self.geo.lower
            return lx + lw / 2.0, ly + lh / 2.0
        return None

    def _tower(self, side: str, tower_id: int, towers: dict[int, tuple[float, float]]) -> tuple[float, float]:
        p = towers.get(int(tower_id))
        return self.transform.to_screen_f(side, p[0], p[1]) if p is not None else self.field_centre(side)


# --------------------------------------------------------------------------------------------------
# the overlay
# --------------------------------------------------------------------------------------------------

class CursorOverlay:
    """Draws every programme player's cursor, trail and click rings (``c`` toggles). Reads the driver's published
    ``actions`` (``(apply tick, player, Action)``) and ``observation()``; ``players``: whose cursors (default both).
    ``clock``: the sim time in seconds to animate at (default: the published observation's tick)."""

    def __init__(self, players: Iterable[int] = (0, 1), *, speed: float = CURSOR_SPEED, visible: bool = True,
                 clock: Callable[[Any], float] | None = None) -> None:
        self.players = tuple(players)
        self.speed = float(speed)
        self.visible = visible
        self.clock = clock
        self.models: dict[int, CursorModel] = {}
        self.towers: dict[int, dict[int, tuple[float, float]]] = {0: {}, 1: {}}
        self.resolver: TargetResolver | None = None
        self._n = 0
        self._gen: int | None = None

    def _init(self, app: Any) -> None:
        d = app.driver
        self.resolver = TargetResolver(app.hud)
        t = self._now(app)
        for p in self.players:
            m = self.models.get(p) or CursorModel(speed=self.speed)
            cx, cy = self.resolver.field_centre(d.map_side(p))
            m.reset(cx, cy, t)
            self.models[p] = m
        self._n = 0
        self._gen = getattr(d, "generation", 0)
        self.towers = {0: {}, 1: {}}

    def _now(self, app: Any) -> float:
        if self.clock is not None:
            return float(self.clock(app))
        return float(app.driver.observation().tick) * DT

    def update(self, app: Any) -> None:
        d = app.driver
        if self.resolver is None or getattr(d, "generation", 0) != self._gen:
            self._init(app)
        obs = d.observation()
        view = int(d.human_index)
        for p, board in ((view, obs.my_board), (1 - view, obs.opponent_board)):
            if board.towers is not None:
                self.towers[p] = {int(t.id): (float(t.x), float(t.y)) for t in board.towers}
        acts = d.actions
        new, self._n = acts[self._n:], len(acts)
        for tick, p, a in new:
            m = self.models.get(int(p))
            label = action_label(a)
            if m is None or label is None:
                continue
            powers = d.info(int(p)).my_powers
            pt = self.resolver.point(a, d.map_side(int(p)), towers=self.towers.get(int(p)),  # type: ignore
                                     obs=obs, powers=powers)
            if pt is not None:
                m.push(int(tick) * DT, pt, label, action_detail(a), click=label not in NO_CLICK)
        now = self._now(app)
        for m in self.models.values():
            m.update(now)

    def draw(self, surface: Any, app: Any) -> None:
        self.update(app)
        if not self.visible:
            return
        now = self._now(app)
        view = int(app.driver.human_index)
        for p, m in self.models.items():
            colour = CURSOR_COLOURS[0 if p == view else 1]
            self._draw_trail(surface, m, colour)
            for c, age in m.rings(now):
                self._draw_ring(surface, c, age, colour)
            self._draw_cursor(surface, m.pos, colour)

    @staticmethod
    def _draw_trail(surface: Any, m: CursorModel, colour: tuple[int, int, int]) -> None:
        import pygame

        pts = [(int(x), int(y)) for _t, x, y in m.trail]
        if len(pts) >= 2:
            pygame.draw.lines(surface, colour, False, pts, 1)

    @staticmethod
    def _draw_ring(surface: Any, c: Click, age: float, colour: tuple[int, int, int]) -> None:
        from bloonsim.ui.render import alpha_circle

        lc = LABEL_COLOURS.get(c.label, colour)
        a = int(255 * (1.0 - age))
        alpha_circle(surface, (*lc, a), (c.x, c.y), 6 + 20 * age, width=3)
        text = c.label + (f" {c.detail}" if c.detail else "")
        small_text(surface, text, (c.x + 14, c.y - 22), lc, size=17)

    @staticmethod
    def _draw_cursor(surface: Any, pos: tuple[float, float], colour: tuple[int, int, int]) -> None:
        import pygame

        x, y = int(pos[0]), int(pos[1])
        pygame.draw.circle(surface, (0, 0, 0), (x, y), 9, 3)
        pygame.draw.circle(surface, colour, (x, y), 8, 2)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            pygame.draw.line(surface, (0, 0, 0), (x + dx * 4, y + dy * 4), (x + dx * 14, y + dy * 14), 4)
            pygame.draw.line(surface, colour, (x + dx * 4, y + dy * 4), (x + dx * 13, y + dy * 13), 2)

    def key(self, name: str, app: Any) -> bool:
        if name == "c":
            self.visible = not self.visible
            return True
        return False
