"""The bot's plan: one file per map, ``decision_core/plans/<map>.json``, written by the plan search, read here.

    {"map": "park", "left": {"economy": [step, ...], "defence": [step, ...]}, "right": {...}}

A map side's plan (:class:`Plan`) is two ordered lists. A step is an object with only the fields its kind needs:

| kind      | fields                          | done when                                                        |
|-----------|---------------------------------|------------------------------------------------------------------|
| buy       | tower, spot                     | a tower of the type stands at the spot                           |
| upgrade   | tower, spot, path, tier         | that tower has ``tier`` upgrades on ``path`` (0 or 1)            |
| eco       | what (the bloon set), income    | our income is at least ``income`` (``what`` is sent until then)  |

``economy``: farms, farm tiers and eco steps; ``defence``: towers and tower tiers, each with an optional ``round``
(standing by the start of that round). ``spot`` is ``[x, y]`` on that map side. What is done is read from the
board. One executor (:func:`next`) plays the plan for the live player and every fork: a defence step with a round
is due from the start of the round before it and is bought as soon as the cash covers it, ahead of the economy;
else the first open economy step when the cash covers it (nothing later in the list before it). A defence step
without a round is bought only by the reaction (``react.defend``). A file whose sides are step lists (the old
format) loads as: its farm and eco steps the economy, its other buy / upgrade steps the defence with their round.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

PLANS_DIR = Path(__file__).resolve().parent / "plans"
KINDS = ("buy", "upgrade", "eco")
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
    #: the lives above half are spread over this many rushes (:func:`spare`)
    BUFFER_RUSHES: int = 3
    #: the share of a farm's bananas counted (collection loss)
    FARM_COLLECT: float = 0.98
    #: a defence holds only if it would still hold with this many times the lives the fork loses
    DEFEND_MARGIN: float = 1.25
    #: farms standing at 2/0 before the plan's eco steps and farm tiers above 2/0 go on (``PlanPlayer._more``)
    FARMS_AT_2: int = 4
    #: (round, income) points of the least income an eco step sends to (:func:`eco_target`): linear between points,
    #: flat after the last, none before the first
    ECO_BY_ROUND: tuple = ((6, 300), (8, 350), (10, 400), (12, 550), (15, 800), (20, 900), (25, 1300))
    #: the share of the next purchase's price an eco send leaves in the cash (``PlanPlayer._eco``)
    ECO_HOLD: float = 1.0
    #: the farms-first mode ends at the start of this round (``PlanPlayer._low``)
    FARMS_MODE_LAST_ROUND: int = 99
    #: the late defence (``PlanPlayer._late``): (round, tower type, path index, tier on that path, towers, tier on the
    #: other path): from 3 rounds before the round on, until that many towers of the type have both tiers
    LATE_SET: tuple = ((13, "MonkeyApprentice", 1, 3, 2, 0), (21, "MonkeyApprentice", 1, 3, 4, 0),
                       (24, "Bloonchipper", 0, 4, 1, 2))
    #: an eco step ``react.licensed`` refused is not asked again for this many ticks (``PlanPlayer._step``)
    ECO_RETRY_TICKS: int = 300
    # ---- react ----
    #: the least a hold fork looks ahead (ticks); it runs on while a sent bloon is left (``run``'s ``sent``)
    HOLD_TICKS: int = 1200
    #: the player thinks this often (ticks)
    THINK_TICKS: int = 60
    #: the answers that hold are forked on with the plan and compared; of each resort at most this many
    HOLD_N: int = 3
    #: the checkpoint when the plan has no open step due by the next round's end: this many of its next open steps
    GOAL_N: int = 3
    #: the cap of a fork with a send stream or ``run``'s ``sent`` (ticks)
    RUSH_TICKS: int = 3600
    #: the bloon sets tried per budget: the largest by total RBE, each plain, camo, regrow and camo regrow
    RUSH_N: int = 3
    #: a kill is guaranteed only when the fork's damage is at least his lives times this (latency, fork error)
    KILL_MARGIN: float = 1.25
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
    KILL_FARM_SHARE: float = 0.7
    #: a fork is stepped in chunks of this many ticks
    CHUNK_TICKS: int = 30
    #: the measured spots a new tower of a type is offered at (``react._spots``)
    NEW_SPOTS: int = 3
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
    what: str | None = None
    income: float | None = None
    round: int | None = None  # a defence step: standing by the start of this round (None: the reaction's)

    def to_dict(self) -> dict[str, Any]:
        return {k: (list(v) if k == "spot" else v) for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True)
class Plan:
    """A map side's plan: the two ordered lists. A step is named by its index in :attr:`all` (the economy first,
    so an economy index is the same in a plan with no defence)."""

    economy: tuple[Step, ...] = ()
    defence: tuple[Step, ...] = ()
    #: ``Params.ECO_BY_ROUND`` of the player whose plan this is (:func:`farms_first`; (): none, :func:`eco_target`)
    curve: tuple = ()

    @property
    def all(self) -> tuple[Step, ...]:
        return self.economy + self.defence

    def of(self, steps: Sequence[Step]) -> "Plan":
        """This plan with :attr:`all` replaced by ``steps`` (the same lengths)."""
        n = len(self.economy)
        return Plan(tuple(steps[:n]), tuple(steps[n:]), self.curve)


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
    content given instead); an empty one when the map has no plan file. A
    side in the old format (a list of steps with ``round`` / ``offset``) loads as: its farm and eco steps the
    economy in order, its other buy / upgrade steps the defence in order with their ``round``; its sell, target and
    power steps are not read."""
    from bloonsim.economy.sells import ECO_TOWERS

    v = (_doc(map_name) if doc is None else doc).get(str(side)) or {}
    if isinstance(v, dict):
        return Plan(*(tuple(step_from(s) for s in v.get(k) or ()) for k in ("economy", "defence")))
    old = [s for s in v if s.get("kind") in KINDS]
    eco = lambda s: s["kind"] == "eco" or s.get("tower") in ECO_TOWERS  # noqa: E731
    keys = ("kind", "tower", "spot", "path", "tier", "what", "income")
    return Plan(tuple(step_from({k: s[k] for k in keys if k in s}) for s in old if eco(s)),
                tuple(step_from({**{k: s[k] for k in keys if k in s}, "round": int(s.get("round", 0))})
                      for s in old if not eco(s)))


