"""The named parameters of search v2 (``docs/league/SEARCH_V2.md``; every capital-letter name of that document with
the default it gives). ``to_dict()`` goes into every result file.

Built: the tuples ``BUILT_S1`` .. ``BUILT_S5`` (the result file's ``approximations.built`` lists those in force);
the rest (``LOOK_*``, ``LIFE_PRICE_BY_ROUND``, ``N_LOADOUTS``, ``FRONTIER_K2``) are present with their defaults and
not read yet (S6-S9).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any

#: the parameters S1 reads (the result file's ``approximations.built``)
BUILT_S1 = ("POLL_TICKS", "LAND_TICKS", "MAX_SET", "SLEEP", "SLEEP_EXEMPT_KINDS", "SLEEP_DEFENCE", "TT_CANONICAL",
            "TT_CHECK",
            "M1_CHECK", "SELLS", "SELL_FROM_ROUND", "FINALS", "MAX_NODES", "SEARCH_CAP_S", "CHECK_TOL_CASH",
            "INCOME_POLL_CAP", "TT_HISTORY", "LEAF_MERGE", "LEAF_PAD_TICKS", "LEAF_FARM_ROUNDS", "SELL_TO_FUND",
            "CARRY_BAND", "CARRY_BAND_MAX", "CARRY_BAND_LIVES", "CARRY_POOL", "CACHE", "ROUND_CLOCK",
            "RECORDED_TOWER_SEEDS", "SEED_ROBUST", "SEED_SAMPLES", "INCUMBENT_ROTATE", "SEED_NBR")
BUILT_S3 = ("TARGET_DEFAULT", "TARGET_BRANCH", "TARGET_SET", "ABILITY_RULE", "ABILITY_BRANCH", "POWER_BRANCH",
            "SELLS", "WAVE_POINTS", "LEAK_LEAD", "ECO_SETS", "ECO_PROTECT", "SEND_QUEUE_LIMIT", "ECO_COUNTS")
BUILT_S4 = ("BOUND", "BANANA_ROUNDS", "SEEDS", "DOM_SUPERSET", "DOM_CHECK", "BOUND_CHECK", "MAX_NODES")
BUILT_S5 = ("FRONTIER", "BOUND_TIGHT", "TIGHT_ASSUME_T1", "FRONTIER_SLACK", "FRONTIER_MAX_TIER", "FRONTIER_MAX_SETS", "MONO_CHECK",
            "FRONTIER_ONLY")
BUILT_S2 = ("SPOTS_V2", "SPOT_MAX", "SPOT_STRETCH", "SPOT_JACCARD", "SPOT_MIN_COVER", "SPOT_SINGLE_TYPES",
            "SPOT_EXTRA", "SPOT_USE_PX", "SPOT_MEMBERS")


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
    #: rule (s): sells at decision points and at field-clear (S3); towers are sold only from this round on (1 =
    #: from round 1, the default from 2026-11-13 round 4: a pro sold before round 4 on DUEKHAP; kept as a parameter)
    SELLS: bool = False
    SELL_FROM_ROUND: int = 1
    #: a set holds sells only when each is needed to pay for the set's purchases (``Search2._sells_fund``, A-S1);
    #: b4b (sells from round 1, unrestricted) found no line above the seeds in 650k nodes where b4c (sells from
    #: round 4) found 8855
    SELL_TO_FUND: bool = True
    #: rule (w): wave ticks are decision points and sleep is off (the A-M1 full test; S3)
    WAVE_POINTS: bool = False
    #: ticks before the first leak of a node's wait line that count as a wave tick (S3)
    LEAK_LEAD: int = 120
    # ---- §3.3 sleep ----
    SLEEP: bool = True
    #: item kinds never put to sleep (the A-M1 fallback: a kind with a violation is added during the search)
    SLEEP_EXEMPT_KINDS: tuple[str, ...] = ()
    #: A2: defence items (places and upgrades of attack towers) sleep too. A later purchase of one can leak fewer
    #: lives (DUDOLCK/0~s r1, run s3d: Glue placed at 1081 kept 147 lives, at 720 146), so the A-M1 claim holds
    #: only for eco items (money only); False = only eco items sleep (exact, more nodes). Default False (item 6,
    #: 2026-11-13): a run that claims a proof has defence sleep off
    SLEEP_DEFENCE: bool = False
    #: with SLEEP_DEFENCE off: a first pass with defence sleep on, given this share of the stage's wall, fills F
    #: with incumbents (real lines); the tables are cleared and the exact pass runs against that F
    INCUMBENT_PASS: bool = True
    INCUMBENT_SHARE: float = 0.25
    # ---- §4 canonical sets, transposition ----
    MAX_SET: int = 4
    #: A1 (2026-11-13): off by default. With the purchase history in the key (TT_HISTORY) the check run a124 had 0
    #: canonical merges and 0 D1 prunes over 117,945 groups (every equal key was already an exact merge), and without
    #: it the key merged non-equivalent positions; exact merging (state hash) carries the transpositions
    TT_CANONICAL: bool = False
    #: A1: the canonical key holds each spot's purchase history (decision tick and tiers of every purchase), so two
    #: towers of equal tiers reached by different upgrade orders or ticks are different positions
    TT_HISTORY: bool = True
    #: A4: a node no awake item can become affordable on before the window ends is a leaf: merged with an equal
    #: leaf (canonical key and vector) or stepped once to the end
    LEAF_MERGE: bool = True
    LEAF_PAD_TICKS: int = 600
    LEAF_FARM_ROUNDS: float = 1.0
    # ---- §4.4 eco streams (S3) ----
    #: eco sets offered as stream modes (the non-dominated first). 4 (2026-11-13, item 1: the pros' BlueSpaced1
    #: sends had no item at 2)
    ECO_SETS: int = 4
    #: drop an eco set dominated on (income per $, income per second of queue): off (2026-11-13, item 1: the pros
    #: send BlueSpaced1, dominated so, for reasons the window's measure does not see)
    ECO_DOMINANCE: bool = False
    ECO_PROTECT: int = 2
    SEND_QUEUE_LIMIT: int = 5
    #: round 8 (the coordinator's decision): every unlocked send is also a discrete purchase of n copies, n from 1 to
    #: the queue's free places (``Policy.queue_free``), beside the stream modes. OFF by default at the round-8 stop:
    #: the queue count still over-offers (277k queue_full refusals on DUAATBU r3, r8eco) and on pro_p r3 the searched
    #: lines left F (r8pw: only P's own line); on with --set ECO_COUNTS=True
    ECO_COUNTS: bool = False
    # ---- §5 spots (S2) ----
    #: S2's coverage classes (on after brief S2; ``--set SPOTS_V2=False`` for S1's spot lists, v1's)
    SPOTS_V2: bool = True
    N_SPOTS: int = 4
    #: A3: coverage representatives per type by farthest-point selection (the best-coverage spot first, then one
    #: per distinct track stretch, then the candidate farthest in Jaccard distance from those kept); the pros' spots
    #: come on top as extra candidates (the owner, 2026-11-13)
    SPOT_MAX: int = 4
    #: a track stretch: (route, this share of the route) holding most of a spot's covered samples
    SPOT_STRETCH: float = 0.25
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
    #: S4: branch-and-bound against the Pareto set F of finished lines on (lives, FW near, FW end); off = S1-S3
    BOUND: bool = True
    #: the bananas a farm can still drop in the window, in rounds (the bound's over-estimate)
    BANANA_ROUNDS: float = 1.0
    #: S5: the defence frontier is computed and tightens the bound (and orders the children, seeds F)
    FRONTIER: bool = True
    #: the tightening subtracts (1 - sell fraction) x (the frontier's cheapest set for a leak level - the line's
    #: defence spend). It is admissible only when that cheapest set is a lower bound over every targeting the line
    #: can play: the frontier tests the engine's default targeting at ideal timing, so with TARGET_BRANCH (a mode at
    #: placement) it would need the minimum over the static modes of each placed tower, and with TARGET_CHANGES (modes
    #: switched over time) no static test is a lower bound. So the tightening stays off with either (round 4 item 4b);
    #: switching it on there is the assumption A-T1 (static default targeting is as good as any targeting for a set)
    BOUND_TIGHT: bool = True
    #: round 5 item 10: the A-T1 check's switch: the tightening applies with TARGET_BRANCH / TARGET_CHANGES on too (the
    #: assumption A-T1 taken); off by default
    TIGHT_ASSUME_T1: bool = False
    FRONTIER_SLACK: float = 1.25
    FRONTIER_K2: int = 5
    #: the frontier's tiers per path and its cap on tested sets
    #: 4 (2026-11-13, item 8: tiers 3+ and their abilities, fired by ABILITY_RULE in the test runs)
    FRONTIER_MAX_TIER: int = 4
    FRONTIER_MAX_SETS: int = 5000
    #: the S5 check: compute the defence frontier (and the greedy seeds) only, write the file, no search
    FRONTIER_ONLY: bool = False
    # ---- 2026-11-13 round: the window, P inside the space, seeds ----
    #: item 1: translate the recorded lines into items and replay them (``search2-covers``), no search
    COVERS_ONLY: bool = False
    #: item 2: a window of round j > 1 runs rounds 1..j from the round-1 start, stage by stage, each stage's F carried
    #: as the next stage's start states (False: round j alone from the bot's own position at T(j))
    WINDOW_FROM_ROUND1: bool = True
    #: round 4 item 3 (A-W1): the next stage starts from F and from the finished lines within a band of F: a line
    #: dominated at T(r+1) whose shortfall to some F member is at most the stage's root bound gap on FW near and FW
    #: end and at most CARRY_BAND_LIVES lives; at most CARRY_BAND_MAX of them (least shortfall first) from a pool of
    #: the CARRY_POOL best dominated lines (lives, then FW near + FW end)
    CARRY_BAND: bool = False  # off (the coordinator, round 5: w3b / w3c, the band changed nothing at the cap)
    CARRY_BAND_MAX: int = 8
    CARRY_BAND_LIVES: int = 0
    CARRY_POOL: int = 64
    #: round 5 item 1: the round clock of the search's rollouts: "record" (the record's round starts and round seeds
    #: imposed, the recorded opponent's inputs at their recorded ticks: the pro in the same seat receiving the same
    #: sends; ``ladder_lib.clock``), "own" (the ladder game's clock, the bot's own rounds)
    ROUND_CLOCK: str = "record"
    #: with ROUND_CLOCK "record": recorded placements take their recorded tower seeds (MatchConfig.recorded_seeds)
    RECORDED_TOWER_SEEDS: bool = True
    #: round 6 decision 2: a placement of a seed-dependent tower type (``ladder_lib.seeds``) takes the fixed seed
    #: SEED_LIST[0] in the search; a line entering F is replayed with SEED_LIST[1..SEED_SAMPLES-1] and judged on the
    #: worst lives and the mean wealth (seed lines too; the pro's recorded seed only in the covers' record replay)
    #: round 6 decision 1: the powers the bot may take (the owner's account decides; empty: every power seen in the
    #: ZOMG records) and the power sets per map the loadout search adds to each tower set (the most used)
    #: the owner, 2026-11-14: the bot's arena has exactly these three
    POWERS_AVAILABLE: tuple = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
    N_POWER_SETS: int = 2
    #: the loadout's economy and sabotage powers are search items at every decision point (policy.Policy.items)
    ECO_POWER_ITEMS: bool = True
    SEED_ROBUST: bool = True
    SEED_SAMPLES: int = 3
    #: round 7 item 6: a line dominated on seed 0 is judged over the seeds when, with its FW near / FW end raised by
    #: the seed spread (the largest measured in the search, at least these), no F member dominates it (274: the
    #: FW near spread seen in round 6)
    SEED_SPREAD_NEAR: float = 274.0
    SEED_SPREAD_END: float = 274.0
    #: round 6 item 2: the incumbent pass takes its open frames from per-lives buckets in rotation (a line that keeps
    #: its lives gets depth beside one that sells its defence); the stage first runs the seeds' neighbourhoods (each
    #: seed line with one step's timing moved by +-SEED_NBR_SHIFT ticks, or one step's item replaced by another
    #: offered item of its kind, at most SEED_NBR_SUBS per step), each a finished line of the search
    INCUMBENT_ROTATE: bool = True
    #: round 7 item 1: the bot's own line translated into items is a seed (with its neighbourhood) and is traced
    #: through the search's enumeration (``res["trace"]``)
    TRACE_BOT: bool = True
    #: round 8: the trace walk orders a decision's subsets by the bound only up to this many (else unordered rank)
    TRACE_ORDER_MAX: int = 1500
    #: round 7 items 1-2: with ROUND_CLOCK "record", the bot's rows (chosen on the ladder game's clock) keep their round
    #: and their ticks into it ("round_offset"; the raw rows stay a forced line "bot_raw") or their own ticks ("raw")
    BOT_ROWS_CLOCK: str = "round_offset"
    #: round 7 item 4: farm (eco place / up) items sleep in the exact pass too (off: the exact pass's claim then holds
    #: without A-M1 for farms, which failed on two BananaFarm placements in round 6)
    SLEEP_ECO_EXACT: bool = False
    #: round 7 item 1: eco send modes (kind "eco") sleep in the exact pass too (off: A-M1 is untested for them; the
    #: bot's own eco set was asleep at its purchase on DUAATBU r2, the trace walk's cut). Cost measured (r7c vs r7b,
    #: DUAATBU r3 cap 900): nodes 970,544 vs 800,772 in the same wall, the r2 exact pass 135,028 vs 49,323
    SLEEP_SENDS_EXACT: bool = False
    SEED_NBR: bool = True
    SEED_NBR_SHIFT: tuple = (-360, -120, 120, 360)
    SEED_NBR_SUBS: int = 4
    SEED_NBR_MAX: int = 400
    # ---- round 5 item 8: the drills (drill_core) ----
    #: defence sets may be funded by selling the bot's towers (a sale's cost: the farm output it gives up over
    #: LadderParams.NEAR_ROUNDS at FARM_COLLECT; a non-farm tower's sale costs 0 on the FW measure, its sell value
    #: being liquid already; its lost defence is in the test); at most DRILL_MAX_SELLS sales in a set
    DRILL_SELLS: bool = True
    DRILL_MAX_SELLS: int = 2
    #: cheapest_kill (L7): the rounds of the kill window from the drill's round, and the copies of one send per set
    KILL_ROUNDS: int = 1
    KILL_MAX_COPIES: int = 12
    #: round 6 item 5: his field in the kill test also played by OpponentPolicy (his seat type) from our rush on
    KILL_REACTING: bool = True
    #: round 6 item 6: the defence test's horizon runs this many rounds past the rush's (a sale's lost defence)
    DRILL_EXTRA_ROUNDS: int = 1
    #: item 3: the other recordings' lines on the map and seat side seed F (at most this many)
    SEED_RECORDS: bool = True
    SEED_RECORDS_MAX: int = 8
    #: S6 (§9.3): the longer-play test of the pro in the seat against F's best line, two rounds past the window
    LONGER: bool = False
    #: S7: a search whose cache key (root state hash, opponent rows, loadout, these parameters, round, engine, the
    #: search's sources) has a stored result is not run again (``<r>/search2/_cache.json``)
    CACHE: bool = True
    #: S4: F is seeded with the forced lines and the greedy lines (§6.4)
    SEEDS: bool = True
    # ---- §7 free-move policies (S3) ----
    #: per-type default targeting at placement ((type, mode) pairs; a type not listed: First, the engine's default)
    TARGET_DEFAULT: tuple[tuple[str, str], ...] = ()
    #: ("all",) by default (2026-11-13, item 1: the pros set targeting right after placing; their lines are not in
    #: the space without it)
    TARGET_BRANCH: tuple[str, ...] = ("all",)
    #: item 7: a targeting change of a standing tower is an item at the polls where the set of bloon classes in its
    #: range changes (a decision point then: a (tower, class) pair first in range on the line), modes of TARGET_SET.
    #: On by default (item 1: the pros change targeting after placement; t7b 2026-11-13: 971 range points on DUDOLCK
    #: r1, 5250 items, BOUND_CHECK 0 violations)
    TARGET_CHANGES: bool = True
    #: field points (2026-11-13): a node with bloons on our field is polled every POLL_TICKS, and a poll where a
    #: bloon class appears that was not on the field at the last poll is a decision point with the defence items
    #: offered again (A-M1 is false for defence: a later placement can leak fewer lives)
    FIELD_POINTS: bool = True
    #: the poll period while bloons are on our field (field points; 30 cost 3 lives on DUAGFDM/0~s r1, covers)
    FIELD_POLL_TICKS: int = 10
    TARGET_SET: tuple[str, ...] = ("First", "Last", "Strong", "Close")
    ABILITY_RULE: str = "in_range"
    ABILITY_BRANCH: bool = False
    POWER_BRANCH: bool = False
    #: a track power is placed at the spot a logged line of the seat used (else atoms' track point)
    POWER_KNOWN_SPOT: bool = True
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


__all__ = ["BUILT_S1", "BUILT_S2", "BUILT_S3", "BUILT_S4", "BUILT_S5", "SearchV2Params", "parse_overrides"]
