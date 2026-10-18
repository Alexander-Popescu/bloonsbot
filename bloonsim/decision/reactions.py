"""The defender's reactions to a rush, and the one reaction policy shared by the forks and the live player (B3).

Two parts:

* **Reaction catalogue** (:func:`reaction_catalogue`): what the defending player can actually execute at this moment,
  read from a (belief) state: its Tower and Track powers with a use left (Tower Boost and its variants, Red Hot
  Spikes, glue / acid / bundles / pineapples / lightning piles placed on its sent route, Glue Storm, Spike Storm,
  Shield, Juggerlanche), selling its eco towers to fund upgrades (``sell_buy``), emergency purchases from a candidate
  list (the base plan's next steps and single upgrades / new towers, funded by cash and, when short, eco sells:
  ``buy:<label>``), targeting changes of its attack towers (``target:Strong`` / ``target:First``) and ability use
  (``abilities``). Bloon, Economy and Sabotage powers act on the opponent or the economy and are not defensive
  reactions. Each :class:`Reaction` carries its actions, fixed when the catalogue is built (the fork and the live
  player issue the same actions), and a ``price`` (scarce resources: a free targeting change before a power use
  before an eco sell).
* **The policy** (:class:`ReactionPolicy`): one object owned by the live player. The vulnerability finder arms
  copies of it (:meth:`ReactionPolicy.fork_copy`) with candidate reaction sets inside its forks; the live player arms
  the set the finder chose (:meth:`ReactionPolicy.arm`) and calls :meth:`ReactionPolicy.live` at every decision.
  Both run the same :meth:`ReactionPolicy.decide` on a :class:`ReactionView` of the same observable facts, so the
  fork's held / not-held verdict is the outcome of what the player will really do:

  - *trigger*: the opponent's sends whose first bloon appeared on our track (``Observation.own_field_sends``
    entries flagged ``new``; the forks see the same fact at the same decision: :class:`.vulnfinder.VulnForker`)
    add their RBE to a sliding window of ``window_s``; the policy triggers at the first decision where
    the window holds the arming's gate (``gate_rbe``, at least ``min_rbe``: a rush, not an eco send), or
    (``on_leak``) where our lives dropped since the previous decision;
  - *delay*: it acts ``delay_ticks`` after the trigger (the bot sees the rush, then reacts), at its decision
    cadence; the armed set is active only from ``armed_from`` (the tick the think's result applies);
  - *actions*: every armed reaction's actions, in order (sells before purchases), once; an action refused because
    it was not possible yet (power cooling down, cash, ability not ready) is re-issued at the next decision, at most
    ``retries`` times;
  - *keep-last rule* (the scripted boost policy, ``meta.json`` ``keep_one_until_round``): a power's last use is not
    in the catalogue before that round unless our lives are at most ``emergency_lives``; the fork and the live
    player read the rule from the same :class:`ReactionConfig`.

The kill finder (:mod:`.killfinder`) models the *opponent's* reactions with the shared helpers here
(:func:`rhs_point`, :func:`sell_buy_actions`, :data:`ECO_TOWERS`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from bloonsim.analysis._core import TOWER_BOOST

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState

RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
#: tower types a defender sells for cash under pressure (those present in the game data)
ECO_TOWERS: tuple[str, ...] = ("BananaFarm", "MonkeyBank")
#: Red Hot Spikes (and other placed track powers): fraction of the defender's sent route
RHS_FRACTION = 0.85
#: power categories whose powers help the defender's own field
DEFENSIVE_CATEGORIES: tuple[str, ...] = ("Tower", "Track")
#: reject reasons worth a retry at the next decision (the action may become possible)
RETRY_REASONS: frozenset[str] = frozenset({"power_not_ready", "power_locked", "insufficient_cash",
                                           "ability_not_ready"})


# ------------------------------------------------------------------------------------------------------------------
# shared helpers (also used by the kill finder for the opponent's reactions)
# ------------------------------------------------------------------------------------------------------------------

_TRACK_POINTS: dict[tuple[str, str, str, int], tuple[float, float] | None] = {}


def track_point(gd: "GameData", map_name: str, map_side: str, power: str = RED_HOT_SPIKES,
                fraction: float = RHS_FRACTION) -> tuple[float, float] | None:
    """A valid placement spot for track power ``power`` on ``map_side``'s sent route near ``fraction`` of its length
    (the leak path near the exit; cached)."""
    key = (power, map_name, map_side, int(round(fraction * 1000)))
    if key not in _TRACK_POINTS:
        from bloonsim.players.scripted import FieldGeometry, SpotPlanner

        pd = gd.powers.get(power)
        if pd is None:
            _TRACK_POINTS[key] = None
        else:
            geom = FieldGeometry.from_game_data(gd, map_name, map_side, (), pd.tower_type)
            _TRACK_POINTS[key] = SpotPlanner(geom, 8.0).route_point(fraction, geom.on_path)
    return _TRACK_POINTS[key]


def rhs_point(gd: "GameData", map_name: str, map_side: str, fraction: float = RHS_FRACTION
              ) -> tuple[float, float] | None:
    """A valid Red Hot Spikes spot on ``map_side``'s sent route near ``fraction`` of its length (cached)."""
    return track_point(gd, map_name, map_side, RED_HOT_SPIKES, fraction)


