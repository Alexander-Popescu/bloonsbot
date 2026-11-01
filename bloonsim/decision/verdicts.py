"""Verdict cache and the anytime loop (DESIGN.md "Verdict cache and the anytime loop", ROADMAP B11).

The kill finder and the vulnerability finder answer one question per (plan, reaction set) with a fork of the belief
state. A full think asks up to 24 such questions every 3-4 s; the design of record wants the answers on every
decision tick (0.1 s). This module keeps every answer (a *verdict*) across decision ticks with an explicit
**dependency signature** computed from the Observation and the belief only (B4a), so that an answer is reused while
what it depends on is unchanged, re-validated with one fork from the current state when only "soft" inputs moved,
and dropped when a "hard" input changed. A small per-tick fork budget (the *anytime loop*) re-validates the answers
that matter most and fills the missing ones, so the player always has a recent kill and threat verdict.

**Signatures** (:func:`kill_signature`, :func:`threat_signature`): explicit tuples of named fields, never ``hash()``
of Python objects (randomised per process) nor the engine's ``state_hash`` (it covers the whole state, natural
bloons and every timer included, so it changes on every tick and would never let a verdict live longer than one
tick). ``hard`` fields drop a verdict when they change; ``soft`` fields only record what the verdict was computed
with (its age and the exact cash), and a soft change (the tick advancing inside the same round phase, cash moving
inside its bucket, the natural round's bloons moving) leaves the verdict valid but due for re-validation.

* kill verdict (our plan against the opponent's board): round and round phase; the opponent's board (type,
  upgrades, position, targeting of every tower, placed track items included); the opponent's lives; the opponent's
  power activations seen and their powers' readiness from the belief (ready now / within ``ready_slack_s``, earliest
  and latest: their reactions); the opponent's cash estimate in ``opp_cash_step`` log buckets (what their
  sell-and-upgrade reaction can buy; only for a verdict that is a kill); our powers (uses left of each, Bloon Boost
  ready now or within ``ready_slack_s``); the sends queued or in flight toward the opponent. Our cash only enters
  through "still affordable": a cached plan is rebuilt from the current lattice (:func:`replan`) and dropped when it
  no longer fits our cash (:func:`fits`, checked on every loop tick: cost above the lattice's spendable cash, a
  variant or boost mode gone).
* threat verdict (an opponent plan against our board, with our armed reaction set): round and round phase; our
  board; our lives; our powers (uses left, ready now, ready within ``ready_slack_s``); the opponent's power
  activations and their Bloon Boost's readiness; our cash only under a set that spends it (``buy`` /
  ``sell_buy``): whether it still covers the set's need (:func:`cash_need`), and below it 5 % bands; the opponent
  waves seen on our track (a counter of ``Observation.own_field_sends`` entries flagged new) and the queue toward
  us when it is visible; the reaction policy's state (responding, triggered, fired reactions, actions pending, the
  waves inside its trigger window, the arming's trigger); the leak tolerance and the no-rush baseline's allowance.
  The opponent's cash estimate and income are soft: they shape their plans' schedules (re-derived by :func:`replan`
  on every re-validation) and which plans exist (a new plan is simply unverified). The reaction set and its trigger
  gate are part of the verdict's key, not of the signature: re-arming selects other verdicts and leaves these
  valid.

Any power use (ours: uses left; theirs: an activation) is a hard field of both kinds. A new opponent wave on our
track is a hard field of threats only; a send of ours toward them is a hard field of kills only.

**The anytime loop** (:meth:`VerdictCache.select_tasks`, :meth:`VerdictCache.run_tasks`), each decision tick without a
rush event, in priority order: (1) re-validate the threat *head* (the freshest verdict of the worst class under the
armed reaction set; after a hard change dropped it, its plan again); (2) one kill task while the kill question is
open: an actionable (robust) kill until it is sent, else the first of the kill lattice's first ``kill_top`` plans in
the kill finder's prior order that is not cached and that the kill gate's known-failure memory
(``killfinder.KillGate``, shared with the kill thinks: the loop records its non-kills there) does not name, else the
stalest kill verdict; (3) unverified opponent plans (ordered by the dataset prior ``OpponentPriors.p_rush`` of their
bloon family when present, else by cost, strongest first); (4) under a hole, the failing class's other plans, oldest
first; (5) the stalest verdict of either kind (round-robin by age). A task is
started only while the tick's budget (``tick_forks`` forks, ``tick_ticks`` simulated ticks) has room; once started it
completes its verdict (the robust re-check of a kill, one escalation of an unresolved fork), which may overshoot the
budget by those forks. Results apply ``tick_latency_ticks`` later (virtual latency, as every think); meanwhile the
verdict they replace stays readable. Budgets are forks and simulated ticks, never wall time; jobs go through
:mod:`.forkpool` sessions and are consumed in task order, so verdicts are identical on any worker count.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.rushes import Lattice, RushPlan
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState

KILL = "kill"
THREAT = "threat"
#: threat verdicts worst first (the vulnerability finder's severity rank)
THREAT_RANK = {"dead": 0, "broken": 1, "error": 2, "unresolved": 3, "held": 9}
#: kill verdict classes: a kill that survived the defender's reactions, one that did not, one not re-checked
KILL_CLASSES = ("robust", "fragile", "kill", "held", "unresolved", "error")
KILLS = ("robust", "fragile", "kill")


# ------------------------------------------------------------------------------------------------------------------
# signatures
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Buckets:
    """Bucket sizes of the signatures' cash fields (log steps: 1.25 = a 25 % band) and the power readiness slack."""

    own_cash: float = 1.25
    opp_cash: float = 1.25
    opp_income: float = 1.25
    ready_slack_s: float = 5.0

    @classmethod
    def from_config(cls, cfg: Any) -> "Buckets":
        return cls(own_cash=float(cfg.verdict_own_cash_step), opp_cash=float(cfg.verdict_opp_cash_step),
                   opp_income=float(cfg.verdict_opp_income_step), ready_slack_s=float(cfg.verdict_ready_slack_s))


def log_bucket(x: float | None, step: float) -> int | None:
    """``floor(log_step(x))`` (x below 1 counts as 1); None stays None (a hidden value)."""
    if x is None:
        return None
    return int(math.floor(math.log(max(float(x), 1.0)) / math.log(float(step)) + 1e-9))


@dataclass(frozen=True, slots=True)
class Signature:
    """``hard``: (name, value) pairs that drop a verdict when they change; ``soft``: (name, value) pairs recorded with
    it (a change makes it due for re-validation, never invalid)."""

    hard: tuple[tuple[str, Any], ...]
    soft: tuple[tuple[str, Any], ...] = ()

    def changed(self, other: "Signature", free: frozenset[str] = frozenset()) -> list[str]:
        """Names of the hard fields that differ (in field order), ``free`` ones excepted."""
        a, b = dict(self.hard), dict(other.hard)
        return [k for k in dict.fromkeys([*a, *b]) if k not in free and a.get(k) != b.get(k)]

    def matches(self, other: "Signature", free: frozenset[str] = frozenset()) -> bool:
        """The hard fields agree, except the ``free`` ones (fields a given verdict does not depend on)."""
        if not free:
            return self.hard == other.hard
        return not self.changed(other, free)


