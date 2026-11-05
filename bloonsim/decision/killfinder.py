"""The kill finder: does any rush the attacker can afford right now knock the defender out, against the
defender's board as it is and the defender's plausible reactions? Exact: every verdict is a fork of the whole
match on the full-tick C++ engine (``bloonsim.fast.rollout.Rollout``, strict: a tick that would need the Python
engine raises ``NativeRequired`` and the plan is reported ``error``, never silently slow).

Fork conventions (``analysis._core.prepare_fork``): a private clone of the (belief) state, the attacker kept alive
(its own field is the vulnerability finder's question), the defender's lives optionally scaled by ``1 + margin``.
The attacker pays with its **real cash** (no fork cash bonus): purchases follow the plan's exact ticks
(:mod:`.rushes`), and a send the engine refuses is reported (``PlanVerdict.rejected``); a refusal for a full queue
is retried on the next tick, like ``analysis._core.run_fork``.

One fork per (plan, reaction set) on a clone of a per-decision base ``Rollout`` (clone: ~20 us): the plan's sends
are submitted at their purchase ticks, Bloon Boost at its tick, the reactions at theirs; the fork steps natively in
chunks between those events (stop conditions in C++: the defender's first leak, then its death) and checks "rush
gone" every ``CHECK_TICKS``. It ends at the first of:

* the defender's death -> **kill** (``death_tick``);
* rush gone: every send bought and spawned, nothing queued or in flight toward the defender, no sent bloon (or
  child) alive on its field -> **held**;
* the horizon (B1: the rush's last spawn + the slowest bloon's crossing time of the defender's sent route x 1.1 +
  2 s, at least ``sim_s``; ``analysis.coverage.rush_tail_s``) with rush bloons alive -> **unresolved** (not a kill,
  not evidence of a hold).

Reactions of the defender (B3; :data:`REACTIONS`), each only when its power has a use left (from the state's
trackers: the belief derives them from the activations seen; ``assume_ready`` makes unknown powers ready):

* ``tower_boost``: Tower Boost when the first rush bloon spawns (or when it comes off cooldown, if later);
* ``red_hot_spikes``: Red Hot Spikes on the defender's sent route at 85 % of its length, timed to meet the first
  leak of the no-reaction fork (lead = the leaker's travel time over the last 15 %);
* ``sell_buy``: at the first spawn the defender sells its eco towers (``ECO_TOWERS``) and spends that plus its cash
  (the belief's upper bound) on upgrades of its attack towers, cheapest legal upgrade first;
* ``income`` (opt-in, :data:`KNOWN_REACTIONS`; on in ``SearchConfig.kill_finder_reactions``): from the defender's
  first reaction on, every ``INCOME_TICKS`` it spends its cash (income and pops included): its options are its
  cheapest legal upgrades, the dearest affordable upgrades first, and (``places``) a new tower of its loadout at the
  best free book / coverage spot; with several options it takes the one a lookahead sub-fork per option says it
  survives best (``defender_forks`` sub-forks per fork, counted in the budget), else the cheaper.

**Defender model** (DESIGN.md "Verdicts robust to what the opponent controls"): every reaction starts
``reaction_delay`` ticks after the first rush spawn (the player passes the replay dataset's p10, :func:`defender_delay`),
and a kill is robust only if it survives every set of :meth:`KillFinder.robust_sets` (the joint reactions, and the
income model without the eco sell).

**The pro reaction model** (2026-11-01, branch ``dec-kill-human``; :mod:`.humanreact`, opt-in, every default as
before): fitted from 3245 pro rush events, it passes the reactions the pros of the rush's threat class used (at least
``min_freq`` of them), the class's median first-spend delay (``delay_by_class``: each plan reacts at its class's
delay, :meth:`KillFinder.delay_of`) and the pro build. Its reactions besides the catalogue above: ``powers`` (every
other defensive power with a use left, Tower / Track category, native, at the reaction or when ready; track powers at
``reactions.track_point``), ``abilities`` (every ready tower ability of the defender, its purchases included, checked
every :data:`ABILITY_TICKS`), and ``focus`` (the ``income`` reaction pumps the tower it placed, dearest upgrade
first; ``defender_towers`` = the type pros place most against the class). Measured on the D9 pro positions (22 false
"robust kills"): 10 were held by the human's reaction, 5 the fork disagrees with the replay of the human's own inputs,
4 the engine (the replay with the human's inputs dies too), 3 the record's window; the model takes precision 0.043 ->
0.059: what is missing is the reactions' execution (heli ``move_target`` onto the rush, Dartling aim, where a track
power lands, the tower a pro picks), not their delay (``PRO_YARDSTICK_2026-10-30.md`` §10).

Search (:func:`find_kill`): plans in the given order (the cheap prior of :func:`.rushes.enumerate_sends`), one
no-reaction fork each; a kill there is re-checked against all reactions together (one fork); if it survives, the
kill is **robust** (the single reactions are not run: reactions are assumed to be jointly at least as strong as
each one alone); if not, each reaction alone is run while the budget lasts (which one saves them: trace data).
After the first robust kill the finder refines it downwards (cheaper siblings of the same family, binary search,
``refine_forks``) and stops (``stop_at_first_robust``).

Pruning, and what is sound:

* **cost pruning (sound for the objective)**: once a robust kill of cost C is known, a plan costing >= C is never
  forked; the finder wants the cheapest kill, and nothing is inferred about the skipped plan;
* **superset-of-a-failure pruning (a heuristic)**: if plan B was held or unresolved and took less than
  ``(1 - prune_margin)`` of the defender's lives, a plan A of the same family (same variants in the same order, the
  same spacing) with every count <= B's and no boost where B had none is skipped as ``pruned``. This assumes
  damage is monotone in the sends, which the exact simulator does not guarantee (shared targeting, pierce absorbed by
  other bloons, round timing moved by sends still on the field, RNG streams); the margin gate keeps it to plans that
  failed by far. ``prune_margin=None`` turns it off;
* **a superset of a kill is not pruned as "lethal"**: the extra sends can change round timing and targeting, so a
  more expensive plan is not assumed to kill (it is simply never needed, see cost pruning).

**Frozen defender cap (2026-10-19, branch ``dec-fixes``).** In a fork the defender buys nothing (its board is frozen
at the fork point; its income piles up as cash its ``sell_buy`` reaction may spend), while the real opponent keeps
building. A rush's horizon reaches far into the next natural rounds (a BFB crosses Park's sent route in ~80 s), so a
frozen late-game board can die to the natural waves, not to the rush: measured on Park, search vs meta, rounds 20-21,
a single ``1xZebraSpaced1`` ($125) was a robust "kill" taking 150/150 lives on the true state, and meta finished on
150 lives. With ``KillBudget.baseline`` the no-rush fork therefore runs to the longest plan horizon: a death within
``sim_s`` is ``already`` (as before); otherwise its first natural leak tick (``KillResult.natural_leak``) caps every
fork: a kill whose death comes at or after it is reported ``unresolved`` (the frozen-board model is not trusted past
the first natural leak).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

from bloonsim.analysis._core import BLOON_BOOST, TOWER_BOOST, prepare_fork, secs_to_ticks
# the reaction helpers are shared with the vulnerability finder's reaction policy (decision/reactions.py)
from bloonsim.decision.reactions import ECO_TOWERS, RED_HOT_SPIKES, RHS_FRACTION, power_ready_tick, rhs_point
from bloonsim.decision.reactions import placement_candidates, sell_buy_actions
from bloonsim.decision.rushes import RushPlan

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

REACTIONS: tuple[str, ...] = ("tower_boost", "red_hot_spikes", "sell_buy")
#: every reaction the forks know (``income``: opt-in, on in ``SearchConfig.kill_finder_reactions``; ``powers`` /
#: ``abilities``: the human reaction model's, :mod:`.humanreact`)
KNOWN_REACTIONS: tuple[str, ...] = REACTIONS + ("income", "powers", "abilities")
#: ticks between the ``abilities`` reaction's checks for a ready tower ability
ABILITY_TICKS = 60
#: ticks between "rush gone" checks once every send is bought
CHECK_TICKS = 30
#: the ``income`` reaction: ticks between the defender's checks for an affordable upgrade from the first spawn on
INCOME_TICKS = 60
#: the defender's lookahead sub-forks per reaction fork (``SearchConfig.kill_defender_forks``): one per option of a
#: choice (cheap upgrades / the dearest upgrades / a placement), so one lookahead choice; later choices take the
#: cheaper option
DEFENDER_FORKS = 3
#: the defender's reaction delay without a dataset (ticks from the first rush spawn to its first defensive action):
#: the real-match quantiles (DESIGN.md §7: median 297 ticks = 4.9 s, p10 72 = 1.2 s, p90 905)
REACTION_DELAY_TICKS: dict[float, int] = {0.1: 72, 0.5: 297, 0.9: 905}
#: the quantile a kill must survive: the fastest plausible defender (p10)
DEFENDER_DELAY_Q = 0.1
#: [dec-rush] the reaction sets a kill must survive to be robust (:meth:`KillFinder.robust_sets`): "joint" = every
#: available reaction together (and the income model without the eco sell), the rule before; "single" = each
#: available reaction alone, i.e. the opponent's best single affordable reaction (E10 match 4: the joint set held
#: kills that every single reaction lost to)
ROBUST_MODES: tuple[str, ...] = ("joint", "single")
#: [kill.observed_profile] the response kind each purchase reaction needs the opponent to have shown in our rush
#: windows (``opponent.ResponseProfile``): the ``income`` model, the ``save`` / ``up1`` tiers and the recorded pro
#: responses buy; ``sell_buy`` sells and buys (kept when he has shown either). Powers / abilities are never skipped.
OBSERVED_KINDS: dict[str, tuple[str, ...]] = {"income": ("buy",), "save": ("buy",), "up1": ("buy",),
                                              "pro": ("buy",), "sell_buy": ("buy", "sell"), "takedown": ("buy",)}
#: [takedown] loadout towers whose ability kills a MOAB-class bloon outright: type -> (path, tier, ability slot).
#: Game data (engine.abilities.ability_slots): MonkeyBuccaneer 0-4 Monkey Pirates, slot 3, the harpoon
#: (projectiles._cutoff_now, CHarpoon::OnCutOffEnd: Damage 20000 + Kill). Apprentice 0-4 (slot 5, Summon Phoenix)
#: is a damage ability, not a takedown; Ace has no ability slot at any legal tier. e10_match14_ceramic: all four
#: BFB orders (t24072 / t25341 / t27096 / t28045) were taken down by a Buccaneer placed at the spawn, 0-4, harpoon,
#: sold ~100 ticks later.
TAKEDOWN_TOWERS: dict[str, tuple[int, int, int]] = {"MonkeyBuccaneer": (1, 4, 3)}
#: [takedown] ticks between the takedown set's steps, and from the harpoon to the resale
TAKEDOWN_STEP_TICKS = 30
TAKEDOWN_SELL_TICKS = 100
#: [takedown] bloon name prefixes of the MOAB class (a plan with one of them triggers the set)
MOAB_CLASS: tuple[str, ...] = ("MOAB", "BFB", "ZOMG", "DDT")
#: reactions kept whatever the profile (``kill.observed_profile.keep``; default: sell_buy, the analysis's
#: "frozen + sell_buy verdict only" for a defender who never bought during a rush)
OBSERVED_KEEP: tuple[str, ...] = ("sell_buy",)


def observed_filter(sets: Sequence[tuple[str, ...]], profile: Mapping[str, Any] | None
                    ) -> tuple[tuple[tuple[str, ...], ...], list[str]]:
    """[kill.observed_profile] The robust sets the observed opponent can answer with (e10_match11: 0 purchases in
    any rush window all match; the ``income`` set dropped a $810 kill at t10095, r9-r15 kills held as fragile).
    ``profile`` (``ResponseProfile.kw``): ``windows`` closed rush windows, ``min_windows`` (default 2), ``shown`` the
    response kinds he used in them, ``keep`` reactions never skipped (default :data:`OBSERVED_KEEP`). Fewer than
    ``min_windows`` windows (or no profile): ``sets`` unchanged (the pro-dataset prior). Else a reaction whose kind
    (:data:`OBSERVED_KINDS`) he has never shown is skipped: a ``save`` / ``up1`` / ``pro:<i>`` set is dropped whole,
    any other set loses that reaction (powers kept), an emptied or repeated set is dropped. Returns (sets, one note
    per skipped set)."""
    if not profile or int(profile.get("windows", 0) or 0) < int(profile.get("min_windows", 2) or 2):
        return tuple(tuple(s) for s in sets), []
    shown = set(profile.get("shown") or ())
    keep = set(profile.get("keep", OBSERVED_KEEP) or ())

    def unshown(r: str) -> bool:
        base = "pro" if r.startswith("pro:") else r
        kinds = OBSERVED_KINDS.get(base)
        return kinds is not None and base not in keep and not (shown & set(kinds))

    out: list[tuple[str, ...]] = []
    notes: list[str] = []
    why = (f"{int(profile['windows'])} rush windows, shown {','.join(sorted(shown)) or 'nothing'}"
           + (f", {profile['buys_per_window']} buys/window" if profile.get("buys_per_window") is not None else ""))
    for s in sets:
        s = tuple(s)
        head = s[0] if s else ""
        if head in ("save", "up1", "takedown") or head.startswith("pro:"):
            if unshown(head):
                notes.append(f"set {'+'.join(s)} skipped for the observed profile ({why})")
                continue
        kept = tuple(r for r in s if not unshown(r))
        if kept != s:
            notes.append(f"set {'+'.join(s)} -> {'+'.join(kept) or 'none'} for the observed profile ({why})")
        if kept and kept not in out:
            out.append(kept)
    return tuple(out), notes


def defender_delay(priors: Any = None, q: float = DEFENDER_DELAY_Q) -> tuple[int, str]:
    """(ticks, source) of the defender's reaction delay at quantile ``q``: the replay dataset's
    ``OpponentPriors.reaction_delay(q)`` when ``priors`` has samples, else the hand-set quantiles
    (:data:`REACTION_DELAY_TICKS`; the nearest one)."""
    if priors is not None:
        try:
            v = priors.reaction_delay(float(q))
        except (KeyError, AttributeError, TypeError):
            v = None
        if v is not None:
            return max(0, int(round(float(v)))), f"dataset p{int(round(q * 100))}"
    k = min(REACTION_DELAY_TICKS, key=lambda x: (abs(x - float(q)), x))
    return REACTION_DELAY_TICKS[k], f"hand-set p{int(round(k * 100))}"
#: [T2] a ``pro:<i>`` response action refused for cash / a power not ready, or with nothing affordable yet, is
#: re-resolved every PRO_RETRY_TICKS, at most PRO_RETRIES times (the pro bought it from the income that came in)
PRO_RETRY_TICKS = 60
PRO_RETRIES = 10
#: retries of a reaction refused because its power is not ready yet (float32 cooldown edge)
_POWER_RETRIES = 3
__all__ = ["ECO_TOWERS", "GATE_SKIPS", "RED_HOT_SPIKES", "RHS_FRACTION", "REACTIONS", "GateCheck", "KillBudget",
           "KillFinder", "KillGate", "KillResult", "PlanVerdict", "find_kill", "finder_stats", "rhs_point"]


# ------------------------------------------------------------------------------------------------------------------
# results
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class PlanVerdict:
    """One plan's verdict. ``verdict``: "kill" | "held" | "unresolved" | "pruned" | "error"."""

    plan: RushPlan
    verdict: str
    lives_before: int = 0
    lives_taken: int = 0
    leak_tick: int | None = None  # absolute tick of the defender's first life lost in the fork
    death_tick: int | None = None
    end_tick: int = 0
    ticks: int = 0
    sends_bought: int = 0
    rejected: tuple[str, ...] = ()
    #: reaction set -> verdict ("all" = every available reaction together; single names when run alone;
    #: "kill*" = inferred from the combined fork)
    reactions: dict[str, str] = field(default_factory=dict)
    robust: bool | None = None  # None: not checked (not a kill, or robustness off)
    note: str = ""
    #: the no-reaction fork was unresolved and re-run with a longer horizon ("" = not escalated; see KillFinder.fork)
    escalated: str = ""
    #: the defender's reaction delay of the robustness forks (ticks after the first rush spawn; None: not checked)
    reaction_delay: int | None = None
    #: the defender's placements and lookahead choices in the robustness forks ((tick, what), reporting)
    defender: tuple[tuple[int, str], ...] = ()

    @property
    def cost(self) -> float:
        return self.plan.cost

    @property
    def kill(self) -> bool:
        return self.verdict == "kill"

    def as_dict(self) -> dict[str, Any]:
        return {"plan": self.plan.key, "cost": round(self.plan.cost, 2), "rbe": self.plan.rbe,
                "level": self.plan.level, "verdict": self.verdict, "lives_before": self.lives_before,
                "lives_taken": self.lives_taken, "leak_tick": self.leak_tick, "death_tick": self.death_tick,
                "ticks": self.ticks, "sends": self.plan.n_sends, "bought": self.sends_bought,
                "rejected": list(self.rejected), "reactions": dict(self.reactions), "robust": self.robust,
                "note": self.note, "escalated": self.escalated, "reaction_delay": self.reaction_delay,
                "defender": [list(x) for x in self.defender]}