def _towers(ms: "MatchState", gd: "GameData", side: int) -> list[Any]:
    sd = ms.sides[side]
    return sorted((t for t in sd.towers.values() if t.kind == "tower" and t.type_name in gd.towers),
                  key=lambda t: t.id)


def sell_values(ms: "MatchState", gd: "GameData", side: int, types: Iterable[str] = ECO_TOWERS
                ) -> list[tuple[int, float]]:
    """(tower id, sell value) of ``side``'s towers of ``types``, by id."""
    from bloonsim.engine.towers import sell_value

    sd = ms.sides[side]
    eco = {t for t in types if t in gd.towers}
    return [(t.id, float(sell_value(t, gd, int(sd.round.round), unknowns=ms.config.unknowns)))
            for t in _towers(ms, gd, side) if t.type_name in eco]


def sell_buy_actions(ms: "MatchState", gd: "GameData", side: int, *, eco_types: Iterable[str] = ECO_TOWERS,
                     cash: float | None = None) -> tuple[list[Any], list[Any]]:
    """(sells, upgrades): the eco towers' SellTower actions and the upgrades ``side`` can then afford (its cash, or
    ``cash``, plus the sell values), cheapest legal upgrade first (repeatedly, over every attack tower)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.match.actions import SellTower, UpgradeTower

    eco = {t for t in eco_types if t in gd.towers}
    total = float(ms.players[side].cash) if cash is None else float(cash)
    sells = []
    for tid, v in sell_values(ms, gd, side, eco):
        sells.append(SellTower(tid))
        total += v
    towers = _towers(ms, gd, side)
    pm = float(gd.rules.price_modifier)
    tiers = {t.id: list(tiers_of(tuple(t.upgrade_seq))) for t in towers if t.type_name not in eco}
    types = {t.id: t.type_name for t in towers}
    ups = []
    while True:
        best = None
        for tid, (p1, p2) in tiers.items():
            td = gd.towers[types[tid]]
            for path, (n1, n2) in ((0, (p1 + 1, p2)), (1, (p1, p2 + 1))):
                tier = (p1, p2)[path]
                prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
                if tier >= len(prices) or not is_legal_combo(gd, types[tid], n1, n2):
                    continue
                c = float(prices[tier]) * pm
                if c <= total and (best is None or (c, tid, path) < best[:3]):
                    best = (c, tid, path)
        if best is None:
            break
        c, tid, path = best
        total -= c
        tiers[tid][path] += 1
        ups.append(UpgradeTower(tid, path))
    return sells, ups


def power_ready_tick(ms: "MatchState", gd: "GameData", side: int, power: str) -> int:
    """First tick ``side``'s ``power`` is ready (its tracker accumulates float32 dt every tick)."""
    from bloonsim.constants import DT
    from bloonsim.match import powers as mp

    t = mp.tracker(ms, side, power)
    if t is None:
        return int(ms.tick)
    cd = float(mp.cooldown_of(ms, gd, side, power))
    return int(ms.tick) + max(0, int(math.ceil((cd - float(t.elapsed)) / float(DT))))