def from_spots(gd: Any, sd: Any, pr: Params = DEFAULT) -> Plan:
    """The plan of a map side without one in its plan file (``sd``: the side's ``SideState``): the first
    ``FARMS_AT_2`` farm spots of ``map_spots.spots``, each bought and upgraded to 2/0; no defence steps (the
    reaction places its towers at ``map_spots``' defence spots, ``react._spots``)."""
    from bloonsim.decision_core.map_spots import FARM, spots

    return Plan(tuple(s for q in spots(gd, sd).farms[:pr.FARMS_AT_2] for s in (
        Step("buy", FARM, q), Step("upgrade", FARM, q, 0, 1), Step("upgrade", FARM, q, 0, 2))))


def plan_for(gd: Any, sd: Any, doc: dict[str, Any] | None = None, pr: Params = DEFAULT) -> Plan:
    """The plan the player plays on the map side of ``sd`` (a ``SideState``): :func:`load` (``doc``: a plan file's
    content given instead of the file); a side with no steps there and no ``doc``: :func:`from_spots`; then
    :func:`farms_first`."""
    plan = load(str(sd.map_name), str(sd.map_side), doc)
    return farms_first(from_spots(gd, sd, pr) if not plan.all and doc is None else plan, pr)


def farms_first(plan: Plan, pr: "Params" = None) -> Plan:
    """``plan`` with its farm tier steps above 2 (:func:`high_farm`) moved behind every other economy step (their order
    kept); its ``curve`` is ``pr.ECO_BY_ROUND``."""
    pr = DEFAULT if pr is None else pr
    return Plan(tuple([s for s in plan.economy if not high_farm(s)] + [s for s in plan.economy if high_farm(s)]),
                plan.defence, tuple(pr.ECO_BY_ROUND))


