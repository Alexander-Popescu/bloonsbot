"""The Match: create, submit actions, step, observe, fork.  [WS5]

``Match`` wraps one ``MatchState`` and the process-wide ``GameData``. It is the only entry point that mutates
state. Players never get the state, only Observations.

``step()`` runs one tick (ES §1.1, §2.1):
1. ``phases.PRE_ORDER`` with ``ctx.slot = None``.
2. For each slot in ``constants.SLOT_ORDER``: ``phases.SLOT_PHASE_ORDER`` with ``ctx.slot = slot``. A slot whose
   game is over is skipped, like the engine's game-over gating.
3. ``phases.POST_ORDER``. Then ``tick += 1``.
``dt`` is always ``constants.DT`` (float32 1/60).

Actions: a player's own actions apply to their own field at APPLY_ACTIONS of the stamped tick (UseAbility as
the game's ability button: BeginFiring there, fired by that tick's TOWERS phase). Their cross-field
effects (sends, Bloon Boost) travel through ``match.network``.

Sim conventions:
* **Unimplemented phases/actions.** While other workstreams are still landing, a phase or action handler that
  raises ``NotImplementedError`` is reported once (``UNIMPLEMENTED``, ``phase:<name>`` / ``action:<Type>``) and
  skipped (the action is rejected with ``UNSUPPORTED``); strict mode raises. ``Match(tolerate_unimplemented=False)``
  re-raises instead.
* **Phase overrides.** ``Match(..., phase_overrides={Phase.X: fn or "module:function"})`` replaces phase
  implementations (tests, experiments). Overrides are part of the Match, not the state; ``fork()`` keeps them.
* **Action log.** Every submitted action is recorded with its submit tick (``Match.action_log``), so
  ``players.replay`` can reproduce the run exactly (submit order fixes ``seq``). ``digest_every=N`` records
  ``state_digest`` after every tick that is a multiple of N (``Match.digests``, keyed by ``state.tick``).
"""

from __future__ import annotations

import math
from bisect import insort
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

from bloonsim.constants import POWER_INITIAL_ELAPSED_FRACTION, SLOT_ORDER, TARGET_MODE_FLAGS
from bloonsim.engine import phases as _phases
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import Phase, PhaseFn, StepContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.actions import Action, ActionResult, RejectReason, StampedAction
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchResult, MatchState, PowerTrackerState
    from bloonsim.players.base import MatchInfo


# --------------------------------------------------------------------------------------------------
# configuration and initial state
# --------------------------------------------------------------------------------------------------

def effective_powers(gd: "GameData", loadout: "Loadout", sandbox: bool = False) -> tuple[str, ...]:
    """``match.powers.effective_powers`` (WS4), or the documented rule while WS4 is not merged: forced powers
    override the loadout; otherwise the loadout minus banned powers, at most ``maximum_powers`` ([s-powers] no cap
    in Sandbox)."""
    from bloonsim.match import powers

    try:
        return tuple(powers.effective_powers(gd, loadout, sandbox=sandbox))
    except NotImplementedError:
        r = gd.rules
        if r.forced_powers and not (sandbox and loadout.powers):  # [sim-bucc-fix] as powers.effective_powers
            return tuple(r.forced_powers)
        chosen = tuple(p for p in loadout.powers if p not in r.banned_powers)
        return chosen[: r.maximum_powers] if (r.maximum_powers > 0 and not sandbox) else chosen


def initial_trackers(gd: "GameData", names: tuple[str, ...]) -> list["PowerTrackerState"]:
    """``match.powers.init_trackers`` (WS4), or ES §9.1 directly while WS4 is not merged: ``max_uses = Count``,
    ``elapsed = MaxCooldown * 0.5`` when HasInitialCooldown, else ``MaxCooldown`` (float32)."""
    from bloonsim.match import powers
    from bloonsim.match.state import PowerTrackerState

    try:
        return list(powers.init_trackers(gd, names))
    except NotImplementedError:
        out = []
        for n in names:
            pd = gd.powers[n]
            mx = f32(pd.max_cooldown)
            elapsed = f32(mx * POWER_INITIAL_ELAPSED_FRACTION) if pd.has_initial_cooldown else mx
            out.append(PowerTrackerState(power=n, max_uses=int(pd.count), elapsed=elapsed))
        return out


def validate_config(config: "MatchConfig", gd: "GameData") -> None:
    """Raise ValueError for an unknown map/side, an illegal loadout (count, unknown tower, power rules)."""
    r = gd.rules
    maps = {row[0] for row in gd.map_list}
    if config.map_name not in maps:
        raise ValueError(f"unknown map {config.map_name!r}")
    if sorted(config.map_sides) != ["left", "right"]:
        raise ValueError(f"map_sides must be a permutation of left/right, got {config.map_sides!r}")
    if r.mode and config.mode != r.mode:
        raise ValueError(f"config mode {config.mode!r} != GameData mode {r.mode!r}")
    if r.ruleset and config.ruleset != r.ruleset:
        raise ValueError(f"config ruleset {config.ruleset!r} != GameData ruleset {r.ruleset!r}")
    if config.data_fingerprint and config.data_fingerprint != gd.fingerprint:
        raise ValueError("config was created for different game data (fingerprint mismatch)")
    if len(config.loadouts) != 2:
        raise ValueError("exactly two loadouts are required")
    # SelectableTowerCount chosen slots, plus the lobby's random-roll ("lottery") slot when the match used it
    # (MatchConfig.lottery_tower; legacy knob UnknownsConfig.extra_lottery_towers), legal only under CanRollLottery
    lottery = (1 if config.lottery_tower else 0) + config.unknowns.extra_lottery_towers
    if lottery and not r.can_roll_lottery and not config.sandbox:
        raise ValueError(f"lottery tower not allowed: LobbyRules.CanRollLottery is false in "
                         f"{r.mode or config.mode}/{r.ruleset or config.ruleset}")
    max_towers = r.selectable_tower_count + lottery
    for i, lo in enumerate(config.loadouts):
        if not lo.towers:
            raise ValueError(f"player {i}: empty tower loadout")
        if max_towers > 0 and len(lo.towers) > max_towers and not config.sandbox:
            raise ValueError(f"player {i}: {len(lo.towers)} towers > {max_towers} allowed")
        if len(set(lo.towers)) != len(lo.towers):
            raise ValueError(f"player {i}: duplicate towers in loadout")
        for t in lo.towers:
            if t not in gd.towers:
                raise ValueError(f"player {i}: unknown tower {t!r}")
        # [sim-bucc-fix] a Sandbox loadout that names powers (the recorded trackers) is not held to ForcedPowers:
        # a Sandbox trace without a recorded ruleset composes the Boosts Only fallback (powers.effective_powers)
        if r.forced_powers and not (config.sandbox and lo.powers):
            if lo.powers and set(lo.powers) != set(r.forced_powers):
                raise ValueError(f"player {i}: powers are forced to {r.forced_powers!r}")
        else:
            # [s-powers] a Sandbox profile holds every track power (13 trackers in the session S trace)
            if r.maximum_powers > 0 and len(lo.powers) > r.maximum_powers and not config.sandbox:
                raise ValueError(f"player {i}: more than {r.maximum_powers} powers")
            for p in lo.powers:
                if p not in gd.powers:
                    raise ValueError(f"player {i}: unknown power {p!r}")
                if p in r.banned_powers:
                    raise ValueError(f"player {i}: power {p!r} is banned")
    if config.max_round is not None and config.max_round < 0:
        raise ValueError("max_round must be >= 0")
    if config.max_ticks is not None and config.max_ticks <= 0:
        raise ValueError("max_ticks must be > 0")
    if getattr(config, "hand_aim", "auto") not in ("auto", "off"):
        raise ValueError(f"hand_aim must be 'auto' or 'off', got {config.hand_aim!r}")