def send_rbe(gd: "GameData", bloonset: str) -> int:
    """RBE of one send of ``bloonset`` (quantity x the bloon's RBE)."""
    d = gd.send(bloonset)
    return int(d.quantity) * int(gd.bloons[d.bloon].rbe)


def action_key(a: Any) -> tuple:
    """Identity of an action for matching results (ignores engine-filled fields such as ``rng_state``)."""
    return (type(a).__name__,) + tuple((k, getattr(a, k)) for k in getattr(a, "__dataclass_fields__", {})
                                       if k != "rng_state")


# ------------------------------------------------------------------------------------------------------------------
# configuration and reactions
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class PowerReserve:
    """Keep-last rule of one power: its last use waits until ``keep_one_until_round`` unless lives <=
    ``emergency_lives`` (the scripted ``PowerPolicy`` fields of the same names)."""

    keep_one_until_round: int = 0
    emergency_lives: int = 0


@dataclass(frozen=True, slots=True)
class ReactionConfig:
    """The policy's rules (tuning, not game behaviour). Ticks are 1/60 s."""

    delay_ticks: int = 15  # the bot sees the rush, then acts (0.25 s)
    min_rbe: float = 60.0  # RBE started on our field within ``window_s`` that makes a rush
    window_s: float = 8.0
    on_leak: bool = True  # a life lost also triggers
    retries: int = 30  # re-issues of an action refused as not possible yet (one per decision)
    ready_slack_s: float = 5.0  # a power still cooling down is offered when ready within this many seconds
    track_fraction: float = RHS_FRACTION  # placed track powers: fraction of our sent route
    eco_types: tuple[str, ...] = ECO_TOWERS
    target_modes: tuple[str, ...] = ("Strong", "First")  # targeting reactions offered
    reserves: tuple[tuple[str, PowerReserve], ...] = ()  # power -> keep-last rule
    powers: bool = True
    sell_buy: bool = True
    buys: bool = True
    targeting: bool = True
    abilities: bool = True

    def reserve(self, power: str) -> PowerReserve:
        for name, r in self.reserves:
            if name == power:
                return r
        return PowerReserve()

    @classmethod
    def from_script(cls, script_cfg: Any, **kw: Any) -> "ReactionConfig":
        """The keep-last rules of a scripted strategy's ``tower_boost`` / ``red_hot_spikes`` policies (one boost
        policy for the fork and the reflex layer: B3)."""
        names = script_cfg.power_names
        res = []
        for name, pol in ((names.tower_boost, script_cfg.tower_boost), (names.red_hot_spikes, script_cfg.red_hot_spikes)):
            if pol.keep_one_until_round or pol.emergency_lives:
                res.append((name, PowerReserve(int(pol.keep_one_until_round), int(pol.emergency_lives))))
        return cls(reserves=tuple(res), track_fraction=float(script_cfg.red_hot_spikes.path_fraction), **kw)


@dataclass(frozen=True, slots=True)
class Reaction:
    """One executable reaction: ``actions`` issued in order at the policy's trigger (+ delay)."""

    key: str
    kind: str  # "power" | "sell_buy" | "buy" | "target" | "ability"
    actions: tuple[Any, ...]
    price: float  # preference: lower = cheaper in scarce resources (tie-break by key)
    power: str | None = None
    cost: float = 0.0  # cash spent (buy / sell_buy upgrades), sell value given up included in ``note``
    note: str = ""


def reaction_set_key(rs: Sequence[Reaction]) -> str:
    return "+".join(r.key for r in rs) if rs else "none"


def power_allowed(cfg: ReactionConfig, power: str, uses_left: int, round_: int, lives: int) -> bool:
    """The keep-last rule (fork and live player alike)."""
    if uses_left <= 0:
        return False
    if uses_left == 1:
        r = cfg.reserve(power)
        if round_ < r.keep_one_until_round and not (r.emergency_lives > 0 and lives <= r.emergency_lives):
            return False
    return True


