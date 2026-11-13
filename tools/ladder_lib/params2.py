"""The named parameters of search v2 (``docs/league/SEARCH_V2.md``; every capital-letter name of that document with
the default it gives). ``to_dict()`` goes into every result file.

Built in S1 (the rest are present with their defaults and not read yet; the result file lists which are built):
``POLL_TICKS``, ``LAND_TICKS``, ``MAX_SET``, ``SLEEP``, ``SLEEP_EXEMPT_KINDS``, ``TT_CANONICAL``, ``TT_CHECK``,
``M1_CHECK``, ``SELLS``, ``SELL_FROM_ROUND``, ``WAVE_POINTS`` (present, off: rule (w) is S3), ``FINALS``,
``MAX_NODES``, ``SEARCH_CAP_S``, ``CHECK_TOL_CASH``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

#: the parameters S1 reads (the result file's ``approximations.built``)
BUILT_S1 = ("POLL_TICKS", "LAND_TICKS", "MAX_SET", "SLEEP", "SLEEP_EXEMPT_KINDS", "TT_CANONICAL", "TT_CHECK",
            "M1_CHECK", "SELLS", "SELL_FROM_ROUND", "FINALS", "MAX_NODES", "SEARCH_CAP_S", "CHECK_TOL_CASH",
            "INCOME_POLL_CAP")
BUILT_S2 = ("SPOTS_V2", "N_SPOTS", "SPOT_JACCARD", "SPOT_MIN_COVER", "SPOT_SINGLE_TYPES", "SPOT_EXTRA",
            "SPOT_USE_PX", "SPOT_MEMBERS")


@dataclass(frozen=True)
class SearchV2Params:
    # ---- §3 decision points ----
    #: a node with a farm / an eco stream / a collectable on its field is polled at most this many ticks apart
    POLL_TICKS: int = 30
    #: a node without one is polled at the next income payout, but at most this many ticks apart (a guard: the
    #: payout timer is read from the observation)
    INCOME_POLL_CAP: int = 360
    #: ticks after a submit at which the purchase has landed (rule (c) is tested then)
    LAND_TICKS: int = 2
    #: rule (s): sells at decision points and at field-clear (S3); towers are sold only from this round on
    SELLS: bool = False
    SELL_FROM_ROUND: int = 4
    #: rule (w): wave ticks are decision points and sleep is off (the A-M1 full test; S3)
    WAVE_POINTS: bool = False
    #: ticks before the first leak of a node's wait line that count as a wave tick (S3)
    LEAK_LEAD: int = 120
    # ---- §3.3 sleep ----
    SLEEP: bool = True
    #: item kinds never put to sleep (the A-M1 fallback: a kind with a violation is added during the search)
    SLEEP_EXEMPT_KINDS: tuple[str, ...] = ()
    # ---- §4 canonical sets, transposition ----
    MAX_SET: int = 4
    TT_CANONICAL: bool = True
    # ---- §4.4 eco streams (S3) ----
    ECO_SETS: int = 2
    ECO_PROTECT: int = 2
    SEND_QUEUE_LIMIT: int = 5
    ECO_COUNTS: bool = False
    # ---- §5 spots (S2) ----
    #: S2's coverage classes (on after brief S2; ``--set SPOTS_V2=False`` for S1's spot lists, v1's)
    SPOTS_V2: bool = True
    N_SPOTS: int = 4
    SPOT_JACCARD: float = 0.80
    SPOT_MIN_COVER: float = 0.5
    #: types with one spot (eco towers are always single; global-reach types by range; Heli Pilot in pursuit)
    SPOT_SINGLE_TYPES: tuple[str, ...] = ("HeliPilot",)
    #: A-SP test: None, or "v1" (v1's spot list added as extra items)
    SPOT_EXTRA: str | None = None
    #: a ZOMG winner seat "used" a pro spot when one of its placements of the type is this close (px, on our side)
    SPOT_USE_PX: float = 12.0
    #: members of a class kept (in walk order) for the replacement of a blocked representative
    SPOT_MEMBERS: int = 6
    #: A-SP tolerance: lives and dollars
    SPOT_TOL_LIVES: int = 1
    SPOT_TOL_CASH: float = 25.0
    # ---- §6 dominance and bound (S4 / S5) ----
    DOM_SUPERSET: bool = True
    BOUND_CHECK: bool = True
    FRONTIER_SLACK: float = 1.25
    FRONTIER_K2: int = 5
    # ---- §7 free-move policies (S3) ----
    #: per-type default targeting at placement ((type, mode) pairs; a type not listed: First, the engine's default)
    TARGET_DEFAULT: tuple[tuple[str, str], ...] = ()
    TARGET_BRANCH: tuple[str, ...] = ()
    TARGET_SET: tuple[str, ...] = ("First", "Last", "Strong", "Close")
    ABILITY_RULE: str = "in_range"
    ABILITY_BRANCH: bool = False
    POWER_BRANCH: bool = False
    # ---- §9 window (S6) ----
    LOOK_MODE: str = "exact"
    LOOK_ROUNDS: int = 2
    #: $ per life by round ((round, price) pairs); empty = unfitted
    LIFE_PRICE_BY_ROUND: tuple[tuple[int, float], ...] = ()
    # ---- §10 loadouts (S8) ----
    N_LOADOUTS: int = 5
    # ---- §11 checks ----
    #: shares of the sampled checks (deterministic samples by a hash of the line)
    M1_CHECK: float = 0.02
    TT_CHECK: float = 0.02
    DOM_CHECK: float = 0.02
    MONO_CHECK: float = 0.05
    #: a check's cash / FW difference below this many dollars is equality
    CHECK_TOL_CASH: float = 5.0
    # ---- caps and finals ----
    #: nodes (decision-point segments) at most; a hit breaks ``exhaustive``
    MAX_NODES: int = 2_000_000
    #: wall cap of one search in seconds (the finals and the forced lines come after it)
    SEARCH_CAP_S: float = 1020.0
    #: finished lines on the pre-hold frontier that are scored (round-robin over lives beyond)
    FINALS: int = 400

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def with_(self, **kw: Any) -> "SearchV2Params":
        return replace(self, **kw)


def parse_overrides(pairs: list[str]) -> dict[str, Any]:
    """``NAME=value`` pairs (``--set``) into typed overrides of :class:`SearchV2Params`."""
    import ast
    import dataclasses

    fields = {f.name: f for f in dataclasses.fields(SearchV2Params)}
    out: dict[str, Any] = {}
    for p in pairs or ():
        name, _, val = str(p).partition("=")
        name = name.strip()
        if name not in fields:
            raise ValueError(f"--set {p}: no parameter {name!r}")
        try:
            v = ast.literal_eval(val)
        except (ValueError, SyntaxError):
            v = val
        if isinstance(v, list):
            v = tuple(v)
        out[name] = v
    return out


__all__ = ["BUILT_S1", "BUILT_S2", "SearchV2Params", "parse_overrides"]