@dataclass(slots=True)
class KillResult:
    """``verdict``: "kill" (a robust kill: ``best``), "fragile" (kills only without some reaction: ``fragile``),
    "already" (the defender dies without a rush), "none"."""

    verdict: str
    best: PlanVerdict | None
    evaluated: list[PlanVerdict]
    tick: int
    side: int
    lives: int  # the defender's lives in the fork (after the margin)
    forks: int = 0
    ticks: int = 0
    wall_s: float = 0.0
    pruned: int = 0
    exhausted: bool = False  # the budget ran out before every plan was decided
    fragile: PlanVerdict | None = None
    unresolved: int = 0
    plans_total: int = 0
    #: how the plans were funded (the kill gate's :class:`GateCheck`, set by the caller): "avail_now" (cash + the
    #: payouts within the normal horizon), "avail_payout" (... up to the next payout), "sells" ((tower id, value)
    #: of the eco towers a plan beyond that would sell, cheapest first), "payout_tick"
    funding: dict[str, Any] = field(default_factory=dict)
    #: first leak tick of the no-rush fork over the longest plan horizon (the frozen defender cap; None = no
    #: natural leak, or no baseline)
    natural_leak: int | None = None
    #: [dec-powers] plans forked by the near-kill step (boost / camo / regrow variants of the closest plans)
    variants: int = 0
    #: [kill.observed_profile] the robust sets the opponent's observed rush responses skipped (one note per set)
    profile_notes: list[str] = field(default_factory=list)

    @property
    def kill(self) -> bool:
        return self.verdict == "kill"

    def as_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "side": self.side, "verdict": self.verdict, "lives": self.lives,
                "profile_notes": list(self.profile_notes),
                "best": self.best.plan.key if self.best else None,
                "best_cost": round(self.best.plan.cost, 2) if self.best else None,
                "fragile": self.fragile.plan.key if self.fragile else None, "forks": self.forks, "ticks": self.ticks,
                "wall_s": round(self.wall_s, 4), "pruned": self.pruned, "exhausted": self.exhausted,
                "unresolved": self.unresolved, "plans_total": self.plans_total,
                "evaluated": [v.as_dict() for v in self.evaluated]}


@dataclass(frozen=True, slots=True)
class KillBudget:
    """Work budget of one decision, in simulated forks (and optionally simulated ticks), never wall time."""

    max_forks: int = 32
    max_ticks: int | None = None
    refine_forks: int = 6
    robust: bool = True
    report_reactions: bool = True
    stop_at_first_robust: bool = True
    baseline: bool = True
    prune_margin: float | None = 0.25
    cost_prune: bool = True  # skip plans costing >= the best robust kill (off: exhaustive checks)


# ------------------------------------------------------------------------------------------------------------------
# the fork machinery
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _Fork:
    verdict: str
    lives_before: int
    lives_taken: int
    leak_tick: int | None
    death_tick: int | None
    end_tick: int
    ticks: int
    bought: int
    rejected: tuple[str, ...]
    note: str = ""
    escalated: str = ""
    subforks: int = 0  # the defender's lookahead sub-forks inside this fork (counted in the think's budget)
    sub_ticks: int = 0  # their simulated ticks
    delay: int = 0  # the defender's reaction delay in this fork (ticks after the first rush spawn)
    choices: tuple[tuple[int, str], ...] = ()  # the defender's placements and lookahead choices (tick, what)
    #: [kill.observed_profile cash] the defender's purchases in a reaction fork (cash put into towers since the fork
    #: point) and the sell value of the towers he sold there (:meth:`KillFinder.unaffordable`)
    spent: float = 0.0
    sold: float = 0.0
    #: [C10-1b] how the record was computed, never part of it (no ``declog`` field reads these; not compared): the
    #: baseline's recorded ``ShadowRef`` (``ForkJob.reference``), the shadow status ("" not asked, "on" valid shadow
    #: run, "refused:<R>" / "fallback:<R>" / "skip:HORIZON": run on both fields) and the ticks run shadowed
    shadow_ref: Any = field(default=None, compare=False, metadata={"record": False})
    shadow: str = field(default="", compare=False, metadata={"record": False})
    shadow_ticks: int = field(default=0, compare=False, metadata={"record": False})


#: [kill.observed_profile cash] stands for a reaction set dropped as unaffordable in the robust loop (not a hold)
_AFFORD_SKIP = _Fork(verdict="kill", lives_before=0, lives_taken=0, leak_tick=None, death_tick=None, end_tick=0,
                     ticks=0, bought=0, rejected=())


class _ShadowStop(Exception):
    """[C10-1b] A shadow fork was marked invalid (``Rollout.stopped == "shadow:<reason>"``): the fork loop unwinds
    (lookahead sub-forks included) and the fork is run again on both fields from a fresh clone."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _plan_id(plan: RushPlan | None) -> str | None:
    """The key of the "learned" shadow fallbacks: the plan's key (its start offsets share it)."""
    return None if plan is None else str(plan.key)


def shadow_learned(forker: Any, plan: RushPlan | None) -> bool:
    """[C10-1b] Whether ``forker`` skips the shadow for ``plan`` (engine time only, never a record): a fork of the
    same plan fell back on this forker, or its fallbacks outnumber its valid shadow runs (at least 2): a fallback
    costs the attempt plus the two-field run, so trying pays only while most attempts are valid."""
    d = forker.__dict__
    if _plan_id(plan) in d.get("_shadow_fail", ()):
        return True
    ok, bad = d.get("_shadow_stat", (0, 0))
    return bad >= 2 and bad > ok


def shadow_note(forker: Any, plan: RushPlan | None, valid: bool) -> None:
    """[C10-1b] Count a shadow attempt of ``forker`` (:func:`shadow_learned`)."""
    d = forker.__dict__
    ok, bad = d.get("_shadow_stat", (0, 0))
    d["_shadow_stat"] = (ok + 1, bad) if valid else (ok, bad + 1)
    if not valid:
        d.setdefault("_shadow_fail", set()).add(_plan_id(plan))


def shadow_rollout(base: Any, attacker: int, end: int, reference: bool, shadow_ref: Any,
                   learned: bool = False) -> tuple[Any, str]:
    """[C10-1b] A fresh clone of ``base`` for one fork and its shadow status: with ``reference`` (a no-rush
    baseline) it records the attacker's round flow (``Rollout.record_reference``; passive); with ``shadow_ref`` it
    runs with the attacker's field shadowed when the fork's horizon ``end`` is within the reference ("on"), else on
    both fields ("skip:HORIZON"; "skip:LEARNED" when ``learned``: a fork of the same plan on this forker already fell
    back; or "refused:<REASON>" when ``Rollout.shadow`` refuses: a fresh clone then). Which one never changes the
    record, only the engine time."""
    from bloonsim.fast.rollout import ShadowRefused

    r = base.clone()
    if reference and r.is_native:
        r.record_reference(attacker)
        return r, ""
    if shadow_ref is None or not r.is_native:
        return r, ""
    if int(end) > int(shadow_ref.t_end):  # (attempting them anyway: all marked ROUND / REF_END at r26, measured)
        return r, "skip:HORIZON"
    if learned:
        return r, "skip:LEARNED"
    try:
        r.shadow(attacker, shadow_ref)
    except ShadowRefused as e:
        return base.clone(), "refused:" + str(e.reason)
    return r, "on"


def check_shadow(r: Any) -> None:
    """[C10-1b] Raise :class:`_ShadowStop` when the last ``step`` of ``r`` stopped on a shadow mark. (Abandoning a
    fork as soon as it leaves the reference with a deadline before its horizon was measured worse: many such forks
    reach their verdict before the deadline; 54 / 47 % valid instead of 68 / 65 % at r13 / r26.)"""
    s = r.stopped
    if s is not None and s.startswith("shadow:"):
        raise _ShadowStop(s[7:])