def board_key(towers: Iterable[Any] | None) -> tuple | None:
    """Every tower of a board view (towers and placed track items alike): type, upgrades, position (whole pixels),
    targeting; sorted. None when the board is hidden."""
    if towers is None:
        return None
    return tuple(sorted((str(t.type_name), int(t.p1), int(t.p2), int(round(float(t.x))), int(round(float(t.y))),
                         str(t.kind), str(t.targeting or "")) for t in towers))


def powers_key(powers: Iterable[Any] | None, slack_s: float, only_ready: Iterable[str] | None = None) -> tuple:
    """(power, uses left, ready now, ready within ``slack_s``) per power; ``only_ready``: the readiness flags of these
    powers only (the others keep their uses left: a use of any power changes the key)."""
    keep = None if only_ready is None else set(only_ready)
    out = []
    for p in powers or ():
        rd = float(p.ready_in)
        if keep is None or p.power in keep:
            out.append((str(p.power), int(p.uses_left), rd <= 0.0, rd <= float(slack_s)))
        else:
            out.append((str(p.power), int(p.uses_left), None, None))
    return tuple(sorted(out))


def queue_key(sends: Iterable[Any] | None) -> tuple | None:
    if sends is None:
        return None
    return tuple((str(s.bloonset), bool(s.camo), bool(s.regrow), int(s.queued_tick)) for s in sends)


@dataclass(frozen=True, slots=True)
class ObsKeys:
    """The Observation-only fields of the two signatures, computed once per decision and shared (act-fast §3:
    "signatures computed once per decision"): the board keys, our powers (the full key and the Bloon Boost-only
    one), the queues, the opponent's activations. :meth:`of` builds them exactly as :func:`kill_signature` and
    :func:`threat_signature` did per call; passing ``keys=`` to those gives the same tuples."""

    opp_board: tuple | None
    own_board: tuple | None
    own_powers: tuple
    own_powers_boost: tuple
    opp_queue: tuple | None
    own_queue: tuple | None
    opp_powers: tuple

    @classmethod
    def of(cls, obs: "Observation", *, opp_activations: Sequence[tuple[int, str]], bloon_boost: str,
           buckets: Buckets) -> "ObsKeys":
        return cls(opp_board=board_key(obs.opponent_board.towers), own_board=board_key(obs.my_board.towers),
                   own_powers=powers_key(obs.me.powers, buckets.ready_slack_s),
                   own_powers_boost=powers_key(obs.me.powers, buckets.ready_slack_s, only_ready=(bloon_boost,)),
                   opp_queue=queue_key(obs.opponent_board.incoming_sends),
                   own_queue=queue_key(obs.my_board.incoming_sends),
                   opp_powers=tuple((int(t), str(p)) for t, p in opp_activations))


def kill_signature(obs: "Observation", *, opp_lives: int | None, opp_activations: Sequence[tuple[int, str]],
                   opp_cash: float, own_cash: float, bloon_boost: str, buckets: Buckets,
                   opp_ready: tuple | None = None, regime: str = "", keys: ObsKeys | None = None) -> Signature:
    """The dependency signature of a kill verdict (module docstring). ``opp_lives``: the HUD value (the belief's last
    seen one when hidden); ``opp_activations``: the opponent's power activations seen; ``opp_ready``: their powers'
    readiness (:func:`opp_powers_key`); ``opp_cash``: the cash model's estimate (``bounds.live_cash``, the defender's
    cash in the fork); ``own_cash``: our cash net of pending purchases (soft: affordability is checked by
    :func:`replan`); ``keys``: the Observation fields computed once per decision (:class:`ObsKeys`; None = here)."""
    if keys is None:
        keys = ObsKeys.of(obs, opp_activations=opp_activations, bloon_boost=bloon_boost, buckets=buckets)
    hard = (("round", int(obs.round)), ("phase", str(obs.round_phase)),
            ("opp_board", keys.opp_board), ("opp_lives", opp_lives),
            ("opp_powers", keys.opp_powers), ("opp_ready", opp_ready),
            ("regime", str(regime)),
            ("opp_cash", log_bucket(opp_cash, buckets.opp_cash)),
            ("own_powers", keys.own_powers_boost),
            ("opp_queue", keys.opp_queue))
    soft = (("tick", int(obs.tick)), ("own_cash", round(float(own_cash), 2)), ("opp_cash", round(float(opp_cash), 2)))
    return Signature(hard, soft)


def own_cash_field(own_cash: float, need: float | None, step: float) -> Any:
    """The threat signature's own-cash field: without a cash-spending reaction armed, a ``step`` band (the verdicts
    under such a set do not read it: :func:`free_fields`); with one, whether the cash covers the set's ``need`` (the
    fix is still affordable) and, when it does not, the cash in 5 % bands (which of its purchases go through)."""
    if need is None:
        return log_bucket(own_cash, step)
    ok = float(own_cash) + 1e-6 >= float(need)
    return ("need", ok, None if ok else log_bucket(own_cash, 1.05))


def opp_powers_key(belief: Any, tick: int, slack_s: float, only: Iterable[str] | None = None) -> tuple | None:
    """The opponent's powers as the belief sees them at ``tick`` (``only``: these): uses left and whether each is
    ready now / within ``slack_s`` at the earliest and at the latest (a fork's opponent fires a power at its tick and
    is refused while it cools down: their Bloon Boost in a threat fork, their Tower Boost / Red Hot Spikes reactions
    in a kill fork). None without a power view (the ledger model)."""
    if belief is None or not callable(getattr(belief, "powers", None)):
        return None
    keep = None if only is None else set(only)
    out = []
    for pb in belief.powers(int(tick)):
        if keep is not None and pb.power not in keep:
            continue
        lo, hi = float(pb.ready_in_lo), float(pb.ready_in_hi)
        out.append((str(pb.power), int(pb.uses_left), lo <= 0.0, hi <= 0.0, lo <= slack_s, hi <= slack_s))
    return tuple(sorted(out))


def opp_boost_key(belief: Any, tick: int, power: str, slack_s: float) -> tuple | None:
    """:func:`opp_powers_key` of their Bloon Boost only (what a threat fork's attacker uses)."""
    return opp_powers_key(belief, tick, slack_s, only=(power,))