def high_farm(s: Step) -> bool:
    """A farm tier step above 2."""
    from bloonsim.economy.sells import ECO_TOWERS

    return s.kind == "upgrade" and s.tower in ECO_TOWERS and int(s.tier or 0) > 2


def eco_target(s: Step, state: Any, pts: tuple = ()) -> float:
    """The income eco step ``s`` sends to on ``state``: the larger of its own and the curve ``pts`` (a plan's
    ``curve``, ``Params.ECO_BY_ROUND``) at the round."""
    rnd = int(state.round.current or 0)
    v = 0.0
    for (r0, i0), (r1, i1) in zip(pts, pts[1:]):
        if r0 <= rnd <= r1:
            v = i0 + (i1 - i0) * (rnd - r0) / (r1 - r0)
    v = float(pts[-1][1]) if pts and rnd > pts[-1][0] else v
    return max(float(s.income or 0.0), v)


def save(map_name: str, side: str, plan: Plan) -> Path:
    """Write ``plan`` as ``side`` of ``map_name``'s plan file (the other side is kept; a side of the old format is
    rewritten as :func:`load` reads it)."""
    path = PLANS_DIR / f"{map_name}.json"
    sides = {sd: load(map_name, sd) for sd in ("left", "right") if sd in _doc(map_name)}
    sides[str(side)] = plan
    rows = ['"map": ' + json.dumps(str(map_name))] + [
        f'"{sd}": {{' + ",".join(f'\n  "{k}": [' + ",".join("\n   " + json.dumps(s.to_dict()) for s in getattr(p, k))
                                + "\n  ]" for k in ("economy", "defence")) + "\n }"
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
    if s.kind == "eco":
        return float(state.players[int(me)].income) + 1e-6 >= float(s.income or 0.0)
    t = tower_at(state, me, s.tower, s.spot)
    return t is not None and (s.kind == "buy" or tuple(t.upgrade_seq).count(int(s.path or 0)) >= int(s.tier or 0))


def open_steps(plan: Plan, state: Any, me: int, dropped: frozenset | set = frozenset(), defence: bool = False) -> list[int]:
    """The indexes of the economy (``defence``: the defence) steps not done, in list order."""
    n = len(plan.economy)
    return [i for i in (range(n, len(plan.all)) if defence else range(n)) if not done(plan, i, state, me, dropped)]


def respot(plan: Plan, i: int, q: tuple[float, float]) -> Plan:
    """``plan`` with buy step ``i`` and its tower's later steps at spot ``q``."""
    steps = plan.all
    s = steps[i]
    return plan.of([replace(x, spot=q) if j >= i and x.tower == s.tower and x.spot is not None
                    and math.dist(x.spot, s.spot) <= SPOT_PX else x for j, x in enumerate(steps)])


def claim(plan: Plan, state: Any, me: int, a: Any, dropped: frozenset | set = frozenset()) -> tuple[Plan, int | None]:
    """(``plan``, the buy step placement ``a`` plays): the open buy step of its type at its spot, else the first
    open defence buy step of its type, moved with its tower's later steps to ``a``'s spot (:func:`respot`), so a
    planned tower is not bought twice; (``plan``, None) for any other action."""
    if type(a).__name__ != "PlaceTower":
        return plan, None
    steps, q = plan.all, (float(a.x), float(a.y))
    mine = [i for i in range(len(steps)) if steps[i].kind == "buy" and steps[i].tower == a.tower
            and not done(plan, i, state, me, dropped)]
    i = ([i for i in mine if math.dist(steps[i].spot, q) <= SPOT_PX] + [i for i in mine if i >= len(plan.economy)]
         + [None])[0]  # (this module's ``next`` is the executor)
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
    """The set an eco step sends on ``state`` (None: none): of the sets unlocked for us now (plain) whose dollars per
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


def actions(s: Step, state: Any, me: int, gd: Any, curve: tuple = ()) -> tuple:
    """The actions that play ``s`` on ``state``: one, or every send of :func:`eco_set` an eco step's income still
    needs (:func:`eco_target` with ``curve``) and the send queue takes ((): its tower does not stand, no eco set)."""
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower

    if s.kind == "buy":
        return (PlaceTower(str(s.tower), float(s.spot[0]), float(s.spot[1])),)
    if s.kind == "eco":
        from bloonsim.match.sends import quote

        name = eco_set(state, me, gd)
        if name is None:
            return ()
        up = float(quote(state, gd, int(me), name, False, False).income_change)
        need = eco_target(s, state, curve) - float(state.players[int(me)].income)
        n = min(math.ceil(need / up - 1e-9) if up > 0 else 1, _room(state, me))  # the engine refuses past the queue
        return tuple(SendBloons(name) for _ in range(max(1, n)))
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
    now, its actions), or None. The first open defence step with a round ``r`` that is due (from the start of round
    ``r - 1``) when the cash covers it, and while one is due and not covered, nothing; else the first open economy
    step when the cash covers it (an eco step: while the send queue takes a send), and while it is not covered,
    nothing; an eco step whose send the game does not allow yet (locked) is passed over. A defence step without a round is never played here (the reaction's, ``react.defend``). A tower step
    that cannot be played (its tower does not stand, the engine has no price for it) is added to ``dropped``. The
    caller holds an economy step back while the position does not hold without it (``react.money_step``). A plan
    with a ``curve`` (:func:`farms_first`) passes over its eco steps: the live player sends eco apart from the order
    (``PlanPlayer._eco``)."""
    steps, n = plan.all, len(plan.economy)
    rnd, cash = int(state.round.current or 0), float(state.players[int(me)].cash) + 1e-6
    due = [i for i in range(n, len(steps)) if steps[i].round is not None and rnd >= int(steps[i].round) - 1]
    for line in (due, range(n)):
        for i in line:
            if done(plan, i, state, me, dropped) or (plan.curve and steps[i].kind == "eco"):
                continue
            acts = actions(steps[i], state, me, gd, plan.curve)
            c = cost(acts, state, me, gd) if acts else math.inf
            if c == math.inf:  # an eco send the game does not allow yet (``cost``): passed over until allowed
                if steps[i].kind != "eco":
                    dropped.add(i)
                continue
            return (i, acts) if c <= cash and (steps[i].kind != "eco" or _room(state, me) > 0) else None
    return None


def words(plan: Plan, i: int) -> str:
    """Step ``i`` of ``plan.all`` as a person reads it: "farm 1/0", "eco to 400", "Chipper at 512,300
    by round 4" (a defence step with a round)."""
    steps = plan.all
    s = steps[i]
    n = NAMES.get(str(s.tower or s.what), str(s.tower or s.what))
    at = "" if s.spot is None else f" at {s.spot[0]:.0f},{s.spot[1]:.0f}"
    if s.kind == "upgrade":
        tiers = [0, 0]
        for x in steps[:i + 1]:
            if x.kind == "upgrade" and x.spot == s.spot:
                tiers[int(x.path or 0)] = max(tiers[int(x.path or 0)], int(x.tier or 0))
        txt = f"{n} {tiers[0]}/{tiers[1]}{at}"
    else:
        txt = f"eco to {float(s.income or 0):.0f}" if s.kind == "eco" else f"{n}{at}"
    return txt if s.round is None else f"{txt} by round {max(1, int(s.round))}"


__all__ = ["DEFAULT", "DEFEND_MARGIN", "END_ROUND", "FARM_COLLECT", "HALF_LIVES", "KINDS", "MIN_ROUNDS_LEFT", "PLANS_DIR",
           "Params", "Plan", "params_from",
           "SPOT_PX", "Step", "actions", "claim", "clock", "cost", "dead", "done", "eco_set", "economy", "fit", "from_spots", "load", "next", "plan_for",
           "open_steps", "past", "payouts", "respot", "save", "score", "spare", "step_from", "table_start", "horizon", "tower_at", "words"]