class KillFinder:
    """Per-decision fork machinery for attacks on field ``side`` (the defender; the attacker is ``1 - side``).

    Fork execution (:mod:`.forkpool`): ``executor`` runs the forks (None: ``forkpool.resolve_executor``, in-process
    unless a default pool is set); ``escalate`` > 0 re-runs an unresolved fork once with its horizon x ``escalate``
    when ``room(forks, ticks)`` (set by the search from its budget) allows it (:meth:`fork`).

    [C10-1b] ``shadow`` (``SearchConfig.fork_shadow``, ``run_forks(shadow=)``): the no-rush baseline's jobs record
    the attacker's round flow (``ForkJob.reference``) and every job made after its record was consumed carries the
    reference (``shadow_ref``): such a fork runs with the attacker's field not stepped while valid, and re-runs on
    both fields otherwise, so every record is the two-field record (C10_PLAN §2.1 / §2.2)."""

    #: [C10-1b] (parent-side settings: the jobs carry what a worker needs)
    shadow: bool = False
    shadow_ref: Any = None

    def __init__(self, state: "MatchState", side: int, gd: "GameData", *, sim_s: float = 30.0,
                 lives_margin: float = 0.0, reactions: Iterable[str] = REACTIONS, assume_ready: bool = False,
                 strip_attacker: bool = False, require_native: bool = True,
                 attacker_cash: float | None = None, executor: Any = None, escalate: float = 0.0,
                 reaction_delay: int = 0, places: bool = True, defender_forks: int = DEFENDER_FORKS,
                 defender_towers: Sequence[str] | None = None,
                 defender_fixes: Sequence[tuple[str, Any]] = (),
                 delay_by_class: Sequence[tuple[str, int]] = (), focus: bool = False,
                 robust_mode: str = "joint", pro_responses: Any = "auto",
                 burst_window: int | None | str = "auto", observed_profile: Mapping[str, Any] | None = None) -> None:
        from bloonsim.decision.forkpool import Recipe, root_of, seal_recipe
        from bloonsim.fast.rollout import Rollout

        if robust_mode not in ROBUST_MODES:
            raise ValueError(f"robust_mode {robust_mode!r} (one of {ROBUST_MODES})")
        self.set_profile(observed_profile)
        #: [dec-rush] which reaction sets a kill must survive (:meth:`robust_sets`): parent-side only (the jobs carry
        #: their reactions), so no recipe entry
        self.robust_mode = str(robust_mode)
        reactions = tuple(reactions)  # iterated once below; kept for the recipe
        # [live-resident] the base is a pure function of this recipe (forkpool "Transfer"): the root state (or the
        # original of a ``perturb_rng`` sample), this constructor's arguments and the edits recorded after it
        root, derive = root_of(state)
        self._recipe = Recipe(root=root, derive=derive, cls=KillFinder, ctor_kwargs=dict(
            side=side, sim_s=sim_s, lives_margin=lives_margin, reactions=reactions, assume_ready=assume_ready,
            strip_attacker=strip_attacker, require_native=require_native, attacker_cash=attacker_cash,
            escalate=escalate, reaction_delay=reaction_delay, places=places, defender_forks=defender_forks,
            defender_towers=None if defender_towers is None else tuple(defender_towers)))
        #: [train-counter] the counter table's fixes for the defender's board (``counter.defender``; (label, portable
        #: actions), ``decision/counters.py``): offered to the ``income`` reaction's purchase choice ahead of the
        #: cheapest upgrade (:meth:`_fix_option`); empty = the defender model before (and no recipe entry)
        self.defender_fixes: tuple[tuple[str, tuple[Any, ...]], ...] = tuple(
            (str(lb), tuple(tuple(x) if isinstance(x, (list, tuple)) else x for x in acts))
            for lb, acts in defender_fixes)
        if self.defender_fixes:
            self._recipe.ctor_kwargs["defender_fixes"] = self.defender_fixes
        #: [dec-kill-human] the human reaction model's delay per threat class ((family, ticks); a plan of a listed
        #: class reacts at its class's delay, any other at ``reaction_delay``); empty = one delay (and no recipe entry)
        self.delay_by_class: tuple[tuple[str, int], ...] = tuple((str(c), int(t)) for c, t in delay_by_class)
        if self.delay_by_class:
            self._recipe.ctor_kwargs["delay_by_class"] = self.delay_by_class
        #: [dec-kill-human] the ``income`` reaction builds like a pro: once it placed a tower, its options include
        #: "focus" (the cash on that tower's dearest upgrades first) and, past the lookahead budget, it takes focus
        #: first (False: the rule before, and no recipe entry)
        self.focus = bool(focus)
        if self.focus:
            self._recipe.ctor_kwargs["focus"] = True
        # [T2] the pro response set (humanreact.response_sets: per threat class the RESPONSE_N recorded pro responses
        # nearest the defender's cash and loadout) and the pros' burst window (a plan whose sends span longer is a
        # drip, not a rush). "auto": from the committed table (none when it is absent); False / None / 0: off.
        # Resolved once here and shipped resolved in the recipe (the workers never read the table)
        from bloonsim.decision import humanreact as HR

        # "auto" is the building defender's (``income`` requested: the player's SearchConfig.kill_finder_reactions);
        # a finder with the legacy catalogue alone keeps the rule before
        auto = "income" in reactions
        table = HR.load_responses() if auto and "auto" in (pro_responses, burst_window) else None
        if isinstance(pro_responses, str) and pro_responses == "auto":
            towers = tuple(defender_towers if defender_towers is not None
                           else state.players[int(side)].loadout.towers)
            pro_responses = HR.response_sets(table, float(state.players[int(side)].cash), towers)
        self.pro_responses: dict[str, tuple[Any, ...]] = {
            str(c): tuple(tuple(tuple(e) for e in s) for s in v) for c, v in dict(pro_responses or {}).items()}
        self._recipe.ctor_kwargs["pro_responses"] = self.pro_responses
        if isinstance(burst_window, str) and burst_window == "auto":
            burst_window = int(table["burst_window_ticks"]) if table and table.get("burst_window_ticks") else None
        self.burst_window: int | None = int(burst_window) if burst_window else None
        self._recipe.ctor_kwargs["burst_window"] = self.burst_window
        #: the recipe still describes ``base`` (cleared by an edit of ``_ms`` / ``base`` outside a recorded op:
        #: ``forkpool.recipe_op``; such a forker ships its full base)
        self._recipe_ok = False
        #: ticks from the first rush spawn to the defender's first reaction (the fastest plausible human: the
        #: dataset's p10, :func:`defender_delay`); 0 = at the first spawn
        self.reaction_delay = max(0, int(reaction_delay))
        self.places = bool(places)  # the ``income`` reaction also places towers of the defender's loadout
        self.defender_forks = max(0, int(defender_forks))  # lookahead sub-forks per reaction fork (2 per choice)
        self.defender_towers: tuple[str, ...] = tuple(
            defender_towers if defender_towers is not None else state.players[int(side)].loadout.towers)
        self.executor = executor
        self.escalate = float(escalate)
        self._session: Any = None
        #: (forks, ticks) -> whether the search's budget has room for that much more work (escalation gate)
        self.room: Callable[[int, int], bool] | None = None
        #: a live deadline (``find_vulnerabilities(should_stop=)``): the budget test fails once it returns True
        self.should_stop: Callable[[], bool] | None = None
        #: (job, record) -> the jobs the search will likely ask for next (speculative, pool only)
        self.followups: Callable[[Any, Any], list[Any]] | None = None
        self.gd = gd
        self.side = d = int(side)
        self.attacker = a = 1 - d
        self.sim_s = float(sim_s)
        self.tick0 = int(state.tick)
        ms = prepare_fork(state, keep_alive=[a])
        if attacker_cash is not None:  # the cash the plans were built for (e.g. the belief's bound for the opponent)
            ms.players[a].cash = float(attacker_cash)
        pl = ms.players[d]
        if lives_margin and not pl.game_over:
            pl.lives = max(1, int(math.ceil(pl.lives * (1.0 + float(lives_margin)))))
        if assume_ready:
            from bloonsim.match import powers as mp

            for t in pl.powers:
                if t.uses < t.max_uses:
                    t.elapsed = max(float(t.elapsed), float(mp.cooldown_of(ms, gd, d, t.power)))
        if strip_attacker:
            from bloonsim.engine import towers as etowers
            from bloonsim.engine.phases import StepContext

            ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
            sd = ms.sides[a]
            for tid in [t.id for t in sd.towers.values() if t.kind == "tower"]:
                if tid in sd.towers:
                    etowers.remove_tower(sd, ctx, tid)
        self.lives0 = int(pl.lives)
        # [dec-powers] the attacker's Bloon Boost power (its loadout's: BloonPower_Boost or a variant such as
        # BloonPower_ImprovedBoost; ActivatePower(BloonPower_Boost) was refused NOT_IN_LOADOUT in every boosted fork
        # of a loadout without it)
        from bloonsim.decision.rushes import bloon_boost_power

        self.boost_power = bloon_boost_power(ms, a, gd) or BLOON_BOOST
        self._ms = ms  # read-only template: the base Rollout adopts it but is never stepped (only cloned)
        self.base = Rollout(ms, gd, copy=False, require_native=require_native)
        self._requested = reactions
        self.reactions = tuple(r for r in reactions if r in KNOWN_REACTIONS and self._available(ms, r))
        self.forks = 0
        self.ticks = 0
        self._route_len: float | None = None
        seal_recipe(self)

    def submit_base(self, player: int, action: Any) -> Any:
        """Stamp ``action`` into the base (every fork starts with it pending), recorded in the recipe so a worker
        rebuilds the same base (``("submit", player, action)``). The only way to edit a base after construction
        besides ``VulnForker.set_eco_stream``; a direct ``base.submit`` ships the full base."""
        from bloonsim.decision.forkpool import recipe_op

        with recipe_op(self, ("submit", int(player), action)):
            return self.base.submit(player, action)

    # ---- reaction availability and actions ----
    def _available(self, ms: "MatchState", reaction: str) -> bool:
        from bloonsim.match import powers as mp

        d = self.side
        if reaction == "tower_boost":
            t = mp.tracker(ms, d, TOWER_BOOST)
            return t is not None and t.uses < t.max_uses
        if reaction == "red_hot_spikes":
            t = mp.tracker(ms, d, RED_HOT_SPIKES)
            sd = ms.sides[d]
            return t is not None and t.uses < t.max_uses and rhs_point(self.gd, sd.map_name, sd.map_side) is not None
        if reaction == "sell_buy":
            return bool(self._sell_buy_actions(ms)[1])
        if reaction == "income":  # any attack tower with a legal upgrade left
            return _cheapest_upgrade(ms, self.gd, self.side) is not None
        if reaction == "powers":  # [dec-kill-human] a defensive power other than Tower Boost / Red Hot Spikes
            return bool(self._power_actions(ms))
        if reaction == "abilities":  # a tower ability now, or (with the income reaction) one a purchase may bring
            return bool(_ability_actions(ms, self.gd, self.side, ready_only=False)) or "income" in self._requested
        return False

    def _power_actions(self, ms: "MatchState") -> list[tuple[str, Any]]:
        """[dec-kill-human] (power, ActivatePower) of every defensive power of the defender besides Tower Boost and
        Red Hot Spikes (their own reactions) with a use left that the native forks run: Tower / Track category,
        self-targeted, an instant use or a track placement (``reactions.track_point``, as the vulnerability
        finder's policy places them)."""
        from bloonsim.fast.powers import native_power
        from bloonsim.match.actions import ActivatePower

        from bloonsim.decision.reactions import DEFENSIVE_CATEGORIES, ReactionConfig, track_point

        d = self.side
        sd = ms.sides[d]
        frac = float(ReactionConfig().track_fraction)
        out = []
        for t in ms.players[d].powers:
            if t.power in (TOWER_BOOST, RED_HOT_SPIKES) or t.uses >= t.max_uses:
                continue
            pd = self.gd.powers.get(t.power)
            if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
                continue
            if not native_power(self.gd, t.power):
                continue
            if pd.placement_mode == "Tower":
                pt = track_point(self.gd, sd.map_name, sd.map_side, t.power, frac)
                if pt is None:
                    continue
                out.append((t.power, ActivatePower(t.power, x=pt[0], y=pt[1])))
            elif pd.placement_mode in ("InstantUse", ""):
                out.append((t.power, ActivatePower(t.power)))
        return out

    def robust_sets(self) -> tuple[tuple[str, ...], ...]:
        """The reaction sets a kill must survive to be robust ("Defender model"): every available reaction together
        (the catalogue's powers, sell-and-upgrade with the cash upper bound, the income model with placements) and,
        when both ``income`` and ``sell_buy`` are available, the income model without the eco sell (the defender
        keeps its farms and builds from cash and income: not dominated by the joint set, whose sell-and-upgrade
        spends the cash on upgrades at the first reaction)."""
        if not self.reactions:
            return ()
        if self.robust_mode == "single":
            # [dec-rush] the defender's best single reaction it can afford (each available reaction alone: a power
            # with a use left, sell-and-upgrade with its real cash, the income model building from cash and income
            # at the reaction delay); the joint set of every reaction at once is not a move one human makes in time
            return self._observed(tuple((r,) for r in self.reactions) + self.save_sets() + self.pro_sets()
                                  + self.takedown_sets())
        out = [self.reactions]
        # (the defender model off -- no placements, no lookahead -- keeps the joint set alone: the rule before)
        if "income" in self.reactions and "sell_buy" in self.reactions and (self.places or self.defender_forks):
            out.append(tuple(r for r in self.reactions if r != "sell_buy"))
        return self._observed(tuple(out) + self.save_sets() + self.pro_sets() + self.takedown_sets())

    def takedown_type(self) -> str | None:
        """[takedown] The defender's loadout tower with a MOAB-takedown ability (:data:`TAKEDOWN_TOWERS`), or None."""
        gd = getattr(self, "gd", None)
        return next((t for t in getattr(self, "defender_towers", ()) or ()
                     if t in TAKEDOWN_TOWERS and gd is not None and t in gd.towers), None)

    def takedown_sets(self) -> tuple[tuple[str, ...], ...]:
        """[takedown] ``("takedown",)`` when his loadout holds a takedown tower and the building defender is
        modelled (``income`` / ``places``): e10_match14_ceramic, four BFB kills judged robust by every set were each
        taken down by a Buccaneer placed at the spawn, tiered to 0-4, the harpoon fired and the ship sold. The set
        only acts against a plan with a MOAB-class send (:meth:`_takedown_plan`); its affordability is the
        ``unaffordable`` rule's (his cash + payouts + resale)."""
        if self.takedown_type() is None or not ("income" in getattr(self, "_requested", ()) or self.places):
            return ()
        return (("takedown",),)

    def _takedown_plan(self, plan: RushPlan | None) -> bool:
        """[takedown] ``plan`` sends a MOAB-class bloon (:data:`MOAB_CLASS`)."""
        if plan is None or not plan.sends:
            return False
        for s in plan.sends:
            try:
                b = str(self.gd.send(s.bloonset).bloon)
            except Exception:  # noqa: BLE001 -- an unknown set is not a blimp
                continue
            if b.upper().startswith(MOAB_CLASS):
                return True
        return False

    def set_profile(self, profile: Mapping[str, Any] | None) -> None:
        """[kill.observed_profile] The opponent's observed rush response profile (``opponent.ResponseProfile.kw``;
        None: the pro-dataset prior). Parent-side only (the jobs carry their reactions): no recipe entry."""
        self.observed_profile: dict[str, Any] | None = dict(profile) if profile else None
        #: the notes of the sets the profile skipped (``observed_filter``), filled by :meth:`robust_sets`
        self.profile_notes: list[str] = []

    def _observed(self, sets: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
        prof = getattr(self, "observed_profile", None)
        if not prof:
            return sets
        kept, notes = observed_filter(sets, prof)
        self.profile_notes = notes
        return kept

    def save_sets(self) -> tuple[tuple[str, ...], ...]:
        """[m9] ``("save",)`` when the defender has the income model: he keeps his cash (income included) for the
        dearest next tier it reaches by the horizon, then buys it (``_drive``), instead of the income model's
        cheap tiers every second (e10_match9b: two ZOMG orders judged kills, both held by Super 2-3 / Sniper 4-2)."""
        if "income" not in self.reactions:
            return ()
        pw = tuple(r for r in self.reactions if r in ("tower_boost", "powers", "abilities"))
        return (("save",) + pw, ("up1",) + pw)

    def pro_sets(self) -> tuple[tuple[str, ...], ...]:
        """[T2] One reaction set per recorded pro response (``pro:<i>``: the i-th response of the plan's threat class,
        :meth:`pro_sequence`), each followed by the ``income`` lookahead model when the defender has it and by the
        catalogue's powers (``tower_boost`` / ``red_hot_spikes`` / ``powers``) the response does not name."""
        n = max((len(v) for v in self.pro_responses.values()), default=0)
        if not n:
            return ()
        tail = tuple(r for r in self.reactions if r == "income")
        return tuple((f"pro:{i}",) + tail for i in range(n))

    def pro_sequence(self, plan: RushPlan | None, i: int) -> tuple[tuple[Any, ...], ...]:
        """[T2] The i-th recorded pro response against ``plan``'s threat class (pooled row ``""`` when the class is not
        in the table); empty when there are fewer."""
        if plan is None or not plan.sends or not self.pro_responses:
            return ()
        memo = self.__dict__.setdefault("_class_memo", {})
        key = tuple(s.bloonset for s in plan.sends)
        cls = memo.get(key)
        if cls is None:
            from bloonsim.decision.humanreact import threat_class

            cls = memo[key] = threat_class(plan.sends, self.gd) or ""
        seqs = self.pro_responses.get(cls) or self.pro_responses.get("") or ()
        return tuple(seqs[i]) if 0 <= i < len(seqs) else ()

    def is_drip(self, plan: RushPlan | None) -> bool:
        """[T2] ``plan``'s sends span longer than the pros' burst window (``burst_window``: the p95 first-to-last send
        span of the recorded pro rush clusters): a drip the defender answers send by send, not a rush."""
        if plan is None or not self.burst_window or len(plan.purchase_ticks) < 2:
            return False
        return int(plan.purchase_ticks[-1]) - int(plan.purchase_ticks[0]) > int(self.burst_window)

    def _pro_actions(self, ms: "MatchState", entry: Sequence[Any]) -> tuple[list[Any], bool]:
        """[T2] The defender's actions for one recorded pro response entry ``[dt, op, tower_type, path, power]`` on its
        board now: (actions, retry). ``place``: that type at its best free spot when it is in the defender's
        loadout, else the loadout's best useful tower; ``upgrade``: the next tier on the recorded path of the
        defender's most upgraded tower of that type, else (the type absent or the path done) the dearest upgrade
        its cash buys; ``sell_eco``: one eco tower; ``power``: that power when the defender holds it with a use left
        (track powers at their track spot); ``ability``: every ready tower ability. ``retry``: nothing affordable
        yet (re-resolved later)."""
        from bloonsim.match.actions import ActivatePower

        d, gd = self.side, self.gd
        op, typ, path, power = str(entry[1]), str(entry[2]), int(entry[3]), str(entry[4])
        if op == "place":
            types = (typ,) if typ in self.defender_towers else self.defender_towers
            cands = placement_candidates(ms, gd, d, types)
            if not cands:
                return [], False
            return [cands[0][1]], False
        if op == "upgrade":
            if typ in ECO_TOWERS:
                return [], False
            u = _next_upgrade_of_type(ms, gd, d, typ, path)
            if u is not None:
                return [u], False
            big = _upgrades_dearest_first(ms, gd, d, ms.players[d].cash)
            return (big[:1], False) if big else ([], True)
        if op == "sell_eco":
            sells = self._sell_buy_actions(ms)[0]
            return list(sells[:1]), False
        if op == "power":
            from bloonsim.match import powers as mp

            t = mp.tracker(ms, d, power)
            if t is None or t.uses >= t.max_uses:
                return [], False
            if power == TOWER_BOOST:
                return [ActivatePower(TOWER_BOOST)], False
            if power == RED_HOT_SPIKES:
                sd = ms.sides[d]
                pt = rhs_point(gd, sd.map_name, sd.map_side)
                return ([ActivatePower(RED_HOT_SPIKES, x=pt[0], y=pt[1])] if pt is not None else []), False
            return [act for pw, act in self._power_actions(ms) if pw == power], False
        if op == "ability":
            return _ability_actions(ms, gd, d, ready_only=True), False
        return [], False

    def _ready_tick(self, power: str) -> int:
        """First tick the defender's ``power`` is ready (its tracker accumulates float32 dt every tick)."""
        return power_ready_tick(self._ms, self.gd, self.side, power)

    def _sell_buy_actions(self, ms: "MatchState") -> tuple[list[Any], list[Any]]:
        """(sells, upgrades): the eco towers' SellTower actions and the upgrades the defender can then afford,
        cheapest legal upgrade first (repeatedly, over every attack tower): ``reactions.sell_buy_actions``."""
        return sell_buy_actions(ms, self.gd, self.side)

    def _leak_lead_ticks(self, plan: RushPlan) -> int:
        """Ticks the plan's fastest top-layer bloon needs for the last ``1 - RHS_FRACTION`` of the sent route."""
        from bloonsim.analysis.coverage import cross_s, sent_route_length

        if self._route_len is None:
            self._route_len = sent_route_length(self.gd, self._ms, self.side)
        rnd = int(self._ms.sides[self.side].round.round)
        bloons = {self.gd.send(s.bloonset).bloon for s in plan.sends}
        dist = self._route_len * (1.0 - RHS_FRACTION)
        t = min((cross_s(self.gd, b, dist, rnd, plan.boost != "none") for b in bloons), default=0.0)
        return secs_to_ticks(t) if math.isfinite(t) else 0

    def horizon_end(self, plan: RushPlan | None) -> int:
        """B1 horizon: the plan's last spawn + ``analysis.coverage.rush_tail_s`` (or ``sim_s`` without a plan)."""
        if plan is None or not plan.sends:
            return self.tick0 + secs_to_ticks(self.sim_s)
        from bloonsim.analysis import _core
        from bloonsim.analysis.coverage import rush_tail_s

        if not _core.FAST_PATHS:
            tail = rush_tail_s(plan.rush, self.gd, sim_s=self.sim_s, state=self._ms, defender=self.side)
            return max(plan.last_pop_tick, plan.purchase_ticks[-1]) + secs_to_ticks(tail)
        # [dec-overhead] the tail depends on the plan only through its bloonsets and its boost (the slowest crossing
        # of their bloon trees on this forker's fixed defender route and round): one computation per (sets, boost)
        key = (frozenset(s.bloonset for s in plan.sends), plan.boost != "none")
        memo = self.__dict__.setdefault("_tail_memo", {})
        tail = memo.get(key)
        if tail is None:
            tail = memo[key] = rush_tail_s(plan.rush, self.gd, sim_s=self.sim_s, state=self._ms, defender=self.side)
        return max(plan.last_pop_tick, plan.purchase_ticks[-1]) + secs_to_ticks(tail)

    # ---- fork execution (decision/forkpool.py) ----
    def session(self) -> Any:
        """The executor session of this finder's base (opened on first use)."""
        if self._session is None:
            from bloonsim.decision.forkpool import resolve_executor

            self._session = resolve_executor(self.executor).open(self)
        return self._session

    def close(self) -> None:
        """Release the executor session (the workers drop this base)."""
        if self._session is not None:
            self._session.close()
            self._session = None

    @property
    def lookahead(self) -> int:
        """Speculative forks the executor overlaps with the one the search waits for (0: in-process)."""
        return int(getattr(self.session(), "lookahead", 0))

    def prefetch(self, jobs: Iterable[Any]) -> None:
        if self.lookahead:
            self.session().prefetch(jobs)

    def kill_job(self, plan: RushPlan | None, reactions: Sequence[str] = (), *, leak_hint: int | None = None,
                 end_tick: int | None = None) -> Any:
        from bloonsim.decision.forkpool import ForkJob

        return ForkJob(kind="kill", plan=plan, reactions=tuple(reactions), leak_hint=leak_hint, end_tick=end_tick,
                       **self._shadow_fields(plan))

    def _shadow_fields(self, plan: RushPlan | None) -> dict[str, Any]:
        """[C10-1b] The ``ForkJob`` shadow fields of a new job (none unless ``shadow``): a baseline records the
        reference, a plan carries the consumed baseline's reference."""
        if not self.shadow:
            return {}
        if plan is None:
            return {"reference": True}
        return {"shadow_ref": self.shadow_ref} if self.shadow_ref is not None else {}

    def fork(self, job: Any) -> Any:
        """The record of ``job`` from the executor, counted in this finder's budget (``forks`` / ``ticks``). An
        ``unresolved`` record is re-run once with the horizon x ``escalate`` when ``room`` allows it; the record
        then says so (``escalated``; both runs are counted). [C10-1b] A baseline's reference is kept for the jobs
        made after it (``shadow``)."""
        from bloonsim.decision.forkpool import escalated_job

        s = self.session()
        rec = s.result(job)
        if self.shadow and job.reference and getattr(rec, "shadow_ref", None) is not None:
            self.shadow_ref = rec.shadow_ref
        self.forks += 1 + int(getattr(rec, "subforks", 0))
        self.ticks += int(rec.ticks) + int(getattr(rec, "sub_ticks", 0))
        if rec.verdict == "unresolved" and self.escalate > 0 and job.escalation == 0:
            j2 = escalated_job(job, self, self.escalate)
            if self.room is None or self.room(1, int(j2.end_tick) - self.tick0):
                r2 = s.result(j2)
                self.forks += 1 + int(getattr(r2, "subforks", 0))
                self.ticks += int(r2.ticks) + int(getattr(r2, "sub_ticks", 0))
                lost = getattr(rec, "lives_taken", getattr(rec, "lives_lost", 0))
                r2.escalated = (f"unresolved at {rec.end_tick} ({lost} lives) -> {r2.verdict} at {r2.end_tick} "
                                f"(horizon x{self.escalate:g})")
                return r2
            rec.escalated = "unresolved; not escalated (budget)"
        return rec

    # ---- one fork ----
    def run(self, plan: RushPlan | None, reactions: Sequence[str] = (), *, leak_hint: int | None = None,
            end_tick: int | None = None, reference: bool = False, shadow_ref: Any = None) -> _Fork:
        """Fork the base state, play ``plan`` (None = no rush) with the defender's ``reactions``, and judge it
        (``end_tick`` overrides the horizon). The defender's reactions start ``reaction_delay`` ticks after the first
        rush spawn (module docstring "Defender model"). [C10-1b] ``reference``: record the attacker's round flow
        (returned in ``_Fork.shadow_ref``); ``shadow_ref``: run with the attacker's field shadowed while valid, else
        run again on both fields (:func:`shadow_rollout`; the record is the two-field one either way)."""
        from bloonsim.fast import NativeRequired
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.actions import ActivatePower, SendBloons

        d, a = self.side, self.attacker
        end = self.horizon_end(plan) if end_tick is None else int(end_tick)
        r, sh = shadow_rollout(self.base, a, end, reference and plan is None, shadow_ref,
                               shadow_ref is not None and shadow_learned(self, plan))
        start = r.tick
        lives0 = r.lives(d)
        delay = max(0, int(self.delay_of(plan))) if reactions else 0
        # events: (tick, order, player, action, kind) -- kind "send" (index) / "power" / "react"
        ev: list[tuple[int, int, int, Any, Any]] = []
        k = 0
        pro_end = None if not any(n.startswith("pro:") for n in reactions) else 0  # [T2] the response's last tick
        if plan is not None:
            for i, (so, t) in enumerate(zip(plan.sends, plan.purchase_ticks)):
                ev.append((t, k, a, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow), ("send", i)))
                k += 1
            if plan.boost_tick is not None:
                ev.append((plan.boost_tick, k, a, ActivatePower(self.boost_power), ("boost", 0)))
                k += 1
            first = max(plan.first_spawn_tick, start) + delay  # the defender's first possible reaction
            for name in reactions:
                if name == "tower_boost":
                    ev.append((max(first, self._ready_tick(TOWER_BOOST)), k, d, ActivatePower(TOWER_BOOST),
                               ("react", _POWER_RETRIES)))
                elif name == "red_hot_spikes":
                    sd = self._ms.sides[d]
                    pt = rhs_point(self.gd, sd.map_name, sd.map_side)
                    if pt is not None:
                        lead = self._leak_lead_ticks(plan)
                        t = max(first, (leak_hint - lead) if leak_hint is not None else first)
                        ev.append((t, k, d, ActivatePower(RED_HOT_SPIKES, x=pt[0], y=pt[1]),
                                   ("react", _POWER_RETRIES)))
                elif name == "sell_buy":
                    sells, ups = self._sell_buy_actions(self._ms)
                    for s in sells:
                        ev.append((first, k, d, s, ("react", 0)))
                        k += 1
                    for u in ups:
                        ev.append((first + 1, k, d, u, ("react", 0)))
                        k += 1
                elif name == "powers":  # [dec-kill-human] every other defensive power at the reaction (or when ready)
                    for pw, act in self._power_actions(self._ms):
                        ev.append((max(first, self._ready_tick(pw)), k, d, act, ("react", _POWER_RETRIES)))
                        k += 1
                elif name == "up1":  # [m9] +1 tier on each attack tower, his cash + the plan's eco payback
                    ms = r.state
                    ms.players[d].cash = float(ms.players[d].cash) + max(0.0, float(plan.eco or 0.0))
                    r.invalidate()
                    for u in _one_tier_each(self._ms, self.gd, d):
                        ev.append((first, k, d, u, ("react", 0)))
                        k += 1
                elif name.startswith("pro:"):  # [T2] a recorded pro response, at the pro's own ticks after the spawn
                    seq = self.pro_sequence(plan, int(name[4:]))
                    t0 = max(plan.first_spawn_tick, start)
                    for e in seq:
                        ev.append((t0 + max(0, int(e[0])), k, d, None, ("pro", tuple(e), PRO_RETRIES)))
                        k += 1
                    pro_end = max(pro_end, t0 + (max(0, int(seq[-1][0])) if seq else 0))
                k += 1
        ev.sort(key=lambda e: (e[0], e[1]))
        st = _KillRun(r=r, ev=ev, sent_total=len(plan.sends) if plan is not None else 0, lives0=lives0,
                      stop=StopWhen(lives_below=(None, lives0) if d == 1 else (lives0, None)))
        # ``income``: from the first spawn (+ the reaction delay) on, every INCOME_TICKS the defender spends its cash
        # (income and pops included) on its cheapest legal upgrades and, with ``places``, a new tower of its
        # loadout, as a real opponent keeps building while a slow rush crosses (the frozen board died to a lone BFB
        # that meta held without a leak: DESIGN.md "Frozen defender", "Defender model")
        if plan is not None and "income" in reactions:
            st.inc_next = max(plan.first_spawn_tick, start) + delay + 2
            if pro_end is not None:  # [T2] after a pro response the income model takes over from its last action
                st.inc_next = max(st.inc_next, pro_end + 2)
            st.place_min = self._place_min() if self.places else None
        st.look = max(0, int(self.defender_forks)) if plan is not None and "income" in reactions else 0
        if plan is not None and "save" in reactions:  # [m9] save for the dearest reachable next tier (_drive)
            st.save = True
            st.inc_next = max(plan.first_spawn_tick, start) + delay + 2
        if plan is not None and "abilities" in reactions:  # [dec-kill-human] ready tower abilities from the reaction on
            st.abil_next = max(plan.first_spawn_tick, start) + delay
        if plan is not None and "takedown" in reactions and self._takedown_plan(plan):
            # [takedown] place / tier / harpoon / sell from the first spawn (+ the delay) on (:meth:`_takedown_step`)
            st.td = {"next": max(plan.first_spawn_tick, start) + delay, "tid": None, "fired": None, "eco_sold": False,
                     "done": False}
        try:
            self._drive(st, plan, end)
        except NativeRequired as e:
            st.verdict, st.note = "error", f"NativeRequired: {e}"
        except _ShadowStop as e:  # [C10-1b] discard the shadow run: the same fork on both fields
            shadow_note(self, plan, False)  # the plan's other forks: two-field
            f = self.run(plan, reactions, leak_hint=leak_hint, end_tick=end_tick)
            f.shadow, f.shadow_ticks = "fallback:" + e.reason, st.r.tick - start + st.sub_ticks
            return f
        lives_end = st.r.lives(d)
        self.forks += 1
        self.ticks += st.r.tick - start
        spent, sold = 0.0, 0.0
        if plan is not None and reactions:
            try:
                spent, sold = self._defender_spend(st.r.state)
            except Exception:  # noqa: BLE001 -- reporting only: no spend read leaves the verdict as before
                spent, sold = 0.0, 0.0
        f = _Fork(verdict=st.verdict, lives_before=lives0, lives_taken=max(0, lives0 - lives_end),
                  leak_tick=st.leak, death_tick=st.death, end_tick=st.r.tick, ticks=st.r.tick - start,
                  bought=st.bought, rejected=tuple(st.rejected), note=st.note, subforks=st.subforks,
                  sub_ticks=st.sub_ticks, delay=delay, choices=tuple(st.choices), spent=spent, sold=sold)
        if sh:
            f.shadow = sh
            if sh == "on":
                f.shadow_ticks = f.ticks + f.sub_ticks
                shadow_note(self, plan, True)
        if reference and plan is None and st.r.shadow_slot is None:
            f.shadow_ref = st.r.reference()  # None when the fork left the C++ engine
        return f

    def _new_towers(self, ms: "MatchState") -> list[int]:
        """[dec-kill-human] Ids of the defender's attack towers placed in this fork (not on the fork base)."""
        base = self._ms.sides[self.side].towers
        return [int(t.id) for t in ms.sides[self.side].towers.values()
                if t.kind == "tower" and t.id not in base and t.type_name not in ECO_TOWERS]

    def _defender_spend(self, ms: "MatchState") -> tuple[float, float]:
        """[kill.observed_profile cash] (purchases, sales) of the defender in a fork ending on ``ms``: the cash put
        into his towers since the fork point (the end towers' spend less the fork base's) and the sell value of the
        base towers gone at the end (sold in the fork)."""
        from bloonsim.engine.towers import sell_value

        d = self.side
        base = self._ms.sides[d].towers
        end = ms.sides[d].towers
        spent = 0.0
        for t in end.values():
            if t.kind != "tower":
                continue
            b = base.get(t.id)
            spent += max(0.0, float(t.total_spent) - (float(b.total_spent) if b is not None else 0.0))
        rnd = int(self._ms.sides[d].round.round)
        sold = sum(float(sell_value(t, self.gd, rnd, unknowns=self._ms.config.unknowns)) for tid, t in base.items()
                   if t.kind == "tower" and tid not in end)
        return round(spent, 2), round(sold, 2)

    def unaffordable(self, f: Any, plan: RushPlan | None) -> str:
        """[kill.observed_profile cash] Why a reaction set's fork ``f`` that held the rush is not his to make, or "":
        its purchases cost more than his unspent cash at the think (the observed profile's ``cash``: the cash
        model's estimate, not the fork's bound) plus his income payouts inside the rush's duration (fork point to
        the plan's horizon) plus what he sold in the fork. No ``cash`` in the profile (the knob off): "" (the rule
        before). Independent of ``min_windows``: an unaffordable answer is no answer whatever he has shown."""
        prof = getattr(self, "observed_profile", None) or {}
        cash = prof.get("cash")
        spent = float(getattr(f, "spent", 0.0) or 0.0)
        if cash is None or plan is None or spent <= 0.0:
            return ""
        from bloonsim.analysis.eco import payout_ticks

        d = self.side
        pl = self._ms.players[d]
        start = int(self.tick0)
        end = int(self.horizon_end(plan))
        inc = float(getattr(pl, "income", 0.0) or 0.0)
        n = len(payout_ticks(float(getattr(pl, "income_timer", 0.0) or 0.0), start, end,
                             period=float(self.gd.rules.give_cash_timer)))
        sold = float(getattr(f, "sold", 0.0) or 0.0)
        avail = float(cash) + n * inc + sold
        if spent <= avail + 1e-6:
            return ""
        return (f"his purchases ${spent:.0f} > his cash ${float(cash):.0f} + {n} payouts x ${inc:.0f} + sells "
                f"${sold:.0f} = ${avail:.0f} inside the rush (t{start}-t{end}; killfinder defender cash "
                f"${float(pl.cash):.0f})")

    def delay_of(self, plan: RushPlan | None) -> int:
        """The defender's reaction delay against ``plan``: its threat class's delay (``delay_by_class``,
        :func:`.humanreact.threat_class`) when listed, else ``reaction_delay``."""
        if not self.delay_by_class or plan is None or not plan.sends:
            return int(self.reaction_delay)
        memo = self.__dict__.setdefault("_class_memo", {})
        key = tuple(s.bloonset for s in plan.sends)
        cls = memo.get(key)
        if cls is None:
            from bloonsim.decision.humanreact import threat_class

            cls = memo[key] = threat_class(plan.sends, self.gd) or ""
        return int(dict(self.delay_by_class).get(cls, self.reaction_delay))

    def _place_min(self) -> float | None:
        """Price of the cheapest useful tower of the defender's loadout (the placement gate), None without one."""
        from bloonsim.players.scripted import _tower_range

        pm = float(self.gd.rules.price_modifier)
        prices = [float(self.gd.towers[t].base_cost) * pm for t in self.defender_towers
                  if t in self.gd.towers and t not in ECO_TOWERS and _tower_range(self.gd, t) > 0.0]
        return min(prices) if prices else None

    # ---- [train-counter] the counter table's fixes in the defender's purchase choice (counter.defender) ----
    def _fixes_left(self, st: "_KillRun") -> bool:
        """A table fix not bought in this fork yet (a bought one is in ``st.choices`` as ``fix:<label>``)."""
        done = {w[4:] for _, w in st.choices if w.startswith("fix:")}
        return any(lb not in done for lb, _ in self.defender_fixes)

    def _fix_option(self, ms: "MatchState", cash: float, st: "_KillRun") -> tuple[str, list[Any]] | None:
        """The first table fix (in table order) not bought yet that applies to the defender's board now and that
        ``cash`` pays (``counters.resolve_fix`` / ``fix_price``): ``(label, actions)``, else None. Bought: in
        ``st.choices``, or read from the board (an upgrade's source tower moved on, a ``new:<type>`` has more towers
        of its type than the fork point: a lookahead sub-fork records no choice)."""
        from bloonsim.decision.counters import fix_price, parse_fix, resolve_fix

        done = {w[4:] for _, w in st.choices if w.startswith("fix:")}
        for lb, _ in self.defender_fixes:
            if lb in done:
                continue
            try:
                f = parse_fix(lb)
                if f["op"] == "new":
                    typ = f["type"]
                    n0 = sum(1 for t in self._ms.sides[self.side].towers.values()
                             if t.kind == "tower" and t.type_name == typ)
                    if sum(1 for t in ms.sides[self.side].towers.values()
                           if t.kind == "tower" and t.type_name == typ) > n0:
                        continue
                acts = resolve_fix(lb, ms, self.side, self.gd, cash=cash)
            except ValueError:
                continue
            if acts and fix_price(ms, self.side, acts, self.gd) <= cash:
                return lb, list(acts)
        return None

    def _drive(self, st: "_KillRun", plan: RushPlan | None, end: int) -> None:
        """Step ``st`` to its verdict (the fork loop of :meth:`run`; a lookahead sub-fork runs the same loop on a
        clone of ``st``)."""
        from bloonsim.match.actions import PlaceTower

        d, r = self.side, st.r
        while True:
            if r.over:
                break
            now = r.tick
            if now >= end:
                break
            ev = st.ev
            while st.ei < len(ev) and ev[st.ei][0] <= now:
                _, order, p, act, kind = ev[st.ei]
                st.ei += 1
                if kind[0] == "pro":  # [T2] a recorded pro response entry, resolved on the board now
                    acts, retry = self._pro_actions(r.state, kind[1])
                    if retry and kind[2] > 0:
                        _insert_event(ev, st.ei, (now + PRO_RETRY_TICKS, order, p, None, ("pro", kind[1], kind[2] - 1)))
                    for x in acts:
                        sa = r.submit(p, x)
                        st.out_seq[sa.seq] = (order, p, x, kind)
                    if acts:
                        st.choices.append((now, f"pro:{kind[1][1]}:{kind[1][2] or kind[1][4]}"))
                    continue
                sa = r.submit(p, act)
                st.out_seq[sa.seq] = (order, p, act, kind)
            if st.save and st.inc_next is not None and now >= st.inc_next:
                # [m9] e10_match9b t32252: 1xZOMG judged a kill by every set (income bought cheap tiers each second);
                # the pro kept his cash (sold a Dartling) for Super 2-2 -> 2-3 and the ZOMG never leaked. The
                # defender keeps his cash for the dearest next tier his cash + income reach by the horizon.
                st.inc_next = now + INCOME_TICKS
                cash = r.cash(d)
                inc = float(getattr(r.state.players[d], "income", 0.0) or 0.0)
                sold = any(c.startswith("save-sell") for _, c in st.choices)
                sell = None if sold else _save_sell(r.state, self.gd, d)
                sv = sell[0] if sell is not None else 0.0
                tgt = _save_target(r.state, self.gd, d, cash + sv + inc * max(0, end - now) / SAVE_PAY_TICKS,
                                   avoid=None if sell is None else sell[1].tower_id)
                if tgt is None:
                    st.inc_next = None
                elif cash >= tgt[0] or (sell is not None and cash + sv >= tgt[0]):
                    acts = [tgt[1]]
                    if cash < tgt[0]:  # he sold one attack tower for the dear tier (the Dartling for Super 2-3)
                        acts.insert(0, sell[1])
                        st.choices.append((now, f"save-sell:{sell[1].tower_id}"))
                    for u in acts:
                        sa = r.submit(d, u)
                        st.out_seq[sa.seq] = (-1, d, u, ("react", 0))
                    st.choices.append((now, f"save:{tgt[1].tower_id}.{tgt[1].path}"))
            if not st.save and st.inc_next is not None and now >= st.inc_next:
                st.inc_next = now + INCOME_TICKS
                cash = r.cash(d)
                up_ok = st.inc_min is not None and cash >= st.inc_min
                pl_ok = st.place_min is not None and cash >= st.place_min
                fx_ok = bool(self.defender_fixes) and self._fixes_left(st)  # [train-counter] counter.defender
                if up_ok or pl_ok or fx_ok:
                    ms = r.state
                    fx = self._fix_option(ms, cash, st) if fx_ok else None
                    _, ups = sell_buy_actions(ms, self.gd, d, sell=False)
                    pc = None
                    if pl_ok:
                        cands = placement_candidates(ms, self.gd, d, self.defender_towers)
                        pc = cands[0] if cands and cands[0][0] <= cash else None
                        if not cands:
                            st.place_min = None  # no free spot for any useful tower: placements are over
                    # the defender's options this second: "up" its affordable upgrades cheapest first (the rule
                    # before), "big" the same cash on the dearest affordable upgrades first (a real defender buys
                    # its build's next big upgrade: DIAG_BR fix 4), "place" a new tower plus cheap upgrades with
                    # the rest
                    opts: dict[str, list[Any]] = {}
                    if fx is not None:  # [train-counter] the table's fix ahead of the cheapest upgrade
                        opts["fix"] = list(fx[1])
                    if ups:
                        opts["up"] = list(ups)
                        bigs = _upgrades_dearest_first(ms, self.gd, d, cash)
                        if [repr(u) for u in bigs] != [repr(u) for u in ups]:
                            opts["big"] = bigs
                    if pc is not None:
                        opts["place"] = [pc[1]] + list(sell_buy_actions(ms, self.gd, d, cash=cash - pc[0],
                                                                        sell=False)[1])
                    if self.focus:  # [dec-kill-human] pump the tower it placed in this fork, dearest upgrade first
                        new = self._new_towers(ms)
                        fu = _upgrades_dearest_first(ms, self.gd, d, cash, only=new) if new else []
                        if fu:
                            opts["focus"] = fu
                    choice = next(iter(opts), "")
                    if len(opts) >= 2:
                        if st.look >= len(opts):  # one lookahead sub-fork per option: the defender takes the best
                            choice = self._lookahead(st, plan, end, opts)
                        elif "fix" in opts:  # [train-counter] else the table's fix first
                            choice = "fix"
                        elif "focus" in opts:  # [dec-kill-human] else the new tower first
                            choice = "focus"
                        elif "place" in opts:  # else the cheaper of an upgrade and a placement
                            up_price = _cheapest_upgrade(ms, self.gd, d)
                            choice = "place" if pc[0] < (up_price if up_price is not None else math.inf) else "up"
                        else:
                            choice = "up"
                    acts = opts.get(choice, [])
                    for u in acts:
                        sa = r.submit(d, u)
                        st.out_seq[sa.seq] = (-1, d, u, ("react", 0))
                    if choice == "place":
                        st.choices.append((now, "place:" + pc[1].tower))
                    elif choice == "big":
                        st.choices.append((now, "big:" + ",".join(f"{u.tower_id}.{u.path}" for u in acts)))
                    elif choice == "fix":
                        st.choices.append((now, "fix:" + fx[0]))
                    elif choice == "focus":
                        st.choices.append((now, "focus:" + ",".join(f"{u.tower_id}.{u.path}" for u in acts)))
                    # prices only rise; a new tower brings new upgrades (no id yet): check again next time
                    st.inc_min = 0.0 if choice in ("place", "fix") else _cheapest_upgrade(ms, self.gd, d, after=acts)
                    if st.inc_min is None and st.place_min is None and not (fx_ok and self._fixes_left(st)):
                        st.inc_next = None  # nothing left to upgrade or place
            if st.abil_next is not None and now >= st.abil_next:
                # [dec-kill-human] the ``abilities`` reaction: every ready tower ability of the defender (bought
                # ones included), checked every ABILITY_TICKS (a pro fires them as they come off cooldown)
                st.abil_next = now + ABILITY_TICKS
                for u in _ability_actions(r.state, self.gd, d, ready_only=True):
                    sa = r.submit(d, u)
                    st.out_seq[sa.seq] = (-1, d, u, ("react", 0))
            if st.td is not None and not st.td["done"] and now >= st.td["next"]:
                self._takedown_step(st, now)
            nxt = ev[st.ei][0] if st.ei < len(ev) else end
            if st.td is not None and not st.td["done"]:
                nxt = min(nxt, st.td["next"])
            if st.inc_next is not None:
                nxt = min(nxt, st.inc_next)
            if st.abil_next is not None:
                nxt = min(nxt, st.abil_next)
            all_in = st.sends_in()
            n = min(nxt, end) - now
            if all_in:
                n = min(n, CHECK_TICKS)
            n = max(1, n)
            r.step(n, stop=st.stop)
            check_shadow(r)  # [C10-1b] a marked shadow fork (or sub-fork) unwinds to run(): re-run on both fields
            if st.out_seq:
                for seq, ok, why in r.poll_results():
                    item = st.out_seq.pop(seq, None)
                    if item is None:
                        continue
                    order, p, act, kind = item
                    if kind[0] == "send":
                        if ok:
                            st.bought += 1
                        elif why == "queue_full":  # a queue race: retry on the next tick, first in line
                            ev.insert(st.ei, (r.tick, order, p, act, kind))
                        else:
                            st.rejected.append(f"{act.bloonset}:{why}")
                    elif kind[0] == "react" and not ok and why == "power_not_ready" and kind[1] > 0:
                        ev.insert(st.ei, (r.tick, order, p, act, ("react", kind[1] - 1)))
                    elif kind[0] == "react" and not ok and isinstance(act, PlaceTower) and why != "insufficient_cash":
                        st.place_min = None  # the spot was refused: no further placements in this fork
                    elif not ok and kind[0] == "boost":
                        st.note = f"boost refused: {why}"
                    elif (kind[0] == "pro" and not ok and kind[2] > 0
                          and why in ("insufficient_cash", "power_not_ready")):  # [T2] the pro waited for it
                        _insert_event(ev, st.ei, (r.tick + PRO_RETRY_TICKS, order, p, None,
                                                  ("pro", kind[1], kind[2] - 1)))
            if r.stopped is not None and r.stopped.startswith("lives") and st.leak is None:
                st.leak = r.tick - 1
                st.stop = None
            if r.over or r.game_over(d):
                st.death = r.tick - 1
                st.verdict = "kill"
                break
            if plan is not None and st.sends_in() and st.gone(d, self.attacker):
                st.verdict = "held"
                break
        if st.verdict == "unresolved" and (plan is None or (st.sends_in() and st.gone(d, self.attacker))):
            st.verdict = "held"  # no rush, or the rush is gone exactly at the horizon

    def _takedown_step(self, st: "_KillRun", now: int) -> None:
        """[takedown] One step of the takedown cycle (e10_match14_ceramic t25339-t25731): place his takedown tower at
        his best spot (``placement_candidates``), tier it on the ability path as his cash allows (one eco tower sold
        once when short, as he sold a 2-0 farm), fire the ability once it is ready with a sent bloon alive, sell the
        tower :data:`TAKEDOWN_SELL_TICKS` later. Every action is a real fork input (refused when unaffordable)."""
        from bloonsim.data.upgrades import tiers_of
        from bloonsim.engine.abilities import ability_ready
        from bloonsim.match.actions import SellTower, UpgradeTower, UseAbility

        td = st.td
        td["next"] = now + TAKEDOWN_STEP_TICKS
        d, gd, r = self.side, self.gd, st.r
        typ = self.takedown_type()
        if typ is None:
            td["done"] = True
            return
        path, tier, slot = TAKEDOWN_TOWERS[typ]
        ms = r.state
        cash = float(r.cash(d))
        sd = ms.sides[d]

        def submit(x: Any, label: str) -> None:
            sa = r.submit(d, x)
            st.out_seq[sa.seq] = (-1, d, x, ("react", 0))
            st.choices.append((now, f"takedown:{label}"))

        def eco_sale() -> None:
            if td["eco_sold"]:
                return
            sells = self._sell_buy_actions(ms)[0][:1]
            if sells:
                td["eco_sold"] = True
                submit(sells[0], f"sell_eco:{sells[0].tower_id}")

        if td["tid"] is None or td["tid"] not in sd.towers:
            base = self._ms.sides[d].towers
            new = [int(t.id) for t in sd.towers.values()
                   if t.kind == "tower" and t.type_name == typ and t.id not in base]
            if new:
                td["tid"] = new[0]
            elif td["fired"] is not None:
                td["done"] = True
                return
            else:
                cands = placement_candidates(ms, gd, d, (typ,))
                if not cands:
                    td["done"] = True
                    return
                if cands[0][0] <= cash:
                    submit(cands[0][1], "place:" + typ)
                else:
                    eco_sale()
                return
        t = sd.towers[td["tid"]]
        if td["fired"] is not None:
            if now >= td["fired"] + TAKEDOWN_SELL_TICKS:
                submit(SellTower(int(t.id)), f"sell:{t.id}")
                td["done"] = True
            return
        p = list(tiers_of(tuple(t.upgrade_seq)))
        if p[path] < tier:
            pm = float(gd.rules.price_modifier)
            prices = gd.towers[typ].upgrade_prices[path]
            k, left = p[path], cash
            while k < tier and k < len(prices) and float(prices[k]) * pm <= left:
                left -= float(prices[k]) * pm
                submit(UpgradeTower(int(t.id), path), f"tier:{t.id}.{path}")
                k += 1
            if k < tier:
                eco_sale()
            return
        if ability_ready(t, slot) and r.sent_alive(d):
            submit(UseAbility(int(t.id), slot), f"fire:{t.id}.{slot}")
            td["fired"] = now

    def _lookahead(self, st: "_KillRun", plan: RushPlan | None, end: int, opts: Mapping[str, Sequence[Any]]) -> str:
        """The defender's choice among its purchase options (``up`` / ``big`` / ``place``: :meth:`_drive`): one
        sub-fork per option (a clone of the fork now, the option bought, the rest played with the cheaper rule and no
        further lookahead); the option after which the defender survives with the fewest lives lost wins (ties: in
        the order up, big, place)."""
        res = {}
        for opt, acts in opts.items():
            c = st.clone()
            c.look = 0
            for x in acts:
                sa = c.r.submit(self.side, x)
                c.out_seq[sa.seq] = (-1, self.side, x, ("react", 0))
            t0 = c.r.tick
            self._drive(c, plan, end)
            st.subforks += 1
            st.sub_ticks += c.r.tick - t0 + c.sub_ticks
            res[opt] = (c.verdict == "kill", st.lives0 - c.r.lives(self.side))
        order = {"up": 0, "big": 1, "place": 2}
        best = min(opts, key=lambda o: (res[o], order.get(o, 9)))
        st.look -= len(opts)
        st.choices.append((st.r.tick, "lookahead " + " ".join(f"{o}={res[o]}" for o in opts) + f" -> {best}"))
        return best