def threat_signature(obs: "Observation", *, opp_activations: Sequence[tuple[int, str]], opp_cash: float,
                     opp_income: float, own_cash: float, waves_seen: int, policy_state: tuple, tolerance: int,
                     allowance: int, buckets: Buckets, need: float | None = None,
                     opp_boost: tuple | None = None, regime: str = "", offsets: Any = (0,),
                     keys: ObsKeys | None = None) -> Signature:
    """The dependency signature of a threat verdict (module docstring). ``waves_seen``: opponent waves seen on our
    track so far (:meth:`VerdictCache.observe`); ``policy_state``: :func:`policy_key` of our reaction policy;
    ``need``: :func:`cash_need` of the armed set; ``opp_boost``: :func:`opp_boost_key`; ``offsets``: the start
    offsets a verdict is judged over (``SearchConfig.threat_start_offsets``; a verdict judged over other offsets
    answers another question); ``keys``: the Observation fields computed once per decision (:class:`ObsKeys`)."""
    from bloonsim.decision.vulnfinder import parse_offsets

    if keys is None:
        keys = ObsKeys.of(obs, opp_activations=opp_activations, bloon_boost="", buckets=buckets)
    hard = (("round", int(obs.round)), ("phase", str(obs.round_phase)),
            ("own_board", keys.own_board), ("own_lives", obs.me.lives),
            ("own_powers", keys.own_powers),
            ("opp_powers", keys.opp_powers),
            ("opp_boost", opp_boost), ("regime", str(regime)),
            ("own_cash", own_cash_field(own_cash, need, buckets.own_cash)),
            ("waves", int(waves_seen)), ("own_queue", keys.own_queue),
            ("policy", tuple(policy_state)), ("tolerance", int(tolerance)), ("allowance", int(allowance)),
            ("offsets", parse_offsets(offsets)))
    soft = (("tick", int(obs.tick)), ("own_cash", round(float(own_cash), 2)), ("opp_cash", round(float(opp_cash), 2)),
            ("opp_income", round(float(opp_income), 2)),
            ("opp_cash_band", log_bucket(opp_cash, buckets.opp_cash)),
            ("opp_income_band", log_bucket(opp_income, buckets.opp_income)))
    return Signature(hard, soft)


#: hard fields a verdict does not depend on, by kind and answer: a kill that is not a kill without reactions does not
#: depend on the defender's cash (only their sell-and-upgrade reaction spends it); a threat verdict under a reaction
#: set that spends no cash (no ``buy`` / ``sell_buy``) does not depend on ours
CASH_REACTIONS = frozenset({"buy", "sell_buy"})


def free_fields(kind: str, verdict: str, set_spends: bool = False) -> frozenset[str]:
    if kind == KILL:
        return frozenset() if verdict in KILLS else frozenset({"opp_cash"})
    return frozenset() if set_spends else frozenset({"own_cash"})


def policy_key(policy: Any, tick: int) -> tuple:
    """The reaction policy's state at ``tick`` that a fork's reactions depend on: responding, triggered, the
    reactions fired in this response, actions still to issue or answer, and (armed, not triggered) the RBE of the
    opponent waves inside the trigger window: a wave leaving the window (``react_window_s`` after it was seen) moves
    the tick a rush would trigger the reactions at."""
    if policy is None:
        return ()
    t = int(tick)
    trig = policy.triggered_at is not None
    win = None
    wait = tuple(r.key for r in getattr(policy, "power_wait", ()))  # powers held back by the power gate
    if policy.armed and (not trig or wait):  # the waves inside the window (RBE, and the send for class / price)
        span = int(round(float(policy.cfg.window_s) * 60.0))
        win = tuple(tuple(w[1:]) for w in policy.window if t - int(w[0]) <= span)
    trigger = getattr(policy, "trigger", None)
    tkey = trigger.describe() if trigger is not None and hasattr(trigger, "describe") else None
    cw = tuple(w[0].key for w in getattr(policy, "cash_wait", ()))  # [dec-react-cash] reactions held for cash
    return (bool(policy.responding_at(t)), trig, tuple(sorted(policy.fired_keys)), win, len(policy.queue),
            len(policy.waiting), tkey) + ((wait,) if wait else ()) + ((("cash_wait",) + cw,) if cw else ())


def cash_need(policy: Any, obs: "Observation") -> float | None:
    """The cash the armed set's actions need (None: it spends none): a ``buy`` its price; ``sell_buy`` the cash its
    upgrades were planned with (the reaction's cost minus what selling our eco towers returns now, from the
    Observation's sell values)."""
    if policy is None:
        return None
    eco = set(policy.cfg.eco_types)
    sv = sum(int(t.sell_value or 0) for t in (obs.my_board.towers or ()) if t.type_name in eco)
    need = 0.0
    spends = False
    for r in policy.armed:
        if r.kind == "buy":
            need += float(r.cost)
            spends = True
        elif r.kind == "sell_buy":
            need += max(0.0, float(r.cost) - sv)
            spends = True
    return need if spends else None


# ------------------------------------------------------------------------------------------------------------------
# verdicts
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class Verdict:
    """One cached answer. ``key``: kill ``(plan key,)``; threat ``(plan key, reaction set key, gate)``. ``tick``: the
    state tick it was computed (or last re-validated) on; ``ready``: from when the player may use it."""

    kind: str
    key: tuple
    plan: "RushPlan"
    verdict: str
    tick: int
    ready: int
    sig: Signature
    lives: int = 0  # kill: lives taken; threat: lives lost
    leak_tick: int | None = None
    source: str = "loop"  # "think" (seeded by a full think) | "loop" (first computed by the loop) | "reval"
    first_tick: int = 0
    revals: int = 0
    acted: bool = False
    note: str = ""
    #: hard fields this verdict does not depend on (:func:`free_fields`)
    free: frozenset[str] = frozenset()
    #: the verdict of the same key it replaced, while this one is not usable yet (latency): readers fall back to it
    prev: "Verdict | None" = None

    def age(self, now: int) -> int:
        return int(now) - int(self.tick)

    @property
    def plan_key(self) -> str:
        return str(self.key[0])

    def as_dict(self, now: int | None = None) -> dict[str, Any]:
        d = {"kind": self.kind, "key": list(self.key), "verdict": self.verdict, "tick": self.tick,
             "ready": self.ready, "lives": self.lives, "source": self.source, "revals": self.revals}
        if now is not None:
            d["age"] = self.age(now)
        return d


def kill_class(nr: Any, rx: Any | None, robust_check: bool) -> str:
    """The kill finder's verdict of one plan: ``robust`` (the no-reaction fork kills and so does the fork with every
    reaction), ``fragile`` (only without them), ``kill`` (not re-checked), else the no-reaction verdict."""
    if nr.verdict != "kill":
        return str(nr.verdict)
    if rx is None:
        return "robust" if not robust_check else "kill"
    return "robust" if rx.verdict == "kill" else "fragile"


def threat_severity(v: Verdict) -> tuple:
    return (THREAT_RANK.get(v.verdict, 9), -int(v.lives), -float(v.plan.cost), v.plan_key)


def _parts(lat: "Lattice", plan: "RushPlan") -> tuple | None:
    try:
        keys, shares, sp_name, mode = plan.family
    except (TypeError, ValueError):
        return None
    try:
        comp = [lat.by_key[k] for k in keys]
        sp_i, sp = next((i, s) for i, s in enumerate(lat.spacings) if s.name == sp_name)
    except (KeyError, StopIteration):
        return None
    if mode not in lat.modes or float(plan.cost) > float(lat.avail) + 1e-6:
        return None
    return comp, shares, sp_i, sp, mode


def schedule_key(plan: "RushPlan") -> tuple:
    """A plan's schedule relative to the tick it was planned on: purchase ticks, wave starts and pops, first spawn,
    boost tick (the dependency of a verdict on the sender's exact cash and payouts)."""
    t0 = int(plan.tick0)
    return (tuple(int(t) - t0 for t in plan.purchase_ticks), tuple(int(t) - t0 for t in plan.wave_starts),
            tuple(int(t) - t0 for t in plan.wave_pops), int(plan.first_spawn_tick) - t0,
            None if plan.boost_tick is None else int(plan.boost_tick) - t0)


