"""A stand-in "game window" for offline closed-loop tests: a real bloonsim ``Match`` drawn by the bloonsim UI,
captured as degraded frames, and driven by screen-point clicks / keys exactly like the live client.  [IO]

``SimGameWindow`` implements both a capture source (``grab()``) and an ``InputBackend``: a click at a screen point
is mapped back to the UI canvas (through the same ``WindowInfo`` / embedding a real capture would have) and
handled by ``bloonsim.ui.hud.Hud`` -- the human UI's own input code -- whose actions go to the match. ``sleep``
advances the match clock, so timing and verification run in game time. Nothing touches the real screen or input.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from bloonsim.screen.geometry import FrameGeometry, WindowInfo
from bloonsim.screen.synth import Degrade, SimUiRenderer, embed, ensure_pygame

DT = 1.0 / 60.0


@dataclass
class SimGameWindow:
    gd: Any
    map_name: str = "park"
    loadouts: tuple[tuple[str, ...], tuple[str, ...]] = (("DartMonkey", "TackTower", "BananaFarm"),
                                                         ("DartMonkey", "BombTower", "BananaFarm"))
    degrade: Degrade = field(default_factory=lambda: Degrade(scale=1.25, offset=(14, 40), pad=(10, 10), noise=3.0))
    window_origin_pt: tuple[float, float] = (100.0, 60.0)
    backing_scale: float = 2.0
    seed: int = 1
    me: int = 0
    log: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        ensure_pygame()
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.ui.hud import Hud, UiState
        from bloonsim.ui.render import Layout

        cfg = MatchConfig(map_name=self.map_name, loadouts=(Loadout(self.loadouts[0]), Loadout(self.loadouts[1])),
                          seed=self.seed)
        self.match = Match.new(cfg, self.gd)
        self.renderer = SimUiRenderer(self.map_name, gd=self.gd)
        self.ui = UiState()
        self.hud = Hud(self.renderer.assets, self.renderer.catalog, Layout())
        self._frame_i = 0
        self._last_geo: FrameGeometry | None = None

    # ---- clock ----
    def now(self) -> float:
        return self.match.tick * DT

    def advance(self, seconds: float) -> None:
        n = max(0, int(round(seconds / DT)))
        if n:
            self.match.step(n)

    # ---- capture ----
    def window(self, frame_shape: tuple[int, ...]) -> WindowInfo:
        h, w = frame_shape[:2]
        return WindowInfo(self.window_origin_pt[0], self.window_origin_pt[1], w / self.backing_scale,
                          h / self.backing_scale, self.backing_scale, 4242, "bloonsim", "SimGameWindow")

    def observation(self) -> Any:
        return self.match.observe(self.me)

    def grab(self) -> tuple[np.ndarray, WindowInfo]:
        obs = self.observation()
        self.hud.observe(obs, self.ui)
        canvas = self.renderer.render(obs, self.ui)
        d = self.degrade
        d = Degrade(d.scale, d.offset, d.pad, d.noise, d.blur, d.background, d.jpeg_quality, d.seed + self._frame_i)
        self._frame_i += 1
        frame, geo = embed(canvas, d)
        win = self.window(frame.shape)
        self._last_geo = geo.with_window(win)
        return frame, win

    @property
    def true_geometry(self) -> FrameGeometry:
        if self._last_geo is None:
            self.grab()
        assert self._last_geo is not None
        return self._last_geo

    # ---- input (InputBackend) ----
    def _canvas(self, x: float, y: float) -> tuple[int, int]:
        geo = self.true_geometry
        fx, fy = geo.window.screen_to_frame(x, y)
        d = self.degrade
        return int(round((fx - d.offset[0]) / d.scale)), int(round((fy - d.offset[1]) / d.scale))

    def _submit(self, actions: Sequence[Any]) -> None:
        if actions:
            self.match.submit(self.me, list(actions))
            self.log.append("actions " + ", ".join(type(a).__name__ for a in actions))

    def move(self, x: float, y: float) -> None:
        self.hud.mouse_move(self._canvas(x, y), self.ui)

    def click(self, x: float, y: float, button: str = "left") -> None:
        pos = self._canvas(x, y)
        self.log.append(f"click {pos}")
        self._submit(self.hud.handle_click(pos, self.observation(), self.ui, 1 if button == "left" else 3))

    def down(self, x: float, y: float) -> None:  # the bloonsim UI has no drag: press = click
        self.click(x, y)

    def up(self, x: float, y: float) -> None:
        self.move(x, y)

    def key(self, name: str) -> None:
        self.log.append(f"key {name}")
        self._submit(self.hud.handle_key(name, self.observation(), self.ui))

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)