class _KillRun:
    """The mutable state of one kill fork (:meth:`KillFinder.run`): the rollout, the pending events and action
    results, the verdict so far and the defender's ``income`` state; :meth:`clone` copies it for a lookahead
    sub-fork (the rollout is a native copy)."""

    __slots__ = ("r", "ev", "ei", "out_seq", "bought", "rejected", "leak", "death", "stop", "verdict", "note",
                 "sent_total", "lives0", "inc_next", "inc_min", "place_min", "look", "subforks", "sub_ticks",
                 "choices", "abil_next", "save", "td")

    def __init__(self, r: Any, ev: list, sent_total: int, lives0: int, stop: Any) -> None:
        self.r = r
        self.ev = ev
        self.ei = 0
        self.out_seq: dict[int, tuple[int, int, Any, Any]] = {}  # seq -> (order, player, action, kind)
        self.bought = 0
        self.rejected: list[str] = []
        self.leak: int | None = None
        self.death: int | None = None
        self.stop = stop
        self.verdict = "unresolved"
        self.note = ""
        self.sent_total = sent_total
        self.lives0 = lives0
        self.inc_next: int | None = None  # next income check (None: no income reaction, or nothing left to buy)
        self.inc_min: float | None = 0.0  # cheapest upgrade at the last check (0: check now; None: none left)
        self.place_min: float | None = None  # cheapest useful tower of the loadout (None: no placements)
        self.look = 0  # lookahead sub-forks left (two per choice)
        self.subforks = 0
        self.sub_ticks = 0
        self.choices: list[tuple[int, str]] = []
        self.abil_next: int | None = None  # next ``abilities`` check (None: no ability reaction)
        self.save = False  # [m9] the ``save`` reaction: cash kept for his dearest reachable next tier
        self.td: dict[str, Any] | None = None  # [takedown] the takedown cycle's state (None: no takedown set)

    def clone(self) -> "_KillRun":
        c = _KillRun.__new__(_KillRun)
        for k in self.__slots__:
            setattr(c, k, getattr(self, k))
        c.r = self.r.clone()
        c.ev = list(self.ev)
        c.out_seq = dict(self.out_seq)
        c.rejected = list(self.rejected)
        c.choices = list(self.choices)
        c.td = dict(self.td) if self.td is not None else None
        c.subforks = c.sub_ticks = 0
        return c

    def sends_in(self) -> bool:  # every send bought or refused for good (none waiting, none unanswered)
        return (self.bought + len(self.rejected) >= self.sent_total
                and not any(kd[0] == "send" for _, _, _, kd in self.out_seq.values()))

    def gone(self, d: int, a: int) -> bool:  # nothing queued or in flight toward the defender, no sent bloon alive
        r = self.r
        return r.queue_len(d) == 0 and r.inflight_sends(a) == 0 and not r.sent_alive(d)


