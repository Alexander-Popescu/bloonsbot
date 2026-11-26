"""The danger trigger: danger seen on a field, never a wave's class (eco or rush). The plan bot
(``decision_core.player.PlanPlayer.act``) thinks at once when it fires; ``fork.vulnfinder`` reads it in its forks.

Danger on a field, at a decision:

* a leak on that field since the previous decision, or
* live bloons on that field past :data:`REACT_PROGRESS` of their route whose RBE (the bloon type's,
  :func:`bloon_rbe`) adds up to at least :data:`REACT_PROGRESS_RBE`: the defence let a real amount through most
  of the track.
"""

from __future__ import annotations

from typing import Any, Iterable

from bloonsim.decision_core.plan import DEFAULT as _DEFAULT

#: the share of its route a bloon has covered from which it counts as deep; the deep RBE that is danger (the
#: defaults: ``plan.Params``; the player passes its own)
REACT_PROGRESS, REACT_PROGRESS_RBE = _DEFAULT.REACT_PROGRESS, _DEFAULT.REACT_PROGRESS_RBE
#: red bloon equivalents by bloon name prefix (lower case), MOAB-class marked
RBE_V1: tuple[tuple[str, float, bool], ...] = (
    ("red", 1.0, False), ("blue", 2.0, False), ("green", 3.0, False), ("yellow", 4.0, False), ("pink", 5.0, False),
    ("black", 11.0, False), ("white", 11.0, False), ("purple", 11.0, False), ("lead", 23.0, False),
    ("zebra", 23.0, False), ("rainbow", 47.0, False), ("ceramic", 104.0, False), ("moab", 616.0, True),
    ("bfb", 3164.0, True), ("zomg", 16656.0, True), ("ddt", 816.0, True), ("bad", 55760.0, True))


def bloon_rbe(name: str) -> tuple[float, bool]:
    """(RBE, MOAB-class) of a bloon by its name (prefix match on the lower-case name; unknown: 1, not MOAB)."""
    low = str(name).lower()
    for pre, rbe, moab in RBE_V1:
        if low.startswith(pre):
            return rbe, moab
    return 1.0, False


def deep_rbe(bloons: Iterable[Any] | None, progress: float = REACT_PROGRESS) -> float:
    """The RBE of the live bloons of ``bloons`` (``match.observation.BloonView``: ``type_name``, ``distance``,
    ``route_length``) past ``progress`` of their route (a bloon type's RBE, :func:`bloon_rbe`)."""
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


__all__ = ["REACT_PROGRESS", "REACT_PROGRESS_RBE", "bloon_rbe", "deep_rbe", "in_danger", "obs_deep_rbe"]
