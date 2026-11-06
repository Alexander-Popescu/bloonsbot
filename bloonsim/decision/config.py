"""SearchPlayer tunables and presets.

Every number here is a decision-layer parameter, not game behaviour; game numbers come from ``GameData``. Two classes
(``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §1.3; branch ``act-behaviour``):

* **compute**: work budgets, periods, caps, horizons, the fork executor, the vote size (``rng_samples``), the trace
  caps. Calibrated, never learned. Work budgets are counted in fork rollouts and simulated ticks, never in wall
  time, so a decision depends only on the state and the configuration (reproducible); the wall-clock latency of a
  think on the worker pool is measured by :mod:`bloonsim.decision.latency`.
* **behaviour**: what to do given the verdicts (the spend arbitration scalars ``kill_save_payouts`` /
  ``kill_curve_plans`` / ``fix_*`` / ``defence_order_s`` / ``kill_order_s`` / ``kill_pending_reserve``, the early
  defence and counter-rush rules, ``kill_defender_delay_q``, the ``react_*`` gates and trigger, the leak tolerance
  table). These fields are **pass-through aliases** of the behaviour file ``decision/behaviours/<behaviour>.json``
  (:mod:`bloonsim.decision.behaviour`, ``ALIASES``): the player loads ``behaviour`` and overlays every alias field
  whose value differs from the dataclass default (so ``preset("default,kill_save_payouts=0")`` and ``--ablate``
  keep working), and reads the result back into these fields. The behaviour is the learnable, versioned part; its
  hash is stamped in every decision record. ``preset("default,b:plan_prior.speed_w=0.5")`` overrides a behaviour
  parameter that has no alias.

The opponent model (``decision/bounds.json`` presets + fit) and the exact semantics (engine, verdict rules, gates) are
neither.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class SearchConfig:
    name: str = "default"
    #: the player's base config: "none" (``lines.BOT_BASE``) = the decision player's own mechanics
    #: (``decision/bot_base.json``: no build order, no scheduled rush; owner 2026-11-05 "only the newest strategy
    #: should ever work", spec §5 (f)). An opponent built on this class (the best-response rusher, the exploiters)
    #: names its opponent script here (``"meta"``: ``bloonsim/eval/opponents/meta.json``); scheduled rushes are
    #: never played (kills are the kill finder's)
    base: str = "none"
    #: the behaviour file (``decision/behaviours/<name>.json``, or a path; :mod:`bloonsim.decision.behaviour`): the
    #: versioned parameter vector of the behaviour-class fields below and of the hooks (plan prior, reaction prices,
    #: eco choice, placement ...). "default" = today's decisions exactly
    behaviour: str = "default"
    #: ``preset("default,b:<param>=<value>")`` overrides of behaviour parameters without an alias field
    behaviour_overrides: tuple[tuple[str, str], ...] = ()
    #: think results are applied this many ticks after the think started (virtual latency of the async search).
    #: 84 ticks = 1.4 s: the live p95 of a periodic think's result on the real-time replays (8 workers, no game
    #: running; ``docs/live/results/g3_w1w2_2026-10-22.md`` §3: 30 modelled + 48-54 late at p95; was 30 until
    #: 2026-10-22, which the harness could not deliver live)
    latency_ticks: int = 84
    #: forks remove the towers of the field not under test (2.4x faster forks, measured; see executor.Rollout.strip).
    #: Off by default: the win rates in docs/decision/DESIGN.md were measured without it.
    strip_other: bool = False

    # ---- defence: does our board hold what the opponent can afford? ----
    defence: bool = True
    threat_from_round: int = 2
    threat_period_s: float = 4.0  # re-check at most this often
    threat_skip_max: int = 3  # a safe check is repeated only when its inputs changed, or after this many periods
    threat_horizon_s: float = 6.0  # rushes the opponent can buy within this many seconds
    #: minimum seconds simulated after the last send spawned; the fork runs longer when the rush's slowest bloon
    #: (children included) needs longer to cross our sent route (analysis.coverage.rush_tail_s)
    threat_sim_s: float = 15.0
    #: the checkpoint schedule's tolerance without a vulnerability-finder judge (checkpoints.reserve_schedule)
    threat_tolerance_frac: float = 0.30
    threat_tolerance_max: int = 1000
    fix_candidates: int = 7  # defence purchases tried per think (x fix_threats forks: one pool batch)
    #: steps of the base plan are bought anyway later: rank them at this fraction of their cost
    fix_plan_discount: float = 0.5
    fix_threats: int = 2  # against the worst failing threats
    fix_max_plan_steps: int = 3  # base-plan prefixes (1..n next defence steps) among the candidates
    fix_cash_payouts: int = 2  # candidates may cost up to cash + this many income payouts
    defence_order_s: float = 20.0  # a fix need not bought this long after its deadline expires
    #: the spend decision buys a fix need this many ticks before its ``needed_by`` tick (the failing plan's first
    #: purchase, a checkpoint's deadline): the reaction / placement latency; until then its cost is held
    fix_lead_ticks: int = 12
    #: spend decision records kept in SearchPlayer.spend_trace
    spend_trace_max: int = 4000
    #: opponent cash upper bound = estimate x (1 + margin) + abs (covers unseen sends' timing, farms, discounts);
    #: used by the worst_case cash bound and by the kill finder's defender (always: I4, belief.build_belief "kill")
    opp_cash_margin: float = 0.10
    opp_cash_abs: float = 100.0
    #: the opponent cash model preset (decision/bounds.py, bounds.json; DESIGN.md "Opponent cash model"): the cash
    #: the vulnerability finder's opponent plans and the checkpoint schedule use (the kill finder's defender takes
    #: the upper bound whatever the preset: the estimate is the optimistic side for a kill, REVIEW_CORRECTNESS I4).
    #: "lenient" = a reasonable estimate with named slack (the bot reacts to a rush in real time);
    #: "worst_case" = the belief's upper bound x (1 + opp_cash_margin) + opp_cash_abs (before 2026-10-19);
    #: "exact_now" = the belief's upper bound now, no margin
    cash_bound: str = "lenient"

    # ---- attack: is there a lethal rush we can afford now? ----
    attack: bool = True
    kill_from_round: int = 2
    kill_period_s: float = 3.0
    kill_horizon_s: float = 2.0  # rushes we can buy within this many seconds (cash now + at most one payout)
    kill_sim_s: float = 30.0  # minimum, as threat_sim_s (a BFB needs ~80 s to cross Park's sent route)
    kill_min_cash: float = 300.0  # the kill think's cash gate with kill_gate="cash" (and the verdict loop's)
    #: when a due kill think runs (kill finder only; DESIGN.md "Kill gate"): "cheapest" (default since 2026-10-19:
    #: whenever our cash, plus the eco towers' sell value and the payouts up to the next one, reaches the cheapest
    #: plan of the rush lattice not already known to fail against this opponent board; the last thinks' "not a kill"
    #: verdicts are reused until the opponent's board, lives, powers, cash bound bucket or the round change),
    #: "cash" (``kill_min_cash`` and the skip signature: the rule before)
    kill_gate: str = "cheapest"
    #: a robust kill that needs cash we will have by the next payout becomes a ``kill_pending``: eco keeps its cost
    #: back (capped like the checkpoint reserve, ``bounds.json`` ``reserve_cap_*``) and the kill is sent when the
    #: cash is there; dropped when the opponent board changes or after the payout + ``kill_order_s``
    kill_pending_reserve: bool = True
    kill_order_s: float = 15.0
    #: the kill curve and save-for-kill (DESIGN.md "The spend decision"): when nothing our cash affords now is a
    #: robust kill, the plans affordable only after 1 .. N more payouts are forked (cheapest first, at most
    #: ``kill_curve_plans`` plans and ``kill_curve_forks`` forks per curve think); a robust one is held for (no eco,
    #: no line step from that cash) while the vulnerability report says we survive the hold. 0 = off
    kill_save_payouts: int = 2
    kill_curve_forks: int = 4
    kill_curve_plans: int = 6

    # ---- kill finder (decision/killfinder.py, DESIGN.md "Kill finder"): the kill check ----
    #: True: the rush lattice + exact kill finder (native forks, defender reactions); False: no kill thinks
    kill_finder: bool = True
    kill_finder_forks: int = 24  # forks per kill think (budget; never wall time)
    #: simulated ticks per kill think (0 = no tick budget): 60000 ticks = 1000 s of forks, ~1-2 s of one core
    #: (DESIGN.md "Kill finder" budget policy)
    kill_finder_ticks: int = 60000
    kill_finder_plans: int = 256  # lattice size after the prior ordering
    kill_finder_refine: int = 6  # forks spent refining the first robust kill downwards
    kill_finder_spacings: str = "allout,spaced:2"
    #: "income" (2026-10-19, dec-fixes): the defender spends its cash and income on upgrades while the rush crosses
    kill_finder_reactions: str = "tower_boost,red_hot_spikes,sell_buy,income"
    #: the defender model (DESIGN.md "Defender model"): the ``income`` reaction also places the cheapest useful
    #: tower of their loadout at the best free book / coverage spot; between its options (cheap upgrades, the
    #: dearest affordable upgrades, a placement) the defender chooses by a lookahead of one sub-fork per option, at
    #: most this many sub-forks per reaction fork (counted in the think's fork budget; later choices take the
    #: cheaper option). 3 = one choice among three options (DIAG_BR fix 4: one big upgrade held a "robust" kill)
    kill_defender_places: bool = True
    kill_defender_forks: int = 3
    #: the defender's reaction delay: this quantile of the replay dataset's reaction delay
    #: (``OpponentPriors.reaction_delay``; without a dataset the hand-set p10 72 ticks / median 297): a kill is
    #: robust only against the fastest plausible defender (0.1 = p10, 1.2 s). < 0: react at the first spawn
    kill_defender_delay_q: float = 0.1
    kill_finder_robust: bool = True  # a kill must survive the reactions
    kill_finder_margin: float = 0.0  # the defender's lives x (1 + margin) in the forks
    kill_finder_prune: float = 0.25  # subset-of-a-failure pruning margin (< 0: off)
    kill_finder_assume_ready: bool = False  # the opponent's powers ready whatever the tracker says
    kill_finder_pairs: int = 8  # two-variant compositions in the lattice
    kill_trace_max: int = 4000  # evaluated-plan records kept in SearchPlayer.kill_trace

    # ---- belief and checkpoints (decision/belief.py, decision/checkpoints.py, DESIGN.md "Belief and checkpoints") --
    #: "interval": OpponentBelief (true cash / income intervals from the Observation, send inference from the
    #: bloons on our track); "ledger": the old OpponentModel (sends from Observation.own_field_sends)
    belief: str = "interval"
    #: belief noise (compute; decision/noise.py, docs/training/NOISE.md): the opponent's cash / income in every
    #: scrubbed fork clone x (1 + u), u ~ U[-s, s] per component, keyed by (match seed, tick, side, consumer);
    #: e.g. "cash:0.1+income:0.05" ("+" inside a preset string). "" = off (byte-equal). Robustness training and B5
    #: robustness runs only, never a champion's play preset
    belief_noise: str = ""
    #: eco keeps the checkpoint reserve R(t) and the plan steps a checkpoint needs are bought by its deadline
    checkpoint_reserve: bool = False
    checkpoint_period_s: float = 10.0  # re-evaluate the checkpoints at most this often (forks)
    checkpoint_horizon_rounds: int = 6
    checkpoint_max: int = 2  # checkpoints evaluated with forks per think
    checkpoint_plan_steps: int = 6  # base-plan defence steps offered to the checkpoint evaluation

    # ---- vulnerability finder and reactions (decision/vulnfinder.py, decision/reactions.py; DESIGN.md
    # "Vulnerability finder and reactions"): the threat check when on ----
    #: True: the opponent's rush lattice judged by native forks against our board with our reaction policy (the
    #: one the live player runs); False: no threat thinks and no reaction policy (no powers: the scripted
    #: reflexes are not the decision player's; ScriptedBasePlayer keeps them)
    vuln_finder: bool = True
    vuln_forks: int = 24  # forks per threat think (budget; never wall time)
    vuln_ticks: int = 60000  # simulated ticks per threat think (0 = no tick budget)
    vuln_plans: int = 12  # opponent plans (lattice, prior order) per think
    vuln_variants: int = 6
    vuln_pairs: int = 4
    vuln_spacings: str = "allout"
    vuln_reaction_pairs: int = 3  # two-reaction sets tried per plan after the singles
    #: start offsets (ticks after the plan's own schedule) an opponent plan must hold at (DESIGN.md "Start
    #: offsets"; the opponent chooses when a rush starts): 6 = the decision cadence, 18 / 36 = the measured start-tick
    #: sensitivity range. Offset forks run only after the offset-0 fork held; "0" = one start tick (the rule before)
    threat_start_offsets: str = "0,6,18,36"
    #: the threat think's budgets (``vuln_forks`` / ``vuln_ticks``, ``checkpoint_vuln_forks``) x this when the offsets
    #: go beyond 0: a held plan costs one more fork per offset, so 24 forks left 9 of 12 plans unjudged on the B3
    #: boards and the counter-rush survive check never completed (DESIGN.md "Start offsets"); 1 = the same budget
    threat_offset_budget: float = 2.5
    #: a rush is held if we lose at most this fraction of our lives (plus the no-rush baseline's natural leaks);
    #: only when ``leak_tolerance_lives`` is empty
    vuln_tolerance_frac: float = 0.10
    #: lives a rush may cost and still count as held, by round bucket ``"from_round:lives,..."`` (plus the no-rush
    #: baseline's natural leaks; capped by our lives - 1 and ``threat_tolerance_max``). User, 2026-10-19: "it's ok to
    #: leak some bloons early game to set up better later": generous before round 10, a few lives from 13, none
    #: from 22. The cheapest reaction set that keeps the loss within it is armed, and no defence is bought for a
    #: loss within it (logged as ``accept-leak``). None (default) = the table of ``decision/bounds.json``
    #: (``leak_tolerance.lives``, the single source: the planner's judge reads the same one, DESIGN.md §9.3); a
    #: string overrides it (tuning runs, tests); ``""`` = ``vuln_tolerance_frac`` (the rule before 2026-10-19)
    leak_tolerance_lives: str | None = None
    vuln_fix_forks: int = 14  # forks of the defence-purchase search after a failing think
    vuln_trace_max: int = 4000  # fork records kept in SearchPlayer.vuln_trace
    #: seconds from the trigger (the decision that sees the rush) to the armed actions. 0 (2026-10-19, real-time
    #: reaction): the armed set fires on the decision that sees the wave; perception and actuation latency are the
    #: runner's reaction delay (``react_stamp_ticks``) and the live layer's (Phase E), not a policy pause. The forks
    #: model the same value (one policy), so the B3 identity holds at any delay.
    react_delay_s: float = 0.0
    react_min_rbe: float = 60.0  # RBE of opponent sends started on our field within react_window_s = a rush
    react_window_s: float = 8.0
    react_on_leak: bool = True
    react_kinds: str = "powers,sell_buy,buys,targeting,abilities"
    #: armed when no evaluated rush needs a reaction (insurance against what the belief missed; a power reaction
    #: cannot weaken a hold); empty = nothing (default: an insurance Tower Boost fired on eco sends above the gate
    #: twice by round 4 on Park vs meta, so reactions are armed only when a judged rush needs them)
    react_default: str = ""
    #: the trigger gate of an arming: this fraction of the smallest judged rush's RBE (at least react_min_rbe)
    react_gate_frac: float = 0.5
    #: the arming's trigger kind, chosen per think by the vulnerability finder and used by its forks and the live
    #: arming alike (reactions.Trigger; DESIGN.md "Reaction triggers"): "class" (default since 2026-10-19: the first
    #: spawn of a wave whose bloon type is in a judged plan, the classes the opponent sent within
    #: ``react_eco_lookback_s`` left out; no class left = the RBE gate), "price" (the window's plain price reaches
    #: the rush detector's threshold), "rbe" (the RBE gate only: the rule before). The RBE gate and the leak trigger
    #: stay on under every kind
    react_trigger: str = "class"
    react_eco_lookback_s: float = 120.0  # at most reactions.ECO_MEMORY_TICKS (300 s)
    react_stamp_ticks: int = 0  # ticks between our decision and its actions (the runner's reaction delay)
    checkpoint_vuln_forks: int = 8  # forks per checkpoint plan prefix when the finder judges checkpoints

    # ---- fork executor and budgets (decision/forkpool.py; DESIGN.md "Fork executor and budgets") ----
    #: where the finders' forks run: 0 = in the deciding process; N = the shared spawn pool of N workers (same
    #: decisions either way: budgets are counted on the records the search consumes, never on wall time)
    fork_workers: int = 0
    #: [C10-1b] the kill / threat thinks' forks after their no-rush baseline run with the opponent's field shadowed
    #: (not stepped) while valid and on both fields otherwise: the same records, less engine time
    #: (``docs/simulator/C10_PLAN_2026-10-21.md`` §2.2; off by default this wave). A plan forked before its
    #: baseline's record was consumed (pool speculation) runs on both fields
    fork_shadow: bool = False
    #: speculative forks in flight per think on the pool (0 = one per worker)
    fork_lookahead: int = 0
    #: an unresolved fork of the kill / vulnerability finder is re-run once with its horizon x this, when the
    #: think's budget has room for the whole re-run (0 = off: unresolved stays unresolved)
    fork_escalate: float = 2.0
    #: which finder spends the decision cycle's budget first: "auto" (kill first when the last kill think found a
    #: robust or fragile kill, else the vulnerability finder), "kill", "vuln" (forkpool.think_order)
    fork_priority: str = "auto"
    #: forks / simulated ticks per decision cycle shared by the thinks launched in one act (0 = no shared cap:
    #: each think keeps its own kill_finder_* / vuln_* budget; the fix search counts forks only)
    fork_cycle_forks: int = 0
    fork_cycle_ticks: int = 0
    #: the vote size of the gate verdicts (``queries.QuerySpec.rng_samples``; DESIGN.md "Queries", "Verdict flip
    #: rate"): 1 = the reference fork only; K > 1 = the reference plus K - 1 RNG redraws, voted (compute: more forks,
    #: a stricter verdict; the ``pool`` preset sets 5 per the coordinator's decision of 2026-10-19)
    rng_samples: int = 1
    #: when a think's side effects happen (``decision/thinks.py``; DESIGN.md "Asynchronous thinks"; compute, not a
    #: behaviour field): "inline" = every think runs and records inside its launching act (the default: harness,
    #: tests, training); "deferred" = the act preps and submits it, its run goes to the player's think runner and all
    #: of its side effects happen at its ready tick (the live loop's mode)
    think_mode: str = "inline"

    # ---- rush events (DESIGN.md "Rush events and reaction cadence") ----
    #: which waves seen on our track (``Observation.own_field_sends`` entries flagged new) start the thinks at once
    #: instead of on the timers: "rush" (a cluster of waves, gaps <= ``rush_gap_ticks`` between first spawns, whose
    #: plain price reaches max(``rush_min_cost``, ``rush_income_mult`` x the opponent's income estimate): the replay
    #: dataset's rush, ``trace/dataset_tables.py`` ``RUSH_*``), "any" (every new wave), "off" (timers only)
    rush_trigger: str = "rush"
    rush_min_cost: float = 250.0  # = dataset_tables.RUSH_MIN_COST
    rush_income_mult: float = 1.0  # = dataset_tables.RUSH_INCOME_MULT
    rush_gap_ticks: int = 180  # = dataset_tables.RUSH_GAP_TICKS
    #: modelled latency of an event think (its result applies this many ticks after the event decision); the
    #: periodic thinks keep ``latency_ticks``. 60 ticks = 1.0 s: the live p95 of an event think's result on the
    #: real-time replays (``docs/live/results/g3_w1w2_2026-10-22.md`` §3: 12 modelled + 48-49 late at p95; was 12
    #: = 0.2 s, the event thinks measured on the 15-worker pool, DESIGN.md "Rush events and reaction cadence");
    #: never a wall-clock wait
    rush_latency_ticks: int = 60
    #: a kill the event's kill think finds is sent as a counter-rush once our defence against the wave on the field
    #: is verified held (never before); it waits at most ``counter_rush_wait_s`` for that verdict
    counter_rush: bool = True
    counter_rush_wait_s: float = 3.0
    #: a counter-rush also goes out when the field is not held within the leak tolerance but a survival re-check
    #: (tolerance = our lives - this) says every judged plan leaves us at least this many lives (a death or an
    #: unresolved fork still blocks it). Coordinator, 2026-10-19: leaking is acceptable when it sets up a win
    counter_rush_min_lives: int = 20
    #: counter-rush race (DIAG_BR fix 6; DESIGN.md "Counter-rush race"): when the survive re-check says we die at
    #: tick D (its forks' death tick) and the kill's fork says the opponent dies at tick K < D - margin (K shifted by
    #: the delay from the kill think to the send), the kill goes out without a survive verdict; K >= D - margin or
    #: either tick unresolved keeps the no-send rule
    counter_rush_race: bool = True
    #: the race margin in ticks; None = ``decision/bounds.json`` ``spend_policy.counter_rush_race_margin_ticks``
    counter_rush_race_margin_ticks: int | None = None
    #: survive plans that broke (fewer than ``counter_rush_min_lives`` left) before dying are re-forked without
    #: tolerance up to K + margin when their break tick does not already clear the race; at most this many (more:
    #: unresolved, no send). A resolved race runs once per counter-rush
    counter_rush_race_forks: int = 16
    #: early defence rule (DIAG_BR fix 5; DESIGN.md "Early defence rule"; user: "more eco is preferable", early leaks
    #: within tolerance are fine): before this round a failing threat think buys a fix only for plans that are beyond
    #: the leak tolerance (dead / broken) and that the opponent's cash estimate (not the worst case) affords now plus
    #: one payout; a held base-plan step is preferred over a catalogue purchase; every skipped fix is logged. None =
    #: ``decision/bounds.json`` ``spend_policy.early_defence_round``; 0 = off
    early_defence_round: int | None = None

    # ---- verdict cache and the anytime loop (decision/verdicts.py; DESIGN.md "Verdict cache and the anytime loop")
    #: keep every kill / threat verdict across decision ticks with a dependency signature (Observation and belief
    #: only) and spend ``tick_forks`` forks per decision tick re-validating and filling them; the periodic thinks
    #: stay as the fallback that refreshes everything
    verdict_cache: bool = False
    tick_forks: int = 2  # forks per decision tick of the anytime loop (a started task completes its verdict)
    tick_ticks: int = 12000  # simulated ticks per decision tick (0 = no tick budget)
    #: a loop fork's verdict is usable this many ticks after the state it ran on (virtual latency: one decision)
    tick_latency_ticks: int = 6
    #: signature buckets (log steps: 1.25 = 25 % bands) of our cash (threats), the opponent's cash estimate (both)
    #: and income (threats), and the readiness slack of the powers (ready now / within this many seconds)
    verdict_own_cash_step: float = 1.25
    verdict_opp_cash_step: float = 1.25
    verdict_opp_income_step: float = 1.25
    verdict_ready_slack_s: float = 5.0
    #: a new opponent wave on our track drops the threat verdicts when its RBE reaches this (0 = every wave; the
    #: smaller ones are left to the re-validation like the natural round's bloons)
    verdict_wave_min_rbe: float = 0.0

    # ---- planner: the eco/build line between threats (decision/planner.py) ----
    #: the line is the map's searched line (decision/plans/<map>.json; else no line prior, ``lines.bot_line``)
    #: through ``planner.Planner``; False = the base config's build order (none for ``base`` "none") and eco policy
    planner: bool = False
    #: [overhaul v2] the spend decision is the v2 planner (``decision.plan.planner.Planner``;
    #: docs/decision/OVERHAUL_V2_2026-11-05.md): candidates forked on the engine under his branches, valued, the
    #: invariants, one choice per decision. The rung arbiter was deleted: False raises at the first spend (the flag
    #: is the log header's record only)
    planner_v2: bool = True

    # ---- the margin and thinks-off self-play (branch train-macro; docs/training/MACRO.md, G4 plan §3.7) ----
    #: when periodic threat thinks run: "periodic" (``threat_period_s``, the skip rule: today's), "checkpoints"
    #: (only at the first decision of every round in ``checkpoint_rounds``, plus the rush events' re-checks as
    #: today: the thinks-off self-play player)
    threat_schedule: str = "periodic"
    checkpoint_rounds: str = "4,8,10,12,13,15,18,20,22,25,30"
    #: the margin arbiter's GATE query (decision/queries.py): forks per gate and the report's tightest held plans
    #: forked on top of its failing ones
    gate_forks: int = 6
    gate_plans: int = 4

    def with_(self, **kw: object) -> "SearchConfig":
        return replace(self, **kw)


PRESETS: dict[str, SearchConfig] = {
    "default": SearchConfig(),
    "defence_only": SearchConfig(name="defence_only", attack=False),
    "attack_only": SearchConfig(name="attack_only", defence=False),
    "off": SearchConfig(name="off", defence=False, attack=False),
    "fast": SearchConfig(name="fast", strip_other=True),
    #: the default with the decision rules before 2026-10-19 (worst-case cash, 10 % lives tolerance): comparisons
    "worst_case": SearchConfig(name="worst_case", cash_bound="worst_case", leak_tolerance_lives=""),
    #: the finders' forks on 15 spawn workers, the gate verdicts voted over 5 RNG samples
    "pool": SearchConfig(name="pool", fork_workers=15, rng_samples=5),
    "planner": SearchConfig(name="planner", planner=True, checkpoint_reserve=True),
    #: the verdict cache and the anytime loop on (decision/verdicts.py): a kill and a threat verdict every tick
    "anytime": SearchConfig(name="anytime", verdict_cache=True),
    #: [train-macro] the thinks-off self-play player (G4 plan §3.7): threat thinks only at the calendar rounds and
    #: on rush events, small kill / curve budgets, one start offset, no verdict cache, in-process forks
    "selfplay": SearchConfig(name="selfplay", threat_schedule="checkpoints", vuln_forks=12, threat_start_offsets="0",
                             threat_offset_budget=1.0, kill_period_s=6.0, kill_finder_forks=8, kill_curve_forks=2,
                             rng_samples=1, verdict_cache=False, fork_workers=0, gate_forks=4),
}


def leak_tolerance(table: str | None, round_: int) -> int:
    """Lives tolerated at ``round_`` from a ``"from_round:lives,..."`` table (``SearchConfig.leak_tolerance_lives``;
    None = the table of ``decision/bounds.json``): the entry with the largest ``from_round`` <= ``round_`` (0 before
    the first entry). The one parser of the table (``bounds.leak_tolerance`` and the planner's judge call it)."""
    if table is None:
        from bloonsim.decision.bounds import tolerance_table

        table = str(tolerance_table()["lives"])
    best: tuple[int, int] | None = None
    for part in table.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        r, lives = part.split(":", 1)
        r_i, l_i = int(r), int(lives)
        if r_i <= int(round_) and (best is None or r_i >= best[0]):
            best = (r_i, l_i)
    return best[1] if best is not None else 0


def preset(name: str) -> SearchConfig:
    """A named preset; ``name`` may carry overrides: ``"default,kill_save_payouts=3,attack=0"``; a ``b:`` key
    overrides a behaviour parameter (``"default,b:plan_prior.speed_w=0.5"``; :mod:`.behaviour`)."""
    parts = name.split(",")
    base = PRESETS[parts[0] or "default"]
    kw: dict[str, object] = {}
    bo: list[tuple[str, str]] = list(base.behaviour_overrides)
    for p in parts[1:]:
        k, v = p.split("=", 1)
        if k.startswith("b:"):
            bo.append((k[2:], v))
            kw["behaviour_overrides"] = tuple(bo)
            continue
        cur = getattr(base, k)
        if isinstance(cur, bool):
            kw[k] = v.lower() in ("1", "true", "yes", "on")
        elif isinstance(cur, int):
            kw[k] = int(v)
        elif isinstance(cur, float):
            kw[k] = float(v)
        else:
            kw[k] = v
    return replace(base, **kw) if kw else base
