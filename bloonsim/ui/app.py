"""The pygame application loop.  [WS6]

Each frame: poll events -> ``HumanPlayer`` queue; ``RealtimePacer.ticks_due(wall_dt)`` -> ``runner.drive`` that
many ticks; draw the human's latest Observation (plus an opt-in debug overlay of the full state). Speed keys
change ``RealtimePacer.speed`` (pause, 1x, 2x, 4x, ...). Speed never changes results. Every session writes a
``ReplayLog``.

Drivers: ``MatchDriver`` runs the real match (WS5): ``Match.new(config, gd, digest_every=60)``, ``start_players``
once, then ``drive(match, slots, pacer.ticks_due(frame_dt))`` every frame; the session is saved with
``ReplayLog.from_match(match).save(path)``. Phases another workstream has not implemented yet are reported once
(``UNIMPLEMENTED``) and skipped by the Match. Without game data (WS1), ``main`` falls back to
``bloonsim.ui.dev.FakeDriver`` (a toy preview, clearly bannered). ``--dev`` forces the preview.

Spectator modes (the window plays no side): ``--bot search [--bot-side 0|1] --opponent scripted|br [--workers N]``
watches the decision player (``bloonsim.ui.botgame``: the match on a sim thread, so a think never stalls a frame),
with the players' cursors and clicks (``overlay.CursorOverlay``, key ``c``) and the bot's analysis table
(``table.TableOverlay``, key ``t``, fed by the bot's decision log; with ``--record`` it is also saved as
``<name>.decisions.jsonl`` beside the replay). ``--replay FILE [--stream K] [--side 0|1] [--decisions LOG]``
watches a saved ``ReplayLog`` or a positions ``Stream`` re-simulated (``bloonsim.ui.replay``: pause / speed / seek by
round).
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

from bloonsim.constants import DT

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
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


class MatchDriver:
    """The real match (WS5): ``Match.new`` + ``start_players`` + ``runner.drive``. The human slot has decision
    period 1 and reaction delay 0, so a click applies on the next tick."""

    dev_preview = False

    def __init__(self, config: "MatchConfig", gd: "GameData", players: tuple["Player", "Player"],
                 human_index: int = 0, *, record: bool = True,
                 match_options: Mapping[str, Any] | None = None) -> None:
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot, start_players

        opts = dict(match_options or {})
        if record:
            opts.setdefault("digest_every", DIGEST_EVERY_TICKS)
        self.match = Match.new(config, gd, **opts)
        self.human_index = human_index
        self.players = players
        self.slots = (PlayerSlot(players[0]), PlayerSlot(players[1]))
        start_players(self.match, self.slots)
        self._initial = self.match.observe(human_index, since_tick=self.match.tick)

    def info(self, player: int) -> "MatchInfo":
        return self.match.info(player)

    @property
    def tick(self) -> int:
        return self.match.tick

    @property
    def over(self) -> bool:
        return self.match.result is not None

    def advance(self, n_ticks: int) -> None:
        from bloonsim.match.runner import drive

        if n_ticks > 0:
            drive(self.match, self.slots, n_ticks)

    def observation(self) -> "Observation":
        """The human's latest Observation (the one its ``act`` received). After the end, a final one."""
        if self.over:
            return self.match.observe(self.human_index, since_tick=self.match.tick)
        obs = getattr(self.players[self.human_index], "last_obs", None)
        return obs if obs is not None else self._initial

    def replay_log(self) -> "ReplayLog":
        from bloonsim.players.replay import ReplayLog

        return ReplayLog.from_match(self.match)

    def price(self, base: float, x: float | None = None, y: float | None = None, **kw: Any) -> float:
        """The human's price for a listed price at a position, exactly as the match charges it (``Hud.pricer``;
        ``type_name=`` for a placement, ``tower_id=`` for an upgrade)."""
        return self.match.price(self.human_index, base, x, y, **kw)


def save_replay(driver: Any, path: Path) -> Path | None:
    log = getattr(driver, "replay_log", None)
    if log is None or driver.tick <= 0:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    log().save(path)
    return path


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


