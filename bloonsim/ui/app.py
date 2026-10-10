"""The pygame application loop.  [WS6]

Each frame: poll events -> ``HumanPlayer`` queue; ``RealtimePacer.ticks_due(wall_dt)`` -> ``runner.drive`` that
many ticks; draw the human's latest Observation (plus an opt-in debug overlay of the full state). Speed keys
change ``RealtimePacer.speed`` (pause, 1x, 2x, 4x, ...). Speed never changes results. Every session writes a
``ReplayLog``.

Drivers: ``MatchDriver`` runs the real match (WS5 ``Match`` + ``runner.drive``). Until the engine lands,
``main`` falls back to ``bloonsim.ui.dev.FakeDriver`` (a toy preview, clearly bannered) so the window can be used
and tested. ``--dev`` forces the preview.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Sequence

from bloonsim.constants import DT, FRAME_REMAINDER_EPSILON, MAX_TICKS_PER_FRAME

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo, Player
    from bloonsim.players.replay import ReplayLog
    from bloonsim.ui.catalog import UiCatalog

DEFAULT_TOWERS = ("DartMonkey", "TackTower", "BananaFarm")
DIGEST_EVERY_TICKS = 60


@dataclass(slots=True)
class UiOptions:
    scale: float = 2.0  # window px per map px (two 240x320 sides side by side + HUD)
    speed: float = 1.0
    human_player: int = 0
    debug_overlay: bool = False  # draw full state (reveals hidden info: off by default)
    record_replay: str | None = None  # path for the session's ReplayLog
    fps: int = 60


# --------------------------------------------------------------------------------------------------
# Pacing
# --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class FallbackPacer:
    """Same rule as ``runner.RealtimePacer`` (ES §1.1), used only while WS5's pacer is a stub:
    ``acc += frameDt * speed``, ``acc = min(acc, 6*dt*speed)``, run whole ticks, zero a remainder < 0.001."""

    dt: float
    speed: float = 1.0
    max_ticks_per_frame: int = MAX_TICKS_PER_FRAME
    paused: bool = False
    _carry: float = 0.0

    def ticks_due(self, wall_dt: float) -> int:
        if self.paused:
            return 0
        acc = self._carry + wall_dt * self.speed
        acc = min(acc, self.max_ticks_per_frame * self.dt * self.speed)
        n = int(acc / self.dt + 1e-9)
        acc -= n * self.dt
        self._carry = 0.0 if acc < FRAME_REMAINDER_EPSILON else acc
        return n


def make_pacer(speed: float) -> Any:
    from bloonsim.match.runner import RealtimePacer

    pacer = RealtimePacer(dt=DT, speed=speed)
    try:
        pacer.ticks_due(0.0)
    except NotImplementedError:
        return FallbackPacer(dt=DT, speed=speed)
    return pacer


# --------------------------------------------------------------------------------------------------
# Players, info, recording
# --------------------------------------------------------------------------------------------------


def build_match_info(config: "MatchConfig", gd: "GameData", player: int) -> "MatchInfo":
    """MatchInfo from the config (WS5 may provide its own builder; this mirrors MatchInfo's documentation)."""
    from bloonsim.match.config import Visibility
    from bloonsim.players.base import MatchInfo

    vis = config.visibility[player]
    me, opp = config.loadouts[player], config.loadouts[1 - player]
    forced = tuple(getattr(gd.rules, "forced_powers", ()) or ())
    show_opp = vis.opponent_loadout == Visibility.EXACT
    return MatchInfo(player=player, map_name=config.map_name, my_map_side=config.map_sides[player],
                     opponent_map_side=config.map_sides[1 - player], my_towers=me.towers,
                     my_powers=me.powers or forced, opponent_towers=opp.towers if show_opp else None,
                     opponent_powers=(opp.powers or forced) if show_opp else None, mode=config.mode,
                     ruleset=config.ruleset, dt=DT, is_host=player == config.unknowns.host_slot,
                     data_fingerprint=gd.fingerprint)


class RecordingPlayer:
    """Wraps a player and logs every returned action as the runner stamps it (obs.tick + reaction delay)."""

    def __init__(self, inner: "Player", index: int, log: "ReplayLog", reaction_delay_ticks: int = 0) -> None:
        self.inner = inner
        self.index = index
        self.log = log
        self.delay = reaction_delay_ticks
        self.name = getattr(inner, "name", "player")
        self._seq = 0

    def reset(self, info: "MatchInfo") -> None:
        self.inner.reset(info)

    def act(self, obs: "Observation") -> Sequence["Action"]:
        from bloonsim.match.actions import StampedAction

        actions = tuple(self.inner.act(obs))
        for a in actions:
            self.log.actions.append(StampedAction(obs.tick + self.delay, self.index, self._seq, a))
            self._seq += 1
        return actions


def save_replay(log: "ReplayLog", path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        log.save(path)
        return path
    except NotImplementedError:  # WS5 format not there yet: keep the data as a pickle beside it
        import pickle

        alt = path.with_suffix(".pkl")
        with alt.open("wb") as f:
            pickle.dump(log, f)
        return alt


class MatchDriver:
    """The real match: ``Match.new`` + ``runner.drive`` (WS5)."""

    dev_preview = False

    def __init__(self, config: "MatchConfig", gd: "GameData", players: tuple["Player", "Player"],
                 human_index: int = 0, log: "ReplayLog | None" = None) -> None:
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot

        self.match = Match.new(config, gd)
        self.config = config
        self.gd = gd
        self.human_index = human_index
        self.log = log
        self.players = players
        self.slots = (PlayerSlot(players[0]), PlayerSlot(players[1]))
        for i, p in enumerate(players):
            p.reset(self.info(i))
        self._initial = self.match.observe(human_index)
        self._next_digest = 0

    def info(self, player: int) -> "MatchInfo":
        builder = getattr(self.match, "info", None)
        if callable(builder):
            try:
                return builder(player)
            except NotImplementedError:
                pass
        return build_match_info(self.config, self.gd, player)

    @property
    def tick(self) -> int:
        return self.match.tick

    @property
    def over(self) -> bool:
        return self.match.result is not None

    def advance(self, n_ticks: int) -> None:
        from bloonsim.match.runner import drive

        while n_ticks > 0 and not self.over:
            if self.log is not None and self.tick >= self._next_digest:
                self._digest()
            step = n_ticks if self.log is None else min(n_ticks, self._next_digest - self.tick)
            drive(self.match, self.slots, step)
            n_ticks -= step

    def _digest(self) -> None:
        from bloonsim.match.snapshot import state_digest

        try:
            self.log.digests[self.tick] = state_digest(self.match.state)  # type: ignore[union-attr]
        except NotImplementedError:
            pass
        self._next_digest = self.tick + DIGEST_EVERY_TICKS

    def observation(self) -> "Observation":
        human = self.players[self.human_index]
        inner = getattr(human, "inner", human)
        obs = getattr(inner, "last_obs", None)
        if self.over:
            return self.match.observe(self.human_index)
        return obs if obs is not None else self._initial


# --------------------------------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------------------------------


def _fit_scale(requested: float, canvas: tuple[int, int]) -> float:
    import pygame

    try:
        sizes = pygame.display.get_desktop_sizes()
    except (AttributeError, pygame.error):
        sizes = []
    if not sizes:
        return requested
    dw, dh = sizes[0]
    from bloonsim.ui.render import CANVAS_SCALE

    fit = CANVAS_SCALE * min((dw - 40) / canvas[0], (dh - 100) / canvas[1])
    return max(0.5, min(requested, fit))


def _letterbox(win: tuple[int, int], canvas: tuple[int, int]) -> tuple[float, int, int]:
    k = min(win[0] / canvas[0], win[1] / canvas[1])
    return k, int((win[0] - canvas[0] * k) / 2), int((win[1] - canvas[1] * k) / 2)


def run_ui(config: "MatchConfig", opponent: "Player", gd: "GameData", options: UiOptions | None = None, *,
           driver: Any = None, catalog: "UiCatalog | None" = None, max_frames: int | None = None,
           screenshot: str | None = None, script: Callable[[int, Any], None] | None = None) -> Any:
    """Play ``config`` against ``opponent`` in a window.

    Test hooks: ``driver`` (e.g. a ``FakeDriver``), ``max_frames`` (stop after N frames, each a fixed 1/60 s of
    wall time so runs are reproducible), ``screenshot`` (save the last frame as PNG), ``script(frame, app)`` (called
    every frame before input is polled, e.g. to post synthetic events). Returns the final ``UiState``."""
    import pygame

    from bloonsim.players.replay import ReplayLog
    from bloonsim.ui.assets import make_asset_store
    from bloonsim.ui.catalog import make_catalog
    from bloonsim.ui.hud import Hud, UiState
    from bloonsim.ui.human import HumanPlayer
    from bloonsim.ui.render import Layout, Renderer

    options = options or UiOptions()
    catalog = catalog or make_catalog(gd)
    human = HumanPlayer()
    log: ReplayLog | None = None
    if driver is None:
        h = options.human_player
        log = ReplayLog(config=config, data_fingerprint=getattr(gd, "fingerprint", ""))
        wrapped = [RecordingPlayer(human, h, log), RecordingPlayer(opponent, 1 - h, log)]
        players = (wrapped[0], wrapped[1]) if h == 0 else (wrapped[1], wrapped[0])
        driver = MatchDriver(config, gd, players, human_index=h, log=log)
    else:
        human = _find_human(driver) or human

    pygame.init()
    layout = Layout()
    cw, ch = layout.size
    scale = _fit_scale(options.scale, (cw, ch)) if max_frames is None else options.scale
    k0 = scale / 2.0
    window = pygame.display.set_mode((int(cw * k0), int(ch * k0)), pygame.RESIZABLE)
    canvas = pygame.Surface((cw, ch))
    assets = make_asset_store(catalog.json_root)
    map_name = driver.info(driver.human_index).map_name
    pygame.display.set_caption(f"bloonsim - {catalog.map_display_name(map_name)}"
                               + (" (DEV PREVIEW)" if getattr(driver, "dev_preview", False) else ""))
    hud = Hud(assets, catalog, layout)
    renderer = Renderer(canvas, assets, layout.transform(), catalog=catalog, map_name=map_name, layout=layout)
    ui = UiState(speed=options.speed, debug=options.debug_overlay)
    pacer = make_pacer(options.speed)
    clock = pygame.time.Clock()
    app = _App(window, canvas, hud, renderer, ui, human, driver, (cw, ch))
    frame = 0
    try:
        while not ui.quit:
            wall_dt = clock.tick(options.fps) / 1000.0 if max_frames is None else 1.0 / 60.0
            if script is not None:
                script(frame, app)
            app.poll()
            pacer.speed, pacer.paused = ui.speed, ui.paused
            obs = driver.observation()
            if not ui.paused:
                human.hover(ui.hover, obs)
            driver.advance(pacer.ticks_due(wall_dt))
            app.draw()
            frame += 1
            if max_frames is not None and frame >= max_frames:
                break
        if screenshot:
            Path(screenshot).parent.mkdir(parents=True, exist_ok=True)
            pygame.image.save(canvas, screenshot)
    finally:
        if log is not None and options.record_replay and driver.tick > 0:
            saved = save_replay(log, Path(options.record_replay))
            print(f"replay saved to {saved}", file=sys.stderr)
        pygame.display.quit()
    return ui


def _find_human(driver: Any) -> Any:
    from bloonsim.ui.human import HumanPlayer

    for p in getattr(driver, "players", ()):
        inner = getattr(p, "inner", p)
        if isinstance(inner, HumanPlayer):
            return inner
    return None


class _App:
    """Per-frame input and drawing (kept separate so tests can post events and inspect state)."""

    def __init__(self, window: Any, canvas: Any, hud: Any, renderer: Any, ui: Any, human: Any, driver: Any,
                 canvas_size: tuple[int, int]) -> None:
        self.window, self.canvas, self.hud, self.renderer = window, canvas, hud, renderer
        self.ui, self.human, self.driver, self.canvas_size = ui, human, driver, canvas_size

    def to_canvas(self, pos: tuple[int, int]) -> tuple[int, int]:
        k, ox, oy = _letterbox(self.window.get_size(), self.canvas_size)
        return int((pos[0] - ox) / k), int((pos[1] - oy) / k)

    def poll(self) -> None:
        import pygame

        obs = self.driver.observation()
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.ui.quit = True
            elif ev.type == pygame.VIDEORESIZE:
                self.window = pygame.display.get_surface()
            elif ev.type == pygame.MOUSEMOTION:
                self.hud.mouse_move(self.to_canvas(ev.pos), self.ui)
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button in (1, 3):
                self.ui.shift = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
                for a in self.hud.handle_click(self.to_canvas(ev.pos), obs, self.ui, button=ev.button):
                    self.human.push(a)
            elif ev.type == pygame.KEYDOWN:
                shift = bool(ev.mod & pygame.KMOD_SHIFT)
                for a in self.hud.handle_key(pygame.key.name(ev.key), obs, self.ui, shift=shift):
                    self.human.push(a)
            elif ev.type == pygame.KEYUP and ev.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
                self.ui.shift = False

    def draw(self) -> None:
        import pygame

        obs = self.driver.observation()
        self.hud.observe(obs, self.ui)
        self.canvas.fill((30, 30, 30))
        self.renderer.draw(obs, self.ui)
        self.hud.draw(self.canvas, obs, self.ui)
        if getattr(self.driver, "dev_preview", False):
            from bloonsim.ui.render import draw_text

            draw_text(self.canvas, self.hud.assets, "DEV PREVIEW - toy driver, not the simulator",
                      (self.hud.geo.centre[0] + self.hud.geo.centre[2] // 2, self.hud.geo.lower[1] - 30),
                      font="oetztype_22_black_stroke", size=0.75, colour=(255, 220, 80), anchor="center")
        win = self.window
        if win.get_size() == self.canvas_size:
            win.blit(self.canvas, (0, 0))
        else:
            k, ox, oy = _letterbox(win.get_size(), self.canvas_size)
            win.fill((0, 0, 0))
            size = (max(1, int(self.canvas_size[0] * k)), max(1, int(self.canvas_size[1] * k)))
            win.blit(pygame.transform.smoothscale(self.canvas, size), (ox, oy))
        pygame.display.flip()


# --------------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bloonsim.ui", description="Play bloonsim in a window.")
    p.add_argument("--map", default="park", help="LevelDefinitions map name (default park)")
    p.add_argument("--opponent", default="idle", choices=("idle", "scripted"), help="opponent player")
    p.add_argument("--towers", default=",".join(DEFAULT_TOWERS), help="your loadout, comma separated")
    p.add_argument("--opponent-towers", default=None, help="opponent loadout (default: same as yours)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--side", type=int, default=0, choices=(0, 1), help="your player index (0 = left side)")
    p.add_argument("--speed", type=float, default=1.0, help="initial sim speed (sim-only: 1, 2, 4, 8)")
    p.add_argument("--scale", type=float, default=2.0, help="window px per map px (shrinks to fit the screen)")
    p.add_argument("--record", default=None, help="replay file (default ~/.bloonsim/replays/<map>-<seed>.json)")
    p.add_argument("--no-record", action="store_true")
    p.add_argument("--debug", action="store_true", help="debug overlay (paths, bloon ids)")
    p.add_argument("--dev", action="store_true", help="force the toy DEV PREVIEW driver")
    p.add_argument("--frames", type=int, default=None, help="stop after N frames (headless capture)")
    p.add_argument("--screenshot", default=None, help="save the last frame to this PNG")
    return p


def _make_opponent(kind: str, towers: tuple[str, ...]) -> Any:
    if kind == "scripted":
        from bloonsim.players.scripted import ScriptConfig, ScriptedPlayer

        return ScriptedPlayer(ScriptConfig(towers=towers))
    from bloonsim.players.idle import IdlePlayer

    return IdlePlayer()


def _load_gd() -> Any:
    from bloonsim.data.gamedata import load_game_data

    try:
        return load_game_data()
    except NotImplementedError:
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m bloonsim.ui --map park --opponent scripted --towers DartMonkey,BananaFarm,...``."""
    args = _parser().parse_args(argv)
    if args.screenshot and args.frames is not None:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    towers = tuple(t for t in args.towers.split(",") if t)
    opp_towers = tuple(t for t in (args.opponent_towers or args.towers).split(",") if t)
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.ui.catalog import make_catalog

    h = args.side
    loadouts = (Loadout(towers), Loadout(opp_towers)) if h == 0 else (Loadout(opp_towers), Loadout(towers))
    config = MatchConfig(map_name=args.map, loadouts=loadouts, seed=args.seed)
    record = None if args.no_record else (args.record or str(Path.home() / ".bloonsim" / "replays" /
                                                             f"{args.map}-seed{args.seed}.json"))
    options = UiOptions(scale=args.scale, speed=args.speed, human_player=h, debug_overlay=args.debug,
                        record_replay=record)
    opponent = _make_opponent(args.opponent, opp_towers)
    gd = None if args.dev else _load_gd()
    catalog = make_catalog(gd)
    if not catalog.available:
        print("game_data/Assets/JSON not found (set BLOONSIM_GAME_DATA)", file=sys.stderr)
        return 2
    if args.map not in catalog.map_names():
        print(f"unknown map {args.map!r}; maps: {', '.join(catalog.map_names())}", file=sys.stderr)
        return 2
    driver = None
    if gd is not None:
        try:
            run_ui(config, opponent, gd, options, catalog=catalog, max_frames=args.frames,
                   screenshot=args.screenshot)
            return 0
        except NotImplementedError as e:
            print(f"engine not available yet ({e}); running the DEV PREVIEW instead", file=sys.stderr)
    else:
        print("game data layer (WS1) not available yet; running the DEV PREVIEW", file=sys.stderr)
    from bloonsim.ui.dev import FakeDriver
    from bloonsim.ui.human import HumanPlayer

    human = HumanPlayer()
    opp = opponent
    try:
        opp.reset(_dev_info(catalog, args.map, 1 - h, opp_towers))
    except NotImplementedError:
        print(f"{args.opponent} player not available yet; using idle", file=sys.stderr)
        from bloonsim.players.idle import IdlePlayer

        opp = IdlePlayer()
    players = (human, opp) if h == 0 else (opp, human)
    driver = FakeDriver(catalog, args.map, players, (loadouts[0].towers, loadouts[1].towers), human_index=h)
    run_ui(config, opp, gd, options, driver=driver, catalog=catalog, max_frames=args.frames,
           screenshot=args.screenshot)
    return 0


def _dev_info(catalog: "UiCatalog", map_name: str, player: int, towers: tuple[str, ...]) -> "MatchInfo":
    from bloonsim.ui.dev import FakeMatch

    fm = FakeMatch(catalog, map_name, (towers, towers))
    return fm.info(player)
