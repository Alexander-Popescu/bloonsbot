"""HUD widgets: cash, income + next-tick timer, lives, round, tower shop, upgrade panel, send menu (with
camo/regrow toggles and prices from ``Observation.send_menu``), power buttons (hotkeys 5/6/7), speed controls.  [WS6]

Everything is computed from the human's ``Observation`` plus static display data (``UiCatalog``). Clicks and keys
become the same ``Action`` objects every other player uses; sim-only controls (pause, 1x/2x/4x/8x) only change
``UiState``. Layout (canvas px) is described in ``render.py``. Hotkeys follow the Steam game
(research/strategy/mechanics_tips.md): 1-4 towers, 5-7 powers, ``,`` / ``.`` upgrade path 1 / 2, Backspace sell,
Tab cycle targeting, Shift keeps placing. Sim-only: Space pause, ``[`` / ``]`` speed, F3 debug overlay.

This module must not import ``bloonsim.match.state``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bloonsim.match.actions import (ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower,
                                    UseAbility, WithdrawBank)
from bloonsim.ui.render import BLOON_COLOURS, Layout, draw_text, scaled

if TYPE_CHECKING:
    from typing import Callable, Sequence

    from bloonsim.match.actions import Action, ActionResult
    from bloonsim.match.observation import Observation, SendOption, TowerView
    from bloonsim.ui.assets import AssetStore
    from bloonsim.ui.catalog import UiCatalog

#: Sim-only speeds (the live game has no fast-forward). 0 = pause.
SPEEDS: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
SHOP_KEYS = ("1", "2", "3", "4")
POWER_KEYS = ("5", "6", "7")
MAX_MESSAGES = 4

GOLD = (255, 214, 60)
GREEN = (120, 255, 90)
RED = (255, 90, 80)
GREY = (190, 190, 190)


@dataclass(slots=True)
class UiState:
    """Pure UI state (selection, hover, pending placement); never part of the sim state."""

    selected_tower: int | None = None
    placing: str | None = None
    placing_power: str | None = None
    hover: tuple[str, float, float] | None = None
    camo_toggle: bool = False
    regrow_toggle: bool = False
    messages: list[str] = field(default_factory=list)
    # [WS6] additions
    mouse: tuple[int, int] | None = None  # canvas px
    speed: float = 1.0  # sim-only
    paused: bool = False  # sim-only
    shift: bool = False  # multi-place
    debug: bool = False  # debug overlay (paths, bloon ids)
    quit: bool = False
    #: own tower id -> purchase order of its upgrades (0 = path 1, 1 = path 2), from accepted UpgradeTower results
    upgrade_orders: dict[int, list[int]] = field(default_factory=dict)
    last_obs_tick: int = -1


@dataclass(frozen=True, slots=True)
class Button:
    key: str
    rect: tuple[int, int, int, int]
    enabled: bool = True

    def contains(self, p: tuple[int, int]) -> bool:
        x, y, w, h = self.rect
        return x <= p[0] < x + w and y <= p[1] < y + h

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.rect
        return x + w // 2, y + h // 2


def _money(v: float | None) -> str:
    if v is None:
        return "?"
    iv = int(v) if v >= 0 else -int(-v)
    return f"${iv:,}"


def _short_money(v: float) -> str:
    """Compact price for the narrow send buttons: $25, $1,100, $10k."""
    if v >= 10000:
        k = v / 1000.0
        return f"${k:.0f}k" if abs(k - round(k)) < 0.05 else f"${k:.1f}k"
    return _money(v)


def _signed(v: float) -> str:
    s = f"{v:+.1f}" if abs(v - round(v)) > 1e-6 else f"{int(round(v)):+d}"
    return s


class Hud:
    def __init__(self, assets: "AssetStore | None" = None, catalog: "UiCatalog | None" = None,
                 layout: Layout | None = None) -> None:
        from bloonsim.ui.assets import AssetStore
        from bloonsim.ui.catalog import UiCatalog

        self.assets = assets if assets is not None else AssetStore(None, None)
        self.catalog = catalog if catalog is not None else UiCatalog(None)
        self.geo = layout or Layout()
        self.transform = self.geo.transform()
        self.width, self.height = self.geo.size
        self.income_period = 0.0  # largest next_income_in seen (for the timer fill)
        #: ``(list price, x, y) -> price the match charges there`` (``MatchDriver.price`` -> ``Match.price`` ->
        #: ``match.tower_price``: PriceModifier, village discount, ...). None (dev preview, tests): list prices.
        self.pricer: "Callable[..., float] | None" = None

    def layout(self, width: int, height: int) -> None:
        """The canvas has a fixed layout; the app scales it to the window."""
        self.width, self.height = width, height

    # ------------------------------------------------------------------------------------------
    # Observation bookkeeping
    # ------------------------------------------------------------------------------------------
    def observe(self, obs: "Observation", ui: UiState, results: "Sequence[ActionResult] | None" = None) -> None:
        """Fold a new observation into UI state once: upgrade purchase order, rejections, stale selection.

        ``results``: every own ActionResult since the last call (``HumanPlayer.take_results``; several ticks run per
        frame, each with its own Observation). Default: the results carried by ``obs``."""
        if results is None:
            if obs.tick == ui.last_obs_tick:
                return
            results = obs.action_results
        ui.last_obs_tick = obs.tick
        self.income_period = max(self.income_period, float(obs.next_income_in or 0.0))
        for r in results:
            a = r.action
            if r.accepted:
                if isinstance(a, PlaceTower) and "tower_id" in (r.info or {}):
                    ui.upgrade_orders[int(r.info["tower_id"])] = []
                elif isinstance(a, UpgradeTower):
                    ui.upgrade_orders.setdefault(a.tower_id, []).append(a.path)
                elif isinstance(a, SellTower):
                    ui.upgrade_orders.pop(a.tower_id, None)
            else:
                reason = r.reason.value if r.reason is not None else "rejected"
                self.message(ui, f"{type(a).__name__}: {reason.replace('_', ' ')}")
        if ui.selected_tower is not None and self._own_tower(obs, ui.selected_tower) is None:
            ui.selected_tower = None

    @staticmethod
    def message(ui: UiState, text: str) -> None:
        ui.messages.append(text)
        del ui.messages[:-MAX_MESSAGES]

    @staticmethod
    def _own_tower(obs: "Observation", tower_id: int | None) -> "TowerView | None":
        if tower_id is None:
            return None
        for t in obs.my_board.towers or ():
            if t.id == tower_id:
                return t
        return None

    def _cash(self, obs: "Observation") -> float:
        return float(obs.me.cash) if obs.me.cash is not None else 0.0

    # ---- prices (what the match charges, not the list price) ----
    def _charged(self, base: float, x: float | None = None, y: float | None = None, **kw: object) -> float:
        """``kw``: ``type_name=`` (placement) or ``tower_id=`` (upgrade): the price uses the buying tower's own
        modifier stack ([merge] CGameRules::CalculateTowerBuyPrice / CalculateUpgradePrice)."""
        return float(base) if self.pricer is None else float(self.pricer(base, x, y, **kw))

    def shop_price(self, obs: "Observation", ui: UiState, type_name: str) -> float | None:
        """Price of placing ``type_name`` at the hovered point of the own field (village discount there); with
        the cursor elsewhere, the price outside every aura. None for an unknown tower."""
        ti = self.catalog.tower(type_name)
        if ti is None:
            return None
        h = ui.hover
        if h is not None and h[0] == obs.my_board.map_side:
            return self._charged(ti.cost, h[1], h[2], type_name=type_name)
        return self._charged(ti.cost, type_name=type_name)

    def upgrade_offer(self, tv: "TowerView", path: int) -> tuple[int, str, float, str | None] | None:
        """``catalog.next_upgrade`` with the price the match charges at the tower's position."""
        nxt = self.catalog.next_upgrade(tv.type_name, tv.p1, tv.p2, path)
        if nxt is None:
            return None
        tier, name, base, icon = nxt
        return tier, name, self._charged(base, tv.x, tv.y, tower_id=tv.id), icon

    # ------------------------------------------------------------------------------------------
    # Geometry (pure; shared by draw and handle_click)
    # ------------------------------------------------------------------------------------------
    def buttons(self, obs: "Observation", ui: UiState) -> list[Button]:
        g = self.geo
        cash = self._cash(obs)
        out: list[Button] = []
        # tower shop (left panel)
        lx = g.left_panel[0]
        for i, t in enumerate(obs.me.loadout_towers or ()):
            price = self.shop_price(obs, ui, t)
            col, row = i % 2, i // 2
            out.append(Button(f"shop:{t}", (lx + 8 + col * 90, 168 + row * 98, 84, 94),
                              enabled=price is None or cash >= price))
        # upgrade panel (left panel)
        tv = self._own_tower(obs, ui.selected_tower)
        if tv is not None:
            y0 = 372
            for path in (0, 1):
                nxt = self.upgrade_offer(tv, path)
                out.append(Button(f"up:{path}", (lx + 4, y0 + 34 + path * 90, 180, 86),
                                  enabled=nxt is not None and cash >= nxt[2]))
            out.append(Button("sell", (lx + 4, y0 + 216, 86, 46)))
            if tv.targeting is not None and self._targets(tv):
                out.append(Button("target", (lx + 94, y0 + 216, 90, 46)))
            if tv.ability_ready:
                ready = any(s <= 0 for _slot, s in tv.ability_ready)
                out.append(Button("ability", (lx + 118, y0 + 2, 66, 28), enabled=ready))
            elif self._has_bank(tv):
                out.append(Button("withdraw", (lx + 118, y0 + 2, 66, 28)))
        # powers (right panel)
        rx = g.right_panel[0]
        for i, pv in enumerate(obs.me.powers or ()):
            out.append(Button(f"power:{pv.power}", (rx + 6, 206 + i * 74, 176, 70),
                              enabled=pv.uses_left > 0 and pv.ready_in <= 0))
        # sim speed (right panel)
        out.append(Button("speed:0", (rx + 6, 520, 32, 32)))
        for i, s in enumerate(SPEEDS):
            out.append(Button(f"speed:{s:g}", (rx + 42 + i * 36, 520, 34, 32)))
        # send menu (lower HUD)
        ly = g.lower[1]
        out.append(Button("toggle:camo", (8, ly + 34, 82, 92)))
        out.append(Button("toggle:regrow", (96, ly + 34, 82, 92)))
        for name, (x, y, w, h) in self._send_cells(obs):
            opt = self._send_option(obs, name)
            out.append(Button(f"send:{name}", (x, y, w, h), enabled=self._send_enabled(obs, ui, opt)))
        return out

    def button(self, key: str, obs: "Observation", ui: UiState) -> Button | None:
        for b in self.buttons(obs, ui):
            if b.key == key:
                return b
        return None

    def _send_cells(self, obs: "Observation") -> list[tuple[str, tuple[int, int, int, int]]]:
        g = self.geo
        top, bottom = self.catalog.send_rows()
        menu = [o.bloonset for o in obs.send_menu]
        if not top and not bottom:  # no layout file: menu order, split in two rows
            half = (len(menu) + 1) // 2
            top, bottom = tuple(menu[:half]), tuple(menu[half:])
        else:
            listed = set(top) | set(bottom)
            extra = tuple(m for m in menu if m not in listed)  # new sends after a data update
            bottom = bottom + extra
        x0, x1 = 192, g.lower[2] - 6
        ncol = max(len(top), len(bottom), 1)
        cw = (x1 - x0) // ncol
        out = []
        for r, row in enumerate((top, bottom)):
            for c, name in enumerate(row):
                out.append((name, (x0 + c * cw, g.lower[1] + 6 + r * 72, cw - 4, 68)))
        return out

    @staticmethod
    def _send_option(obs: "Observation", name: str) -> "SendOption | None":
        for o in obs.send_menu:
            if o.bloonset == name:
                return o
        return None

    @staticmethod
    def send_price(opt: "SendOption", camo: bool, regrow: bool) -> float | None:
        """Price with the toggled modifiers, or None when a toggled modifier is unavailable.

        ``camo_cost`` / ``regrow_cost`` are read as the full price with that modifier (WS5: BlueGroup1 with camo
        in round 12 = 92.4). With both toggled, the two factors are combined multiplicatively (display only)."""
        price = float(opt.cost)
        for on, mod in ((camo, opt.camo_cost), (regrow, opt.regrow_cost)):
            if on:
                if mod is None:
                    return None
                price *= float(mod) / float(opt.cost) if opt.cost else 1.0
        return price

    def _send_enabled(self, obs: "Observation", ui: UiState, opt: "SendOption | None") -> bool:
        if opt is None or not opt.unlocked:
            return False
        price = self.send_price(opt, ui.camo_toggle, ui.regrow_toggle)
        return price is not None and self._cash(obs) >= price

    def _targets(self, tv: "TowerView") -> bool:
        ti = self.catalog.tower(tv.type_name)
        return ti is not None and ti.base_range is not None

    def _has_bank(self, tv: "TowerView") -> bool:
        ti = self.catalog.tower(tv.type_name)
        if ti is None:
            return False
        names = ti.upgrade_names[1][: tv.p2] + ti.upgrade_names[0][: tv.p1]
        return any("Bank" in n for n in names)

    # ------------------------------------------------------------------------------------------
    # Input
    # ------------------------------------------------------------------------------------------
    def mouse_move(self, pos: tuple[int, int], ui: UiState) -> None:
        ui.mouse = pos
        ui.hover = self.transform.to_map(pos[0], pos[1])

    def handle_click(self, pos: tuple[int, int], obs: "Observation", ui: UiState, button: int = 1) -> list["Action"]:
        self.mouse_move(pos, ui)
        if button == 3:  # right click cancels
            self._cancel(ui)
            return []
        for b in self.buttons(obs, ui):
            if b.contains(pos):
                return self._press(b, obs, ui)
        hit = self.transform.to_map(pos[0], pos[1])
        if hit is not None:
            return self._field_click(hit, obs, ui)
        return []

    def handle_key(self, key: str, obs: "Observation", ui: UiState, shift: bool = False) -> list["Action"]:
        """``key`` is a pygame key name (``pygame.key.name``), e.g. ``"5"``, ``"backspace"``, ``"tab"``."""
        ui.shift = shift
        k = key.lower()
        if k in SHOP_KEYS:
            towers = obs.me.loadout_towers or ()
            i = SHOP_KEYS.index(k)
            if i < len(towers):
                b = self.button(f"shop:{towers[i]}", obs, ui)
                if b is not None:
                    return self._press(b, obs, ui)
            return []
        if k in POWER_KEYS:
            powers = obs.me.powers or ()
            i = POWER_KEYS.index(k)
            if i < len(powers):
                b = self.button(f"power:{powers[i].power}", obs, ui)
                if b is not None:
                    return self._press(b, obs, ui)
            return []
        simple = {",": "up:0", ".": "up:1", "backspace": "sell", "delete": "sell", "tab": "target"}
        if k in simple:
            b = self.button(simple[k], obs, ui)
            return self._press(b, obs, ui) if b is not None else []
        if k == "escape":
            self._cancel(ui)
        elif k == "space":
            ui.paused = not ui.paused
        elif k in ("[", "]"):
            i = SPEEDS.index(ui.speed) if ui.speed in SPEEDS else 0
            i = max(0, i - 1) if k == "[" else min(len(SPEEDS) - 1, i + 1)
            ui.speed = SPEEDS[i]
            ui.paused = False
        elif k == "f3":
            ui.debug = not ui.debug
        return []

    @staticmethod
    def _cancel(ui: UiState) -> None:
        ui.placing = None
        ui.placing_power = None
        ui.selected_tower = None

    def _press(self, b: Button, obs: "Observation", ui: UiState) -> list["Action"]:
        kind, _, arg = b.key.partition(":")
        if kind != "shop":
            ui.placing = None
        if kind != "power":
            ui.placing_power = None
        if kind == "speed":
            v = float(arg)
            if v == 0:
                ui.paused = not ui.paused
            else:
                ui.speed, ui.paused = v, False
            return []
        if kind == "toggle":
            if arg == "camo":
                ui.camo_toggle = not ui.camo_toggle
            else:
                ui.regrow_toggle = not ui.regrow_toggle
            return []
        # No client-side refusal: the Observation the UI holds can be a tick (or a frame of ticks) old, and the real
        # client checks current state. ``Button.enabled`` only greys the button; the match validates every action
        # and its ACTION_REJECTED result becomes the message (``observe``). Only a finished match is final.
        if obs.match_over:
            return []
        if kind == "shop":
            if ui.placing == arg:
                ui.placing = None
            else:
                ui.placing, ui.selected_tower = arg, None
            return []
        if kind == "send":
            return [SendBloons(arg, camo=ui.camo_toggle, regrow=ui.regrow_toggle)]
        if kind == "power":
            pi = self.catalog.power(arg)
            mode = pi.placement_mode if pi else "InstantUse"
            if mode == "InstantUse":
                return [ActivatePower(arg)]
            ui.placing_power = None if ui.placing_power == arg else arg
            ui.placing = None
            return []
        tv = self._own_tower(obs, ui.selected_tower)
        if tv is None:
            return []
        if kind == "up":
            return [UpgradeTower(tv.id, int(arg))]
        if kind == "sell":
            ui.selected_tower = None
            return [SellTower(tv.id)]
        if kind == "target":
            ti = self.catalog.tower(tv.type_name)
            modes = ti.target_modes if ti else ()
            if not modes:
                return []
            i = modes.index(tv.targeting) + 1 if tv.targeting in modes else 0
            return [SetTargeting(tv.id, modes[i % len(modes)])]
        if kind == "ability":
            return [UseAbility(tv.id)]
        if kind == "withdraw":
            return [WithdrawBank(tv.id)]
        return []

    def _field_click(self, hit: tuple[str, float, float], obs: "Observation", ui: UiState) -> list["Action"]:
        side, x, y = hit
        own = side == obs.my_board.map_side
        if obs.match_over:
            return []
        if ui.placing:
            if not own:
                return []
            t = ui.placing
            if not ui.shift:
                ui.placing = None
            return [PlaceTower(t, x, y)]
        if ui.placing_power:
            p = ui.placing_power
            pi = self.catalog.power(p)
            mode = pi.placement_mode if pi else "Tower"
            if not own:
                return []
            if mode == "TargetTower":
                tv = self._tower_at(obs, x, y)
                if tv is None:
                    return []
                ui.placing_power = None
                return [ActivatePower(p, target_tower_id=tv.id)]
            ui.placing_power = None
            return [ActivatePower(p, x=x, y=y)]
        if own:
            tv = self._tower_at(obs, x, y)
            ui.selected_tower = tv.id if tv is not None else None
        else:
            ui.selected_tower = None
        return []

    def _tower_at(self, obs: "Observation", x: float, y: float) -> "TowerView | None":
        best, best_d = None, None
        for t in obs.my_board.towers or ():
            ti = self.catalog.tower(t.type_name)
            r = max(10.0, ti.placement_radius if ti and ti.placement_radius else 10.0,
                    max(ti.placement_w, ti.placement_h) / 2 if ti else 0.0)
            d = (t.x - x) ** 2 + (t.y - y) ** 2
            if d <= r * r and (best_d is None or d < best_d):
                best, best_d = t, d
        return best

    # ------------------------------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------------------------------
    def draw(self, surface: Any, obs: "Observation", ui: UiState) -> None:
        self._draw_backgrounds(surface)
        btns = {b.key: b for b in self.buttons(obs, ui)}
        self._draw_stats(surface, obs)
        self._draw_shop(surface, obs, ui, btns)
        self._draw_upgrades(surface, obs, ui, btns)
        self._draw_right(surface, obs, ui, btns)
        self._draw_sends(surface, obs, ui, btns)
        hover = next((b for b in btns.values() if ui.mouse is not None and b.contains(ui.mouse)), None)
        if hover is not None:
            self._outline(surface, hover.rect, (255, 255, 255, 120))
        if obs.match_over:
            self._draw_game_over(surface, obs)

    # ---- pieces ----
    def _blit(self, surface: Any, frame: str | None, rect: tuple[int, int, int, int], *, fit: bool = False,
              flip_x: bool = False, alpha: int | None = None) -> bool:
        x, y, w, h = rect
        img = scaled(self.assets, frame, fit=(w, h), flip_x=flip_x) if fit else \
            scaled(self.assets, frame, (w, h), flip_x=flip_x)
        if img is None:
            return False
        if alpha is not None:
            img = img.copy()
            img.set_alpha(alpha)
        surface.blit(img, img.get_rect(center=(x + w // 2, y + h // 2)))
        return True

    def _box(self, surface: Any, rect: tuple[int, int, int, int], colour: tuple[int, int, int, int],
             radius: int = 8) -> None:
        import pygame

        x, y, w, h = rect
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(s, colour, s.get_rect(), border_radius=radius)
        surface.blit(s, (x, y))

    def _outline(self, surface: Any, rect: tuple[int, int, int, int], colour: tuple[int, int, int, int]) -> None:
        import pygame

        x, y, w, h = rect
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(s, colour, s.get_rect(), 2, border_radius=8)
        surface.blit(s, (x, y))

    def _text(self, surface: Any, text: str, pos: tuple[float, float], size: float = 0.7, *,
              colour: tuple[int, int, int] | None = None, anchor: str = "topleft",
              font: str = "oetztype_22_black_stroke") -> tuple[int, int, int, int]:
        return draw_text(surface, self.assets, text, pos, font=font, size=size, colour=colour, anchor=anchor)

    def _draw_backgrounds(self, surface: Any) -> None:
        import pygame

        g = self.geo
        for rect, frame, flip in ((g.left_panel, "side_hud_bg", False), (g.right_panel, "side_hud_bg", True),
                                  (g.centre, "centre_strip_bg", False)):
            if not self._blit(surface, frame, rect, flip_x=flip):
                pygame.draw.rect(surface, (205, 175, 130), rect)
        x, y, w, h = g.lower
        img = scaled(self.assets, "lower_hud_bg", (960, h))
        if img is not None:
            for tx in range(x, x + w, img.get_width()):
                surface.blit(img, (tx, y))
        else:
            pygame.draw.rect(surface, (205, 175, 130), g.lower)
        pygame.draw.line(surface, (90, 60, 30), (x, y), (x + w, y), 3)

    def _draw_stats(self, surface: Any, obs: "Observation") -> None:
        import pygame

        lx = self.geo.left_panel[0]
        self._box(surface, (lx + 4, 4, 180, 132), (25, 70, 150, 200), 12)
        # cash
        if not self._blit(surface, "cash_icon", (lx + 10, 12, 26, 30), fit=True):
            self._text(surface, "$", (lx + 14, 10), 1.0, colour=GOLD)
        self._text(surface, _money(obs.me.cash).lstrip("$"), (lx + 42, 8), 0.95,
                   font="oetztype_30_black_stroke", colour=GOLD)
        # income + timer
        period = self.income_period or 1.0
        frac = max(0.0, min(1.0, 1.0 - float(obs.next_income_in) / period))
        bx, by = lx + 8, 50
        if not self._blit(surface, "income_button_yellow", (bx, by, 34, 34), fit=True):
            pygame.draw.rect(surface, (230, 190, 30), (bx, by, 34, 34), border_radius=6)
        fill = scaled(self.assets, "income_button_green_timer_fill", fit=(32, 32))
        if fill is not None and frac > 0:
            fh = max(1, int(fill.get_height() * frac))
            surface.blit(fill, (bx + 1, by + 1 + fill.get_height() - fh),
                         (0, fill.get_height() - fh, fill.get_width(), fh))
        self._text(surface, f"+{int(obs.me.income or 0):,}", (lx + 48, 50), 0.85, colour=GREEN)
        self._text(surface, f"in {obs.next_income_in:.1f}s", (lx + 48, 72), 0.55)
        # lives
        if not self._blit(surface, "lives_icon", (lx + 10, 96, 28, 30), fit=True):
            pygame.draw.circle(surface, RED, (lx + 24, 111), 12)
        self._text(surface, str(obs.me.lives if obs.me.lives is not None else "?"), (lx + 46, 94), 0.9,
                   font="oetztype_30_black_stroke")
        self._text(surface, "TOWERS", (lx + 94, 146), 0.7, anchor="midtop")

    def _draw_shop(self, surface: Any, obs: "Observation", ui: UiState, btns: dict[str, Button]) -> None:
        import pygame

        for i, t in enumerate(obs.me.loadout_towers or ()):
            b = btns.get(f"shop:{t}")
            if b is None:
                continue
            x, y, w, h = b.rect
            ti = self.catalog.tower(t)
            if not self._blit(surface, "tower_thumbs_box", (x + 2, y, w - 4, 74)):
                self._box(surface, (x + 2, y, w - 4, 74), (200, 200, 210, 230))
            icon = ti.shop_icon if ti else None
            if icon and not b.enabled:
                icon = icon + "_greyed"
            if not self._blit(surface, icon, (x + 8, y + 6, w - 16, 62), fit=True):
                sprite = self.assets.tower_sprite(t, 0, 0)
                if sprite is not None:
                    img = sprite.surface
                    k = min(56 / img.get_width(), 56 / img.get_height(), 1.0)
                    img = pygame.transform.smoothscale(img, (int(img.get_width() * k), int(img.get_height() * k)))
                    surface.blit(img, img.get_rect(center=(x + w // 2, y + 37)))
                else:
                    self._text(surface, t[:8], (x + w // 2, y + 37), 0.5, anchor="center")
            price = self.shop_price(obs, ui, t)
            self._text(surface, _money(price) if price is not None else "?", (x + w // 2, y + 74), 0.65,
                       colour=GOLD if b.enabled else RED, anchor="midtop")
            if i < len(SHOP_KEYS):
                self._text(surface, SHOP_KEYS[i], (x + 6, y + 2), 0.55)
            if ui.placing == t:
                self._outline(surface, b.rect, (120, 255, 120, 255))

    def _draw_upgrades(self, surface: Any, obs: "Observation", ui: UiState, btns: dict[str, Button]) -> None:
        tv = self._own_tower(obs, ui.selected_tower)
        lx, y0 = self.geo.left_panel[0], 372
        if tv is None:
            self._text(surface, "Click a tower", (lx + 94, y0 + 40), 0.6, anchor="midtop", colour=GREY)
            self._text(surface, "to upgrade it", (lx + 94, y0 + 62), 0.6, anchor="midtop", colour=GREY)
            return
        ti = self.catalog.tower(tv.type_name)
        if not self._blit(surface, "upgrade_panel_top", (lx + 2, y0, 184, 32)):
            self._box(surface, (lx + 2, y0, 184, 32), (40, 120, 220, 230))
        order = ui.upgrade_orders.get(tv.id)
        self._text(surface, f"{tv.p1}/{tv.p2}", (lx + 10, y0 + 6), 0.7)
        if order:
            self._text(surface, "order " + "".join("L" if p == 0 else "R" for p in order), (lx + 50, y0 + 10), 0.5)
        for path in (0, 1):
            b = btns.get(f"up:{path}")
            if b is None:
                continue
            x, y, w, h = b.rect
            nxt = self.upgrade_offer(tv, path)
            frame = "upgrade_box_grey" if nxt is None else "upgrade_box_green" if b.enabled else "upgrade_box_red"
            if not self._blit(surface, frame, b.rect):
                col = (120, 120, 120, 230) if nxt is None else (90, 180, 50, 230) if b.enabled else (190, 40, 40, 230)
                self._box(surface, b.rect, col)
            tier_now = (tv.p1, tv.p2)[path]
            cell = scaled(self.assets, "upgrade_path_green_cell", (11, 11))
            for k in range(4):
                cx, cy = x + 8 + k * 14, y + h - 18
                self._box(surface, (cx, cy, 12, 12), (30, 30, 30, 200), 3)
                if k < tier_now:
                    if cell is not None:
                        surface.blit(cell, (cx, cy))
                    else:
                        self._box(surface, (cx + 1, cy + 1, 10, 10), (120, 255, 90, 255), 2)
            if nxt is None:
                self._text(surface, "MAX" if tier_now >= 4 else "PATH CLOSED", (x + w // 2, y + 30), 0.75,
                           anchor="midtop")
                continue
            tier, name, price, icon = nxt
            if not self._blit(surface, icon, (x + 6, y + 6, 54, 54), fit=True):
                self._box(surface, (x + 6, y + 6, 54, 54), (255, 255, 255, 60))
            words, lines, cur = name.split(), [], ""
            for wd in words:
                if len(cur) + len(wd) + 1 > 12 and cur:
                    lines.append(cur)
                    cur = wd
                else:
                    cur = (cur + " " + wd).strip()
            lines.append(cur)
            for li, line in enumerate(lines[:3]):
                self._text(surface, line, (x + 64, y + 6 + li * 17), 0.5)
            self._text(surface, _money(price), (x + w - 6, y + h - 6), 0.75, colour=GOLD, anchor="bottomright")
            self._text(surface, "," if path == 0 else ".", (x + w - 10, y + 2), 0.5, anchor="topright")
        b = btns.get("sell")
        if b is not None:
            if not self._blit(surface, "sell_box", b.rect):
                self._box(surface, b.rect, (190, 40, 40, 230))
            self._text(surface, "SELL", (b.center[0], b.rect[1] + 4), 0.55, anchor="midtop")
            self._text(surface, _money(tv.sell_value), (b.center[0], b.rect[1] + 22), 0.6, colour=GOLD,
                       anchor="midtop")
        b = btns.get("target")
        if b is not None:
            if not self._blit(surface, "target_box", b.rect):
                self._box(surface, b.rect, (200, 200, 210, 230))
            self._text(surface, "TARGET", (b.center[0], b.rect[1] + 4), 0.5, anchor="midtop", colour=GREY)
            self._text(surface, str(tv.targeting), (b.center[0], b.rect[1] + 22), 0.6, anchor="midtop")
        for key, label in (("ability", "ABILITY"), ("withdraw", "BANK")):
            b = btns.get(key)
            if b is not None:
                if not self._blit(surface, "rect_button", b.rect):
                    self._box(surface, b.rect, (40, 140, 230, 230))
                self._text(surface, label, b.center, 0.5, anchor="center", colour=None if b.enabled else GREY)
        if ti is None:
            self._text(surface, tv.type_name, (lx + 10, y0 + 300), 0.5)

    def _draw_right(self, surface: Any, obs: "Observation", ui: UiState, btns: dict[str, Button]) -> None:
        import pygame

        rx = self.geo.right_panel[0]
        # opponent
        self._box(surface, (rx + 4, 4, 180, 98), (150, 35, 35, 200), 12)
        self._text(surface, "OPPONENT", (rx + 94, 8), 0.7, anchor="midtop")
        op = obs.opponent
        self._text(surface, f"Lives {op.lives if op.lives is not None else '?'}", (rx + 12, 36), 0.6)
        self._text(surface, f"Cash {_money(op.cash)}", (rx + 12, 56), 0.6)
        self._text(surface, f"Income {('+%d' % int(op.income)) if op.income is not None else '?'}",
                   (rx + 12, 76), 0.6)
        # round
        self._box(surface, (rx + 4, 108, 180, 66), (25, 70, 150, 200), 12)
        self._text(surface, f"ROUND {obs.round}", (rx + 94, 112), 0.9, anchor="midtop",
                   font="oetztype_30_black_stroke")
        sub = obs.round_phase.replace("_", " ").lower()
        if obs.next_round_in is not None:
            sub = f"next in {obs.next_round_in:.1f}s"
        self._text(surface, sub, (rx + 94, 148), 0.55, anchor="midtop")
        # powers
        self._text(surface, "BOOSTS", (rx + 94, 182), 0.7, anchor="midtop")
        for i, pv in enumerate(obs.me.powers or ()):
            b = btns.get(f"power:{pv.power}")
            if b is None:
                continue
            x, y, w, h = b.rect
            pi = self.catalog.power(pv.power)
            sq = (x, y, 70, 68)
            if not self._blit(surface, "boost_button" if b.enabled else "boost_button_greyed", sq):
                self._box(surface, sq, (40, 140, 230, 230) if b.enabled else (120, 120, 120, 230))
            icon = pi.hud_icon if pi else None
            if icon and not b.enabled:
                icon += "_greyed"
            if not self._blit(surface, icon, (x + 8, y + 8, 54, 52), fit=True):
                self._text(surface, pv.power.split("_")[-1][:6], (x + 35, y + 34), 0.45, anchor="center")
            if pv.ready_in > 0 and pi and pi.max_cooldown > 0:
                frac = max(0.0, min(1.0, pv.ready_in / pi.max_cooldown))
                fh = int(64 * frac)
                self._box(surface, (x + 3, y + 2 + 64 - fh, 64, fh), (200, 30, 30, 110), 6)
            if ui.placing_power == pv.power:
                self._outline(surface, sq, (255, 160, 40, 255))
            label = pv.power.split("_", 1)[-1].replace("RedHotSpikes", "Red Hot Spikes").replace("Boost", " Boost")
            label = label.strip()
            kind = pv.power.split("_", 1)[0].replace("Power", "")
            if label == "Boost":
                label = f"{kind} Boost"
            self._text(surface, label[:16], (x + 76, y + 4), 0.5)
            self._text(surface, f"x{pv.uses_left}", (x + 76, y + 24), 0.7, colour=GOLD)
            status = "READY" if b.enabled else ("USED UP" if pv.uses_left <= 0 else f"{pv.ready_in:.0f}s")
            self._text(surface, status, (x + 76, y + 46), 0.55, colour=GREEN if b.enabled else GREY)
            if i < len(POWER_KEYS):
                self._text(surface, POWER_KEYS[i], (x + 6, y + 2), 0.55)
        # incoming sends on my side
        self._text(surface, "INCOMING", (rx + 10, 432), 0.55)
        inc = obs.my_board.incoming_sends
        if inc is None:
            self._text(surface, "hidden", (rx + 10, 452), 0.5, colour=GREY)
        else:
            for k, s in enumerate(inc[:5]):
                si = self.catalog.send(s.bloonset)
                sp = self.assets.bloon_sprite(si.bloon, s.camo, s.regrow) if si else None
                cx, cy = rx + 22 + k * 34, 470
                if sp is not None:
                    img = sp.surface
                    kk = min(28 / img.get_width(), 34 / img.get_height())
                    img = pygame.transform.smoothscale(img, (int(img.get_width() * kk), int(img.get_height() * kk)))
                    surface.blit(img, img.get_rect(center=(cx, cy)))
                else:
                    pygame.draw.circle(surface, (200, 60, 60), (cx, cy), 10)
        # sim speed controls
        self._text(surface, "SIM SPEED", (rx + 10, 498), 0.55)
        for key in ["speed:0"] + [f"speed:{s:g}" for s in SPEEDS]:
            b = btns[key]
            v = float(key.split(":")[1])
            active = ui.paused if v == 0 else (not ui.paused and ui.speed == v)
            self._box(surface, b.rect, (60, 170, 60, 240) if active else (30, 60, 120, 220), 6)
            if v == 0:
                if not self._blit(surface, "pause_icon", (b.rect[0] + 6, b.rect[1] + 6, 20, 20), fit=True):
                    self._text(surface, "II", b.center, 0.6, anchor="center")
            else:
                self._text(surface, f"{v:g}x", b.center, 0.6, anchor="center")
        self._text(surface, f"t {obs.time:6.1f}s  tick {obs.tick}", (rx + 10, 558), 0.45, colour=GREY)
        for k, m in enumerate(ui.messages[-MAX_MESSAGES:]):
            self._text(surface, m[:34], (rx + 6, 578 + k * 15), 0.36, colour=RED)

    def _draw_sends(self, surface: Any, obs: "Observation", ui: UiState, btns: dict[str, Button]) -> None:
        import pygame

        ly = self.geo.lower[1]
        self._text(surface, "SEND BLOONS", (94, ly + 8), 0.65, anchor="midtop")
        for key, label, camo, regrow in (("toggle:camo", "CAMO", True, False),
                                         ("toggle:regrow", "REGROW", False, True)):
            b = btns[key]
            on = ui.camo_toggle if camo else ui.regrow_toggle
            x, y, w, h = b.rect
            if not self._blit(surface, "bloon_type_toggle" if on else "bloon_type_bg", (x + 6, y, w - 12, 66)):
                self._box(surface, (x + 6, y, w - 12, 66), (90, 200, 40, 230) if on else (50, 50, 60, 230))
            sp = self.assets.bloon_sprite("Red", camo, regrow)
            if sp is not None:
                img = sp.surface
                kk = min(38 / img.get_width(), 46 / img.get_height())
                img = pygame.transform.smoothscale(img, (int(img.get_width() * kk), int(img.get_height() * kk)))
                surface.blit(img, img.get_rect(center=(x + w // 2, y + 33)))
            self._text(surface, label, (x + w // 2, y + 70), 0.5, anchor="midtop", colour=GREEN if on else GREY)
        cash = self._cash(obs)
        for name, rect in self._send_cells(obs):
            b = btns.get(f"send:{name}")
            opt = self._send_option(obs, name)
            x, y, w, h = rect
            self._box(surface, rect, (25, 70, 150, 215) if (b and b.enabled) else (40, 50, 70, 215), 8)
            si = self.catalog.send(name)
            bloon = si.bloon if si else name.split("Group")[0].split("Spaced")[0]
            camo = ui.camo_toggle and opt is not None and opt.camo_cost is not None
            regrow = ui.regrow_toggle and opt is not None and opt.regrow_cost is not None
            sp = self.assets.bloon_sprite(bloon, camo, regrow)
            if sp is not None:
                img = sp.surface
                kk = min(34 / img.get_width(), 44 / img.get_height(), 0.9)
                img = pygame.transform.smoothscale(img, (max(1, int(img.get_width() * kk)),
                                                         max(1, int(img.get_height() * kk))))
                surface.blit(img, img.get_rect(center=(x + 20, y + h // 2)))
            else:
                pygame.draw.circle(surface, BLOON_COLOURS.get(bloon, (200, 200, 200)), (x + 20, y + h // 2), 13)
            if si is not None:
                self._text(surface, f"x{si.quantity}", (x + w - 4, y + 2), 0.45, anchor="topright")
            if "Spaced" in name:
                self._text(surface, "spaced", (x + 38, y + 2), 0.38, colour=GREY)
            if opt is None:
                continue
            price = self.send_price(opt, ui.camo_toggle, ui.regrow_toggle)
            self._text(surface, _short_money(price) if price is not None else "--", (x + w - 4, y + 22), 0.6,
                       colour=GOLD if price is not None and cash >= price else RED, anchor="topright")
            eco = opt.income_change
            self._text(surface, _signed(eco), (x + w - 4, y + 44), 0.55, colour=GREEN if eco >= 0 else RED,
                       anchor="topright")
            if not opt.unlocked or price is None:
                self._box(surface, rect, (0, 0, 0, 100), 8)
                self._blit(surface, "bloon_padlock", (x + 8, y + h // 2 - 14, 22, 30), fit=True)

    def _draw_game_over(self, surface: Any, obs: "Observation") -> None:
        import pygame

        w, h = self.geo.size
        shade = pygame.Surface((w, h), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 110))
        surface.blit(shade, (0, 0))
        won = obs.winner == obs.player
        frame = "winner_banner" if won else "loser_banner"
        self._blit(surface, frame, (w // 2 - 260, h // 2 - 120, 520, 160), fit=True)
        text = "VICTORY!" if won else ("DRAW" if obs.winner is None else "DEFEAT")
        self._text(surface, text, (w // 2, h // 2 - 40), 1.6, anchor="center", font="oetztype_44")
        self._text(surface, "Close the window to quit", (w // 2, h // 2 + 30), 0.7, anchor="center")
