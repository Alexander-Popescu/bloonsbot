"""Shared types of the v2 planner (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md; the orchestrator's INTERFACES)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

#: candidate kinds (the spec's §3 generators; the pruning / fork-budget priority order when over the cap). Orchestrator
#: 2026-11-05: targeting right after the tiers (free forks; the m19:t8704 "upgrade + targeting" row was starved when
#: it came last), before attack / compounds / new towers
KINDS: tuple[str, ...] = ("hold", "economy", "eco_send", "tier", "targeting", "attack", "compound", "new", "cycle",
                          "power", "ability")


@dataclass(frozen=True)
class Candidate:
    label: str                       # e.g. "hold", "farm:place", "farm:up:62:0", "up:Bloonc#534.0->10",
                                     # "sell:64+381+up:Appr#140.1->13+up:Appr#523.1->13", "new:MonkeyAce",
                                     # "send:1xZOMGSpaced1|human|boost:exit", "power:MonkeyGlue", "tgt:#684->Strong"
    kind: str                        # one of KINDS
    actions: tuple[tuple[int, Any], ...]   # (tick OFFSET from the decision tick, bloonsim.match.actions action);
                                     # sorted by offset; offset 0 = enacted now, k*enact_ticks for later steps
    cost: float                      # cash outlay of the purchases / sends (list prices; sales not subtracted)
    sales: float = 0.0               # sale proceeds of the SellTower actions (engine.towers.sell_value)
    origin: str = ""                 # generator name ("econ", "path_chains", "new_tower_chains", "cycle", "lattice"...)
    plan: Any = None                 # attack: the RushPlan (our sends); None otherwise
    penalty: float = 0.0             # attack: econ.send_penalty (eco income lost x remaining payouts)
    new_types: tuple[str, ...] = ()  # non-farm PlaceTower types in `actions` (invariants a / e)
    sold_ids: tuple[int, ...] = ()   # tower ids sold in `actions` (invariant b)
    upgraded_ids: tuple[int, ...] = ()  # tower ids tiered in `actions` (invariant b)
    power: str | None = None         # power kind: the ActivatePower name (invariant d)
    is_cycle: bool = False           # the ability sell-and-rebuy cycle (exempt from b)
    note: str = ""

    @property
    def net_cost(self) -> float:
        return float(self.cost) - float(self.sales)


@dataclass(frozen=True)
class Branch:
    key: str                         # "none" | "observed" | "pro:0" | "pro:1" | "joint" | "takedown" | "rush"
    weight: float                    # w_b (0 for "rush": it enters L_worst only)
    plausible: bool = True           # enters L_worst (every table branch with w_b > 0, plus rush)
    his_plan: Any = None             # RushPlan of HIS sends against us ("rush"), else None
    reaction_set: tuple[str, ...] = ()   # KillFinder reaction keys driving HIS side when our candidate sends
    his_sells: tuple[str, ...] = ()  # tower types he may sell in this branch (observed: as shown; joint: eco types)
    delay: int = 0                   # his reaction delay in ticks (defender_delay)
    note: str = ""


@dataclass(frozen=True)
class SideRead:
    """features_at(state, side, gd): one side of a fork's end state."""
    lives: int
    cash: float
    income: float
    uncollected: float = 0.0
    expired: float = 0.0
    bank: float = 0.0
    sell: float = 0.0                # sell-back value of the ECO towers (econ's rule)
    farm_rate: float = 0.0           # econ.farm_rate of the standing farms ($ per round)
    def_steps: int = 0               # non-farm tiers + non-farm towers
    powers_left: int = 0
    farms: int = 0
    farm_tiers: int = 0
    dead: bool = False
    death_tick: int | None = None


@dataclass(frozen=True)
class BranchOutcome:
    branch: Branch
    ours: SideRead
    his: SideRead
    end_tick: int
    ticks: int
    forks: int = 1
    error: str = ""                  # non-empty: the fork failed (the candidate is dropped)


@dataclass(frozen=True)
class Evaluation:
    candidate: Candidate
    outcomes: tuple[BranchOutcome, ...]
    V: float                         # 0 when any plausible branch dies; else sigmoid(logit)
    logit: float
    lives_worst: int                 # our lives at H in the worst plausible branch
    lives_lost_worst: int
    dead_branches: tuple[str, ...]
    his_lives_ev: float
    econ_ours_ev: float
    econ_his_ev: float
    forks: int
    cached: bool = False
    unknown: bool = False            # every fork of the candidate errored: no reading (never a death bound); the
                                     # planner drops the candidate (the hold: the survival scan's forecast stands in)


@dataclass(frozen=True)
class Refusal:
    rule: str                        # "inv.a" .. "inv.f"
    label: str                       # the candidate's label
    line: str                        # the full log line (spec §5 formats)


@dataclass
class PlanContext:
    """Everything the planner reads for one decision (built by the player live, by tools/replay_planner.py offline)."""
    state: Any                       # MatchState: the fork base / belief (never mutated: forkers clone it)
    obs: Any                         # our Observation at this tick
    me: int
    gd: Any
    tick: int
    round: int
    cash: float                      # our cash now
    free: float                      # cash minus pending costs
    income: float
    behaviour: Any = None            # the behaviour (knobs under "plan.*" via behaviour.get / .block); None = defaults
    executor: Any = None             # the fork pool (forkpool.shared_pool) or None (in-process forks)
    kill_plans: tuple[tuple[Any, str], ...] = ()   # (RushPlan, verdict) rows of the latest kill scan:
                                     # verdict in {"kill","fragile","bait","pressure"}; the attack generator reads them
    profile: dict[str, Any] | None = None    # opponent.ResponseProfile.kw() (his observed responses) or None
    loadout: tuple[str, ...] = ()    # our tower types (the lobby's), lottery tower last
    his_loadout: tuple[str, ...] = ()
    map_name: str = ""
    side: str = ""                   # "left" / "right" (the pro-book mirror)
    line_source: str = "none"        # "pro:<map>" | "pro:_pool" | "none" (invariant f)
    recent_sales: tuple[tuple[int, str, float, float], ...] = ()   # (tick sold, type, x, y) within the last 600 ticks
    budget_forks: int = 320
    scan_trusted: bool = True        # the scan's trust rule (distrust_dead): False -> invariant (a)'s escape is off
    scan_forecast: tuple[int, int, bool] | None = None   # the field survival scan's (lives lost, lives, dead) of
                                     # this decision's board; the hold's reading when every hold fork errors
    enact_ticks: int = 48
    decision_seq: int = 0
    previous: Any = None             # the previous Decision (the remembered plan) or None
    cache: Any = None                # a dict the planner may use across decisions (position-signature -> Evaluation)
    reaction_policy: Any = None      # our ReactionPolicy (the player's self.reactions): it answers his rush in the
                                     # "rush" branch (a threat is a reserve); None -> plan.forks builds a default
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Decision:
    tick: int
    round: int
    chosen: Evaluation | None        # None only when nothing could be forked
    evaluations: tuple[Evaluation, ...]      # every candidate forked, best first
    refusals: tuple[Refusal, ...]
    horizon: int                     # absolute tick H
    forks: int
    wall_s: float
    cache_hits: int
    token: str                       # the plan token of this decision (invariants.make_token)
    first_step: tuple[Any, ...]      # the actions to enact now (offset <= enact_ticks), in order
    lines: tuple[str, ...]           # "plan: ..." log lines (candidates with V, the choice, the refusals)
    hold: Evaluation | None = None   # the hold candidate's evaluation (the reference)
    signature: tuple = ()
