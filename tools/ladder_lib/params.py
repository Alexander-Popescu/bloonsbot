"""The ladder's named parameters (``ROUND_LADDER.md`` §2.2) and its output folders (§2.7).

Every capital-letter name of §2.2 lives in :class:`LadderParams` so a round can be re-judged without replaying.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

#: the one budget tier (a key of ``bloonsim.league.bots.TIERS``) of every offline ladder game and of every search's
#: replay of the bot's game (``ladder.py one / run``, ``search``, ``search-one``, ``search2``, ``search2-one``, the
#: drills): the search then replays the same bot game the ladder played at the same commit. The live loop does not
#: read it.
LADDER_TIER = "full"


@dataclass(frozen=True)
class LadderParams:
    #: H1: lives slack for rounds <= ``LIVES_SLACK_EARLY_ROUNDS`` / after
    LIVES_SLACK_EARLY: int = 0
    LIVES_SLACK_LATE: int = 2
    LIVES_SLACK_EARLY_ROUNDS: int = 3
    #: H2: lives the bot's frozen hold may lose over the pro's
    HOLD_SLACK: int = 2
    #: H3 dominance: income may be this many dollars below the pro's
    INCOME_EPS: float = 1.0
    #: H3 dominance: liquid at least this share of the pro's
    LIQUID_FRAC: float = 0.97
    #: H3 priced: forward wealth at least this share of the pro's (at either horizon)
    FW_FRAC: float = 0.97
    #: H3 priced: the near horizon in rounds
    NEAR_ROUNDS: int = 5
    #: H3 priced: the share of a farm's bananas per round counted (collection loss)
    FARM_COLLECT: float = 0.98
    #: B's liquid moved to P's boundary tick by its income (``clock`` of §2.2)
    CLOCK_ADJUST: bool = True
    #: the frozen hold window is capped at the main run's T(j+2) + this many ticks (§2.1 item 4)
    HOLD_PAD_TICKS: int = 1200
    #: ``sim_off``: run P against the record (``trace.propos`` fidelity tolerances: lives max(3, 5 %), cash
    #: max($150, 10 %))
    SIM_LIVES_TOL: int = 3
    SIM_LIVES_TOL_REL: float = 0.05
    SIM_CASH_TOL: float = 150.0
    SIM_CASH_TOL_REL: float = 0.10
    #: the arena rooms whose seats are judged (the owner 2026-11-13: ZOMG only). A seat is kept when its pool row's
    #: ``room`` (the record's ``room.name``, ``pool._room``) holds one of the words, case-insensitive; () = all rooms
    ROOMS: tuple = ("ZOMG",)
    # ---- the verdict (ROUND1_READING.md §4a, the owner's rule of 2026-11-13) ----
    #: "whole": round k is judged at T(k+2), after the bot played round k+1 itself, on W = FW + life price x lives
    #: (V1: behind on W at both horizons beyond ``FW_FRAC``; V2: behind on lives AND on FW at both horizons);
    #: "split": the old H1 / H2 / H3 at T(k+1). Both are always printed; this one decides pass / fail
    VERDICT: str = "whole"
    #: ((from round, $ per life), ...): the price of round r is the last entry whose round is <= r (unfitted: the
    #: core's flat $20)
    LIFE_PRICE_BY_ROUND: tuple = ((1, 20.0),)
    #: V1 also needs W_B < W_P - W_EPS
    W_EPS: float = 0.0
    #: where the whole verdict's P comes from: "record" = the record itself (lives from the event-9 timeline; cash
    #: and income from the last GT sample before T(k+2) moved to it by the recorded decisions, payouts and pickups;
    #: the board from the recorded inputs; T(k+2) the record's own round start), a quantity the record lacks from
    #: run P and marked (``ladder_lib.precord``); "sim" = run P, the record only where run P is off it (``sim_off``,
    #: not counted), as before 2026-11-13. Forward wealth uses ``FARM_COLLECT`` for B and P alike either way
    P_SOURCE: str = "record"
    #: the reported column ``collect`` of P's record row (never in W): his recorded pickups over the bananas his farms
    #: dropped in the completed rounds whose farms did not change inside the round, when those bananas are at least
    #: this many (else ``FARM_COLLECT``; 1 of 2 bananas is no share)
    P_COLLECT_MIN_BANANAS: int = 10
    #: "live": the hold is judged by the lives the bot actually lost in round k+1 (inside W); the frozen hold is a
    #: reported column only. "frozen": H2 is a fail of the split verdict as built in L2
    H2_MODE: str = "live"
    # ---- the per-round search (§2.3, brief L4) ----
    #: slice length in ticks; a node buys at most ``ATOMS_PER_SLICE`` atoms at a slice start
    SLICE_TICKS: int = 60
    ATOMS_PER_SLICE: int = 3
    #: combinations of atoms one node may buy at one slice start (more are cut and ``exhaustive`` is false)
    MAX_COMBOS: int = 1500
    #: coverage spots per tower type besides the pro spots (``SpotPlanner.score("coverage")``), at least
    #: ``COVER_SEP_PX`` apart; the planner's grid step
    N_COVER: int = 8
    COVER_SEP_PX: float = 24.0
    COVER_GRID_PX: float = 8.0
    #: towers are sold only from this round on
    SELL_FROM_ROUND: int = 4
    #: the beam: nodes kept per slice in rounds <= ``BEAM_EARLY_ROUNDS`` / after; the share kept for the highest
    #: defence spend
    BEAM_EARLY: int = 2000
    BEAM_LATE: int = 500
    BEAM_EARLY_ROUNDS: int = 3
    BEAM_DEFENCE_SHARE: float = 0.25
    #: the share kept by FW(near) alone, whatever the lives (the rest: round-robin over lives by FW)
    BEAM_ECONOMY_SHARE: float = 0.25
    #: free moves (targeting, ability, power) are single atoms, never combined with purchases in one slice
    FREE_SINGLE: bool = True
    #: end-of-round nodes that get the frozen hold and the measure (the forced lines come on top)
    FINALS: int = 60
    #: merge key: cash rounded to this many dollars
    MERGE_CASH: float = 5.0
    #: free moves offered as atoms (targeting changes, ready abilities, defensive powers)
    TARGETING_ATOMS: bool = True
    #: a targeting change is offered only for a tower placed or upgraded since the node's previous slice (False:
    #: every slice, which crowds the beam with lines that only switch modes)
    TARGETING_ON_CHANGE: bool = True
    #: the whole verdict of a search line: each finalist is continued through round j+1 with the cheapest single
    #: defence atom that holds the opponent's recorded round j+1 (no life lost), else nothing (a lower bound)
    CONTINUE_LINES: bool = True
    ABILITY_ATOMS: bool = True
    POWER_ATOMS: bool = True
    #: a power the engine refused on a line (``power_locked`` at the game start) is offered again on it after this
    #: many ticks past the slice end
    POWER_RETRY_TICKS: int = 120
    #: eco sends: also the atom "as many of one send as the cash and the queue take"
    ECO_MAX_ATOM: bool = True
    #: our send queue limit assumed by the "as many" atom
    SEND_QUEUE_LIMIT: int = 5
    #: the frozen hold of a fork: the opponent's round-(j+1) submissions moved by the fork's T(j+1) - the main run's
    #: (his recorded inputs are re-timed onto the simulator's round clock, §1.1.3)
    HOLD_RETIME: bool = True
    #: the owner 2026-11-13: lives are not a hard constraint; the search keeps every non-dominated end-of-round
    #: line. ``LIFE_PRICE`` ($ per life) None = no weighting (frontier only); a number adds the line
    #: ``FW_near - LIFE_PRICE x lives lost`` as "best priced" to the report (never used to prune)
    LIFE_PRICE: float | None = None
    #: a defensive power use counts as a cost in the frontier (one more dimension, fewer is better)
    POWERS_IN_FRONTIER: bool = True
    #: wall cap of one search in seconds (the best so far is reported when it hits)
    SEARCH_CAP_S: float = 1200.0

    def room_ok(self, room: Any) -> bool:
        if not self.ROOMS:
            return True
        low = str(room or "").lower()
        return any(str(w).strip().lower() in low for w in self.ROOMS if str(w).strip())

    def life_price(self, r: int) -> float:
        price = 0.0
        for rr, v in sorted((int(a), float(b)) for a, b in self.LIFE_PRICE_BY_ROUND):
            if rr <= int(r):
                price = v
        return price

    def beam(self, j: int) -> int:
        return int(self.BEAM_EARLY if int(j) <= self.BEAM_EARLY_ROUNDS else self.BEAM_LATE)

    def lives_slack(self, k: int) -> int:
        return self.LIVES_SLACK_EARLY if int(k) <= self.LIVES_SLACK_EARLY_ROUNDS else self.LIVES_SLACK_LATE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ladder_root() -> Path:
    """``<main checkout>/game_data/league/ladder``."""
    from bloonsim.league import paths

    return paths.path("ladder")


def out_dir(version_id: str, loadout: str, k: int) -> Path:
    """``ladder/<version id>/<loadout>/r<k>``."""
    from bloonsim.league import paths

    return paths.path("ladder", str(version_id), str(loadout), f"r{int(k)}")


def ref_dir() -> Path:
    """``ladder/_ref`` (the pro reference runs, one file per match)."""
    from bloonsim.league import paths

    return paths.path("ladder", "_ref")


def core_arg(value: str | None) -> tuple[dict[str, Any] | None, str | None]:
    """The ``--core`` value of ``ladder.py one / run / table / diff``: a path to an existing JSON file holding an
    object (read), else JSON text of an object. ``(object, value for a child process)``: the child gets the path
    as given for a file, else the object re-serialised compactly; ``(None, None)`` without ``--core``."""
    import json

    if value is None:
        return None, None
    p = Path(value)
    try:
        is_file = p.is_file()
    except (OSError, ValueError):  # JSON text too long for a file name
        is_file = False
    if is_file:
        obj = json.loads(p.read_text(encoding="utf-8"))
        child = str(value)
    else:
        obj = json.loads(value)
        child = None
    if not isinstance(obj, dict):
        raise ValueError(f"--core {value!r}: not a JSON object")
    if child is None:
        child = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return obj, child


__all__ = ["LADDER_TIER", "LadderParams", "core_arg", "ladder_root", "out_dir", "ref_dir"]
