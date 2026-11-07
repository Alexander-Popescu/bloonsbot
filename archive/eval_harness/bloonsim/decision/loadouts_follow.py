"""[archived 2026-11-07, last ran in bbeff39a] ``loadouts.follow``: the harness-side plumbing that made a headless
decision player play a ``loadout=map`` loadout through the line ``Planner`` (``decision/planner.py``). Called only by
``eval/players.py`` and ``decision/arena.py``.

Revive: put :func:`follow` back into ``bloonsim/decision/loadouts.py`` (after ``retarget_line``, where it sat) with
``planner.py``; its test is ``archive/eval_harness/tests/decision/test_loadouts.py``.
"""

from __future__ import annotations

from typing import Any, Sequence

from bloonsim.decision.loadouts import loadout_key


def follow(player: Any, towers: Sequence[str]) -> bool:
    """Make the decision ``player`` play ``towers`` (call before its ``reset``): its ``Planner`` resolves the line
    of ``(map, towers)`` at ``reset`` (the pro line, else no line prior). A player without a line (no ``set_line``)
    whose config already brings that loadout is left as it is (False); a decision player always gets a ``Planner``,
    also when its base brings the loadout (B1 2026-11-05, as ``live.loop.LivePlayer.follow_loadout`` since
    da12aa7: the base config carries no build, the pro line does). True = following."""
    from bloonsim.decision.lines import BOT_BASE

    towers = tuple(towers)
    own = getattr(player, "follow_loadout", None)
    if callable(own):  # [W10] the root player reads its loadout from the match (search.player.RootPlayer)
        own(towers)
        return True
    lp = getattr(player, "line_planner", None)
    if lp is None:
        if not hasattr(player, "set_line"):
            cfg = getattr(player, "cfg", None)
            if cfg is not None and loadout_key(cfg.towers) == loadout_key(towers):
                return False
            raise ValueError(f"loadout=map: player {getattr(player, 'name', player)!r} plays no line (a decision "
                             f"player spec is needed)")
        from bloonsim.decision.planner import Planner

        scfg = getattr(player, "scfg", None)
        lp = Planner(fallback=str(getattr(scfg, "base", BOT_BASE)))
        player.line_planner = lp
    lp.towers = towers
    return True