def _ability_actions(ms: "MatchState", gd: "GameData", side: int, *, ready_only: bool) -> list[Any]:
    """[dec-kill-human] ``UseAbility`` of every ability slot of ``side``'s placed towers (``engine.abilities``:
    their own slots, else their aircraft's); ``ready_only``: only the slots whose weapon waits ready (own slots:
    ``ability_ready``; aircraft slots: the aircraft ``aircraft_user`` picks is ready)."""
    from bloonsim.engine.abilities import ability_ready, aircraft_user, tower_ability_slots, usable_ability_slots
    from bloonsim.match.actions import UseAbility

    sd = ms.sides[side]
    out = []
    for t in sorted(sd.towers.values(), key=lambda t: t.id):
        if t.kind != "tower":
            continue
        own = tower_ability_slots(gd, t)
        for slot in usable_ability_slots(sd, gd, t):
            if ready_only:
                if slot in own:
                    if not ability_ready(t, slot):
                        continue
                else:
                    u = aircraft_user(sd, gd, t, slot)
                    if u is None or not (u[0].enabled and ability_ready(u[0], u[1])):
                        continue
            out.append(UseAbility(t.id, slot))
    return out


def _upgrades_dearest_first(ms: "MatchState", gd: "GameData", side: int, cash: float,
                            only: Iterable[int] | None = None) -> list[Any]:
    """The upgrades ``cash`` buys on ``side``'s attack towers, the dearest affordable legal upgrade first,
    repeatedly (the ``income`` reaction's "big" option: one big upgrade instead of many cheap tiers). Never an
    upgrade the C++ engine refuses (``bridge.upgrade_native``, as ``reactions.sell_buy_actions``: an opponent Heli
    x/3 would otherwise be upgraded to x/4 inside a kill fork, which then dies at its next step; NATIVE_GAPS §4.3)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import UpgradeTower

    pm = float(gd.rules.price_modifier)
    keep = None if only is None else {int(i) for i in only}
    towers = [t for t in ms.sides[side].towers.values()
              if t.kind == "tower" and t.type_name in gd.towers and t.type_name not in ECO_TOWERS
              and (keep is None or int(t.id) in keep)]
    tiers = {t.id: list(tiers_of(tuple(t.upgrade_seq))) for t in towers}
    types = {t.id: t.type_name for t in towers}
    seqs = {t.id: tuple(t.upgrade_seq) for t in towers}  # purchase orders (upgrade_native)
    total = float(cash)
    out = []
    while True:
        best = None
        for tid in sorted(tiers):
            p = tiers[tid]
            td = gd.towers[types[tid]]
            for path in (0, 1):
                prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
                n = [p[0], p[1]]
                n[path] += 1
                if p[path] >= len(prices) or not is_legal_combo(gd, types[tid], n[0], n[1]):
                    continue
                c = float(prices[p[path]]) * pm
                if (c <= total and (best is None or (-c, tid, path) < (-best[0], best[1], best[2]))
                        and upgrade_native(gd, types[tid], seqs[tid], path)):
                    best = (c, tid, path)
        if best is None:
            return out
        c, tid, path = best
        total -= c
        tiers[tid][path] += 1
        seqs[tid] = seqs[tid] + (path,)
        out.append(UpgradeTower(tid, path))


#: [m9] ticks per income payment assumed by the ``save`` reaction's reach (cash + income x horizon / this)
SAVE_PAY_TICKS = 360


def recheck_order(state: "MatchState", side: int, gd: "GameData", sends: Sequence[tuple[str, bool, bool]],
                  offsets: Sequence[int], boost_offset: int | None, tick: int, *, cache: Any = None,
                  sig: tuple | None = None, plan_key: Any = None, **kw: Any) -> tuple[bool, str, int, int]:
    """[m9] The send-time re-check of a kill order (e10_match9b t32252: the gate forked 840 ticks before the send and
    he built a Sniper 2-3 in the gap): ``sends`` (bloonset, camo, regrow) at ``tick`` + ``offsets`` (none: all at
    ``tick``), the boost at ``tick + boost_offset``, forked on ``state`` (the board and cash now) with no reaction and
    then every :meth:`KillFinder.robust_sets` set (``kw``: the KillFinder's keywords). Returns (still a robust kill,
    the first failing set ("frozen" for the no-reaction fork, "" when it kills), lives taken, his lives)."""
    from bloonsim.analysis._core import SendOrder

    t0 = int(tick)
    pts = tuple(t0 + (int(offsets[i]) if i < len(offsets) else 0) for i in range(len(sends)))
    so = tuple(SendOrder(s, camo=bool(c), regrow=bool(r)) for s, c, r in sends)
    comp: dict[str, int] = {}
    for s, c, r in sends:
        key = s + ("+c" if c else "") + ("+r" if r else "")
        comp[key] = comp.get(key, 0) + 1
    plan = RushPlan(sends=so, purchase_ticks=pts, wave_starts=(), wave_pops=(), first_spawn_tick=pts[0] if pts else t0,
                    boost_tick=None if boost_offset is None else t0 + int(boost_offset),
                    composition=tuple(comp.items()), spacing="recheck",
                    # [boost-exit] a boost after the first send is the exit timing (the label only; the tick decides)
                    boost="none" if boost_offset is None
                    else ("exit" if pts and t0 + int(boost_offset) > pts[0] else "first"),
                    fraction=1.0, level=0, cost=0.0, eco=0.0, rbe=0, prior=0.0, tick0=t0)
    from bloonsim.decision.speculate import cached as _spec_cached

    kf = KillFinder(state, side, gd, **kw)

    def run(rs: tuple, leak_hint: int | None = None) -> Any:
        # [speculate] read first: a fresh background verdict of the order's plan x set costs no fork
        hit = (_spec_cached(cache, ("kill", plan_key, tuple(rs)), sig, t0)
               if cache is not None and plan_key is not None else None)
        return hit.record if hit is not None else kf.run(plan, rs, leak_hint=leak_hint)

    try:
        f = run(())
        if f.verdict != "kill":
            return False, "frozen", int(f.lives_taken), int(f.lives_before)
        notes = []
        for rs in kf.robust_sets():
            g = run(tuple(rs), f.leak_tick)
            if g.verdict != "kill":
                why = kf.unaffordable(g, plan)  # [kill.observed_profile cash] an answer he cannot pay for
                if why:
                    notes.append(f"set {'+'.join(rs)} dropped as unaffordable: {why}")
                    continue
                return False, "+".join(rs), int(g.lives_taken), int(g.lives_before)
        # [kill.observed_profile] the ok line names the sets the observed profile skipped (one rule note per order)
        notes = list(kf.__dict__.get("profile_notes") or []) + notes
        why = f"(kill.observed_profile: {'; '.join(notes)})" if notes else ""
        return True, why, int(f.lives_taken), int(f.lives_before)
    finally:
        kf.close()


#: [m9] the share of a tower's spend the ``save`` reaction assumes a sale returns
SAVE_SELL_SHARE = 0.7


def _save_sell(ms: "MatchState", gd: "GameData", side: int) -> tuple[float, Any] | None:
    """[m9] (assumed sale value, SellTower) of ``side``'s cheapest attack tower (least spent; never a Village or an
    eco tower), the one a pro sells to reach a dear tier (None: fewer than two attack towers)."""
    from bloonsim.match.actions import SellTower

    towers = [t for t in ms.sides[side].towers.values()
              if t.kind == "tower" and t.type_name in gd.towers and t.type_name not in ECO_TOWERS
              and t.type_name != "MonkeyVillage"]
    if len(towers) < 2:
        return None
    t = min(towers, key=lambda x: (float(x.total_spent), int(x.id)))
    return SAVE_SELL_SHARE * float(t.total_spent), SellTower(int(t.id))


def _one_tier_each(ms: "MatchState", gd: "GameData", side: int) -> list[Any]:
    """[m9] One UpgradeTower per attack tower of ``side`` (its dearest legal next tier), dearest first."""
    out = []
    for t in ms.sides[side].towers.values():
        if t.kind != "tower" or t.type_name not in gd.towers or t.type_name in ECO_TOWERS:
            continue
        others = [int(o.id) for o in ms.sides[side].towers.values() if int(o.id) != int(t.id)]
        best = _save_target(ms, gd, side, math.inf, avoid_all=others)
        if best is not None:
            out.append(best)
    out.sort(key=lambda e: -e[0])
    return [u for _, u in out]


def _save_target(ms: "MatchState", gd: "GameData", side: int, reach: float,
                 avoid: int | None = None, avoid_all: Sequence[int] = ()) -> tuple[float, Any] | None:
    """[m9] (price, UpgradeTower) of the dearest legal next tier on ``side``'s attack towers priced at most
    ``reach`` (None: none); ``avoid`` = a tower id left out (the one he would sell)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import UpgradeTower

    pm = float(gd.rules.price_modifier)
    best = None
    for t in ms.sides[side].towers.values():
        if t.kind != "tower" or t.type_name not in gd.towers or t.type_name in ECO_TOWERS:
            continue
        if (avoid is not None and int(t.id) == int(avoid)) or int(t.id) in avoid_all:
            continue
        td = gd.towers[t.type_name]
        p = list(tiers_of(tuple(t.upgrade_seq)))
        for path in (0, 1):
            prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
            n = [p[0], p[1]]
            n[path] += 1
            if p[path] >= len(prices) or not is_legal_combo(gd, t.type_name, n[0], n[1]):
                continue
            c = float(prices[p[path]]) * pm
            if c <= reach and (best is None or (-c, t.id, path) < (-best[0], best[1], best[2])) \
                    and upgrade_native(gd, t.type_name, tuple(t.upgrade_seq), path):
                best = (c, int(t.id), path)
    return None if best is None else (best[0], UpgradeTower(best[1], best[2]))


