"""Test players for headless fixture matches: the player-spec part of the archived ``decision/arena.py``
(``archive/eval_harness/``, 2026-11-07), kept here because the tests of live modules build their boards with it.

* ``"meta"``, ``"easy"``, ``"checkpoint_banker"`` ...: a ``ScriptedPlayer`` on that opponent script
  (``bloonsim/players/opponents``); ``"none"`` (``lines.BOT_BASE``): the decision player's own base config;
* ``"pool:<name>"``: a strategy of the regression pool ``tests/ws7/strategies/<name>.json``;
* ``"search"`` or ``"search:<preset>"``: :class:`bloonsim.search.player.RootPlayer` (the preset is ignored).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

POOL_DIR = Path(__file__).resolve().parents[1] / "ws7" / "strategies"


def strategy_config(spec: str) -> Any:
    """The ``ScriptConfig`` of ``spec``: ``"none"`` = the decision player's own base (``lines.bot_config``),
    ``"pool:<name>"`` a regression-pool script, else an opponent script or a JSON path."""
    from bloonsim.decision.lines import BOT_BASE, bot_config
    from bloonsim.players.scripted import load_strategy

    if spec == BOT_BASE:
        return bot_config()
    if spec.startswith("pool:"):
        return load_strategy(POOL_DIR / f"{spec[5:]}.json")
    return load_strategy(spec)


def make_player(spec: str, gd: Any) -> Any:
    """A fresh player for ``spec`` (module docstring)."""
    if spec == "search" or spec.startswith("search:"):
        from bloonsim.decision.lines import BOT_BASE
        from bloonsim.search.player import PERIOD_TICKS, RootPlayer

        return RootPlayer(gd, towers=tuple(strategy_config(BOT_BASE).towers), period_ticks=PERIOD_TICKS)
    from bloonsim.players.scripted import ScriptedPlayer

    return ScriptedPlayer(strategy_config(spec), gd=gd)


def loadout_towers(player: Any) -> tuple[str, ...]:
    """The player's loadout: its strategy's tower list."""
    return tuple(player.cfg.towers)
