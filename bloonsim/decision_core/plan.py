"""The bot's plan: one file per map, ``decision_core/plans/<map>.json``, read here.

    {"map": "park", "left": {"defence": [step, ...]}, "right": {...}}

A map side's plan (:class:`Plan`) is one ordered list of defence steps. A step is an object with only the fields its
kind needs:

| kind      | fields                          | done when                                                        |
|-----------|---------------------------------|------------------------------------------------------------------|
| buy       | tower, spot                     | a tower of the type stands at the spot                           |
| upgrade   | tower, spot, path, tier         | that tower has ``tier`` upgrades on ``path`` (0 or 1)            |

Each step has an optional ``round`` (standing by the start of that round). ``spot`` is ``[x, y]`` on that map side.
What is done is read from the board. One executor (:func:`next`) plays the plan for the live player and every fork:
a step with a round is due from the start of the round before it and is bought as soon as the cash covers it. A
step without a round is bought only by the reaction (``react.defend``). The economy is not in the plan: the player
chooses it by payback time (``PlanPlayer._choose_eco_action``).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

PLANS_DIR = Path(__file__).resolve().parent / "plans"
KINDS = ("buy", "upgrade")
#: a tower is "at the spot" within this many pixels
SPOT_PX = 4.0


@dataclass(frozen=True)
class Params:
    """Every number the bot decides by (``react``, ``player``, ``danger`` and this module), one object a player
    carries (``player.PlanPlayer(params=)``) and passes to every function that reads one (``pr``); :data:`DEFAULT`
    holds today's values and the module-level names of the same name are read from it."""

    # ---- plan ----
    #: the round to whose end the economy is projected (a round number)
    END_ROUND: int = 19
    #: the least number of rounds counted ahead of the position's round, also past the end round
    MIN_ROUNDS_LEFT: int = 4
    #: half the starting lives: leaks down to here are free, every life below is kept if anything keeps it
    HALF_LIVES: int = 75
    #: the life budget (``react.within``): a fork's lives left, after ``DEFEND_MARGIN`` times its loss, are at least
    #: the larger of ``LIFE_FLOOR`` and ``LIFE_SHARE`` x our lives
    LIFE_FLOOR: int = 78
    LIFE_SHARE: float = 0.7712
    #: the lives above half are spread over this many rushes (:func:`spare`)
    BUFFER_RUSHES: int = 5
    #: the share of a farm's bananas counted (collection loss)
    FARM_COLLECT: float = 0.98
    #: a defence holds only if it would still hold with this many times the lives the fork loses
    DEFEND_MARGIN: float = 1.4294
    # ---- react ----
    #: the least a hold fork looks ahead (ticks); it runs on while a sent bloon is left (``run``'s ``sent``)
    HOLD_TICKS: int = 1200
    #: the player thinks this often (ticks)
    THINK_TICKS: int = 60
    #: the answers that hold are forked on with the plan and compared; of each resort at most this many
    HOLD_N: int = 3
    #: the cap of a fork with a send stream or ``run``'s ``sent`` (ticks)
    RUSH_TICKS: int = 3600
    #: the bloon sets tried per budget: the largest by total RBE, each plain, camo, regrow and camo regrow
    RUSH_N: int = 3
    #: a kill is guaranteed only when the fork's damage is at least his lives times this (latency, fork error)
    KILL_MARGIN: float = 1.175
    #: a kill candidate whose fork does no damage is forked once more with the sends this many times our money pays;
    #: when that is short too, it is not forked again until our money, the rounds or his lives have moved past it
    KILL_AHEAD: float = 2.0
    #: the forks a kill check may run in one think: a candidate (the most damage found so far first) is started only
    #: when the most forks it can need fit in what is left of this (the first of a think always); the rest at the
    #: next thinks
    KILL_FORKS: int = 12
    #: ticks from a kill's decision to its first send in the forks (live, each sale is clicked and verified, then
    #: the send panel is opened, before the first send)
    KILL_LAG: int = 450
    #: in a kill's race (``react._race``) his counter-rush starts at our first send (:data:`KILL_LAG` out) plus his
    #: answer's latency (``react._answer``'s); False: at once, from the kill's decision
    RACE_AFTER_OURS: bool = True
    #: his answer to a kill in the forks (``react._answer``): one order every this many ticks after his first (a
    #: player's order: about 0.85 s, live act.jsonl)
    ANSWER_PACE_TICKS: int = 51
    #: his answer to a kill sells, with his first order, farms whose sale pays up to this share of what all his farms'
    #: sales pay (``react._answer``)
    KILL_FARM_SHARE: float = 0.8499
    #: a boost-bait (``react.kill``) costs at most this share of our net worth (our cash and every tower's sale)
    BAIT_SHARE: float = 0.1685
    #: a fork is stepped in chunks of this many ticks
    CHUNK_TICKS: int = 30
    #: the measured spots a new tower of a type is offered at (``react._spots``)
    NEW_SPOTS: int = 3
    #: the core tiers, (tower, path-0 tier, path-1 tier) (``react.retained``, ``react.answers``' chains): a tower at
    #: or on the way to one (both tiers at most its) keeps ``RETAIN_CORE`` of its cumulative cost in a fork end's
    #: order; each tower with both tiers at most 1 beyond the ``CLUTTER_FREE`` of its type that cost most keeps
    #: ``RETAIN_SPARE``; any other its sale value
    CORE_TIERS: tuple = (("MonkeyApprentice", 2, 2), ("MonkeyApprentice", 2, 3), ("MonkeyApprentice", 2, 4),
                         ("Bloonchipper", 3, 2), ("Bloonchipper", 4, 2))
    RETAIN_CORE: float = 0.7741
    RETAIN_SPARE: float = 0.4233
    CLUTTER_FREE: int = 2
    #: a tower at or past one of these (tower, path-0 tier, path-1 tier) on both paths is played on Strong targeting
    STRONG_TIERS: tuple = (("Bloonchipper", 3, 0),)
    #: the readiness check (``react.reserve``) forks his rush to the end of this many rounds after the current
    AHEAD_ROUNDS: int = 1
    #: his money for a rush (``react._threats``) is rounded to the nearest power of this
    WEALTH_STEP: float = 1.3649
    #: the readiness check (``react.reserve``) starts at most this many new forks in one call
    READY_FORKS: int = 12
    #: an emergency bundle (``react._bundles``) merges at most this many single purchases
    BUNDLE_N: int = 4
    # ---- danger ----
    #: the share of its route a bloon has covered from which it counts as deep
    REACT_PROGRESS: float = 0.6
    #: the deep RBE that is danger
    REACT_PROGRESS_RBE: float = 60.0
    # ---- player ----
    #: when the danger trigger fires, the next think comes this soon after the last (ticks)
    URGENT_TICKS: int = 15
    #: an accepted action whose effect is not seen this many ticks after its result is taken as lost; a refused one
    #: waits this long after its second refusal in a row
    RETRY_TICKS: int = 240
    #: a planned placement is issued at most this many px (each axis) off its spot
    JITTER_PX: float = 7.0
    #: a placed tower is looked for this far from its issued spot (px)
    MOVED_PX: float = 12.0
    #: banana collection: settled within this many px between calls, or expiring within this many seconds; a
    #: banana is clicked again after this many ticks; clicks this close (px) are one
    SETTLE_PX: float = 1.5
    EXPIRY_MARGIN_S: float = 2.0
    RECLICK_TICKS: int = 30
    CLICK_RADIUS: float = 12.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