def fits(lat: "Lattice", plan: "RushPlan") -> bool:
    """The cheap part of :func:`replan`: every variant still in the catalogue, the spacing and boost mode available,
    the cost within the lattice's spendable cash (cash now plus the payouts of its horizon)."""
    return _parts(lat, plan) is not None


def replan(lat: "Lattice", plan: "RushPlan") -> "RushPlan | None":
    """``plan`` (same composition, counts, spacing and boost) rebuilt from the current lattice ``lat``: exact purchase
    ticks from now. None when it no longer fits: a variant left the catalogue, the dispatch is incomplete with the
    cash and payouts now, the boost is not available in time, or its cost exceeds the lattice's spendable cash."""
    parts = _parts(lat, plan)
    if parts is None:
        return None
    comp, shares, sp_i, sp, mode = parts
    counts = [int(c) for _, c in plan.composition]
    for p in lat._build(comp, counts, shares, plan.fraction, plan.level - sp_i, [(sp_i, sp)], [mode]):
        if p.key == plan.key:
            return p
    return None


def plan_family(gd: "GameData", plan: "RushPlan") -> tuple[str, ...]:
    """The dataset bloon families (``trace.dataset_tables.family_of``) of a plan's sends, sorted."""
    from bloonsim.trace.dataset_tables import family_of

    out = set()
    for s in plan.sends:
        try:
            out.add(family_of(gd.send(s.bloonset).bloon))
        except KeyError:
            continue
    return tuple(sorted(out))


def order_threats(plans: Sequence["RushPlan"], gd: "GameData", p_rush: dict[str, float] | None) -> list["RushPlan"]:
    """Opponent plans most likely first: by the dataset prior ``p_rush`` of their most likely bloon family when
    given, else (and on ties) by cost, strongest first; the key breaks the last ties."""
    def k(p: "RushPlan") -> tuple:
        pr = max((p_rush.get(f, 0.0) for f in plan_family(gd, p)), default=0.0) if p_rush else 0.0
        return (-pr, -float(p.cost), p.key)

    return sorted(plans, key=k)


# ------------------------------------------------------------------------------------------------------------------
# fork parameters (shared by the loop, the player's thinks and the offline check)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class ForkParams:
    """How one tick's forks are built: the kill finder's and the vulnerability forker's keyword arguments, the
    threat forks' policy (a fork copy of the live policy: its armed set, memory and gate) and allowance."""

    me: int
    kill: dict[str, Any]
    vuln: dict[str, Any]
    allowance: int = 0
    policy: Any = None
    set_key: str = "none"
    gate: int = 0
    robust: bool = True
    set_spends: bool = False  # the armed set has a reaction that spends our cash (buy / sell_buy)
    #: start offsets a threat verdict is judged over (``vulnfinder`` "Start offsets"; (0,) = one start tick)
    offsets: tuple[int, ...] = (0,)

    def kill_finder(self, state: "MatchState", gd: "GameData", executor: Any = None) -> Any:
        from bloonsim.decision.killfinder import KillFinder

        kf = KillFinder(state, 1 - self.me, gd, executor=executor, **self.kill)
        kf.room = lambda forks, ticks: True  # a started task completes its verdict (one escalation)
        return kf

    def vuln_forker(self, state: "MatchState", gd: "GameData", executor: Any = None) -> Any:
        from bloonsim.decision.vulnfinder import VulnForker

        vf = VulnForker(state, self.me, gd, executor=executor, **self.vuln)
        vf.allowance = int(self.allowance)
        vf.room = lambda forks, ticks: True
        return vf


def kill_jobs_class(kf: Any, plan: "RushPlan", robust: bool) -> tuple[str, Any, Any]:
    """Fork ``plan`` on ``kf`` the way :func:`.killfinder.find_kill` judges one plan (no-reaction fork, then the
    fork with every available reaction when it kills). Returns (class, no-reaction record, reaction record)."""
    nr = kf.fork(kf.kill_job(plan))
    rx = None
    if nr.verdict == "kill" and robust and kf.reactions:
        for rs in kf.robust_sets():  # every robustness set must still kill (killfinder "Defender model")
            rx = kf.fork(kf.kill_job(plan, rs, leak_hint=nr.leak_tick))
            if rx.verdict != "kill":
                break
    return kill_class(nr, rx, robust and bool(kf.reactions)), nr, rx


def threat_job(vf: Any, plan: "RushPlan", params: ForkParams, offset: int = 0) -> Any:
    """The fork job of ``plan`` started ``offset`` ticks later under the armed set (``params``)."""
    from bloonsim.decision.vulnfinder import shift_plan

    return vf.vuln_job(shift_plan(plan, offset), params.policy.fork_copy() if params.policy is not None else None,
                       set_key=params.set_key, allowance=params.allowance)


def threat_job_class(vf: Any, plan: "RushPlan", params: ForkParams) -> tuple[str, Any]:
    """Fork ``plan`` the way :func:`.vulnfinder.find_vulnerabilities` judges it under one set: offset 0, then, if it
    held, every other start offset of ``params.offsets`` until one does not hold. Returns (verdict, the worst
    run's outcome: a failing offset, else the hold losing the most lives; ``offset`` / ``offsets`` set). A started
    task completes its verdict (every offset), as an escalation does."""
    from dataclasses import replace as _replace

    o = vf.fork(threat_job(vf, plan, params))
    if not o.held or not plan.sends or len(params.offsets) <= 1:
        return str(o.verdict), o
    worst, runs = o, [(0, o.verdict, o.lives_lost)]
    for k in params.offsets:
        if k <= 0:
            continue
        r = vf.fork(threat_job(vf, plan, params, k))
        r.offset = int(k)
        runs.append((int(k), r.verdict, r.lives_lost))
        if not r.held:
            worst = r
            break
        if r.lives_lost > worst.lives_lost:
            worst = r
    worst = _replace(worst, offsets=tuple(runs))
    return str(worst.verdict), worst


# ------------------------------------------------------------------------------------------------------------------
# the cache and the loop
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class Task:
    kind: str
    plan: "RushPlan"  # rebuilt for the current tick
    key: tuple
    why: str  # "head" | "kill-reval" | "kill-new" | "kill-stale" | "threat-new" | "threat-stale"


@dataclass(slots=True)
class TickRecord:
    """Per decision tick: the ages of the kill and threat heads (None: no valid verdict; -1: not applicable), the
    loop's forks / simulated ticks, the coverage of the kill lattice's top plans and of the opponent's plans."""

    tick: int
    round: int
    kill_age: int | None
    threat_age: int | None
    forks: int
    ticks: int
    kill_cov: float
    threat_cov: float
    event: bool = False
    drops: int = 0  # verdicts dropped by a hard change at this decision