def limited_towers(gd: "GameData", loadout: "Loadout") -> dict[str, int]:
    """[limited] ``CGame::LoadSetup`` @0x100215094: every tower of the setup's tower list (the loadout) whose
    LimitedAmount (STowerInfo +0x4c) is > 0 enters the limited list with that count; ``CGameProfile::StartGame``
    @0x10024e100 copies it into the profile's limited map (+0x170). In 6.24 only RoadSpikes (10) is such a loadout
    tower (the TrackPower_* towers are power towers)."""
    out: dict[str, int] = {}
    for t in loadout.towers:
        td = gd.towers.get(t)
        n = int((getattr(td, "raw", None) or {}).get("LimitedAmount", 0) or 0)
        if n > 0:
            out[t] = n
    return out


def new_state(config: "MatchConfig", gd: "GameData") -> "MatchState":
    """Initial state: Setup.Money x MoneyModifier, Setup.Health, GiveCashAmount x GiveCashAmountModifier (income
    multiplier profile+0x138 = 1.0, CGameProfile ctor 0x100247551; RulesInfo.initial_cash / initial_income), power
    trackers, empty sides, RNG from seed."""
    from bloonsim.engine.state import SideState
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import MatchState, PlayerState
    from bloonsim.rng import RngStreams

    validate_config(config, gd)
    r = gd.rules
    players = []
    for i, lo in enumerate(config.loadouts):
        names = effective_powers(gd, lo, sandbox=config.sandbox)
        players.append(PlayerState(index=i, loadout=lo, cash=r.initial_cash, income=r.initial_income,
                                   lives=int(r.start_lives), income_multiplier=1.0,
                                   powers=initial_trackers(gd, names), limited=limited_towers(gd, lo)))
    sides = [SideState(index=i, map_name=config.map_name, map_side=config.map_sides[i]) for i in (0, 1)]
    ms = MatchState(config=config, players=players, sides=sides, rng=RngStreams(seed=int(config.seed)),
                    data_fingerprint=gd.fingerprint)
    ms.events.append(Event(kind=EventKind.MATCH_STARTED, tick=0,
                           data={"map": config.map_name, "seed": int(config.seed)}))
    return ms


def match_info(ms: "MatchState", gd: "GameData", player: int) -> "MatchInfo":
    """Static, visibility-filtered match description for ``player``."""
    from bloonsim.constants import DT
    from bloonsim.match.config import Visibility
    from bloonsim.players.base import MatchInfo

    cfg = ms.config
    vis = cfg.visibility[player]
    opp = 1 - player
    show_opp = vis.opponent_loadout is not Visibility.HIDDEN
    return MatchInfo(
        player=player, map_name=cfg.map_name, my_map_side=cfg.map_sides[player],
        opponent_map_side=cfg.map_sides[opp], my_towers=tuple(cfg.loadouts[player].towers),
        my_powers=tuple(t.power for t in ms.players[player].powers),
        opponent_towers=tuple(cfg.loadouts[opp].towers) if show_opp else None,
        opponent_powers=tuple(t.power for t in ms.players[opp].powers) if show_opp else None,
        mode=cfg.mode, ruleset=cfg.ruleset, dt=DT, is_host=(player == cfg.unknowns.host_slot),
        data_fingerprint=gd.fingerprint)


# --------------------------------------------------------------------------------------------------
# the Match
# --------------------------------------------------------------------------------------------------

#: Lives of a player kept alive in a what-if fork (``Match.fork(keep_alive=...)``, ``apply_fork_options``).
KEEP_ALIVE_LIVES = 10 ** 9


def apply_fork_options(ms: "MatchState", *, keep_alive: Iterable[int] = (),
                       cash_bonus: Mapping[int, float] | None = None) -> None:
    """What-if conventions on a (private, forked) state: each ``keep_alive`` player gets :data:`KEEP_ALIVE_LIVES`
    lives and ``game_over`` cleared, so leaks on their field cannot end the fork; ``cash_bonus`` adds cash per
    player."""
    for p in keep_alive:
        pl = ms.players[p]
        pl.lives = KEEP_ALIVE_LIVES
        pl.game_over = False
    for p, amount in (cash_bonus or {}).items():
        ms.players[p].cash += float(amount)


def _bind(order: tuple["Phase", ...], overrides: Mapping["Phase", Any]) -> tuple[tuple["Phase", "PhaseFn"], ...]:
    out = []
    for p in order:
        impl = overrides.get(p, _phases.PHASE_IMPL[p])
        out.append((p, _phases.resolve(impl) if isinstance(impl, str) else impl))
    return tuple(out)


def _sa_key(sa: "StampedAction") -> tuple[int, int, int]:
    return (sa.tick, sa.player, sa.seq)


