"""The league's bot: ``decision_core.player.PlanPlayer`` (it forks in its own process: a game is one process and
replays exactly from its seed).

:data:`TIERS` keeps the two tier names the league's and the ladder's command lines take; both play the same bot.
:data:`KINDS`: ``"tables"`` is the name the stored versions give the bot.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

#: per tier: the processes one game takes
TIERS: dict[str, dict[str, int]] = {"fast": {"workers": 1}, "full": {"workers": 1}}
KINDS = ("tables",)


def make_bot(kind: str, gd: Any, towers: Sequence[str], tier: str, seed: int, params: Mapping[str, Any] | None,
             sink: Any, plan: Mapping[str, Any] | None = None) -> Any:
    """The league bot. ``params``: the version's, ``{"core": {name: value}}`` (``--core``; an arena spec's
    ``params`` arrive as its ``core``): the bot's ``plan.Params`` (``plan.params_from``; any other key raises);
    ``plan``: a plan file's content played instead of the map's plan file (None: the file); ``sink``: the decision
    log sink."""
    from bloonsim.decision_core.plan import params_from
    from bloonsim.decision_core.player import PlanPlayer

    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r} (one of {sorted(TIERS)})")
    if kind not in KINDS:
        raise ValueError(f"unknown bot kind {kind!r} (one of {KINDS})")
    if set(params or {}) - {"core"}:
        raise ValueError(f"the plan bot takes only 'core' version params (got {sorted(params)})")
    return PlanPlayer(gd, log_sink=sink, seed=int(seed), towers=tuple(towers),
                      params=params_from(dict((params or {}).get("core") or {})),
                      plan=None if plan is None else dict(plan))


def close_bot(player: Any) -> None:
    """Close a bot's log (best effort)."""
    try:
        player.close()
    except Exception:  # noqa: BLE001 - best effort
        pass


__all__ = ["KINDS", "TIERS", "close_bot", "make_bot"]