def reaction_catalogue(ms: "MatchState", gd: "GameData", side: int, cfg: ReactionConfig, *,
                       candidates: Sequence[Any] = ()) -> list[Reaction]:
    """Every reaction ``side`` can execute on ``ms`` (see the module docstring), cheapest first. ``candidates``:
    emergency purchases (objects with ``actions``, ``cost``, ``label``: ``search.DefenceCandidate``)."""
    from bloonsim.match.actions import ActivatePower, SellTower, SetTargeting, UseAbility

    out: list[Reaction] = []
    pl = ms.players[side]
    sd = ms.sides[side]
    rnd = int(ms.round.current)
    lives = int(pl.lives)
    if cfg.powers:
        from bloonsim.fast.powers import native_power

        for t in pl.powers:
            pd = gd.powers.get(t.power)
            if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
                continue
            if not power_allowed(cfg, t.power, int(t.max_uses - t.uses), rnd, lives):
                continue
            if not native_power(gd, t.power):
                continue
            if power_ready_tick(ms, gd, side, t.power) > int(ms.tick) + int(round(cfg.ready_slack_s * 60.0)):
                continue  # cooling down beyond the slack: not executable at this moment
            if pd.placement_mode == "Tower":
                pt = track_point(gd, sd.map_name, sd.map_side, t.power, cfg.track_fraction)
                if pt is None:
                    continue
                act: Any = ActivatePower(t.power, x=pt[0], y=pt[1])
            elif pd.placement_mode in ("InstantUse", ""):
                act = ActivatePower(t.power)
            else:  # TargetTower: none among the defensive powers
                continue
            rank = 0.0 if t.power == TOWER_BOOST else 1.0 if t.power == RED_HOT_SPIKES else 2.0
            out.append(Reaction(key=t.power.split("_", 1)[-1], kind="power", actions=(act,), price=10.0 + rank,
                                power=t.power))
    towers = _towers(ms, gd, side)
    eco = {t for t in cfg.eco_types if t in gd.towers}
    attack = [t for t in towers if t.type_name not in eco]
    if cfg.targeting and attack:
        from bloonsim.match.match import allowed_target_modes

        for mode in cfg.target_modes:
            acts = tuple(SetTargeting(t.id, mode) for t in attack
                         if t.targeting != mode and mode in allowed_target_modes(ms, gd, t))
            if acts:
                out.append(Reaction(key=f"target:{mode}", kind="target", actions=acts, price=1.0))
    if cfg.abilities and attack:
        from bloonsim.engine.abilities import tower_ability_slots

        acts = []
        for t in attack:
            for slot in tower_ability_slots(gd, t):
                acts.append(UseAbility(t.id, slot))
        if acts:
            out.append(Reaction(key="abilities", kind="ability", actions=tuple(acts), price=2.0))
    sv = sell_values(ms, gd, side, eco)
    cash = float(pl.cash)
    if cfg.sell_buy and sv:
        sells, ups = sell_buy_actions(ms, gd, side, eco_types=eco)
        if ups:
            out.append(Reaction(key="sell_buy", kind="sell_buy", actions=tuple(sells) + tuple(ups),
                                price=50.0 + len(sells), cost=sum(v for _, v in sv) + cash,
                                note=f"sell {len(sells)} for {sum(v for _, v in sv):.0f}, {len(ups)} upgrades"))
    if cfg.buys:
        for c in candidates:
            cost = float(c.cost)
            sells_needed: list[Any] = []
            have = cash
            for tid, v in sorted(sv, key=lambda x: (x[1], x[0])):  # cheapest eco first
                if have >= cost:
                    break
                sells_needed.append(SellTower(tid))
                have += v
            if have < cost:
                continue
            out.append(Reaction(key=f"buy:{c.label}", kind="buy", actions=tuple(sells_needed) + tuple(c.actions),
                                price=20.0 + cost / 100.0 + 10.0 * len(sells_needed), cost=cost,
                                note=f"{len(sells_needed)} eco sells"))
    out.sort(key=lambda r: (r.price, r.key))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the policy
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class ReactionView:
    """What the policy reads at one decision: the tick, our lives, the RBE of each opponent send whose first bloon
    appeared on our track since the previous decision (before ``tick``), and the results of our own actions since then
    ((action, accepted, reason))."""

    tick: int
    lives: int
    started: Sequence[int] = ()
    results: Sequence[tuple[Any, bool, str | None]] = ()