class Match:
    def __init__(self, state: "MatchState", gd: "GameData", *,
                 phase_overrides: Mapping["Phase", "PhaseFn | str"] | None = None,
                 tolerate_unimplemented: bool = True, digest_every: int | None = None) -> None:
        self.state = state
        self.gd = gd
        self.phase_overrides: dict["Phase", Any] = dict(phase_overrides or {})
        self.tolerate_unimplemented = tolerate_unimplemented
        self.digest_every = digest_every
        #: (submit tick, stamped action) in submit order (replays)
        self.action_log: list[tuple[int, "StampedAction"]] = []
        #: state.tick -> state_digest, recorded when ``digest_every`` is set
        self.digests: dict[int, str] = {}
        self._last_obs_tick: dict[int, int] = {}
        self._pre = _bind(_phases.PRE_ORDER, self.phase_overrides)
        self._slot = _bind(_phases.SLOT_PHASE_ORDER, self.phase_overrides)
        self._post = _bind(_phases.POST_ORDER, self.phase_overrides)

    def options(self) -> dict[str, Any]:
        """Constructor keyword options (to build an equivalent Match, e.g. in a worker)."""
        return {"phase_overrides": dict(self.phase_overrides), "tolerate_unimplemented": self.tolerate_unimplemented,
                "digest_every": self.digest_every}

    # ---- construction ----
    @classmethod
    def new(cls, config: "MatchConfig", gd: "GameData", **options: Any) -> "Match":
        m = cls(new_state(config, gd), gd, **options)
        m._record_digest()
        return m

    @classmethod
    def from_state(cls, state: "MatchState", gd: "GameData", **options: Any) -> "Match":
        """Wrap an existing (e.g. cloned or scenario-built) state; checks the data fingerprint."""
        if state.data_fingerprint and gd.fingerprint and state.data_fingerprint != gd.fingerprint:
            raise ValueError("state was built with different game data (fingerprint mismatch)")
        return cls(state, gd, **options)

    def fork(self, *, drop_events: bool = False, keep_alive: Iterable[int] = (),
             cash_bonus: Mapping[int, float] | None = None) -> "Match":
        """Independent copy (snapshot.clone_state) sharing ``gd``.

        What-if options (all off by default = an exact copy): ``drop_events`` starts the fork with an empty event
        log (cheaper; history does not change the future); ``keep_alive`` and ``cash_bonus`` apply
        :func:`apply_fork_options` to the fork (the fork then no longer replays the same match)."""
        from bloonsim.match.snapshot import clone_state

        m = Match(clone_state(self.state, drop_events=drop_events), self.gd, **self.options())
        m.action_log = list(self.action_log)
        m.digests = dict(self.digests)
        m._last_obs_tick = dict(self._last_obs_tick)
        apply_fork_options(m.state, keep_alive=keep_alive, cash_bonus=cash_bonus)
        return m

    # ---- time ----
    @property
    def tick(self) -> int:
        return self.state.tick

    @property
    def dt(self) -> float:
        from bloonsim.constants import DT

        return DT

    @property
    def time(self) -> float:
        return self.state.time

    @property
    def result(self) -> "MatchResult | None":
        return self.state.result

    # ---- actions ----
    def submit(self, player: int, actions: Sequence["Action"], at_tick: int | None = None) -> list["StampedAction"]:
        """Stamp actions for ``at_tick`` (default: the next tick to run) in submit order."""
        from bloonsim.match.actions import ACTION_TYPES, StampedAction

        ms = self.state
        if player not in (0, 1):
            raise ValueError(f"player must be 0 or 1, got {player!r}")
        tick = ms.tick if at_tick is None else int(at_tick)
        if tick < ms.tick:
            raise ValueError(f"cannot stamp an action for past tick {tick} (next tick is {ms.tick})")
        out = []
        for a in actions:
            if not isinstance(a, ACTION_TYPES):
                raise TypeError(f"not an Action: {a!r}")
            sa = StampedAction(tick=tick, player=player, seq=ms.action_seq, action=a)
            ms.action_seq += 1
            insort(ms.pending_actions, sa, key=_sa_key)
            self.action_log.append((ms.tick, sa))
            out.append(sa)
        return out

    # ---- stepping ----
    def _run_phase(self, phase: "Phase", fn: "PhaseFn", ctx: "StepContext") -> None:
        try:
            fn(self.state, self.gd, ctx)
        except NotImplementedError as e:
            if not self.tolerate_unimplemented:
                raise
            ctx.report_unimplemented(f"phase:{phase.value}" + (f" ({e})" if str(e) else ""))

    def _step_one(self) -> None:
        from bloonsim.engine.phases import StepContext

        ms = self.state
        ctx = StepContext(ms=ms, gd=self.gd, tick=ms.tick)
        for phase, fn in self._pre:
            self._run_phase(phase, fn, ctx)
        for slot in SLOT_ORDER:
            if ms.players[slot].game_over:
                continue
            ctx.slot = slot
            for phase, fn in self._slot:
                self._run_phase(phase, fn, ctx)
        ctx.slot = None
        for phase, fn in self._post:
            self._run_phase(phase, fn, ctx)
        ms.tick += 1
        self._record_digest()

    def _record_digest(self) -> None:
        if self.digest_every and self.state.tick % self.digest_every == 0:
            from bloonsim.match.snapshot import state_digest

            self.digests[self.state.tick] = state_digest(self.state)

    def step(self, n: int = 1) -> None:
        """Run ``n`` ticks (stops early when the match ends)."""
        if n > 0 and self._full_tick():
            from bloonsim.fast.drive import step_full

            step_full(self, n)
            return
        for _ in range(n):
            if self.state.result is not None:
                return
            self._step_one()

    def _full_tick(self) -> bool:
        """[perf] Whether ``step`` goes through the full-tick C++ engine (``MatchConfig.core == "cpp_full"``, the
        extension built, no phase overrides). Each tick still falls back to Python when the state is not supported."""
        cfg = self.state.config
        if (self.phase_overrides or cfg.sandbox or cfg.spectator
                or getattr(cfg, "local_slot", None) is not None):  # [sandbox] / [spectator] / [client] Python only
            return False
        from bloonsim.core import full_tick

        return full_tick(getattr(self.state.config, "core", None))

    def run_until(self, *, tick: int | None = None, time: float | None = None, round_start: int | None = None,
                  max_ticks: int | None = None) -> None:
        """Step until any given condition holds (``state.tick >= tick``, ``time >= time``, round ``round_start``
        has started), the match ends, or ``max_ticks`` ticks ran in this call."""
        if tick is None and time is None and round_start is None and max_ticks is None:
            raise ValueError("run_until needs at least one condition")
        ms = self.state
        if time is None and round_start is None and self._full_tick():  # [perf] a tick count: one chunk
            n = max_ticks if max_ticks is not None else max(tick - ms.tick, 0)  # type: ignore[operator]
            if tick is not None:
                n = min(n, max(tick - ms.tick, 0))
            self.step(n)
            return
        n = 0
        while ms.result is None:
            if tick is not None and ms.tick >= tick:
                return
            if time is not None and ms.time >= time:
                return
            if round_start is not None and ms.round.current >= round_start:
                return
            if max_ticks is not None and n >= max_ticks:
                return
            self._step_one()
            n += 1

    # ---- observation ----
    def observe(self, player: int, since_tick: int | None = None) -> "Observation":
        """Visibility-filtered observation for ``player`` (config.visibility[player]). ``since_tick`` defaults to
        the tick of this Match's previous observation for the player (events/results since then)."""
        from bloonsim.match.observation import build_observation

        since = self._last_obs_tick.get(player, 0) if since_tick is None else since_tick
        obs = build_observation(self.state, self.gd, player, self.state.config.visibility[player], since)
        self._last_obs_tick[player] = self.state.tick
        return obs

    def info(self, player: int) -> "MatchInfo":
        return match_info(self.state, self.gd, player)

    def price(self, player: int, base: float, x: float | None = None, y: float | None = None, *,
              type_name: str | None = None, tower_id: int | None = None) -> float:
        """What ``player`` pays now for a listed price ``base`` (tower base cost or upgrade tier price) at
        ``(x, y)``: :func:`tower_price`, as PlaceTower (``type_name``) / UpgradeTower (``tower_id``) charge it (UI
        display, [CHECK]). Without a position: the price outside every aura (no position-dependent discount)."""
        if x is None or y is None:
            x = y = OFF_FIELD_COORD
        return tower_price(self.state, self.gd, player, base, f32(x), f32(y), type_name=type_name,
                           tower_id=tower_id)

    def digest(self) -> str:
        from bloonsim.match.snapshot import state_digest

        return state_digest(self.state)


# --------------------------------------------------------------------------------------------------
# phase functions bound by engine.phases.PHASE_IMPL
# --------------------------------------------------------------------------------------------------