#: today's values
DEFAULT = Params()


def params_from(d: dict[str, Any]) -> Params:
    """A :class:`Params` from a plain dict of numbers: its keys over the defaults, each as the field's type; an
    unknown key, or a value that type changes (2.5 for an int field), raises."""
    bad = sorted(set(d) - set(Params.__dataclass_fields__))
    if bad:
        raise ValueError(f"unknown parameters {bad} (known: {sorted(Params.__dataclass_fields__)})")
    out = {k: type(getattr(DEFAULT, k))(v) for k, v in d.items()}
    bad = sorted(k for k in d if out[k] != d[k])
    if bad:
        raise ValueError(f"parameters {bad}: not a value of the field's type")
    return replace(DEFAULT, **out)


def searchable(path: Path) -> list[dict[str, Any]]:
    """The rows of the searched parameters' file (``tools/league_lib/params.json``: ``{name, default, lo, hi,
    int}``); raises when a name is not a :class:`Params` field, its default or ``int`` differs from the field's, or
    ``lo <= default <= hi`` fails."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    for r in rows:
        d = getattr(DEFAULT, r["name"], None)
        if r["name"] not in Params.__dataclass_fields__ or r["default"] != d or bool(r["int"]) != isinstance(d, int) \
                or not r["lo"] <= r["default"] <= r["hi"]:
            raise ValueError(f"{path}: row {r} does not match plan.Params ({r['name']} = {d!r})")
    return rows


END_ROUND, MIN_ROUNDS_LEFT = DEFAULT.END_ROUND, DEFAULT.MIN_ROUNDS_LEFT
HALF_LIVES, BUFFER_RUSHES, FARM_COLLECT = DEFAULT.HALF_LIVES, DEFAULT.BUFFER_RUSHES, DEFAULT.FARM_COLLECT
#: the order of :func:`score` written as one number: a life lost past the spare outranks any economy, death
#: outranks those;
#: dead, a life leaked past the death outranks any tick of survival
_LIFE_RANK, _DEAD, _LEAK_RANK = 1e9, -1e15, 1e5


def economy(liquid: float, income: float, farm_rate: float, farm_left: float, ground: float, rnd: int, gd: Any,
            tick: int, timer: float, pr: Params = DEFAULT) -> float:
    """The economy of a position, the one number of the plan search, the live reactions and the verdict: the cash
    it has at the horizon (the start of round E = :data:`END_ROUND`, or ``rnd`` + :data:`MIN_ROUNDS_LEFT` when that
    is later) if nothing more is bought, read in round ``rnd`` at match tick ``tick``, the income timer at ``timer``
    seconds. ``liquid`` (cash + what every tower sells for) + ``ground`` (the bananas on the ground) + ``income`` x
    the payouts from now to the tick H that round E starts at by the table (:func:`horizon`, :func:`payouts`)
    + :data:`FARM_COLLECT` x (``farm_left``, what the farms still drop this round, + ``farm_rate``, their bananas a
    round, x the whole rounds after this one before round E). The farm term counts rounds, not ticks. ``pr``: the
    parameters (those three numbers)."""
    rnd = max(1, int(rnd))
    e = max(pr.END_ROUND, rnd + pr.MIN_ROUNDS_LEFT)
    return float(liquid) + float(ground) + float(income) * payouts(gd, timer, max(0, horizon(gd, rnd, pr) - int(tick))) \
        + pr.FARM_COLLECT * (float(farm_left) + float(farm_rate) * (e - 1 - rnd))


def horizon(gd: Any, rnd: int, pr: Params = DEFAULT) -> int:
    """H of :func:`economy` read in round ``rnd``: the match tick round max(:data:`END_ROUND`, ``rnd`` +
    :data:`MIN_ROUNDS_LEFT`) starts at by the table (:func:`table_start`)."""
    return table_start(gd, max(pr.END_ROUND, max(1, int(rnd)) + pr.MIN_ROUNDS_LEFT))


def table_start(gd: Any, m: int) -> int:
    """The match tick round ``m`` starts at by the game's rounds table (:func:`_length`), round 1 at the
    ``initial_round_delay`` (in ticks; the match's round-1 timer)."""
    from bloonsim.constants import DT

    return round(float(gd.rules.initial_round_delay) / DT) + sum(_length(gd, i) for i in range(1, int(m)))


def _length(gd: Any, m: int) -> int:
    """Round ``m``'s length in ticks by the game's rounds table (``ledger.round_ticks``), kept per game data."""
    from bloonsim.economy.ledger import round_ticks

    key = (id(gd), int(m))
    if key not in _TICKS:
        _TICKS[key] = int(round_ticks(gd, int(m)))
    return _TICKS[key]


_TICKS: dict[tuple, int] = {}


def payouts(gd: Any, timer: float, ticks: int) -> int:
    """The income payouts in ``ticks`` ticks of a player whose income timer stands at ``timer`` seconds: the fires
    of the ``give_cash_timer`` in the window (``match.economy.process_income``)."""
    from bloonsim.constants import DT

    return int((float(timer) + int(ticks) * DT) // float(gd.rules.give_cash_timer))


def score(eco: float, lives: int, start: int, ticks: int = 0, pr: Params = DEFAULT) -> float:
    """The one order of positions, as one number, of an end with ``lives`` left from ``start`` (the lives the
    comparison starts from): dead is below everything (the fewer ``lives`` below zero, the leak past the death, the
    better, then the later the death, ``ticks``); alive, an end that lost at most :func:`spare` of ``start`` ranks
    by the economy (:func:`economy`) alone; every life below that line comes before any economy (so an end past the
    spare ranks below every end within it, and one below :data:`HALF_LIVES` below those). Lives have no price: the
    ranks only keep the levels apart."""
    return _DEAD + _LEAK_RANK * int(lives) + ticks if lives <= 0 else \
        float(eco) - _LIFE_RANK * max(0, int(start) - spare(start, pr) - int(lives))


def spare(lives: int, pr: Params = DEFAULT) -> int:
    """The lives what is on our side now may take from ``lives``: the lives above :data:`HALF_LIVES` over
    :data:`BUFFER_RUSHES` (none at or below half)."""
    return max(0, int(lives) - pr.HALF_LIVES) // pr.BUFFER_RUSHES


DEFEND_MARGIN = DEFAULT.DEFEND_MARGIN


def past(lost: int, lives: int, start: int, pr: Params = DEFAULT) -> int:
    """The hold bar: the lives a fork that loses ``lost`` of ``lives`` goes past it, :data:`DEFEND_MARGIN` times
    ``lost`` (rounded up) minus what is left of the round's spare (``lives`` above ``start`` - :func:`spare` of
    ``start``, the line of :func:`score`; none below it); 0: the position holds. ``start``: the lives at the start
    of the current round (``react.round_lives``), so the spare renews each round. ``react.defend`` and ``react.licensed``
    give it our lives lost to the opponent's sent bloons only; ``react.kill`` all the lives he loses."""
    return max(0, math.ceil(lost * pr.DEFEND_MARGIN) - max(0, int(lives) - int(start) + spare(start, pr)))


def dead(w: float) -> bool:
    """Whether the score ``w`` (:func:`score`) is a dead position's."""
    return w < _DEAD / 2


NAMES = {"BananaFarm": "farm", "Bloonchipper": "Chipper", "MonkeyApprentice": "Apprentice",
         "TowerPower_Boost": "Tower Boost", "BloonPower_Boost": "Bloon Boost", "TrackPower_RedHotSpikes": "Red Hot Spikes"}


@dataclass(frozen=True)
class Step:
    kind: str
    tower: str | None = None
    spot: tuple[float, float] | None = None
    path: int | None = None
    tier: int | None = None
    round: int | None = None  # standing by the start of this round (None: the reaction's)

    def to_dict(self) -> dict[str, Any]:
        return {k: (list(v) if k == "spot" else v) for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True)
class Plan:
    """A map side's plan: its ordered defence steps. A step is named by its index in :attr:`all`."""

    defence: tuple[Step, ...] = ()

    @property
    def all(self) -> tuple[Step, ...]:
        return self.defence

    def of(self, steps: Sequence[Step]) -> "Plan":
        """This plan with :attr:`all` replaced by ``steps``."""
        return Plan(tuple(steps))


def step_from(d: dict[str, Any]) -> Step:
    if d.get("kind") not in KINDS:
        raise ValueError(f"plan step kind {d.get('kind')!r} is not one of {KINDS}")
    spot = d.get("spot")
    d = {k: v for k, v in d.items() if k in Step.__dataclass_fields__}
    return Step(**{**d, "spot": None if spot is None else (float(spot[0]), float(spot[1]))})


@lru_cache(maxsize=None)
def _doc(map_name: str) -> dict[str, Any]:
    try:
        return json.loads((PLANS_DIR / f"{map_name}.json").read_text(encoding="utf-8"))
    except OSError:
        return {}


def load(map_name: str, side: str, doc: dict[str, Any] | None = None) -> Plan:
    """The plan of ``map_name``'s ``side`` (``left`` / ``right``) in the map's plan file (``doc``: a plan file's
    content given instead); an empty one when the map has no plan file."""
    v = (_doc(map_name) if doc is None else doc).get(str(side)) or {}
    return Plan(tuple(step_from(s) for s in v.get("defence") or ()))


def save(map_name: str, side: str, plan: Plan) -> Path:
    """Write ``plan`` as ``side`` of ``map_name``'s plan file (the other side is kept)."""
    path = PLANS_DIR / f"{map_name}.json"
    sides = {sd: load(map_name, sd) for sd in ("left", "right") if sd in _doc(map_name)}
    sides[str(side)] = plan
    rows = ['"map": ' + json.dumps(str(map_name))] + [
        f'"{sd}": {{\n  "defence": [' + ",".join("\n   " + json.dumps(s.to_dict()) for s in p.defence) + "\n  ]\n }"
        for sd, p in sorted(sides.items())]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{\n " + ",\n ".join(rows) + "\n}\n", encoding="utf-8")  # one step per line
    _doc.cache_clear()
    return path


# ---- a step against a position (``state``: a MatchState; ``me``: our slot) ----
def tower_at(state: Any, me: int, tower: str | None, spot: Sequence[float] | None) -> Any:
    """Our tower of type ``tower`` within :data:`SPOT_PX` of ``spot`` (None: none)."""
    if spot is None:
        return None
    for _i, t in sorted(state.sides[int(me)].towers.items()):
        if getattr(t, "kind", "tower") == "tower" and (tower is None or t.type_name == tower) \
                and math.hypot(float(t.x) - spot[0], float(t.y) - spot[1]) <= SPOT_PX:
            return t
    return None


def done(plan: Plan, i: int, state: Any, me: int, dropped: frozenset | set = frozenset()) -> bool:
    """Whether step ``i`` of ``plan.all`` is done on ``state``. ``dropped``: the steps the plan goes on without
    (refused by the engine, not playable)."""
    s = plan.all[i]
    if i in dropped:
        return True
    t = tower_at(state, me, s.tower, s.spot)
    return t is not None and (s.kind == "buy" or tuple(t.upgrade_seq).count(int(s.path or 0)) >= int(s.tier or 0))


def open_steps(plan: Plan, state: Any, me: int, dropped: frozenset | set = frozenset()) -> list[int]:
    """The indexes of the steps not done, in list order."""
    return [i for i in range(len(plan.all)) if not done(plan, i, state, me, dropped)]


def respot(plan: Plan, i: int, q: tuple[float, float]) -> Plan:
    """``plan`` with buy step ``i`` and its tower's later steps at spot ``q``."""
    steps = plan.all
    s = steps[i]
    return plan.of([replace(x, spot=q) if j >= i and x.tower == s.tower and x.spot is not None
                    and math.dist(x.spot, s.spot) <= SPOT_PX else x for j, x in enumerate(steps)])


def claim(plan: Plan, state: Any, me: int, a: Any, dropped: frozenset | set = frozenset()) -> tuple[Plan, int | None]:
    """(``plan``, the buy step placement ``a`` plays): the open buy step of its type at its spot, else the first
    open buy step of its type, moved with its tower's later steps to ``a``'s spot (:func:`respot`), so a planned
    tower is not bought twice; (``plan``, None) for any other action."""
    if type(a).__name__ != "PlaceTower":
        return plan, None
    steps, q = plan.all, (float(a.x), float(a.y))
    mine = [i for i in range(len(steps)) if steps[i].kind == "buy" and steps[i].tower == a.tower
            and not done(plan, i, state, me, dropped)]
    i = ([i for i in mine if math.dist(steps[i].spot, q) <= SPOT_PX] + mine + [None])[0]
    return (plan, None) if i is None else (respot(plan, i, q), i)


def fit(plan: Plan, state: Any, me: int, gd: Any, dropped: frozenset | set = frozenset(),
        only: int | None = None, skip: Any = ()) -> tuple[Plan, list[tuple[int, tuple[float, float]]]]:
    """(``plan`` with each buy step not done whose spot is not legal on ``state`` (``maps_ai.placement.legal``: the
    mask, a tower standing there) at the legal spot nearest it (``nearest_legal``), its tower's later steps with it
    (:func:`respot`); the (index, spot) of each step moved). ``only``: that step alone; ``skip``: the steps left as
    they are (a placement of theirs on its way). The live player and its forks place a plan tower by this one rule."""
    from bloonsim.maps_ai.placement import legal, nearest_legal

    sd, moved = state.sides[int(me)], []
    for i in range(len(plan.all)) if only is None else (only,):
        s = plan.all[i]
        if s.kind != "buy" or i in skip or done(plan, i, state, me, dropped) or legal(sd, gd, str(s.tower), *s.spot):
            continue
        q = nearest_legal(sd, gd, str(s.tower), *s.spot)
        if q is not None:
            plan = respot(plan, i, q)
            moved.append((i, q))
    return plan, moved


def _room(state: Any, me: int) -> int:
    """The sends our queue on his side still takes."""
    from bloonsim.constants import SEND_QUEUE_SIZE

    return SEND_QUEUE_SIZE - len(state.sides[1 - int(me)].spawner.send_queue)


def eco_set(state: Any, me: int, gd: Any) -> str | None:
    """The eco send on ``state`` (None: none): of the sets unlocked for us now (plain) whose dollars per
    +1 income is no higher than the cheapest rate of the sets unlocked in round 2, the one with the most income per
    tick its wave holds our queue slot (income per send / (count x interval): the queue's head wave spawns its count
    one interval apart and the next starts when it ends, ``engine.spawning.process_spawning``); ties: the cheaper
    send. Kept per side and round of that side."""
    from bloonsim.match.sends import quote

    key = (id(gd), int(me), int(state.sides[int(me)].round.round))
    if key not in _ECO:
        qs = [(s, quote(state, gd, int(me), s.name, False, False), quote(state, gd, int(me), s.name, False, False,
                                                                           round=2)) for s in gd.sends]
        rate = lambda q: float(q.cost) / float(q.income_change)  # noqa: E731
        base = min((rate(q2) for _s, _q, q2 in qs if q2.unlocked and float(q2.income_change) > 0), default=None)
        ok = [] if base is None else [
            (float(q.income_change) / (int(s.quantity) * float(s.interval)), -float(q.cost), s.name) for s, q, _q2 in qs
            if q.unlocked and float(q.income_change) > 0 and rate(q) <= base * (1 + 1e-6)]  # float32 rates
        _ECO[key] = max(ok)[2] if ok else None
    return _ECO[key]


_ECO: dict[tuple, str | None] = {}


def actions(s: Step, state: Any, me: int, gd: Any) -> tuple:
    """The action that plays ``s`` on ``state`` ((): its tower does not stand)."""
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    if s.kind == "buy":
        return (PlaceTower(str(s.tower), float(s.spot[0]), float(s.spot[1])),)
    t = tower_at(state, me, s.tower, s.spot)
    return () if t is None else (UpgradeTower(int(t.id), int(s.path or 0)),)


def cost(acts: Sequence[Any], state: Any, me: int, gd: Any) -> float:
    """The cash a step's actions take on ``state`` (purchases at the engine's price, sends at their quote, else 0;
    inf: the engine would refuse them)."""
    name = type(acts[0]).__name__
    if name in ("PlaceTower", "UpgradeTower"):
        from bloonsim.lab.answers import price_actions

        c = price_actions(state, me, gd, tuple(acts))
        return math.inf if c is None else float(c)
    if name == "SendBloons":
        from bloonsim.match.sends import quote

        a = acts[0]
        q = quote(state, gd, int(me), a.bloonset, bool(a.camo), bool(a.regrow))
        return len(acts) * float(q.cost) if q.unlocked and q.modifiers_allowed else math.inf
    return 0.0


def clock(state: Any) -> tuple[int, int]:
    """(the round, ticks into it) of ``state``; before round 1 starts (0, ticks since the match started)."""
    r = state.round
    return int(r.current or 0), int(round((float(state.time) - float(r.round_started_at)) * 60.0))


def next(plan: Plan, state: Any, me: int, gd: Any, dropped: set) -> tuple[int, tuple] | None:
    """The plan's one executor, for the live player and every fork: (the index in ``plan.all`` of the step played
    now, its actions), or None. The first open step with a round ``r`` that is due (from the start of round
    ``r - 1``) when the cash covers it, and while one is due and not covered, nothing. A step without a round is
    never played here (the reaction's, ``react.defend``). A step that cannot be played (its tower does not stand,
    the engine has no price for it) is added to ``dropped``."""
    steps = plan.all
    rnd, cash = int(state.round.current or 0), float(state.players[int(me)].cash) + 1e-6
    for i, s in enumerate(steps):
        if s.round is None or rnd < int(s.round) - 1 or done(plan, i, state, me, dropped):
            continue
        acts = actions(s, state, me, gd)
        c = cost(acts, state, me, gd) if acts else math.inf
        if c == math.inf:
            dropped.add(i)
            continue
        return (i, acts) if c <= cash else None
    return None


def words(plan: Plan, i: int) -> str:
    """Step ``i`` of ``plan.all`` as a person reads it: "Chipper 1/0 at 512,300", "Chipper at 512,300 by round 4"
    (a step with a round)."""
    steps = plan.all
    s = steps[i]
    n = NAMES.get(str(s.tower), str(s.tower))
    at = "" if s.spot is None else f" at {s.spot[0]:.0f},{s.spot[1]:.0f}"
    if s.kind == "upgrade":
        tiers = [0, 0]
        for x in steps[:i + 1]:
            if x.kind == "upgrade" and x.spot == s.spot:
                tiers[int(x.path or 0)] = max(tiers[int(x.path or 0)], int(x.tier or 0))
        txt = f"{n} {tiers[0]}/{tiers[1]}{at}"
    else:
        txt = f"{n}{at}"
    return txt if s.round is None else f"{txt} by round {max(1, int(s.round))}"


__all__ = ["DEFAULT", "DEFEND_MARGIN", "END_ROUND", "FARM_COLLECT", "HALF_LIVES", "KINDS", "MIN_ROUNDS_LEFT", "PLANS_DIR",
           "Params", "Plan", "params_from",
           "SPOT_PX", "Step", "actions", "claim", "clock", "cost", "dead", "done", "eco_set", "economy", "fit", "load",
           "next", "open_steps", "past", "payouts", "respot", "save", "score", "spare", "step_from", "table_start",
           "horizon", "tower_at", "words"]
