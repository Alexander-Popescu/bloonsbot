"""Watch the bot play one recorded pro seat in a window (the ladder's game: ``ladder_lib.game.setup_game`` + ``Driver``).

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/watch.py --map swamp [--seat <match/side>] [--speed 4]

The bot's field (``ui.render``) and a text panel: round, cash, income, lives, the plan's next steps and what the bot
is weighing (``live.overlay``'s panels). Keys: space pauses, up / down change the speed, escape quits.
``--headless --frames N``: no window (SDL dummy video), N frames, then exit (the check).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

PANEL_H = 330  # the text panel under the two fields (canvas px)
FONT_PX = 17


def pick_fixture(map_name: str, seat: str | None) -> dict:
    """The survival fixture of ``seat`` (default: the first ladder seat of ``map_name``)."""
    from bloonsim.league import pool as P
    from bloonsim.league.scoring import SURVIVAL_SUFFIX

    from ladder_lib.game import _fixture

    if seat is None:
        seats = [str(s["seat"]) for s in P.ladder_seats(P.load_pool()) if str(s.get("map")) == map_name]
        if not seats:
            raise SystemExit(f"watch: no recorded seat of map {map_name!r} in the pool")
        seat = seats[0]
    return _fixture(seat + SURVIVAL_SUFFIX)


def main() -> int:
    ap = argparse.ArgumentParser(prog="tools/watch.py", description="Watch the bot play one recorded pro seat.")
    ap.add_argument("--map", required=True)
    ap.add_argument("--seat", default=None, help="<match>/<side> (default: the map's first recorded seat)")
    ap.add_argument("--speed", type=int, default=1, help="game ticks per frame at 60 frames/s (1 = real time)")
    ap.add_argument("--headless", action="store_true", help="no window (SDL dummy video driver)")
    ap.add_argument("--frames", type=int, default=None, help="stop after this many frames")
    a = ap.parse_args()
    if a.headless:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    import pygame

    from bloonsim.league.bots import close_bot
    from bloonsim.live.overlay import LEVELS, OverlayModel, _cut
    from bloonsim.ui.assets import make_asset_store
    from bloonsim.ui.catalog import make_catalog
    from bloonsim.ui.render import FIELD_H, Layout, Renderer

    from ladder_lib.game import Driver, setup_game, snapshot
    from ladder_lib.params import LADDER_TIER

    fx = pick_fixture(a.map, a.seat)
    model = OverlayModel(budgets={})
    sink = SimpleNamespace(write=model.on_decision_record, close=lambda: None)
    gs = setup_game(fx, {}, LADDER_TIER, "own", sink)
    r, b = gs.r, gs.b
    drv = Driver(r, gs.slots, b, [], [], gs.sampler, int(r.tick))

    pygame.init()
    layout = Layout()
    cw, ch = layout.size[0], FIELD_H + PANEL_H
    info = pygame.display.Info()
    k = min(1.0, 0.9 * (info.current_w or cw) / cw, 0.9 * (info.current_h or ch) / ch)
    window = pygame.display.set_mode((int(cw * k), int(ch * k)))
    pygame.display.set_caption(f"watch {gs.game['map']} {fx['seat']}")
    canvas = pygame.Surface((cw, ch))
    catalog = make_catalog(gs.gd)
    assets = make_asset_store(catalog.json_root)
    renderer = Renderer(canvas, assets, layout.transform(), catalog=catalog, map_name=gs.game["map"], layout=layout)
    renderer.side_labels = ("BOT", "PRO")
    font = pygame.font.SysFont("menlo", FONT_PX)
    clock = pygame.time.Clock()
    speed, paused, frame = max(1, a.speed), False, 0
    try:
        while a.frames is None or frame < a.frames:
            for e in pygame.event.get():
                if e.type == pygame.QUIT or (e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE):
                    return 0
                if e.type == pygame.KEYDOWN and e.key == pygame.K_SPACE:
                    paused = not paused
                elif e.type == pygame.KEYDOWN and e.key == pygame.K_UP:
                    speed = min(64, speed * 2)
                elif e.type == pygame.KEYDOWN and e.key == pygame.K_DOWN:
                    speed = max(1, speed // 2)
            if not paused and not r.over:
                drv.cap = int(r.tick) + speed
                drv.to_round(1 << 30)
            canvas.fill((24, 24, 28))
            renderer.draw(r.observe(b, since_tick=int(r.tick)), None)
            s = snapshot(r.state, b, gs.gd, gs.sampler)
            now = time.monotonic()
            head = (f"round {s['round']}  tick {s['tick']}  cash ${s['cash']:,.0f}  income +${s['income']:,.0f}  "
                    f"lives {s['lives']}  speed x{speed}" + ("  PAUSED" if paused else "")
                    + ("  MATCH OVER" if r.over else ""))
            cols = [[(head, "info")] + model.plan_panel(now).lines, model.weighing_panel(now).lines]
            for ci, lines in enumerate(cols):
                x, y = 12 + ci * cw // 2, FIELD_H + 10
                for text, level in lines:
                    if y > ch - FONT_PX - 4:
                        break
                    canvas.blit(font.render(_cut(text, 66), True, LEVELS.get(level, LEVELS["info"])), (x, y))
                    y += FONT_PX + 5
            window.blit(pygame.transform.smoothscale(canvas, window.get_size()), (0, 0))
            pygame.display.flip()
            clock.tick(60 if a.frames is None else 0)
            frame += 1
    finally:
        close_bot(gs.bot)
        pygame.quit()
    print(f"watch: {frame} frames, tick {int(r.tick)}, round {int(r.state.round.current or 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