@dataclass(slots=True)
class LoopState:
    """What one tick's task selection needs (built by the player from the Observation and the belief)."""

    now: int
    kill_ok: bool
    threat_ok: bool
    kill_plans: Sequence["RushPlan"] = ()  # the kill lattice, prior order (current tick)
    threat_plans: Sequence["RushPlan"] = ()  # the opponent's plans, most likely first (current tick)
    kill_lat: Any = None
    threat_lat: Any = None
    set_key: str = "none"
    gate: int = 0
    monotone: bool = True  # the armed set has no reaction that can hurt (a "none" hold stays a hold)
    opp_lives: int = 0
    #: the kill gate's known-failure memory (``killfinder.KillGate.known_fail``: plans a think or the loop forked
    #: without a robust kill against this opponent, and their subsets): new kill plans it names are not forked
    known_fail: Any = None
    kill_top: int = 24


class VerdictCache:
    """The cached verdicts of one player (module docstring). ``latency``: ticks from a loop fork's state to the tick
    its verdict may be used."""

    def __init__(self, gd: "GameData", *, buckets: Buckets | None = None, latency: int = 6,
                 wave_min_rbe: float = 0.0) -> None:
        self.gd = gd
        self.buckets = buckets or Buckets()
        self.latency = int(latency)
        #: a new opponent wave on our track is a hard change of the threat signature from this RBE (0: every wave)
        self.wave_min_rbe = float(wave_min_rbe)
        self.entries: dict[tuple[str, tuple], Verdict] = {}
        self.sigs: dict[str, Signature] = {}
        self.waves_seen = 0
        self._wave_obs = -1
        self._heads: Any = None  # reactions.IntervalHeads (M6: waves of unknown first tick), made at the first read
        self._last_head: "RushPlan | None" = None  # the plan of the last threat head (refilled first after a drop)
        self.pending_drops = 0  # drops by an invalidation earlier in the same decision (a think seeding first)
        self.last_kills: list[tuple[Any, str, int]] = []
        #: tasks selected per tick (the budget decides how many run; a few spare ones keep the forks busy)
        self.max_tasks = 6
        self.records: list[TickRecord] = []
        #: re-validations of a valid verdict: (age, kind, old verdict, new verdict, old lives, new lives)
        self.revals: list[tuple[int, str, str, str, int, int]] = []
        self.stats: dict[str, Any] = {"drops": {KILL: {}, THREAT: {}}, "unaffordable": {KILL: 0, THREAT: 0},
                                      "forks": 0, "ticks": 0, "tasks": {}, "think_kill": 0, "think_kill_new": 0,
                                      "think_threat_unsafe": 0, "think_hole_new": 0, "loop_kills": 0,
                                      "loop_holes": 0, "seeded": 0}
        self.last: dict[str, Any] = {}  # the last loop tick's (state, params, lattices): the offline check

    # ---- observation ----
    def observe(self, obs: "Observation") -> None:
        """Every observation: count the opponent waves seen on our track (``own_field_sends`` entries flagged new; a
        head of unknown first tick, an interval spawn modifier, counts once: ``reactions.IntervalHeads``, M6)."""
        if int(obs.tick) == self._wave_obs:
            return
        self._wave_obs = int(obs.tick)
        if self._heads is None:
            from bloonsim.decision.reactions import IntervalHeads

            self._heads = IntervalHeads(self.gd)
        for e in self._heads.entries(obs):
            if not e[5]:
                continue
            if self.wave_min_rbe > 0.0:
                from bloonsim.decision.reactions import send_rbe

                try:
                    if send_rbe(self.gd, e[1]) < self.wave_min_rbe:
                        continue
                except KeyError:
                    pass
            self.waves_seen += 1

    def invalidate(self, sigs: dict[str, Signature]) -> int:
        """Drop every verdict whose hard signature differs from the current one of its kind; counts the drops by the
        first changed field. Returns the number dropped."""
        self.sigs = dict(sigs)
        drop = []
        for k, v in self.entries.items():
            s = sigs.get(v.kind)
            if s is None:
                continue
            if not v.sig.matches(s, v.free):
                ch = v.sig.changed(s, v.free)
                why = ch[0] if ch else "?"
                d = self.stats["drops"][v.kind]
                d[why] = d.get(why, 0) + 1
                drop.append(k)
            elif v.prev is not None and not v.prev.sig.matches(s, v.prev.free):
                v.prev = None
        for k in drop:
            del self.entries[k]
        return len(drop)

    # ---- store ----
    @staticmethod
    def usable(v: Verdict | None, now: int | None) -> Verdict | None:
        """``v`` or the verdict it replaced, whichever is the latest usable at ``now`` (None: the latest, pending
        or not: what the loop knows)."""
        if now is None:
            return v
        while v is not None and v.ready > now:
            v = v.prev
        return v

    def put(self, v: Verdict) -> Verdict:
        """Store ``v`` unless a verdict of the same key computed on a later state is cached. A verdict that replaces
        a valid one of the same key counts as a re-validation (its old and new answers are recorded); the old one
        stays readable until ``v`` is usable."""
        k = (v.kind, v.key)
        old = self.entries.get(k)
        if old is not None:
            if old.tick > v.tick:
                return old
            if old.tick < v.tick and old.sig.matches(v.sig, old.free):
                self.revals.append((v.tick - old.tick, v.kind, old.verdict, v.verdict, old.lives, v.lives))
                v.revals = old.revals + 1
                v.first_tick = old.first_tick
                v.acted = old.acted and old.verdict == v.verdict
                if v.source == "loop":
                    v.source = "reval"
            if v.ready > old.ready:
                v.prev = old  # readable meanwhile
                if old.ready <= v.tick:
                    old.prev = None  # usable from now on: nothing older is needed
        self.entries[k] = v
        return v

    def mark_acted(self, v: Verdict) -> None:
        """An order was given on ``v``: neither it nor its re-validations with the same answer act again."""
        v.acted = True
        cur = self.entries.get((v.kind, v.key))
        while cur is not None:
            if cur.verdict == v.verdict:
                cur.acted = True
            cur = cur.prev

    def drop(self, kind: str, key: tuple, why: str = "unaffordable") -> None:
        if self.entries.pop((kind, key), None) is not None and why == "unaffordable":
            self.stats["unaffordable"][kind] += 1

    def get(self, kind: str, key: tuple, now: int | None = None) -> Verdict | None:
        return self.usable(self.entries.get((kind, key)), now)

    def valid(self, kind: str, now: int | None = None) -> list[Verdict]:
        """Valid verdicts of ``kind`` (``now``: the latest usable at ``now`` of each key), in insertion order."""
        out = []
        for v in self.entries.values():
            if v.kind == kind:
                u = self.usable(v, now)
                if u is not None:
                    out.append(u)
        return out

    # ---- the current verdicts ----
    def threat_key(self, plan_key: str, set_key: str, gate: int) -> tuple:
        return (plan_key, set_key, int(gate))

    def threat_for(self, plan_key: str, set_key: str, gate: int, monotone: bool, now: int | None = None
                   ) -> Verdict | None:
        """The verdict of an opponent plan under the armed set: its own, else (a monotone set) a hold without
        reactions under the same gate."""
        v = self.get(THREAT, self.threat_key(plan_key, set_key, gate), now)
        if v is not None:
            return v
        if monotone and set_key != "none":
            w = self.get(THREAT, self.threat_key(plan_key, "none", gate), now)
            if w is not None and w.verdict == "held":
                return w
        return None

    def threats_under(self, set_key: str, gate: int, monotone: bool, now: int | None = None) -> list[Verdict]:
        seen: dict[str, Verdict | None] = {}
        for v in self.entries.values():
            if v.kind != THREAT or v.plan_key in seen:
                continue
            seen[v.plan_key] = self.threat_for(v.plan_key, set_key, gate, monotone, now)
        return [w for w in seen.values() if w is not None]

    def threat_head(self, set_key: str, gate: int, monotone: bool, now: int | None = None) -> Verdict | None:
        """The threat verdict the player reads: among the valid verdicts under the armed set, those of the worst
        class (dead, broken, error, unresolved, held: the vulnerability finder's rank), and of these the most
        recently computed (then the most severe). Its class is the answer ("the armed set holds every judged plan" or
        not); the loop re-validates it every tick, so it stays fresh while the class does not change (the finer
        order inside a class, lives lost, would make the head jump between plans of the same class and age)."""
        vs = self.threats_under(set_key, gate, monotone, now)
        if not vs:
            return None
        worst = min(THREAT_RANK.get(v.verdict, 9) for v in vs)
        cls = [v for v in vs if THREAT_RANK.get(v.verdict, 9) == worst]
        return min(cls, key=lambda v: (-v.tick, threat_severity(v)))

    def threat_status(self, plan_keys: Iterable[str], set_key: str, gate: int, monotone: bool,
                      now: int | None = None) -> str:
        """The cache's answer for the opponent plans ``plan_keys`` under the armed set, with the vulnerability
        finder's semantics (B1, REVIEW_CORRECTNESS_2026-10-19): "unsafe" when a valid verdict fails, "safe" only when
        **every** plan has a valid held verdict, else "unresolved" (a plan without a verdict, e.g. one an exhausted
        think never forked, is never read as held). A "held" ``threat_head`` alone is not "safe"."""
        keys = list(plan_keys)
        vs = [self.threat_for(k, set_key, gate, monotone, now) for k in keys]
        if any(v is not None and v.verdict != "held" for v in vs):
            return "unsafe"
        return "safe" if keys and all(v is not None for v in vs) else "unresolved"

    def kill_head(self, now: int | None = None) -> Verdict | None:
        """The cheapest valid robust kill, else fragile, else unchecked kill; else the most recently computed kill
        verdict (the latest evidence that there is none)."""
        vs = self.valid(KILL, now)
        if not vs:
            return None
        for cls in KILLS:
            ks = [v for v in vs if v.verdict == cls]
            if ks:
                return min(ks, key=lambda v: (float(v.plan.cost), v.plan_key))
        return max(vs, key=lambda v: (v.tick, v.plan_key))

    def robust_kill(self, now: int | None = None) -> Verdict | None:
        h = self.kill_head(now)
        return h if h is not None and h.verdict == "robust" else None

    # ---- the loop ----
    def select_tasks(self, st: LoopState) -> list[Task]:
        """The tick's tasks in priority order (module docstring); each plan already rebuilt for ``st.now``. Plans
        that no longer fit are dropped from the cache on the way."""
        out: list[Task] = []
        now = st.now
        taken: set[tuple] = set()
        self.sweep(st)

        def threat_task(v_plan: "RushPlan", why: str) -> bool:
            key = self.threat_key(v_plan.key, st.set_key, st.gate)
            if (THREAT, key) in taken:
                return False
            p = replan(st.threat_lat, v_plan) if st.threat_lat is not None else None
            if p is None:
                for k in [key, self.threat_key(v_plan.key, "none", st.gate)]:
                    self.drop(THREAT, k)
                return False
            taken.add((THREAT, key))
            out.append(Task(THREAT, p, key, why))
            return True

        # (1) the threat head under the armed set (after a hard change dropped it: its plan again, from now)
        if st.threat_ok:
            for _ in range(4):  # a head that no longer fits is dropped: the next one
                head = self.threat_head(st.set_key, st.gate, st.monotone)
                if head is None:
                    if self._last_head is not None:
                        threat_task(self._last_head, "head-refill")
                    break
                if threat_task(head.plan, "head"):
                    self._last_head = head.plan
                    break
        def kill_task(plan: "RushPlan", why: str) -> bool:
            key = (plan.key,)
            if (KILL, key) in taken:
                return False
            p = replan(st.kill_lat, plan) if st.kill_lat is not None else None
            if p is None:
                self.drop(KILL, key)
                return False
            taken.add((KILL, key))
            out.append(Task(KILL, p, key, why))
            return True

        # the remaining tasks in priority order, generated lazily (each one rebuilt only when it is reached)
        def kill_cands(kv: list[Verdict]) -> Iterable[tuple[str, "RushPlan", str]]:
            """The kill tasks in order: an actionable kill (robust, or not yet re-checked: re-validated every tick
            until it is sent), the lattice's first ``kill_top`` plans in prior order not known to fail (the kill
            gate's memory) and not cached, the stalest kill verdict (a fragile kill is not actionable: it is in
            this round-robin like a failure; the lattice's top plans first among equal ages), and with no kill
            verdict cached at all (a hard change dropped what the kill gate still remembers as failures) the gate's
            known failures in prior order, so the kill question keeps a fresh answer."""
            for v in sorted((v for v in kv if v.verdict in ("robust", "kill")),
                            key=lambda v: (KILLS.index(v.verdict), float(v.plan.cost), v.plan_key)):
                yield KILL, v.plan, "kill-reval"
            have = {v.plan_key for v in kv}
            # the first ``kill_top`` plans not known to fail (only those are read: the scan stops there)
            fresh: list["RushPlan"] = []
            for p in st.kill_plans:
                if len(fresh) >= max(1, st.kill_top):
                    break
                if not (st.known_fail is not None and st.known_fail(p)):
                    fresh.append(p)
            for p in fresh:
                if p.key not in have:
                    yield KILL, p, "kill-new"
            top = {p.key for p in st.kill_plans[: max(1, st.kill_top)]}
            for v in sorted((v for v in kv if v.verdict not in ("robust", "kill")),
                            key=lambda v: (v.tick, v.plan_key not in top, v.plan_key)):
                yield KILL, v.plan, "kill-stale"
            if not kv:
                for p in st.kill_plans[: max(1, st.kill_top)]:
                    yield KILL, p, "kill-known"

        # the remaining tasks in priority order, generated lazily (each one rebuilt only when it is reached)
        def rest() -> Iterable[tuple[str, "RushPlan", str]]:
            kv = self.valid(KILL) if st.kill_ok else []
            under = self.threats_under(st.set_key, st.gate, st.monotone) if st.threat_ok else []
            # (2) one kill task every tick while the kill question is open (its answer stays one decision old)
            kc = iter(kill_cands(kv)) if st.kill_ok else iter(())
            for item in kc:
                yield item
                if (KILL, (item[1].key,)) in taken:
                    break
            # (3) unverified opponent plans, most likely first
            if st.threat_ok:
                have_t = {v.plan_key for v in under}
                for p in st.threat_plans:
                    if p.key not in have_t:
                        yield THREAT, p, "threat-new"
            # (4) under a failing class (a hole), the class's other plans, oldest first (the answer stays fresh when
            # the head's re-validation leaves the class)
            worst = min((THREAT_RANK.get(v.verdict, 9) for v in under), default=9)
            if worst < THREAT_RANK["held"]:
                for v in sorted((v for v in under if THREAT_RANK.get(v.verdict, 9) == worst),
                                key=lambda v: (v.tick, v.plan_key)):
                    yield THREAT, v.plan, "threat-class"
            # (5) the stalest verdict of either kind (round-robin by age; the kill lattice's top plans first among
            # equal ages), then whatever kill task is left
            top = {p.key for p in st.kill_plans[: max(1, st.kill_top)]}
            stale = [(v.tick, 0 if v.plan_key in top else 1, KILL, v.plan_key, v.plan) for v in kv
                     if v.verdict not in ("robust", "kill")]
            stale += [(v.tick, 0, THREAT, v.plan_key, v.plan) for v in under]
            for _t, _o, kind, _k, plan in sorted(stale, key=lambda x: x[:4]):
                yield kind, plan, ("kill-stale" if kind == KILL else "threat-stale")
            yield from kc

        for kind, plan, why in rest():
            if len(out) >= self.max_tasks:
                break
            if kind == KILL:
                kill_task(plan, why)
            else:
                threat_task(plan, why)
        return out

    def sweep(self, st: LoopState) -> int:
        """Drop the verdicts whose plan no longer fits the current lattice (our cash for kills, the opponent's cash
        estimate for threats: :func:`fits`), so the player never reads a verdict on a plan that cannot be sent. (A
        stricter rule, dropping a verdict whose plan rebuilt now has another relative schedule, was measured on the B3
        boards: it dropped 70-111 threat verdicts per board, cut the threat head's coverage to 51-70 % and removed
        none of the cached-vs-fresh mismatches; DESIGN "Verdict cache and the anytime loop".)"""
        n = 0
        for (kind, key), v in list(self.entries.items()):
            lat = st.kill_lat if kind == KILL else st.threat_lat
            if lat is None:
                continue
            if not fits(lat, v.plan):
                self.drop(kind, key)
                n += 1
        return n

    def run_tasks(self, tasks: Sequence[Task], *, state: "MatchState", params: ForkParams, sigs: dict[str, Signature],
                  max_forks: int, max_ticks: int | None, executor: Any = None) -> tuple[int, int]:
        """Run ``tasks`` in order while the budget has room (a started task completes its verdict) and store the
        verdicts (usable ``latency`` ticks later). Forks go through the executor's sessions, all of a tick's first
        jobs prefetched together, consumed in task order. Returns (forks, simulated ticks) consumed; the kill
        verdicts of the tick are in :attr:`last_kills` (plan, verdict class, lives taken: the kill gate records the
        failures)."""
        self.last_kills: list[tuple[Any, str, int]] = []
        if not tasks:
            return 0, 0
        gd = self.gd
        now = int(state.tick)
        kf = params.kill_finder(state, gd, executor) if any(t.kind == KILL for t in tasks) else None
        vf = params.vuln_forker(state, gd, executor) if any(t.kind == THREAT for t in tasks) else None
        finders = [f for f in (kf, vf) if f is not None]

        def spent() -> tuple[int, int]:
            return sum(f.forks for f in finders), sum(f.ticks for f in finders)

        try:
            if kf is not None:
                kf.followups = (lambda job, rec: [kf.kill_job(job.plan, rs, leak_hint=rec.leak_tick)
                                                  for rs in kf.robust_sets()]
                                if (not job.reactions and rec.verdict == "kill" and params.robust and kf.reactions)
                                else [])
                kf.prefetch([kf.kill_job(t.plan) for t in tasks[:max_forks] if t.kind == KILL])
            if vf is not None:
                firsts = {t.plan.key: t.plan for t in tasks if t.kind == THREAT and t.plan.sends}

                def vfollow(job: Any, rec: Any) -> list[Any]:  # a hold at offset 0: its other start offsets next
                    p0 = firsts.get(job.plan.key) if job.plan is not None else None
                    if (p0 is None or not rec.held or job.escalation or len(params.offsets) <= 1
                            or job.plan.purchase_ticks != p0.purchase_ticks):
                        return []
                    return [threat_job(vf, p0, params, k) for k in params.offsets if k > 0]

                vf.followups = vfollow
                vf.prefetch([threat_job(vf, t.plan, params) for t in tasks[:max_forks] if t.kind == THREAT])
            for t in tasks:
                f, k = spent()
                if f >= max_forks or (max_ticks is not None and k >= max_ticks):
                    break
                n = self.stats["tasks"]
                n[t.why] = n.get(t.why, 0) + 1
                if t.kind == KILL:
                    cls, nr, rx = kill_jobs_class(kf, t.plan, params.robust)
                    self.last_kills.append((t.plan, cls, int(nr.lives_taken)))
                    note = nr.escalated or ""
                    self.put(Verdict(KILL, t.key, t.plan, cls, now, now + self.latency, sigs[KILL],
                                     lives=int(nr.lives_taken), leak_tick=nr.leak_tick, first_tick=now, note=note,
                                     free=free_fields(KILL, cls)))
                else:
                    cls, o = threat_job_class(vf, t.plan, params)
                    self.put(Verdict(THREAT, t.key, t.plan, cls, now, now + self.latency, sigs[THREAT],
                                     lives=int(o.lives_lost), leak_tick=o.leak_tick, first_tick=now,
                                     note=o.escalated or "", free=free_fields(THREAT, cls, params.set_spends)))
        finally:
            for fnd in finders:
                fnd.close()
        f, k = spent()
        self.stats["forks"] += f
        self.stats["ticks"] += k
        return f, k

    def apply_staged(self, staging: "StagingCache") -> int:
        """A deferred anytime-loop tick's results (``think_mode="deferred"``; branch ``live-async``): its verdicts
        stored in the order the tick computed them (``put`` on the cache as it stands now), its task / fork / tick
        counts added, its kill verdicts as :attr:`last_kills`. Returns how many verdicts."""
        for v in staging.staged:
            self.put(v)
        n = self.stats["tasks"]
        for k, c in staging.stats["tasks"].items():
            n[k] = n.get(k, 0) + c
        self.stats["forks"] += int(staging.stats["forks"])
        self.stats["ticks"] += int(staging.stats["ticks"])
        self.last_kills = list(staging.last_kills)
        return len(staging.staged)

    # ---- seeding from the full thinks ----
    def seed_kill(self, res: Any, *, sig: Signature, tick: int, ready: int) -> int:
        """Store the verdicts of a kill think (``killfinder.KillResult``); returns how many."""
        n = 0
        for v in res.evaluated:
            if v.verdict not in ("kill", "held", "unresolved", "error"):
                continue
            cls = v.verdict
            if v.verdict == "kill":
                cls = "robust" if v.robust else ("fragile" if v.robust is False else "kill")
            self.put(Verdict(KILL, (v.plan.key,), v.plan, cls, int(tick), int(ready), sig, lives=int(v.lives_taken),
                             leak_tick=v.leak_tick, source="think", first_tick=int(tick), acted=True,
                             free=free_fields(KILL, cls)))
            n += 1
        self.stats["seeded"] += n
        return n

    def seed_threat(self, rep: Any, *, sig: Signature, tick: int, ready: int) -> int:
        """Store the forked verdicts of a threat think (``vulnfinder.VulnReport``): every plan's no-reaction fork and
        its fork under the armed set; plans whose verdict was inferred and the event's field plan are skipped."""
        n = 0
        gate = int(round(float(rep.gate_rbe)))
        armed_key = rep.armed_key
        spends = any(r.kind in CASH_REACTIONS for r in rep.armed)
        for v in rep.vulns:
            if v.plan.spacing == "seen":
                continue
            for o in (v.base, v.outcome):
                if o is None or o.verdict == "pending" or o.set_key not in ("none", armed_key):
                    continue
                if not getattr(o, "complete", True):  # held at offset 0, start offsets unforked: no verdict yet
                    continue
                key = self.threat_key(v.plan.key, o.set_key, gate)
                self.put(Verdict(THREAT, key, v.plan, str(o.verdict), int(tick), int(ready), sig,
                                 lives=int(o.lives_lost), leak_tick=o.leak_tick, source="think",
                                 first_tick=int(tick), acted=True,
                                 free=free_fields(THREAT, str(o.verdict), spends and o.set_key == armed_key)))
                n += 1
        self.stats["seeded"] += n
        return n

    # ---- measurement ----
    def coverage(self, st: LoopState) -> tuple[float, float]:
        """Fractions of the kill lattice's top ``kill_top`` plans and of the opponent's plans with a valid verdict
        (threats: under the armed set) usable now."""
        kc = tc = 0.0
        if st.kill_ok and st.kill_plans:
            top = list(st.kill_plans[: max(1, st.kill_top)])
            have = {v.plan_key for v in self.valid(KILL, st.now)}
            kc = sum(1 for p in top if p.key in have) / len(top)
        if st.threat_ok and st.threat_plans:
            tc = sum(1 for p in st.threat_plans
                     if self.threat_for(p.key, st.set_key, st.gate, st.monotone, st.now) is not None
                     ) / len(st.threat_plans)
        return kc, tc