def apply_pending_actions(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase APPLY_ACTIONS: pop the actions stamped <= tick, order them by (tick, player, seq), then validate,
    apply and record an ActionResult (plus ACTION_REJECTED events).

    Dispatch:
    * PlaceTower / UpgradeTower / SellTower / SetTargeting / SetAimPoint -> engine.towers / placement;
    * UseAbility / TowerCommand -> engine.abilities / subtowers;
    * SendBloons -> match.sends;
    * ActivatePower -> match.powers;
    * CollectAt / WithdrawBank -> engine.collectables.

    [tv2-apprentice] UseAbility applies here too, as the ability button's BeginFiring (WINDUP, timer 0,
    ``abilities.use_ability(begin=True)``; CAbilityButton::FireNextWeapon @0x10033c19f -> CWeapon::BeginFiring
    @0x10036d284) and the TOWERS phase fires it: the click frame shows the ability weapon in cooldown with timer 0 and
    its tasks unmoved (MOAB Assassin trace 1 frame 4545), and a launched aircraft runs in the click tick's AIRCRAFT
    phase (Summon Phoenix's first flame, trace 2 frame 18239). verify1's LATE_ACTIONS phase is gone."""
    from bloonsim.match.events import Event, EventKind

    pend = ms.pending_actions
    n = 0
    while n < len(pend) and pend[n].tick <= ctx.tick:
        n += 1
    if n == 0:
        apply_cursor(ms, gd, ctx)
        return
    due = pend[:n]
    pend[:n] = []
    order = ms.config.unknowns.action_order_within_tick
    if order != "player_index":
        ctx.report_unknown("action_order_within_tick", f"unsupported value {order!r}; using player_index")
    for sa in due:
        res = apply_action(ms, gd, ctx, sa)
        ms.action_results.append(res)
        if not res.accepted:
            ctx.emit(Event(kind=EventKind.ACTION_REJECTED, tick=ctx.tick, player=sa.player,
                           data={"action": type(sa.action).__name__, "seq": sa.seq,
                                 "reason": res.reason.value if res.reason else None}))
    apply_cursor(ms, gd, ctx)


def check_match_end(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase END_CHECK: a player with ``game_over`` loses (both -> "both_dead"); config limits -> "limit".

    ``max_round = r`` ends the match when round r+1 starts (round r was played out); ``max_ticks = n`` ends it
    after n ticks. A limit result has no winner."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import MatchResult

    if ms.result is not None:
        return
    dead = [p.index for p in ms.players if p.game_over]
    cfg = ms.config
    result = None
    if len(dead) == 2:
        result = MatchResult(winner=None, reason="both_dead", tick=ctx.tick, round=ms.round.current)
    elif len(dead) == 1:
        result = MatchResult(winner=1 - dead[0], reason="lives", tick=ctx.tick, round=ms.round.current)
    elif cfg.max_round is not None and ms.round.current > cfg.max_round:
        result = MatchResult(winner=None, reason="limit", tick=ctx.tick, round=ms.round.current)
    elif cfg.max_ticks is not None and ctx.tick + 1 >= cfg.max_ticks:
        result = MatchResult(winner=None, reason="limit", tick=ctx.tick, round=ms.round.current)
    if result is not None:
        ms.result = result
        ctx.emit(Event(kind=EventKind.MATCH_ENDED, tick=ctx.tick,
                       data={"winner": result.winner, "reason": result.reason, "round": result.round}))


# ---- action application ----

def _find_tower(ms: "MatchState", player: int, tower_id: int,
                subtower: bool = False) -> "tuple[TowerState | None, RejectReason | None]":
    """The player's placed tower ``tower_id``; ``subtower``: a sub-tower (an Engineer sentry, ``kind == "subtower"``)
    also qualifies (``SetTargeting`` only: the game's sentry upgrade screen has the targeting button)."""
    from bloonsim.match.actions import RejectReason

    t = ms.sides[player].towers.get(tower_id)
    if t is None:
        if tower_id in ms.sides[1 - player].towers:
            return None, RejectReason.NOT_OWNER
        return None, RejectReason.NO_SUCH_TOWER
    if t.owner != player:
        return None, RejectReason.NOT_OWNER
    if (t.kind != "tower" and not (subtower and t.kind == "subtower")) or t.flags.get("sold"):
        return None, RejectReason.NO_SUCH_TOWER  # [tv2-chipper] a sold tower stays until the TOWERS phase
    return t, None


#: A coordinate far outside both 240x320 fields: no aura reaches it (``Match.price`` without a position).
OFF_FIELD_COORD = -1.0e6

#: The lobby's consumable auto-collector (TowerDefinitions/MonkeyFarmer.tower; ES §6.4b)
MONKEY_FARMER = "MonkeyFarmer"
#: The lobby's inventory towers, placed without a loadout slot: premium_items.json's ``UnlockType: OneUseTower``
#: items (tags INVENTORY), Monkey Farmer and Robo Farmer (ES §6.4b: "RoboFarmer is the same"). real_matches_v8
#: (tools/placement_loadout_audit.py): 1003 recorded Monkey Farmer and 4 Robo Farmer placements outside the seat's
#: listed towers, every one in a seat that lists a BananaFarm, under ShouldAllowMonkeyFarmer true.
INVENTORY_TOWERS: tuple[str, ...] = (MONKEY_FARMER, "RoboFarmer")


def farmer_refusal(ms: "MatchState", gd: "GameData", player: int, tower: str = MONKEY_FARMER) -> str | None:
    """Why ``player`` may not place the inventory tower ``tower`` (:data:`INVENTORY_TOWERS`) now (None = allowed).
    ES §6.4b:
    * ``LobbyRules.ShouldAllowMonkeyFarmer`` must be true (Default.mode; it is a lobby-declared inventory tower, not
      a loadout slot); INFERRED the same flag for the Robo Farmer (no rule of its own in the mode files);
    * INFERRED: the player's loadout holds a BananaFarm (both towers' Description "You must have a Banana Farm to use
      him"; AbilityIcons.json lists the farmers under BananaFarm).
    No count limit: ``CanBePlacedMultipleTimes`` false does not stop it; the Battles TV trace btdb_20261017_164552
    has three farmers on field 0 (ticks 393, 499, 604) and two on field 1. The lobby-declared count
    (``SOpponentDeclaredMonkeyFarmers``) is not modelled."""
    if tower not in gd.towers:
        return "not in the game data"
    if not gd.rules.should_allow_monkey_farmer:
        return "LobbyRules.ShouldAllowMonkeyFarmer is false"
    if "BananaFarm" not in ms.config.loadouts[player].towers:
        return "needs a BananaFarm in the loadout"
    return None


def _roundf(v: float) -> float:
    """``MATHS::roundf`` @0x1007daf3a (C ``roundf``: halves away from zero) of a float32 value."""
    return float(math.floor(v + 0.5)) if v >= 0.0 else -float(math.floor(-v + 0.5))


def tower_price(ms: "MatchState", gd: "GameData", player: int, base: float, x: float, y: float, *,
                type_name: str | None = None, tower_id: int | None = None) -> float:
    """[merge] What a purchase costs, as ``CGameRules::CalculateTowerBuyPrice`` @0x10029cf38 (placement, called from
    ``tower_placement::buy_tower`` @0x10053da78) and ``CGameRules::CalculateUpgradePrice`` @0x10029ce36 (upgrade,
    ``CTowerManager::UpgradeTower`` @0x10016e82e and the upgrade buttons) compute it (float32):

    1. ``p = base * PriceModifier`` (rules +0x48); the upgrade price is ``roundf``-ed here, the buy price is not;
    2. the RoundPriceModifier term (rules +0x68, compound flag +0x88; 0 in Assault). [WS9] The round argument
       (profile+0x148) is the round at the last round start, i.e. ``SideState.round.round``;
    3. ``p = tower.modifierStack.CalculateCost(p)`` (vtable +0x20 on CBaseTower+0x1c8 = ``CModifierStack::
       CalculateCost`` @0x1002b70b0): ``p = p*a + b`` for every modifier with a Cost pair, levels in order;
    4. ``int(roundf(p / 5) * 5)``: prices are multiples of 5.

    The stack is the **buying tower's own**. Placement: the tower being placed (``type_name``), recombined at its
    position by ``CTowerManager::Process`` (@0x10016decb) like any tower, so an aura's TargetingFilter applies and
    nothing of its own is in it yet. Upgrade (``tower_id``): the tower's current stack, i.e. the auras of *other*
    sources (its own only with ApplyToUser) plus its timed / non-aura Cost modifiers. Without either (UI preview):
    the auras at the point with no tower filter."""
    from bloonsim.engine import modifiers

    p = f32(f32(float(base)) * f32(float(gd.rules.price_modifier)))
    side = ms.sides[player]
    tower = side.towers.get(tower_id) if tower_id is not None else None
    if tower is not None:
        p = f32(_roundf(p))
    rpm = f32(float(gd.rules.round_price_modifier))
    if rpm:
        # [WS9] round = profile+0x148, the CRoundManager+0x28 value copied at each round start
        # (CGame::HandleEvent(CRoundStartedEvent) @0x1002178db); n = max(round, 1) - 1.
        n = max(int(side.round.round), 1) - 1
        if gd.rules.compound_round_price:
            for _ in range(n):
                p = f32(p + f32(p * rpm))
        else:
            p = f32(p + f32(f32(float(n)) * f32(rpm * p)))
    if tower is not None:
        pairs = [m.values.get("Cost") for m in tower.modifiers]
    else:
        ctx = _PriceCtx(ms.config.unknowns)
        pairs = [modifiers.combine_auras(side, ctx, x, y, type_name, exclude_source=None).get("Cost")]
        from bloonsim.engine.tasks.powers_sabotage import placing_cost_pairs

        pairs += placing_cost_pairs(side, x, y, type_name)  # [pw-sabotage] Price Gouge Cost x1.5 (CTowerMovedEvent)
    for pair in pairs:
        if pair is None or modifiers.is_flag_pair(pair):
            continue
        p = f32(f32(p * f32(float(pair[0]))) + f32(float(pair[1])))
    return float(int(f32(_roundf(f32(p / f32(5.0))) * f32(5.0))))


@dataclass(frozen=True)
class _PriceCtx:
    """The bit of a StepContext ``modifiers.combine_auras`` reads (``unknowns``) for a price outside a tick."""

    unknowns: Any


def allowed_target_modes(ms: "MatchState", gd: "GameData", t: "TowerState") -> tuple[str, ...]:
    """The tower's ``AvailableTargetModes`` added by upgrades (tower +0x248), else the base list (STowerInfo +0x1b0):
    ``UnknownsConfig.default_target_modes`` when the base TargetingMode is First/Last/Close/Strong (or absent),
    else only that mode ([RE-UPG] CONFIRMED CTowerFactory::Create 0x10009cfaf, ChangeTargetMode @0x1006cc2b2)."""
    modes: Any = None
    try:
        modes = gd.resolved(t.type_name, t.upgrade_seq).tower_fields.get("AvailableTargetModes")
    except NotImplementedError:
        modes = None
    tdef = gd.towers.get(t.type_name)
    if not modes:
        modes = getattr(tdef, "available_target_modes", None) or ()
    if not modes:
        base = (getattr(tdef, "raw", None) or {}).get("TargetingMode")
        if base is not None and str(base) not in ("First", "Last", "Close", "Strong"):
            modes = (str(base),)
    if not modes:
        modes = ms.config.unknowns.default_target_modes
    return tuple(modes)


def apply_action(ms: "MatchState", gd: "GameData", ctx: "StepContext", sa: "StampedAction") -> "ActionResult":
    from bloonsim.match import actions as A

    def reject(reason: "RejectReason", **info: object) -> "ActionResult":
        return A.ActionResult(tick=ctx.tick, player=sa.player, seq=sa.seq, action=sa.action, accepted=False,
                              reason=reason, info=dict(info))

    if ms.result is not None or ms.players[sa.player].game_over:
        return reject(A.RejectReason.MATCH_OVER)
    handler = _DISPATCH.get(type(sa.action))
    if handler is None:
        return reject(A.RejectReason.UNSUPPORTED)
    try:
        return handler(ms, gd, ctx, sa, reject)
    except NotImplementedError as e:
        what = f"action:{type(sa.action).__name__}" + (f" ({e})" if str(e) else "")
        ctx.report_unimplemented(what)
        return reject(A.RejectReason.UNSUPPORTED, detail=what)


def _ok(ctx: "StepContext", sa: "StampedAction", **info: object) -> "ActionResult":
    from bloonsim.match.actions import ActionResult

    return ActionResult(tick=ctx.tick, player=sa.player, seq=sa.seq, action=sa.action, accepted=True, info=dict(info))


def _do_place(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import placement, towers
    from bloonsim.match import economy
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.events import Event, EventKind

    a = sa.action
    p = sa.player
    # a lobby inventory tower (the farmers): only when it is not a loadout tower (a test/Sandbox loadout may list it
    # like any tower)
    farmer = a.tower in INVENTORY_TOWERS and a.tower not in ms.config.loadouts[p].towers
    if farmer:
        why = farmer_refusal(ms, gd, p, a.tower)
        if why is not None:
            return reject(RejectReason.NOT_IN_LOADOUT, why=f"{a.tower}: {why}")
    elif a.tower not in ms.config.loadouts[p].towers or a.tower not in gd.towers:
        return reject(RejectReason.NOT_IN_LOADOUT)
    # [limited] tower_placement::can_place_another_tower @0x10053d410: a limited tower with 0 left is refused (with
    # the cash test); a mirror (network event 15 @0x10021c3dc) never refuses and uses one while any is left; in
    # [sandbox] (rules +0x3b8 == 1) buy_tower @0x10053d749 neither refuses nor uses one
    left = ms.players[p].limited.get(a.tower)
    if left == 0 and economy.cash_gated(ms, p):
        return reject(RejectReason.LIMITED_TOWER)
    x, y = f32(a.x), f32(a.y)
    from bloonsim.engine.tasks import powers_sabotage as _sab
    from bloonsim.match.client import is_mirror

    # [seeds] the event-15 seed is a mirror's copy of the owner's RNG: applied on a mirror field only; an authoritative
    # field seeds its own tower (the recorded inputs replayed in a participant match keep working unchanged), unless
    # MatchConfig.recorded_seeds (a base game: both seats replayed from the record take the recorded seeds)
    seed = getattr(a, "rng_state", None)
    if seed is not None and not (is_mirror(ms.config, p) or getattr(ms.config, "recorded_seeds", False)):
        seed = None
    if farmer:
        # a lobby-declared inventory tower: tower_placement::buy_tower 0x10053d7c8 TryUseInventoryTower
        # succeeds and returns before RemoveMoney, so it costs nothing (ES §6.4b); no Price Gouge gate either
        price = 0.0
    else:
        gate = _sab.ui_gate_price(ms, gd, p, gd.towers[a.tower].base_cost)
        if gate is not None and not gate <= ms.players[p].cash and economy.cash_gated(ms, p):
            # [pw-sabotage] Price Gouge: CTowerSelectionScreen::CanAffordTower @0x100576e96 (UITowerCostMult price)
            return reject(RejectReason.INSUFFICIENT_CASH, cost=gate)
        price = tower_price(ms, gd, p, gd.towers[a.tower].base_cost, x, y, type_name=a.tower)
    # cost is checked before the mask (tower_placement::can_place); [sandbox] / [spectator] / a [client] mirror:
    # never blocked on cash
    if not price <= ms.players[p].cash and economy.cash_gated(ms, p):
        return reject(RejectReason.INSUFFICIENT_CASH, cost=price)
    side = ms.sides[p]
    chk = placement.can_place(side, gd, ms.config.map_name, a.tower, x, y)
    if not chk.ok:
        return reject(RejectReason.INVALID_PLACEMENT, why=chk.reason, blocking_tower=chk.blocking_tower)
    t = towers.create_tower(side, gd, ctx, a.tower, x, y, owner=p, price_paid=price)
    if seed is not None:
        # [seeds] HandleEvent(15) @0x10021c3dc: seed -> tower+0x330 (mod 2^31-1, 0 -> 1), copied to the +0x128
        # sub-objects (engine.towers.apply_upgrade's mirror rule; CreateTower sub-towers are not in that list)
        from bloonsim.constants import MINSTD_MODULUS

        t.rng_state = int(seed) % MINSTD_MODULUS or 1
        for cid in t.children:
            c = side.towers.get(cid)
            if c is not None and c.kind != "subtower":
                c.rng_state = t.rng_state
    # tower_placement::move_tower's CTowerMovedEvent: ModifyMovingTowers modifiers reached the placing tower
    from bloonsim.engine.modifiers import on_tower_moved

    on_tower_moved(side, ctx, t)
    towers.draw_sort_towers(side, gd)  # [verify1] complete_placement 0x10053db6d
    economy.spend(ms, ctx, p, price)
    if left and not ms.config.sandbox:  # [limited] UseLimitedTower @0x10024f07e (buy_tower / event 15)
        ms.players[p].limited[a.tower] = left - 1
    ctx.emit(Event(kind=EventKind.TOWER_PLACED, tick=ctx.tick, player=p, side=p,
                   data={"tower_id": t.id, "type": a.tower, "x": x, "y": y, "cost": price}))
    return _ok(ctx, sa, tower_id=t.id, cost=price)


def _do_upgrade(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import towers
    from bloonsim.match import economy
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.events import Event, EventKind

    a = sa.action
    p = sa.player
    t, why = _find_tower(ms, p, a.tower_id)
    if t is None:
        return reject(why)
    if a.path not in (0, 1):
        return reject(RejectReason.INVALID_ARGUMENT, why="path must be 0 or 1")
    r = gd.rules
    if not r.can_upgrade_towers:
        return reject(RejectReason.UPGRADE_LOCKED)
    tiers = [t.upgrade_seq.count(0), t.upgrade_seq.count(1)]
    tier = tiers[a.path] + 1
    tdef = gd.towers[t.type_name]
    # [CHECK] no upgrade levels at all (RoadSpikes, MonkeyFarmer, RoboFarmer list 4 zero-price tiers but no
    # legal combo): reject instead of letting gd.resolved raise ValueError and abort the tick.
    if tier > len(tdef.upgrade_prices[a.path]) or not tdef.legal_combos:
        return reject(RejectReason.MAX_TIER)
    cap = r.max_upgrade_path1 if a.path == 0 else r.max_upgrade_path2
    if cap >= 0 and tier > cap:
        return reject(RejectReason.UPGRADE_LOCKED)
    tiers[a.path] = tier
    if (tiers[0], tiers[1]) not in tdef.legal_combos:
        return reject(RejectReason.ILLEGAL_CROSSPATH)
    from bloonsim.match.client import is_mirror

    mirror = is_mirror(ms.config, p)  # [spectator] both fields; [client] the other field of local_slot
    if a.rng_state is not None and not mirror:
        # (the text is in the digest and in C++ fs_actions.cpp why_rng: unchanged although [client] mirrors accept it)
        return reject(RejectReason.UNSUPPORTED, why="UpgradeTower.rng_state needs MatchConfig.spectator")
    price = tower_price(ms, gd, p, tdef.upgrade_prices[a.path][tier - 1], t.x, t.y, tower_id=t.id)
    if not price <= ms.players[p].cash and economy.cash_gated(ms, p):  # [sandbox] / mirror: never blocked on cash
        return reject(RejectReason.INSUFFICIENT_CASH, cost=price)
    if mirror:  # [spectator] a mirror's upgrade (network event 17): no RNG step, the owner's RNG from the message
        towers.apply_upgrade(ms.sides[p], gd, ctx, t, a.path, price, mirror=True, mirror_rng=a.rng_state)
    else:
        towers.apply_upgrade(ms.sides[p], gd, ctx, t, a.path, price)
    economy.spend(ms, ctx, p, price)
    ctx.emit(Event(kind=EventKind.TOWER_UPGRADED, tick=ctx.tick, player=p, side=p,
                   data={"tower_id": t.id, "path": a.path, "tier": tier, "cost": price,
                         "upgrade_seq": tuple(t.upgrade_seq)}))
    return _ok(ctx, sa, tower_id=t.id, cost=price, tier=tier)


def _do_sell(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import towers
    from bloonsim.match import economy
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.events import Event, EventKind

    a = sa.action
    p = sa.player
    t, why = _find_tower(ms, p, a.tower_id)
    if t is None:
        return reject(why)
    if not gd.rules.can_sell_any_towers:
        return reject(RejectReason.SELL_BLOCKED)
    from bloonsim.engine.tasks import powers_sabotage as _sab

    if _sab.ui_feature_disabled(ms, p, _sab.FEATURE_SELLING):
        # [pw-sabotage] Sell Freeze: the Sell button acts only while profile+0x368 == 0 (0x100669920 / 0x1006cac3f)
        return reject(RejectReason.SELL_BLOCKED)
    value = towers.sell_value(t, gd, ms.sides[p].round.round)
    if t.flags.get("sold"):
        return reject(RejectReason.NO_SUCH_TOWER)
    # [verify2] CTowerUpgradeScreen_*::ButtonPressed (0x1006cb064 / 0x100669d3c) only sets the tower's remove flag
    # (+0x184); CTowerManager::Process removes it after its Process of the next tick (0x10016dede) and only then
    # sends CTowerRemovedEvent (TerminateOnTowerRemoved projectiles die after the TASKS phase moved them)
    t.flags["sold"] = True
    if t.flags.get("unsellable"):
        # [sacrifice] a Temple's victim (+0x145 = 0, engine.tasks.special.sacrifice): on a mirror it is removed only
        # when the owner's SOpponentSoldATower arrives (a SellTower input) and pays nothing (pro replay DUEKVMD p1:
        # the record's cash takes no sell value for the six victims of Temple #45; 2026-11-12)
        t.flags["sacrificed"] = True
        ctx.emit(Event(kind=EventKind.TOWER_SOLD, tick=ctx.tick, player=p, side=p,
                       data={"tower_id": t.id, "type": t.type_name, "value": 0, "sacrificed": True}))
        return _ok(ctx, sa, tower_id=t.id, value=0)
    economy.add_cash(ms, ctx, p, value, economy.CashSource.SELL)
    data: dict[str, object] = {"tower_id": t.id, "type": t.type_name, "value": value}
    info: dict[str, object] = {"tower_id": t.id, "value": value}
    if t.bank is not None:
        # [bank-sale] a bank's sale pays its balance on top of the sell value (pro replays, tools/probe_cycle.py,
        # engine_semantics §6.4, 2026-11-12): the stored balance as is, through the bank's cash source (a withdrawal)
        bank = float(t.bank.balance)
        t.bank.balance = 0.0
        t.bank.last_round_end_balance = 0.0
        if bank > 0.0:
            economy.add_cash(ms, ctx, p, bank, economy.CashSource.BANK)
        data["bank"] = bank
        info["bank"] = bank
    ctx.emit(Event(kind=EventKind.TOWER_SOLD, tick=ctx.tick, player=p, side=p, data=data))
    return _ok(ctx, sa, **info)


def _do_targeting(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.events import Event, EventKind

    a = sa.action
    # [sentry-target] the game accepts a targeting change on an Engineer sentry (137 recorded event 23s on sentry ids,
    # pro replay fidelity results, doc removed 2026-11-06); a sentry has the four basic modes (its .tower:
    # TargetingMode First, no AvailableTargetModes -> allowed_target_modes' defaults). Other commands stay refused.
    t, why = _find_tower(ms, sa.player, a.tower_id, subtower=True)
    if t is None:
        return reject(why)
    if a.mode not in TARGET_MODE_FLAGS or a.mode not in allowed_target_modes(ms, gd, t):
        return reject(RejectReason.INVALID_TARGET_MODE)
    changed = a.mode != t.targeting
    t.targeting = a.mode
    if changed:
        # [tv2-sub] CONFIRMED the upgrade screen's ChangeTargetMode (0x10066b108 / 0x1006cc3f6) and the network
        # handler (0x10021d0f2) call CBaseTower::SetTargetMode(mode, true) @0x1002b1ce0, which runs
        # FirePlacementSequence (@0x1002b1cfc: slots whose DisabledOnTargetModes has the new mode are skipped): a Sub
        # switched to Submerged fires its Submerge (slot 7) / Support (slot 5) weapons at once. The UI always picks
        # another mode, so a same-mode request (e.g. derived from a trace where an upgrade set it) only sets it.
        from bloonsim.engine import towers as _towers

        _towers._fire_placement_sequence(ms.sides[t.owner], gd, ctx, t, _towers.spec(gd, t, _towers.ctx_policy(ctx)))
    ctx.emit(Event(kind=EventKind.TARGETING_CHANGED, tick=ctx.tick, player=sa.player, side=sa.player,
                   data={"tower_id": t.id, "mode": a.mode}))
    return _ok(ctx, sa, tower_id=t.id)


def _do_aim(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    a = sa.action
    t, why = _find_tower(ms, sa.player, a.tower_id)
    if t is None:
        return reject(why)
    from bloonsim.engine.towers import aim_passive_towers, set_manual_target

    if t.targeting == "ManualPassive":
        # [aim-shared] a Dartling's aim is the field's one cursor point: every ManualPassive tower of the player that
        # the point does not hit turns to it (CTowerManager::SetManualTargetPositions, the mirror's event-26 handler
        # and the owner's CTowerManager::Input alike), not only the tower the event names
        aimed = aim_passive_towers(ms.sides[t.owner], gd, int(t.owner), f32(a.x), f32(a.y))
    else:
        set_manual_target(t, f32(a.x), f32(a.y))  # [tv2-dartling] also turns the tower (SetManualTargetPosition)
        aimed = [t]
    # [dec-aim] an explicit aim ends the auto-aim stand-in for this tower (engine.weapons.auto_aim_point). [d9-aims]
    # Set under hand_aim "off" too (inert there): a real-trace replay runs "off" and its fork bases run "auto"
    # (trace.humanpos.FORK_CONFIG), so the human's recorded aims survive into the fork and only the towers nobody
    # aimed (the bot's own fork placements) get the stand-in. fs_actions.cpp do_aim sets it the same way.
    for x in aimed:
        x.flags["hand_aimed"] = True
    return _ok(ctx, sa, tower_id=t.id)


def _do_ability(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import abilities
    from bloonsim.match.events import Event, EventKind

    a = sa.action
    t, why = _find_tower(ms, sa.player, a.tower_id)
    if t is None:
        return reject(why)
    from bloonsim.engine.tasks import powers_sabotage as _sab
    from bloonsim.match.actions import RejectReason

    if _sab.ui_feature_disabled(ms, sa.player, _sab.FEATURE_ABILITIES):
        # [pw-sabotage] Deactivated Abilities: CAbilityButton::Process @0x10033c2b8 disables the ability buttons while
        # profile+0x360 > 0 (also CTowerSelectionScreen::ButtonPressed 0x100576e30)
        return reject(RejectReason.ABILITIES_BLOCKED)
    reason = abilities.use_ability(ms, gd, ctx, sa.player, a.tower_id, a.slot,
                                   target_tower_id=getattr(a, "target_tower_id", None), begin=True)
    if reason is not None:
        return reject(reason)
    ctx.emit(Event(kind=EventKind.ABILITY_USED, tick=ctx.tick, player=sa.player, side=sa.player,
                   data={"tower_id": a.tower_id, "slot": a.slot}))
    return _ok(ctx, sa, tower_id=a.tower_id)


def _do_command(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import subtowers

    a = sa.action
    t, why = _find_tower(ms, sa.player, a.tower_id)
    if t is None:
        return reject(why)
    fn = getattr(subtowers, "tower_command", None)
    if fn is None:
        raise NotImplementedError("WS4: engine.subtowers.tower_command")
    reason = fn(ms, gd, ctx, sa.player, a.tower_id, a.command, a.args, a.target_tower_id)
    if reason is not None:
        return reject(reason)
    return _ok(ctx, sa, tower_id=a.tower_id)


def _do_send(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.match import sends

    return sends.buy_send(ms, gd, ctx, sa.player, sa.action, sa.seq)


def _do_power(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.match import powers
    from bloonsim.match.actions import RejectReason

    if sa.action.power not in (t.power for t in ms.players[sa.player].powers):
        return reject(RejectReason.NOT_IN_LOADOUT)
    return powers.activate_power(ms, gd, ctx, sa.player, sa.action, sa.seq)


def _do_collect(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import collectables

    gained = collectables.collect_at(ms, gd, ctx, sa.player, f32(sa.action.x), f32(sa.action.y))
    return _ok(ctx, sa, cash=gained)


def _do_collect_ids(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[collects] a recorded pickup event: exactly the listed own pickups (``engine.collectables.collect_ids``)."""
    from bloonsim.engine import collectables

    gained = collectables.collect_ids(ms, gd, ctx, sa.player, tuple(int(i) for i in sa.action.ids))
    return _ok(ctx, sa, cash=gained)


def _do_hover(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import collectables

    claimed = collectables.hover_collect(ms, gd, ctx, sa.player, f32(sa.action.x), f32(sa.action.y),
                                         claim=sa.action.claim)
    return _ok(ctx, sa, claimed=claimed)


def _do_withdraw(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    from bloonsim.engine import collectables

    t, why = _find_tower(ms, sa.player, sa.action.tower_id)
    if t is None:
        return reject(why)
    gained = collectables.withdraw_bank(ms, gd, ctx, sa.player, sa.action.tower_id)
    return _ok(ctx, sa, cash=gained)


def _do_sandbox_spawn(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[sandbox] ``CSandboxHud::SendBloons`` @0x10035a4fa: build the bloon, Camo / Regen when toggled, then
    ``CBloonManager::Add(b, sent=true, true)`` on the player's own field during input, i.e. before this tick's
    BLOONS phase (so it moves in the tick it is added)."""
    from bloonsim.engine.bloons import add_bloon
    from bloonsim.match.actions import RejectReason

    a = sa.action
    if not ms.config.sandbox:
        return reject(RejectReason.UNSUPPORTED, why="SandboxSpawn needs MatchConfig.sandbox")
    if a.bloon not in gd.bloons:
        return reject(RejectReason.INVALID_ARGUMENT, why=f"unknown bloon {a.bloon!r}")
    bid = add_bloon(ms.sides[sa.player], gd, ctx, a.bloon, sent=True, camo=bool(a.camo), regrow=bool(a.regrow))
    return _ok(ctx, sa, bloon_id=bid)


def _do_sandbox_start_round(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[sandbox] ``CSandboxHud::StartSandboxRound`` @0x10035b988: ignored while the HUD's round flag (+0x4e0) is set
    (a sandbox round is running; cleared by ClearBloons / the round end) or the number is outside 1..99
    (0x10035ba38), else ``CRoundManager::StartRound`` on the player's field (match.rounds.sandbox_start_round)."""
    from bloonsim.match import rounds
    from bloonsim.match.actions import RejectReason

    n = int(sa.action.round)
    if not ms.config.sandbox:
        return reject(RejectReason.UNSUPPORTED, why="SandboxStartRound needs MatchConfig.sandbox")
    if not 1 <= n <= 99:
        return reject(RejectReason.INVALID_ARGUMENT, why=f"round {n} outside 1..99")
    if ms.sides[sa.player].round.active:
        return reject(RejectReason.INVALID_ARGUMENT, why="a sandbox round is already running")
    rounds.sandbox_start_round(ms, gd, ctx, sa.player, n)
    return _ok(ctx, sa, round=n)


def _do_host_start_round(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[spectator] The spectator's round timer for ``round`` fires in this tick's ROUND_START_TIMERS
    (match.rounds.spectator_round_timer): CGameScreen::StartRound without the host part, on both fields."""
    from bloonsim.match import rounds
    from bloonsim.match.actions import RejectReason

    n = int(sa.action.round)
    if not _message_rounds(ms):
        # (the rejection texts stay as before [client]: they are part of a headless match's digest)
        return reject(RejectReason.UNSUPPORTED, why="HostStartRound needs MatchConfig.spectator")
    if n < 1:
        return reject(RejectReason.INVALID_ARGUMENT, why=f"round {n} < 1")
    # [spec-field] the acting player's field only: a spectator starts each mirror on its own (rounds.spectator_field_start)
    rounds.spectator_round_timer(ms, ctx, n, slot=int(sa.player) if ms.config.spectator else None)
    return _ok(ctx, sa, round=n)


def _message_rounds(ms) -> bool:  # noqa: ANN001
    """[spectator] / [client] the round-start messages are inputs: a spectator or a guest client."""
    from bloonsim.match.client import is_guest

    return bool(ms.config.spectator) or is_guest(ms.config, int(ms.config.unknowns.host_slot))


def _do_host_round_scheduled(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[spectator] SHostStartingARound arrival: ReSeedTowers on both fields (match.rounds.spectator_reseed); [client]
    on a guest also the message's timer (``threshold`` given: match.rounds.message_timer)."""
    from bloonsim.match import rounds
    from bloonsim.match.actions import RejectReason

    if not _message_rounds(ms):
        return reject(RejectReason.UNSUPPORTED, why="HostRoundScheduled needs MatchConfig.spectator")
    rounds.spectator_reseed(ms, ctx)
    seed = getattr(sa.action, "seed", None)
    if seed is not None:
        # [seeds] the message's CRoundFactory seed (+0x1c): the next round is generated from it (start_round seeds
        # round_rng from RoundState.round_seed; a spectator's start draws no seed of its own)
        ms.round.round_seed = int(seed)
    thr = getattr(sa.action, "threshold", None)
    if thr is None:  # a spectator's message (the result as before [client])
        return _ok(ctx, sa, round=int(sa.action.round))
    kept = rounds.message_timer(ms, ctx, int(sa.action.round), float(thr))
    return _ok(ctx, sa, round=int(sa.action.round), timer_kept=kept)


def _do_opponent_round_complete(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[client-rc] The guest's SOpponentRoundComplete arrives at a host client (``actions.OpponentRoundComplete``):
    the same handling as the network message (``match.rounds.handle_round_complete``: +4.0 s for round + 1)."""
    from bloonsim.match import rounds
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.client import is_guest

    cfg = ms.config
    if not getattr(cfg, "recorded_opponent_rounds", False) or cfg.local_slot is None or is_guest(
            cfg, int(cfg.unknowns.host_slot)):
        return reject(RejectReason.UNSUPPORTED, why="OpponentRoundComplete needs a host client with "
                                                    "MatchConfig.recorded_opponent_rounds")
    n = int(sa.action.round)
    rounds.opponent_round_complete(ms, ctx, n)
    return _ok(ctx, sa, round=n)


def _do_set_lives(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[spectator] Network event 9 on the acting player's (mirror) field: lives = value (@0x10021d242)."""
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.client import is_mirror

    if not is_mirror(ms.config, sa.player):
        return reject(RejectReason.UNSUPPORTED, why="SetLives needs MatchConfig.spectator")
    ms.players[sa.player].lives = int(sa.action.lives)
    return _ok(ctx, sa, lives=int(sa.action.lives))


def _do_game_over(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[client] The opponent's game-over message on a mirror field (actions.GameOver): the acting player loses (END_CHECK
    ends the match in this tick)."""
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.client import is_mirror

    if not is_mirror(ms.config, sa.player):
        return reject(RejectReason.UNSUPPORTED, why="GameOver needs a mirror field")
    ms.players[sa.player].game_over = True
    return _ok(ctx, sa)


def _do_same_frame(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[draw] actions.SameFrame: no weapon draw before this tick's towers."""
    ctx.same_frame = True
    return _ok(ctx, sa)


def _do_set_cash(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[spectator] The mirror's cash (and income) as recorded (actions.SetCash)."""
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.client import is_mirror

    if not is_mirror(ms.config, sa.player):
        return reject(RejectReason.UNSUPPORTED, why="SetCash needs MatchConfig.spectator")
    p = ms.players[sa.player]
    p.cash = float(sa.action.cash)
    if sa.action.income is not None:
        p.income = float(sa.action.income)
    return _ok(ctx, sa, cash=p.cash)


def _do_remove_bloon(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[spectator] Mirror-only empty-region removal (actions.RemoveBloon): ``engine.bloons.remove_bloon`` of the live,
    unpopped bloon of that type nearest the recorded distance; [park] else of a popped one (its children not spawned
    yet: the region deletes a popped parent before its children appear, park trace 12106 / 23116)."""
    from bloonsim.engine import bloons as B
    from bloonsim.match.actions import REMOVE_BLOON_TOL, RejectReason
    from bloonsim.match.client import is_mirror

    if not is_mirror(ms.config, sa.player):
        return reject(RejectReason.UNSUPPORTED, why="RemoveBloon needs MatchConfig.spectator")
    side = ms.sides[sa.player]
    b = side.bloons
    order = B.tables(gd).order
    for popped in (False, True):
        best, err = None, float(REMOVE_BLOON_TOL)
        for row in range(b.n):
            if not b.alive[row] or bool(b.popped[row]) != popped or order[int(b.type_idx[row])] != sa.action.bloon:
                continue
            e = abs(float(b.distance[row]) - float(sa.action.distance))
            if e <= err:
                best, err = row, e
        if best is not None:
            bid = int(b.id[best])
            B.remove_bloon(side, best, counts_as_popped=True)
            return _ok(ctx, sa, bloon_id=bid, **({"popped": True} if popped else {}))
    return reject(RejectReason.INVALID_ARGUMENT, why="no such bloon")


def _do_set_cursor(ms, gd, ctx, sa, reject):  # noqa: ANN001, ANN202
    """[verify2] Store the player's cursor (``SetCursor``); :func:`apply_cursor` hands it to FollowPlayer aircraft."""
    a = sa.action
    ms.players[sa.player].cursor = (f32(float(a.x)), f32(float(a.y)))
    return _ok(ctx, sa)


def apply_cursor(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """[verify2] ``CAircraftManager::Input`` @0x100101ebc (every frame, before the step): each aircraft in
    FollowPlayer (mode +0x340 == 4) of a player with a known cursor gets ``SetMovementTarget(cursor)``
    @0x10029fe76."""
    from bloonsim.engine import aircraft as air

    for p, pl in enumerate(ms.players):
        if pl.cursor is None:
            continue
        for t in ms.sides[p].towers.values():
            if t.kind != "aircraft":
                continue
            st = air.state(t)
            if st is not None and st.mode == air.FOLLOW_PLAYER:
                st.move_target = pl.cursor


def _build_dispatch() -> dict[type, Callable[..., "ActionResult"]]:
    from bloonsim.match import actions as A

    return {A.PlaceTower: _do_place, A.UpgradeTower: _do_upgrade, A.SellTower: _do_sell,
            A.SetTargeting: _do_targeting, A.SetAimPoint: _do_aim, A.UseAbility: _do_ability,
            A.TowerCommand: _do_command, A.SendBloons: _do_send, A.ActivatePower: _do_power,
            A.CollectAt: _do_collect, A.HoverCollect: _do_hover, A.WithdrawBank: _do_withdraw, A.SandboxSpawn: _do_sandbox_spawn,
            A.SandboxStartRound: _do_sandbox_start_round, A.SetCursor: _do_set_cursor,
            A.HostStartRound: _do_host_start_round, A.HostRoundScheduled: _do_host_round_scheduled,
            A.SetLives: _do_set_lives, A.GameOver: _do_game_over, A.SameFrame: _do_same_frame,A.SetCash: _do_set_cash, A.RemoveBloon: _do_remove_bloon,
            A.CollectIds: _do_collect_ids, A.OpponentRoundComplete: _do_opponent_round_complete}


_DISPATCH = _build_dispatch()