def run_ui(config: "MatchConfig", opponent: "Player | None", gd: "GameData", options: UiOptions | None = None, *,
           driver: Any = None, catalog: "UiCatalog | None" = None, max_frames: int | None = None,
           screenshot: str | None = None, script: Callable[[int, Any], None] | None = None,
           match_options: Mapping[str, Any] | None = None, overlays: "Sequence[Any] | None" = None) -> Any:
    """Play ``config`` against ``opponent`` in a window.

    Test hooks: ``driver`` (e.g. a ``FakeDriver``), ``max_frames`` (stop after N frames, each a fixed 1/60 s of
    wall time so runs are reproducible), ``screenshot`` (save the last frame as PNG), ``script(frame, app)`` (called
    every frame before input is polled, e.g. to post synthetic events), ``match_options`` (passed to ``Match.new``,
    e.g. phase overrides). Returns the final ``UiState``; ``ui.driver`` is not kept, use ``app`` in ``script``.

    A driver with ``spectator = True`` (``botgame.BotMatchDriver``, ``replay.ReplayDriver``) gets a
    :class:`~bloonsim.ui.human.Spectator` seat (no action reaches the match); one with ``start`` / ``close`` (the
    threaded drivers) is started before the first frame and closed before the replay is saved. ``overlays``: objects
    drawn after the HUD every frame (``draw(canvas, app)``), offered every key first (``key(name, app) -> bool``,
    True = consumed)."""
    import pygame

    from bloonsim.match.runner import RealtimePacer
    from bloonsim.ui.assets import make_asset_store
    from bloonsim.ui.catalog import make_catalog
    from bloonsim.ui.hud import Hud, UiState
    from bloonsim.ui.human import HumanPlayer, Spectator
    from bloonsim.ui.render import Layout, Renderer

    options = options or UiOptions()
    catalog = catalog or make_catalog(gd)
    human = HumanPlayer()
    if driver is None:
        h = options.human_player
        players = (human, opponent) if h == 0 else (opponent, human)
        driver = MatchDriver(config, gd, players, human_index=h, record=options.record_replay is not None,
                             match_options=match_options)
    elif getattr(driver, "spectator", False):
        human = Spectator()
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
    hud.pricer = getattr(driver, "price", None)  # charged prices (village discount etc.); dev preview: list prices
    renderer = Renderer(canvas, assets, layout.transform(), catalog=catalog, map_name=map_name, layout=layout)
    labels = getattr(driver, "side_labels", None)
    if labels:
        renderer.side_labels = tuple(labels)
    ui = UiState(speed=options.speed, debug=options.debug_overlay)
    pacer = RealtimePacer(dt=DT, speed=options.speed)
    clock = pygame.time.Clock()
    app = _App(window, canvas, hud, renderer, ui, human, driver, (cw, ch))
    app.overlays = list(overlays or ())
    frame = 0
    start = getattr(driver, "start", None)
    if start is not None:
        start()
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
        close = getattr(driver, "close", None)
        if close is not None:
            close()  # a threaded driver's sim thread stops before its match is read
        if options.record_replay:
            saved = save_replay(driver, Path(options.record_replay))
            if saved is not None:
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
        #: drawn after the HUD, offered every key first (``run_ui(overlays=...)``)
        self.overlays: list[Any] = []

    def key(self, name: str) -> bool:
        """Offer a key (``pygame.key.name``) to the overlays; True when one consumed it."""
        for o in self.overlays:
            fn = getattr(o, "key", None)
            if fn is not None and fn(name, self):
                return True
        return False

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
                if self.key(pygame.key.name(ev.key).lower()):
                    continue
                shift = bool(ev.mod & pygame.KMOD_SHIFT)
                for a in self.hud.handle_key(pygame.key.name(ev.key), obs, self.ui, shift=shift):
                    self.human.push(a)
            elif ev.type == pygame.KEYUP and ev.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
                self.ui.shift = False

    def draw(self) -> None:
        import pygame

        obs = self.driver.observation()
        take = getattr(self.human, "take_results", None)
        self.hud.observe(obs, self.ui, results=take() if take is not None else None)
        self.canvas.fill((30, 30, 30))
        self.renderer.draw(obs, self.ui)
        self.hud.draw(self.canvas, obs, self.ui)
        if getattr(self.driver, "dev_preview", False):
            from bloonsim.ui.render import draw_text

            draw_text(self.canvas, self.hud.assets, "DEV PREVIEW - toy driver, not the simulator",
                      (self.hud.geo.centre[0] + self.hud.geo.centre[2] // 2, self.hud.geo.lower[1] - 30),
                      font="oetztype_22_black_stroke", size=0.75, colour=(255, 220, 80), anchor="center")
        for o in self.overlays:
            o.draw(self.canvas, self)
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
    p = argparse.ArgumentParser(prog="python -m bloonsim.ui", description="Play bloonsim in a window, watch a bot "
                                "play (--bot) or watch a recorded game (--replay).")
    p.add_argument("--map", default="park", help="LevelDefinitions map name (default park)")
    p.add_argument("--opponent", default="idle", choices=("idle", "scripted", "br"),
                   help="opponent player (br: the best-response rusher, --bot only)")
    p.add_argument("--bot", default=None, choices=("search",),
                   help="watch the decision player play (the window is a spectator)")
    p.add_argument("--bot-side", type=int, default=0, choices=(0, 1), help="the bot's player index (--bot)")
    p.add_argument("--workers", type=int, default=4, help="fork workers of the bot's thinks (--bot; 0 = in process)")
    p.add_argument("--replay", default=None,
                   help="watch a recorded game: a ReplayLog (.json, the --record output) or a positions Stream pickle")
    p.add_argument("--stream", type=int, default=0, help="which stream of a Stream pickle (--replay)")
    p.add_argument("--decisions", default=None,
                   help="decision log shown in the analysis table during --replay (default <name>.decisions.jsonl)")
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


#: the scripted opponent plays this opponent script (bloonsim/eval/opponents/<name>.json)
OPPONENT_STRATEGY = "meta"


def _scripted_default_towers() -> tuple[str, ...]:
    """The opponent strategy's own loadout (its build order is skipped for towers it does not have)."""
    from bloonsim.players.scripted import load_strategy

    return tuple(load_strategy(OPPONENT_STRATEGY).loadout_towers())


def _make_opponent(kind: str, towers: tuple[str, ...]) -> Any:
    if kind == "scripted":
        from dataclasses import replace

        from bloonsim.players.scripted import ScriptedPlayer, load_strategy

        # a bare ScriptConfig has no build order: load the strategy and give it this match's loadout
        return ScriptedPlayer(replace(load_strategy(OPPONENT_STRATEGY), towers=towers))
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
    if args.replay:
        return _main_replay(args)
    if args.bot:
        return _main_bot(args)
    if args.opponent == "br":
        print("--opponent br needs --bot (its thinks would stall a human game's frame loop)", file=sys.stderr)
        return 2
    towers = tuple(t for t in args.towers.split(",") if t)
    if args.opponent_towers:
        opp_towers = tuple(t for t in args.opponent_towers.split(",") if t)
    elif args.opponent == "scripted":
        opp_towers = _scripted_default_towers()  # the meta build order needs its own loadout
    else:
        opp_towers = towers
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


def _check_map(catalog: "UiCatalog", map_name: str) -> bool:
    if not catalog.available:
        print("game_data/Assets/JSON not found (set BLOONSIM_GAME_DATA)", file=sys.stderr)
        return False
    if map_name not in catalog.map_names():
        print(f"unknown map {map_name!r}; maps: {', '.join(catalog.map_names())}", file=sys.stderr)
        return False
    return True


def spectator_overlays(driver: Any, title: str = "", table_source: Any = None) -> list[Any]:
    """The overlays of a watched game: the players' cursors and clicks (``c`` toggles), the status line and, with a
    decision log source (``table.LiveSource`` / ``table.TimelineSource``), the analysis table (``t`` toggles)."""
    from bloonsim.ui.overlay import CursorOverlay, StatusOverlay

    out: list[Any] = [CursorOverlay((0, 1)), StatusOverlay(title)]
    if table_source is not None:
        from bloonsim.ui.table import TableOverlay

        out.append(TableOverlay(table_source))
    return out


def decisions_path(record: str | Path) -> Path:
    """The decision log written next to a ``--record`` replay: ``<name>.decisions.jsonl``."""
    p = Path(record)
    return p.with_name(p.stem + ".decisions.jsonl")


def _main_bot(args: argparse.Namespace) -> int:
    """``--bot search``: the decision player against ``--opponent`` (scripted | br), watched (``botgame``)."""
    from bloonsim.ui.botgame import bot_match
    from bloonsim.ui.catalog import make_catalog

    gd = _load_gd()
    if gd is None:
        print("--bot needs the game data (WS1) and the engine", file=sys.stderr)
        return 2
    catalog = make_catalog(gd)
    if not _check_map(catalog, args.map):
        return 2
    opponent = args.opponent
    if opponent == "idle":
        print("--bot: the opponent is the scripted meta player (--opponent scripted | br)", file=sys.stderr)
        opponent = "scripted"
    record = None if args.no_record else (args.record or str(Path.home() / ".bloonsim" / "replays" /
                                                             f"{args.map}-seed{args.seed}-{args.bot}.json"))
    if args.workers > 0:
        print(f"starting {args.workers} fork workers ...", file=sys.stderr)
    from bloonsim.ui.table import LiveSource, UiLogSink

    # the bot's decision log feeds the analysis table (and, with --record, <name>.decisions.jsonl beside the replay)
    if record is not None:
        Path(record).parent.mkdir(parents=True, exist_ok=True)
    sink = UiLogSink(decisions_path(record) if record is not None else None)
    driver = bot_match(gd, map_name=args.map, seed=args.seed, bot=args.bot, bot_side=args.bot_side,
                       opponent=opponent, workers=args.workers, record=record is not None, log_sink=sink)
    me, other = driver.names[args.bot_side], driver.names[1 - args.bot_side]
    driver.side_labels = (f"BOT {me}", other)
    options = UiOptions(scale=args.scale, speed=args.speed, human_player=args.bot_side, debug_overlay=args.debug,
                        record_replay=record)
    title = f"{me} (p{args.bot_side}) vs {other}"
    run_ui(driver.match.state.config, None, gd, options, driver=driver, catalog=catalog, max_frames=args.frames,
           screenshot=args.screenshot, overlays=spectator_overlays(driver, title, LiveSource(sink)))
    if record is not None and sink.path is not None:
        print(f"decision log saved to {sink.path}", file=sys.stderr)
    if driver.error:
        print(driver.error, file=sys.stderr)
        return 1
    return 0


def _main_replay(args: argparse.Namespace) -> int:
    """``--replay FILE``: a saved ReplayLog or a positions Stream, re-simulated and watched (``replay``)."""
    from bloonsim.ui.catalog import make_catalog
    from bloonsim.ui.replay import ReplayControls, ReplayDriver, load_replay

    gd = _load_gd()
    if gd is None:
        print("--replay needs the game data (WS1) and the engine", file=sys.stderr)
        return 2
    import pickle

    try:
        src = load_replay(args.replay, stream=args.stream)
    except (OSError, ValueError, pickle.UnpicklingError) as e:
        print(f"cannot read replay {args.replay}: {e}", file=sys.stderr)
        return 2
    if src.fingerprint and gd.fingerprint and src.fingerprint != gd.fingerprint:
        print("warning: the replay was recorded with different game data; it may diverge", file=sys.stderr)
    catalog = make_catalog(gd)
    if not _check_map(catalog, src.config.map_name):
        return 2
    table = None
    dec = Path(args.decisions) if args.decisions else decisions_path(args.replay)
    if args.decisions or dec.exists():
        from bloonsim.ui.table import TimelineSource

        try:
            table = TimelineSource.load(dec)
        except (OSError, ValueError) as e:
            print(f"cannot read decision log {dec}: {e}", file=sys.stderr)
            return 2
    driver = ReplayDriver(src, gd, view_index=args.side)
    driver.side_labels = (f"REPLAY p{args.side}", f"p{1 - args.side}")
    options = UiOptions(scale=args.scale, speed=args.speed, human_player=args.side, debug_overlay=args.debug,
                        record_replay=None)
    end = f"{src.end_tick / 60.0:.0f}s" if src.end_tick else "?"
    title = f"REPLAY {src.name} ({len(src.entries)} actions, {end})  [left/right] round [home] restart"
    overlays = spectator_overlays(driver, title, table) + [ReplayControls()]
    run_ui(src.config, None, gd, options, driver=driver, catalog=catalog, max_frames=args.frames,
           screenshot=args.screenshot, overlays=overlays)
    if driver.error:
        print(driver.error, file=sys.stderr)
        return 1
    return 0


def _dev_info(catalog: "UiCatalog", map_name: str, player: int, towers: tuple[str, ...]) -> "MatchInfo":
    from bloonsim.ui.dev import FakeMatch

    fm = FakeMatch(catalog, map_name, (towers, towers))
    return fm.info(player)