@dataclass(slots=True)
class _Issued:
    action: Any
    retries: int


@dataclass(slots=True)
class PolicyLog:
    tick: int
    what: str


class ReactionPolicy:
    """The one reaction policy (module docstring). Plain Python state; :meth:`fork_copy` gives an independent copy
    with the same memory (the started-sends window, the last lives seen) and another armed set."""

    def __init__(self, gd: "GameData", side: int, cfg: ReactionConfig | None = None) -> None:
        self.gd = gd
        self.side = int(side)
        self.cfg = cfg or ReactionConfig()
        self.armed: tuple[Reaction, ...] = ()
        self.armed_from = 0
        self.gate_rbe = float(self.cfg.min_rbe)
        self.window: list[tuple[int, int]] = []  # (decision tick first seen, rbe)
        self.last_lives: int | None = None
        self.triggered_at: int | None = None
        self.fired = False
        self.queue: list[_Issued] = []  # to issue at the next decision (retries)
        self.waiting: list[_Issued] = []  # issued, result not seen yet
        self.log: list[PolicyLog] = []
        #: fork copies: (set, tick, gate) armed at the first decision at or after tick
        self._next_arm: tuple[tuple[Reaction, ...], int, float | None] | None = None
        #: live: RBE of the opponent's waves whose first bloon was seen on our track (``Observation.own_field_sends``
        #: entries flagged ``new``) since the previous decision, and the tick of the last observation read
        self._pending: list[int] = []
        self._obs_tick = -1
        self._rbe: dict[str, int] = {}

    # ---- arming ----
    def arm(self, reactions: Sequence[Reaction], from_tick: int, gate_rbe: float | None = None) -> None:
        """Arm ``reactions`` from ``from_tick`` on (replaces the armed set; a new trigger is needed; actions already
        issued keep their retries). ``gate_rbe``: the trigger's RBE threshold for this arming (at least
        ``cfg.min_rbe``; the finder scales it with the rushes it judged, so eco sends do not fire the reactions)."""
        self.armed = tuple(reactions)
        self.armed_from = int(from_tick)
        self.gate_rbe = max(float(self.cfg.min_rbe), float(gate_rbe or 0.0))
        self.triggered_at = None
        self.fired = False
        self._next_arm = None
        self.log.append(PolicyLog(int(from_tick), f"arm {reaction_set_key(self.armed)} gate {self.gate_rbe:.0f}"))

    def fork_copy(self, reactions: Sequence[Reaction] | None = None, from_tick: int | None = None,
                  gate_rbe: float | None = None) -> "ReactionPolicy":
        """A copy for a fork: the same memory and armed set; with ``reactions``, that set is armed at the first
        decision at or after ``from_tick`` (the tick the think's result applies in the live player, which then calls
        :meth:`arm`; until then the current set stays armed, as it does live)."""
        p = ReactionPolicy.__new__(ReactionPolicy)
        p.gd, p.side, p.cfg = self.gd, self.side, self.cfg
        p.armed, p.armed_from, p.gate_rbe = self.armed, self.armed_from, self.gate_rbe
        p.window = list(self.window)
        p.last_lives = self.last_lives
        p.triggered_at, p.fired = self.triggered_at, self.fired
        p.queue = [_Issued(i.action, i.retries) for i in self.queue]
        p.waiting = [_Issued(i.action, i.retries) for i in self.waiting]
        p.log = []
        p._next_arm = self._next_arm
        p._pending, p._obs_tick, p._rbe = list(self._pending), self._obs_tick, self._rbe
        if reactions is not None:
            p._next_arm = (tuple(reactions), int(self.armed_from if from_tick is None else from_tick),
                           gate_rbe)
        return p

    @property
    def idle(self) -> bool:
        """Nothing left to do until re-armed (fired and every action answered, or nothing armed) and no arming
        scheduled with a non-empty set."""
        if self._next_arm is not None and self._next_arm[0]:
            return False
        return (not self.armed or self.fired) and not self.queue and not self.waiting

    @property
    def responding(self) -> bool:
        """Triggered and armed: the rush response is under way (the live player pauses eco and builds)."""
        return self.triggered_at is not None and bool(self.armed)

    def responding_at(self, tick: int) -> bool:
        """The policy triggered on a rush within the last ``window_s`` (or still has actions to issue)."""
        if self.triggered_at is None or not self.armed:
            return False
        return not self.idle or int(tick) - self.triggered_at <= int(round(self.cfg.window_s * 60.0))

    # ---- the decision ----
    def decide(self, view: ReactionView) -> list[Any]:
        cfg = self.cfg
        t = int(view.tick)
        if self._next_arm is not None and t >= self._next_arm[1]:
            self.arm(self._next_arm[0], t, self._next_arm[2])
        for rbe in view.started:
            self.window.append((t, int(rbe)))
        span = int(round(cfg.window_s * 60.0))
        if self.window and t - self.window[0][0] > span:
            self.window = [w for w in self.window if t - w[0] <= span]
        leak = self.last_lives is not None and view.lives < self.last_lives
        self.last_lives = int(view.lives)
        if view.results and self.waiting:
            for act, ok, why in view.results:
                k = action_key(act)
                for i, w in enumerate(self.waiting):
                    if action_key(w.action) == k:
                        self.waiting.pop(i)
                        if not ok and w.retries > 0 and why in RETRY_REASONS:
                            self.queue.append(_Issued(w.action, w.retries - 1))
                        break
        if not self.armed or t < self.armed_from:
            return []
        if self.triggered_at is None:
            rbe = sum(r for _, r in self.window)
            if rbe >= self.gate_rbe or (cfg.on_leak and leak):
                self.triggered_at = t
                self.log.append(PolicyLog(t, f"trigger rbe={rbe} leak={leak}"))
            else:
                return []
        if t < self.triggered_at + cfg.delay_ticks:
            return []
        if not self.fired:
            self.fired = True
            for r in self.armed:
                for a in r.actions:
                    self.queue.append(_Issued(a, cfg.retries))
        if not self.queue:
            return []
        out = [i.action for i in self.queue]
        self.waiting.extend(self.queue)
        self.queue = []
        self.log.append(PolicyLog(t, "issue " + ",".join(type(a).__name__ for a in out)))
        return out

    # ---- live ----
    def observe(self, obs: "Observation") -> None:
        """Read one Observation (call it with every observation, also those without a decision): the opponent's
        waves whose first bloon appeared on our track since the previous observation (``own_field_sends`` entries
        flagged ``new``) are kept for the next decision. An observation already read is ignored."""
        if int(obs.tick) <= self._obs_tick:
            return
        self._obs_tick = int(obs.tick)
        for e in obs.own_field_sends:
            if e[5]:
                name = e[1]
                if name not in self._rbe:
                    self._rbe[name] = send_rbe(self.gd, name)
                self._pending.append(self._rbe[name])

    def live_view(self, obs: "Observation") -> ReactionView:
        """The view from the Observation alone: the waves seen since the previous decision, our lives and the
        results of our actions."""
        self.observe(obs)
        started, self._pending = self._pending, []
        results = [(r.action, bool(r.accepted), r.reason.value if r.reason is not None else None)
                   for r in obs.action_results]
        return ReactionView(tick=int(obs.tick), lives=int(obs.me.lives or 0), started=started, results=results)

    def live(self, obs: "Observation") -> list[Any]:
        """One live decision: the actions to submit now."""
        return self.decide(self.live_view(obs))


def reactions_by_key(reactions: Iterable[Reaction]) -> Mapping[str, Reaction]:
    return {r.key: r for r in reactions}


def with_delay(cfg: ReactionConfig, delay_ticks: int) -> ReactionConfig:
    return replace(cfg, delay_ticks=int(delay_ticks))


__all__ = ["ECO_TOWERS", "RED_HOT_SPIKES", "RHS_FRACTION", "PolicyLog", "PowerReserve", "Reaction", "ReactionConfig",
           "ReactionPolicy", "ReactionView", "action_key", "power_allowed", "power_ready_tick", "reaction_catalogue",
           "reaction_set_key", "rhs_point", "sell_buy_actions", "sell_values", "send_rbe", "track_point"]
