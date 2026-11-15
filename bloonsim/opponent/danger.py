"""The danger trigger: danger seen on a field, never a wave's class (eco or rush). The plan bot
(``decision_core.player.PlanPlayer.act``) thinks at once when it fires; ``fork.vulnfinder`` reads it in its forks.

Danger on a field, at a decision:

* a leak on that field since the previous decision, or
* live bloons on that field past :data:`REACT_PROGRESS` of their route whose RBE (the bloon type's,
  ``features.bloon_rbe``) adds up to at least :data:`REACT_PROGRESS_RBE`: the defence let a real amount through most
  of the track.
"""

from __future__ import annotations

from typing import Any, Iterable

#: the share of its route a bloon has covered from which it counts as deep (placeholder)
REACT_PROGRESS = 0.6
#: the deep RBE that is danger (placeholder)
REACT_PROGRESS_RBE = 60.0


def deep_rbe(bloons: Iterable[Any] | None, progress: float = REACT_PROGRESS) -> float:
    """The RBE of the live bloons of ``bloons`` (``match.observation.BloonView``: ``type_name``, ``distance``,
    ``route_length``) past ``progress`` of their route (a bloon type's RBE, ``fork.features.bloon_rbe``)."""
    from bloonsim.fork.features import bloon_rbe

    tot = 0.0
    for b in bloons or ():
        ln = float(getattr(b, "route_length", 0.0) or 0.0)
        if ln <= 0.0:
            continue
        if float(getattr(b, "distance", 0.0) or 0.0) >= float(progress) * ln:
            tot += float(bloon_rbe(str(getattr(b, "type_name", "")))[0])
    return tot


def obs_deep_rbe(obs: Any, progress: float = REACT_PROGRESS) -> float | None:
    """:func:`deep_rbe` of an observation's own field (``my_board.bloons``); None when the bloons are hidden."""
    board = getattr(obs, "my_board", None)
    bl = getattr(board, "bloons", None) if board is not None else None
    return None if bl is None else deep_rbe(bl, progress)


def in_danger(deep: float | None, leak: bool, min_rbe: float = REACT_PROGRESS_RBE) -> bool:
    """Danger: a leak, or the deep RBE at least ``min_rbe``."""
    return bool(leak) or (deep is not None and float(deep) + 1e-9 >= float(min_rbe))


__all__ = ["REACT_PROGRESS", "REACT_PROGRESS_RBE", "deep_rbe", "in_danger", "obs_deep_rbe"]