class StagingCache:
    """The anytime loop's cache for a deferred tick (``think_mode="deferred"``; branch ``live-async``,
    ``docs/live/G3_PLAN_2026-10-21.md`` §3.1). :meth:`VerdictCache.run_tasks` (the same function, bound here) reads
    from its cache only ``gd``, ``latency`` and, inside ``put``, the entry a new verdict replaces: so the snapshot of
    the entries the run reads is empty, ``put`` buffers every verdict in :attr:`staged`, the statistics start at zero
    and the think thread never touches the player's cache. :meth:`VerdictCache.apply_staged` replays the tick at its
    ready act."""

    def __init__(self, vc: VerdictCache) -> None:
        self.gd = vc.gd
        self.latency = int(vc.latency)
        self.stats: dict[str, Any] = {"tasks": {}, "forks": 0, "ticks": 0}
        self.staged: list[Verdict] = []
        self.last_kills: list[tuple[Any, str, int]] = []

    def put(self, v: Verdict) -> Verdict:
        self.staged.append(v)
        return v

    run_tasks = VerdictCache.run_tasks


# ------------------------------------------------------------------------------------------------------------------
# the offline check: a cached verdict against a fresh fork from the same tick's state
# ------------------------------------------------------------------------------------------------------------------

def fresh_verdict(v: Verdict, state: "MatchState", params: ForkParams, lat: "Lattice", gd: "GameData"
                  ) -> tuple[str, int] | None:
    """The verdict a full fork from ``state`` gives ``v``'s plan (rebuilt from ``lat``, the lattice of that state),
    in-process with the same fork parameters: (verdict, lives). None when the plan no longer fits."""
    from bloonsim.decision.forkpool import InProcessExecutor

    p = replan(lat, v.plan)
    if p is None:
        return None
    ex = InProcessExecutor()
    if v.kind == KILL:
        kf = params.kill_finder(state, gd, ex)
        cls, nr, _ = kill_jobs_class(kf, p, params.robust)
        return cls, int(nr.lives_taken)
    vf = params.vuln_forker(state, gd, ex)
    cls, o = threat_job_class(vf, p, params)
    return cls, int(o.lives_lost)