def _insert_event(ev: list, lo: int, item: tuple) -> None:
    """[T2] Insert ``item`` into the pending part ``ev[lo:]`` of a fork's event list, kept sorted by (tick, order)."""
    i = lo
    key = (item[0], item[1])
    while i < len(ev) and (ev[i][0], ev[i][1]) <= key:
        i += 1
    ev.insert(i, item)


def _next_upgrade_of_type(ms: "MatchState", gd: "GameData", side: int, typ: str, path: int) -> Any:
    """[T2] ``UpgradeTower`` of the next tier on ``path`` of ``side``'s most upgraded tower of type ``typ`` that has
    it legal (``is_legal_combo`` and ``bridge.upgrade_native``), None when none has (cash is not checked: a refusal
    for cash is retried)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import UpgradeTower

    if typ not in gd.towers or path not in (0, 1):
        return None
    td = gd.towers[typ]
    prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
    best = None
    for t in ms.sides[side].towers.values():
        if t.kind != "tower" or t.type_name != typ:
            continue
        p = list(tiers_of(tuple(t.upgrade_seq)))
        n = [p[0], p[1]]
        n[path] += 1
        if p[path] >= len(prices) or not is_legal_combo(gd, typ, n[0], n[1]):
            continue
        if not upgrade_native(gd, typ, tuple(t.upgrade_seq), path):
            continue
        k = (sum(p), -int(t.id))
        if best is None or k > best[0]:
            best = (k, int(t.id))
    return UpgradeTower(best[1], path) if best is not None else None


def _cheapest_upgrade(ms: "MatchState", gd: "GameData", side: int, after: Sequence[Any] = ()) -> float | None:
    """Price of ``side``'s cheapest legal next upgrade on a non-eco tower (after the upgrades ``after`` are bought),
    None when every tower is maxed: the ``income`` reaction's gate (no export while the cash is below it). Upgrades
    the C++ engine refuses are not counted (``bridge.upgrade_native``; the options never contain them)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.fast.bridge import upgrade_native

    pm = float(gd.rules.price_modifier)
    bought: dict[int, list[int]] = {}
    seq_after: dict[int, tuple[int, ...]] = {}
    for u in after:
        bought.setdefault(int(u.tower_id), [0, 0])[int(u.path)] += 1
        seq_after[int(u.tower_id)] = seq_after.get(int(u.tower_id), ()) + (int(u.path),)
    best: float | None = None
    for t in ms.sides[side].towers.values():
        if t.kind != "tower" or t.type_name not in gd.towers or t.type_name in ECO_TOWERS:
            continue
        p = list(tiers_of(tuple(t.upgrade_seq)))
        extra = bought.get(int(t.id), [0, 0])
        p = [p[0] + extra[0], p[1] + extra[1]]
        td = gd.towers[t.type_name]
        seq = tuple(t.upgrade_seq) + seq_after.get(int(t.id), ())
        for path in (0, 1):
            prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
            n = [p[0], p[1]]
            n[path] += 1
            if p[path] >= len(prices) or not is_legal_combo(gd, t.type_name, n[0], n[1]):
                continue
            c = float(prices[p[path]]) * pm
            if (best is None or c < best) and upgrade_native(gd, t.type_name, seq, path):
                best = c
    return best


def _verdict(plan: RushPlan, f: _Fork) -> PlanVerdict:
    return PlanVerdict(plan=plan, verdict=f.verdict, lives_before=f.lives_before, lives_taken=f.lives_taken,
                       leak_tick=f.leak_tick, death_tick=f.death_tick, end_tick=f.end_tick, ticks=f.ticks,
                       sends_bought=f.bought, rejected=f.rejected, note=f.note, escalated=f.escalated)


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------

def _boost_le(a: RushPlan, b: RushPlan) -> bool:
    return a.boost == b.boost or a.boost == "none"


def find_kill(state: "MatchState", side: int, plans: Sequence[RushPlan], budget: KillBudget | int | None = None,
              *, gd: "GameData | None" = None, sim_s: float = 30.0, lives_margin: float = 0.0,
              reactions: Iterable[str] = REACTIONS, assume_ready: bool = False, strip_attacker: bool = False,
              require_native: bool = True, attacker_cash: float | None = None,
              expand: Callable[[RushPlan], Sequence[RushPlan]] | None = None,
              finder: KillFinder | None = None, executor: Any = None, escalate: float = 0.0,
              reaction_delay: int = 0, places: bool = True, defender_forks: int = DEFENDER_FORKS,
              defender_towers: Sequence[str] | None = None, defender_fixes: Sequence[tuple[str, Any]] = (),
              should_stop: Callable[[], bool] | None = None, shadow: bool = False,
              delay_by_class: Sequence[tuple[str, int]] = (), focus: bool = False,
              robust_mode: str = "joint",
              variants: Callable[[RushPlan], Sequence[RushPlan]] | None = None, variant_top: int = 2,
              near_frac: float = 0.5, boost_twin: bool = False, pro_responses: Any = "auto",
              burst_window: Any = "auto", cache: Any = None, sig: tuple | None = None, now: int = 0,
              observed_profile: Mapping[str, Any] | None = None) -> KillResult:
    """Search ``plans`` (attacker ``1 - side`` sends them at field ``side``) for the cheapest robust kill within
    ``budget`` forks. ``attacker_cash``: the attacker's cash in the forks (default: the state's). ``expand``: finer
    plans of a plan's family for the refinement (``rushes.Lattice.siblings``), besides the cheaper family members
    in ``plans``. See the module docstring for the order, the reactions and the pruning rules. ``executor`` /
    ``escalate``: :class:`KillFinder` (fork execution and the escalation of unresolved forks). ``reaction_delay``
    / ``places`` / ``defender_forks`` / ``defender_towers``: the defender model (:class:`KillFinder`; module
    docstring "Defender model"); a direct call reacts at the first spawn (delay 0, stricter than the player's p10).
    ``should_stop``: checked at every fork boundary of the budget test (a live deadline): once it returns True the
    search ends with the verdicts it has (``exhausted``; true fork counts). ``shadow`` [C10-1b]: the forks after the
    no-rush baseline run with the attacker's field shadowed while valid (``KillFinder.shadow``; the same records).
    ``variants`` [dec-powers]: the near-kill step (``rushes.Lattice.variant_plans``): when the plans gave no robust
    kill, the ``variant_top`` plans that came closest (a fragile kill first, then the most lives taken, at least
    ``near_frac`` of the defender's lives) are forked again with the Bloon Boost and the regrow / camo modifiers,
    cheapest first, while the budget lasts. ``boost_twin`` [dec-powers]: a boosted best kill is replaced by its
    unboosted twin when that is a robust kill no later (the scarce boost use kept for when it is needed)."""
    from bloonsim.analysis._core import get_gd
    from bloonsim.decision.speculate import cached as _spec_cached

    t_start = time.perf_counter()
    gd = get_gd(gd)
    bud = budget if isinstance(budget, KillBudget) else KillBudget(max_forks=int(budget) if budget else 32)
    own = finder is None
    kf = finder or KillFinder(state, side, gd, sim_s=sim_s, lives_margin=lives_margin, reactions=reactions,
                              assume_ready=assume_ready, strip_attacker=strip_attacker,
                              require_native=require_native, attacker_cash=attacker_cash, executor=executor,
                              escalate=escalate, reaction_delay=reaction_delay, places=places,
                              defender_forks=defender_forks, defender_towers=defender_towers,
                              defender_fixes=defender_fixes, delay_by_class=delay_by_class, focus=focus,
                              robust_mode=robust_mode, pro_responses=pro_responses, burst_window=burst_window,
                              observed_profile=observed_profile)
    if observed_profile is not None and finder is not None:
        kf.set_profile(observed_profile)
    if shadow:
        kf.shadow = True
    res = KillResult(verdict="none", best=None, evaluated=[], tick=int(state.tick), side=int(side), lives=kf.lives0,
                     plans_total=len(plans))

    def left(extra: int = 0) -> bool:
        if kf.forks + extra >= bud.max_forks or (should_stop is not None and should_stop()):
            return False
        return bud.max_ticks is None or kf.ticks < bud.max_ticks

    def room(forks: int, ticks: int) -> bool:  # escalation: the re-run must fit the budget entirely
        if should_stop is not None and should_stop():
            return False
        return kf.forks + forks <= bud.max_forks and (bud.max_ticks is None or kf.ticks + ticks <= bud.max_ticks)

    def follow(job: Any, rec: Any) -> list[Any]:  # what the search will ask next (speculative, pool only)
        if job.plan is None:
            return []
        if not job.reactions and rec.verdict == "kill" and bud.robust and kf.reactions:
            return [kf.kill_job(job.plan, rs, leak_hint=rec.leak_tick) for rs in kf.robust_sets()]
        if job.reactions == kf.reactions and job.escalation == 0 and rec.verdict != "kill" and bud.report_reactions:
            return [kf.kill_job(job.plan, (r,), leak_hint=job.leak_hint) for r in kf.reactions]
        return []

    kf.room = room
    kf.followups = follow

    def finish(verdict: str) -> KillResult:
        res.verdict = verdict
        res.forks, res.ticks = kf.forks, kf.ticks
        res.unresolved = sum(1 for v in res.evaluated if v.verdict == "unresolved")
        res.wall_s = time.perf_counter() - t_start
        if own:
            kf.close()
        return res

    #: (plan, lives taken, how): forks that did not kill (held / unresolved), for the subset pruning; "how" is
    #: "" for the no-reaction fork and "reactions" for a kill that the combined reactions held
    failures: list[tuple[RushPlan, int, str]] = []
    reported: set[tuple] = set()  # compositions whose single reactions were already reported
    done: set[str] = set()

    def ahead(start: int) -> None:
        """Start the no-reaction forks of the next plans the loop will evaluate (as pruned now) on idle workers."""
        n = min(kf.lookahead, bud.max_forks - kf.forks)
        if n <= 0:
            return
        jobs = []
        for q in plans[start:]:
            if len(jobs) >= n:
                break
            if q.key in done or pruned(q):
                continue
            jobs.append(kf.kill_job(q))
        kf.prefetch(jobs)

    def pruned(p: RushPlan) -> str:
        if kf.is_drip(p):  # [T2] sends spanning longer than the pros' burst window: a drip, not a rush
            return (f"drip: sends span {int(p.purchase_ticks[-1]) - int(p.purchase_ticks[0])} ticks > the pro burst "
                    f"window {kf.burst_window}")
        if bud.cost_prune and res.best is not None and p.cost >= res.best.plan.cost:
            return "cost"
        if bud.prune_margin is not None:
            gate = (1.0 - float(bud.prune_margin)) * kf.lives0
            for q, taken, how in failures:
                if (q.family[:1] == p.family[:1] and q.spacing == p.spacing and _boost_le(p, q)
                        and p.counts_le(q) and taken < gate):
                    return f"subset of {q.key}" + (f" ({how})" if how else "")
        return ""

    natural: list[int | None] = [None]  # the frozen defender cap: first natural leak of the no-rush fork

    def capped(f: Any) -> Any:
        """A kill whose death comes at or after the no-rush fork's first natural leak is not the rush's: the frozen
        board model is not trusted past it (module docstring) -> ``unresolved``."""
        nat = natural[0]
        if f.verdict == "kill" and nat is not None and f.death_tick is not None and f.death_tick >= nat:
            from dataclasses import replace as _replace

            return _replace(f, verdict="unresolved",
                            note=(f.note + "; " if f.note else "") + f"death at {f.death_tick} after the no-rush "
                                 f"fork's first natural leak at {nat} (frozen defender)")
        return f

    def robust(v: PlanVerdict) -> bool:
        """Re-check a kill against the reactions; sets ``v.robust`` / ``v.reactions``."""
        if not bud.robust or not kf.reactions:
            v.robust = True if bud.robust else None
            return True
        # every robustness set must still kill (the joint reactions, then the income model without the eco sell:
        # KillFinder.robust_sets); the first that does not decides "fragile". Not gated by the budget (a think may
        # overshoot by these forks, as by the one robust re-check before)
        single = kf.robust_mode == "single"
        sets = kf.robust_sets()
        for n in kf.__dict__.get("profile_notes") or ():
            if n not in res.profile_notes:
                res.profile_notes.append(n)
        if not sets:  # [kill.observed_profile] every set skipped: the frozen kill stands
            v.robust = True
            v.note = (v.note + "; " if v.note else "") + "observed profile: no reaction set left"
            return True
        for i, rs in enumerate(sets):
            # [speculate] read first: a fresh background verdict of this plan x set costs no fork
            hit = _spec_cached(cache, ("kill", v.plan.key, tuple(rs)), sig, now) if cache is not None else None
            f = capped(hit.record) if hit is not None else capped(kf.fork(kf.kill_job(v.plan, rs,
                                                                                         leak_hint=v.leak_tick)))
            name = "+".join(rs) if single or i > 0 else "all"
            v.reactions[name] = f.verdict
            v.reaction_delay = int(getattr(f, "delay", 0))
            v.defender = v.defender + tuple(getattr(f, "choices", ()))
            if f.escalated:
                v.note = (v.note + "; " if v.note else "") + f"reactions fork {name} {f.escalated}"
            if f.verdict != "kill":
                why = kf.unaffordable(f, v.plan)
                if why:  # [kill.observed_profile cash] an answer he cannot pay for is not in the requirement
                    v.reactions[name] = f"{f.verdict}:unaffordable"
                    n = f"set {'+'.join(rs)} dropped as unaffordable: {why}"
                    if n not in res.profile_notes:
                        res.profile_notes.append(n)
                    v.note = (v.note + "; " if v.note else "") + n
                    f = _AFFORD_SKIP
                    continue
                break
        if f.verdict == "kill":
            for r in kf.reactions:
                v.reactions.setdefault(r, "kill*")
            v.robust = True
            return True
        v.robust = False
        v.note = (v.note + "; " if v.note else "") + f"reactions: {f.lives_taken} lives taken"
        if single:
            v.note += f" ({name} alone)"
        if f.verdict in ("held", "unresolved"):  # what a reacting defender survives: prune its subsets too
            failures.append((v.plan, f.lives_taken, "reactions"))
        if bud.report_reactions and v.plan.composition not in reported:
            reported.add(v.plan.composition)
            for r in kf.reactions:
                if single and r in v.reactions:  # already forked alone
                    continue
                if not left():
                    break
                v.reactions[r] = capped(kf.fork(kf.kill_job(v.plan, (r,), leak_hint=v.leak_tick))).verdict
        return False

    def evaluate(p: RushPlan) -> PlanVerdict:
        if kf.is_drip(p):  # [T2] the refinement / variant steps meet the drip rule too
            v = PlanVerdict(plan=p, verdict="pruned", note=pruned(p))
            done.add(p.key)
            res.evaluated.append(v)
            return v
        v = _verdict(p, capped(kf.fork(kf.kill_job(p))))
        done.add(p.key)
        res.evaluated.append(v)
        if v.kill:
            ok = robust(v)
            if ok and (res.best is None or p.cost < res.best.plan.cost):
                res.best = v
            elif not ok and (res.fragile is None or p.cost < res.fragile.plan.cost):
                res.fragile = v
        elif v.verdict in ("held", "unresolved"):
            failures.append((p, v.lives_taken, ""))
        return v

    def refine(v: PlanVerdict) -> None:
        """Binary search for the cheapest robust kill among the cheaper siblings of ``v``'s family."""
        cand = {p.key: p for p in plans if p.family == v.plan.family and p.cost < v.plan.cost}
        if expand is not None:
            for p in expand(v.plan):
                if p.cost < v.plan.cost:
                    cand.setdefault(p.key, p)
        sib = sorted((p for p in cand.values() if p.key not in done), key=lambda p: (p.cost, p.key))
        lo, hi = 0, len(sib) - 1
        spent0 = kf.forks
        while lo <= hi and kf.forks - spent0 < bud.refine_forks and left():
            mid = (lo + hi) // 2
            if kf.lookahead:  # this probe and both possible next ones
                nxt = [mid, (lo + mid - 1) // 2, (mid + 1 + hi) // 2]
                kf.prefetch([kf.kill_job(sib[i]) for i in nxt if lo <= i <= hi and sib[i].key not in done])
            w = evaluate(sib[mid])
            if w.kill and w.robust is not False:
                hi = mid - 1
            else:
                lo = mid + 1

    if bud.baseline and left():
        # the no-rush fork over the longest plan horizon: a death within sim_s is "already"; otherwise its first
        # natural leak caps every fork (the frozen defender cap)
        hz = max((kf.horizon_end(p) for p in plans), default=kf.horizon_end(None))
        bjob = kf.kill_job(None, end_tick=max(hz, kf.horizon_end(None)))
        if kf.lookahead:
            kf.prefetch([bjob])
            ahead(0)
        b = kf.fork(bjob)
        if b.verdict == "kill" and b.death_tick is not None and b.death_tick < kf.horizon_end(None):
            return finish("already")
        natural[0] = res.natural_leak = b.leak_tick

    # [dec-powers] the near-kill step's forks are kept from the plan loop (two per variant plan it may try)
    reserve = min(int(bud.max_forks) // 4, 4 * int(variant_top)) if variants is not None and variant_top > 0 else 0
    for i, p in enumerate(plans):
        if p.key in done:
            continue
        if not left(reserve):
            res.exhausted = True
            break
        why = pruned(p)
        if why:
            res.pruned += 1
            if why != "cost":
                res.evaluated.append(PlanVerdict(plan=p, verdict="pruned", note=why))
            done.add(p.key)
            continue
        if kf.lookahead:
            ahead(i)
        v = evaluate(p)
        if v.kill and v.robust is not False and res.best is v:
            refine(v)
            if bud.stop_at_first_robust:
                break
    if res.best is None and variants is not None and int(variant_top) > 0:
        # [dec-powers] the near-kill step: the closest plans again with our boost and the camo / regrow modifiers
        near = [v for v in res.evaluated if v.verdict not in ("pruned", "error")
                and (v.kill or v.lives_taken >= float(near_frac) * kf.lives0)]
        near.sort(key=lambda v: (not v.kill, -v.lives_taken, v.plan.cost, v.plan.key))
        for v in near[: int(variant_top)]:
            for q in variants(v.plan):
                if res.best is not None or not left():
                    break
                if q.key in done:
                    continue
                w = evaluate(q)
                w.note = (w.note + "; " if w.note else "") + f"variant of {v.plan.key}"
                res.variants += 1
            if res.best is not None or not left():
                break
    if boost_twin and res.best is not None and res.best.plan.boost != "none":
        # [dec-powers] a boost use is kept only when it is needed for the kill or kills sooner: the same plan without
        # it (its unboosted twin of the lattice) is forked; a robust kill no later than the boosted one replaces it
        b = res.best
        twin_key = b.plan.key.split("|boost:")[0]
        twin = next((q for q in plans if q.key == twin_key), None)
        if twin is not None:
            w = next((x for x in res.evaluated if x.plan.key == twin_key and x.verdict != "pruned"), None)
            if w is None and left():
                w = evaluate(twin)
            if (w is not None and w.kill and w.robust is not False and b.death_tick is not None
                    and w.death_tick is not None and w.death_tick <= b.death_tick):
                res.best = w
                w.note = (w.note + "; " if w.note else "") + f"no boost needed (boosted twin dies t{b.death_tick})"
            elif w is not None:
                b.note = (b.note + "; " if b.note else "") + (
                    f"boost kept: unboosted {w.verdict}" + (f" t{w.death_tick}" if w.death_tick is not None else ""))
    if res.best is not None and res.best.plan.boost in ("first", "mid"):
        # [boost-exit] owner 2026-11-05: the boost right before the anchor bloon exits the send queue is preferred
        # whenever it kills too (the forks judge): a robust kill of the same plan with the exit timing replaces it
        b = res.best
        ex_key = b.plan.key.split("|boost:")[0] + "|boost:exit"
        ex = next((q for q in plans if q.key == ex_key), None)
        if ex is not None:
            w = next((x for x in res.evaluated if x.plan.key == ex_key and x.verdict != "pruned"), None)
            if w is None and left():
                w = evaluate(ex)
            if w is not None and w.kill and w.robust is not False:
                res.best = w
                w.note = (w.note + "; " if w.note else "") + f"boost:exit preferred over boost:{b.plan.boost}"
            elif w is not None:
                b.note = (b.note + "; " if b.note else "") + f"boost:exit {w.verdict}"
    if res.best is not None:
        return finish("kill")
    if res.fragile is not None:
        return finish("fragile")
    return finish("none")


# ------------------------------------------------------------------------------------------------------------------
# the kill gate: when a due kill think runs (SearchConfig.kill_gate "cheapest"; DESIGN.md "Kill gate")
# ------------------------------------------------------------------------------------------------------------------

#: skip reasons of the kill gate (per-match counts: ``SearchPlayer.kill_gate_stats``)
GATE_SKIPS: tuple[str, ...] = ("no_plan", "known_fail", "pending", "cash", "signature")


@dataclass(slots=True)
class GateCheck:
    """The kill gate's answer for one due kill think. ``run``: fork ``plans`` (the lattice's plans not known to fail,
    prior order) with the attacker's cash ``attacker_cash`` (None = the state's: no sells needed); otherwise
    ``reason`` says why it is skipped. ``cheapest``: the cost of the cheapest plan not known to fail (None = none);
    ``bound``: the cash that plan was compared with (cash + payouts in the horizon + the sell value when counted)."""

    run: bool
    reason: str
    plans: list[RushPlan] = field(default_factory=list)
    lattice: Any = None
    attacker_cash: float | None = None
    cheapest: float | None = None
    bound: float = 0.0
    known: int = 0  # lattice plans dropped as known failures
    funding: dict[str, Any] = field(default_factory=dict)


class KillGate:
    """The cheapest-possible-kill lower bound and the reuse of "not a kill" verdicts (``SearchConfig.kill_gate``
    "cheapest"). A due kill think runs when the rush lattice for our cash (plus the payouts up to the next one, and
    when that alone has nothing new, plus the sell value of our eco towers) holds a plan that is not already known
    to fail against this opponent: a plan a previous think forked without a robust kill (held, unresolved, a fragile
    kill, pruned), or one of the same family with every count <= such a plan that took less than ``(1 -
    prune_margin)`` of the defender's lives (the finder's own subset pruning; ``prune_margin`` None: exact plans
    only). The verdicts are dropped when the opponent signature (board, lives, powers used, cash bound bucket,
    round: the caller's) changes. Reads only what the caller passes (the Observation and the belief)."""

    def __init__(self, prune_margin: float | None = 0.25) -> None:
        self.prune_margin = prune_margin
        self.sig: Any = None
        self.failed: dict[str, int] = {}  # plan key -> lives taken
        self.failures: list[tuple[RushPlan, int]] = []
        self.lives0 = 0

    def observe(self, sig: Any) -> bool:
        """Set the opponent signature; True (and the verdicts dropped) when it changed."""
        if sig == self.sig:
            return False
        self.sig = sig
        self.failed.clear()
        self.failures.clear()
        return True

    def known_fail(self, p: RushPlan) -> str:
        if p.key in self.failed:
            return f"failed {p.key}"
        if self.prune_margin is None or self.lives0 <= 0:
            return ""
        gate = (1.0 - float(self.prune_margin)) * self.lives0
        for q, taken in self.failures:
            if (q.family[:1] == p.family[:1] and q.spacing == p.spacing and _boost_le(p, q) and p.counts_le(q)
                    and taken < gate):
                return f"subset of {q.key}"
        return ""

    def record(self, res: KillResult) -> None:
        """Keep the plans ``res`` decided as not a kill (a robust kill, an error or an unforked plan is not kept)."""
        self.lives0 = int(res.lives)
        for v in res.evaluated:
            if v.verdict in ("held", "unresolved", "pruned") or (v.verdict == "kill" and v.robust is False):
                if v.plan.key not in self.failed:
                    self.failed[v.plan.key] = int(v.lives_taken)
                    if v.verdict != "pruned":
                        self.failures.append((v.plan, int(v.lives_taken)))

    def check(self, lattice_for: Callable[[float], Any], cash: float, sells: Sequence[tuple[int, float]] = (), *,
              max_plans: int = 256) -> GateCheck:
        """``lattice_for(cash)``: the rush lattice (``rushes.Lattice``) our side affords with ``cash``; ``sells``:
        (tower id, sell value) of the eco towers a kill may sell. Plans that need the sells are only offered when
        the lattice without them has nothing new."""
        lat = lattice_for(float(cash))
        plans = lat.plans(max_plans)
        fresh = [p for p in plans if not self.known_fail(p)]
        funding: dict[str, Any] = {"avail_payout": float(lat.avail), "sells": []}
        if fresh:
            return GateCheck(True, "run", fresh, lat, None, min(p.cost for p in fresh), float(lat.avail),
                             len(plans) - len(fresh), funding)
        sell_total = float(sum(v for _, v in sells))
        known = len(plans)
        if sell_total > 0:
            lat2 = lattice_for(float(cash) + sell_total)
            plans2 = lat2.plans(max_plans)
            fresh2 = [p for p in plans2 if not self.known_fail(p)]
            known += len(plans2) - len(fresh2)
            if fresh2:
                funding["sells"] = sorted(sells, key=lambda s: (s[1], s[0]))
                return GateCheck(True, "run_sell", fresh2, lat2, float(cash) + sell_total,
                                 min(p.cost for p in fresh2), float(lat2.avail), known, funding)
            if plans2:
                plans = plans2
        bound = float(lat.avail) + sell_total
        if not plans:
            return GateCheck(False, "no_plan", bound=bound, funding=funding)
        return GateCheck(False, "known_fail", bound=bound, known=known, funding=funding)


def finder_stats(results: Sequence[KillResult]) -> Mapping[str, float]:
    """Aggregate forks/s and plans/s over finder runs (wall time of the whole search, planning excluded)."""
    wall = sum(r.wall_s for r in results)
    forks = sum(r.forks for r in results)
    plans = sum(sum(1 for v in r.evaluated if v.verdict != "pruned") for r in results)
    ticks = sum(r.ticks for r in results)
    return {"forks": forks, "plans": plans, "ticks": ticks, "wall_s": wall,
            "forks_per_s": forks / wall if wall > 0 else 0.0, "plans_per_s": plans / wall if wall > 0 else 0.0,
            "ticks_per_s": ticks / wall if wall > 0 else 0.0}