def age_summary(records: Sequence[TickRecord], warmup_tick: int = 0, limit: int = 6) -> dict[str, Any]:
    """Coverage of the per-tick records after ``warmup_tick``: the share of ticks (where the kind applies) whose head
    verdict is valid and at most ``limit`` ticks old, age quantiles, forks per tick."""
    rs = [r for r in records if r.tick >= warmup_tick]

    def part(attr: str) -> dict[str, Any]:
        ages = [getattr(r, attr) for r in rs]
        app = [a for a in ages if a != -1]
        ok = [a for a in app if a is not None and a <= limit]
        known = sorted(a for a in app if a is not None)
        miss = [r for r in rs if getattr(r, attr) != -1 and (getattr(r, attr) is None or getattr(r, attr) > limit)]

        def q(f: float) -> int | None:
            return known[min(len(known) - 1, int(f * len(known)))] if known else None

        return {"ticks": len(app), "na": len(ages) - len(app), "valid": len(known),
                "within_limit": round(len(ok) / len(app), 4) if app else None,
                "age_p50": q(0.5), "age_p90": q(0.9), "age_p99": q(0.99), "age_max": known[-1] if known else None,
                # misses: on a decision whose hard change dropped verdicts (no verdict of the new state can be usable
                # before the latency), on a rush event's decision (no loop forks), the rest (budget, coverage)
                "miss_hard_change": sum(1 for r in miss if r.drops > 0 and not r.event),
                "miss_event": sum(1 for r in miss if r.event),
                "miss_other": sum(1 for r in miss if r.drops == 0 and not r.event)}

    forks = sorted(r.forks for r in rs)
    return {"ticks": len(rs), "limit": limit, "kill": part("kill_age"), "threat": part("threat_age"),
            "forks_per_tick_mean": round(sum(forks) / len(forks), 3) if forks else 0.0,
            "forks_per_tick_max": forks[-1] if forks else 0,
            "sim_ticks_per_tick_mean": round(sum(r.ticks for r in rs) / len(rs), 1) if rs else 0.0,
            "kill_cov_mean": round(sum(r.kill_cov for r in rs) / len(rs), 4) if rs else 0.0,
            "threat_cov_mean": round(sum(r.threat_cov for r in rs) / len(rs), 4) if rs else 0.0}


__all__ = ["Buckets", "ForkParams", "KILL", "LoopState", "Signature", "StagingCache", "THREAT", "Task", "TickRecord",
           "Verdict",
           "VerdictCache", "age_summary", "board_key", "fresh_verdict", "kill_class", "kill_signature",
           "log_bucket", "order_threats", "plan_family", "policy_key", "powers_key", "replan", "threat_signature"]
