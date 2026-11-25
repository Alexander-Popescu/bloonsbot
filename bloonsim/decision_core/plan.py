"""The bot's plan: one file per map, ``decision_core/plans/<map>.json``, written by the optimiser, read here.

    {"map": "park", "left": [step, ...], "right": [step, ...], "lives": {"left": 120, "right": 150}}

``lives`` is no longer read (the half-lives rule of :func:`score` replaced the plan's floor). The steps of a map
side are in the order they are played. A step is an object with only the fields its kind needs:

| kind      | fields                          | done when                                                        |
|-----------|---------------------------------|------------------------------------------------------------------|
| buy       | tower, spot                     | a tower of the type stands at the spot                           |
| upgrade   | tower, spot, path, tier         | that tower has ``tier`` upgrades on ``path`` (0 or 1)            |
| sell      | tower, spot                     | the sale went out and the tower is gone                          |
| target    | tower, spot, what (the mode)    | that tower's targeting is ``what``                               |
| eco       | what (the bloon set), income    | our income is at least ``income`` (``what`` is sent until then)  |
| power     | what (the power), spot or none  | the power's uses are at least its count among the plan's steps   |

and every step has ``round`` and ``offset``: when it is played, in ticks into that round (round 0: before round 1
starts). ``spot`` is ``[x, y]`` on that map side.

The first step not done is the next one, and it is played by one rule (:func:`due`), read by the live player, its
forks and the plan search alike: at its ticks into its round (at once when its round is over), and not before the
cash covers it. What is done is read from the board, so after a reaction the bot is back in the plan at the first
step its board does not satisfy. While that step waits for cash, the live player and its forks play a due eco step
ahead of it when that earns more than the delay costs (:func:`turn`).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

PLANS_DIR = Path(__file__).resolve().parent / "plans"
KINDS = ("buy", "upgrade", "sell", "target", "eco", "power")
#: a tower is "at the spot" within this many pixels
SPOT_PX = 4.0
#: the round the economy is projected to: the median ``final_round`` of the ZOMG-room seats of the pool
#: (``game_data/league/pool/pool.json``, 87 seats, every one of room ZOMG); and the least rounds counted ahead (the
#: seats that reached round 19 went on a median 4 more), so the value does not collapse near the end round
END_ROUND, MIN_ROUNDS_LEFT = 19, 4
#: half the starting lives: leaks down to here are free, every life below is kept if anything keeps it
HALF_LIVES = 75
#: the lives above half are spread over this many rushes (:func:`spare`)
BUFFER_RUSHES = 3
#: the share of a farm's bananas counted (collection loss)
FARM_COLLECT = 0.98
#: the order of :func:`score` written as one number: a life below half outranks any economy, death outranks those
_LIFE_RANK, _DEAD = 1e9, -1e15


def economy(liquid: float, income: float, farm_rate: float, rnd: int, gd: Any, into: int = 0) -> float:
    """The economy of a position, the one number of the plan search, the live reactions and the verdict: the money
    it has at the end of round :data:`END_ROUND` when nothing more is done. ``liquid`` (cash + what every tower
    sells for) + ``income`` x the payouts left + ``farm_rate`` (bananas a round) x :data:`FARM_COLLECT` x the rounds
    left, counted from ``into`` ticks into round ``rnd`` (round lengths: the game's rounds table)."""
    from bloonsim.constants import TICK_RATE_HZ
    from bloonsim.economy.ledger import round_ticks

    rnd = max(1, int(rnd))
    n = max(MIN_ROUNDS_LEFT, END_ROUND + 1 - rnd)
    key = (id(gd), rnd, n)
    if key not in _TICKS:
        _TICKS[key] = (float(round_ticks(gd, rnd)), float(sum(round_ticks(gd, rnd + i) for i in range(n))))
    first, ticks = _TICKS[key]
    gone = min(1.0, max(0.0, float(into) / first))
    return float(liquid) + float(income) * (ticks - gone * first) / (float(gd.rules.give_cash_timer) * TICK_RATE_HZ) \
        + float(farm_rate) * FARM_COLLECT * (n - gone)


_TICKS: dict[tuple, tuple[float, float]] = {}


def score(eco: float, lives: int, ticks: int = 0) -> float:
    """The one order of positions, as one number: dead is below everything (the later the death, ``ticks``, the
    better); alive, every life below :data:`HALF_LIVES` comes before any economy; at or above half only the
    economy (:func:`economy`) counts. Lives have no price: the two ranks only keep the three levels apart."""
    return _DEAD + ticks if lives <= 0 else float(eco) - _LIFE_RANK * max(0, HALF_LIVES - int(lives))


def spare(lives: int) -> int:
    """The lives what is on our side now may take from ``lives``: the lives above :data:`HALF_LIVES` over
    :data:`BUFFER_RUSHES` (none at or below half)."""
    return max(0, int(lives) - HALF_LIVES) // BUFFER_RUSHES


def dead(w: float) -> bool:
    """Whether the score ``w`` (:func:`score`) is a dead position's."""
    return w < _DEAD / 2


NAMES = {"BananaFarm": "farm", "Bloonchipper": "Chipper", "MonkeyApprentice": "Apprentice",
         "TowerPower_Boost": "Tower Boost", "BloonPower_Boost": "Bloon Boost", "TrackPower_RedHotSpikes": "Red Hot Spikes"}


@dataclass(frozen=True)
class Step:
    kind: str
    round: int = 1
    offset: int = 0
    tower: str | None = None
    spot: tuple[float, float] | None = None
    path: int | None = None
    tier: int | None = None
    what: str | None = None
    income: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: (list(v) if k == "spot" else v) for k, v in asdict(self).items() if v is not None}


def step_from(d: dict[str, Any]) -> Step:
    if d.get("kind") not in KINDS:
        raise ValueError(f"plan step kind {d.get('kind')!r} is not one of {KINDS}")
    spot = d.get("spot")
    d = {k: v for k, v in d.items() if k in Step.__dataclass_fields__}  # a stand-in plan's ``tick`` is not read
    return Step(**{**d, "spot": None if spot is None else (float(spot[0]), float(spot[1]))})


@lru_cache(maxsize=None)
def _doc(map_name: str) -> dict[str, Any]:
    try:
        return json.loads((PLANS_DIR / f"{map_name}.json").read_text(encoding="utf-8"))
    except OSError:
        return {}


def load(map_name: str, side: str) -> tuple[Step, ...]:
    """The steps of ``map_name``'s ``side`` (``left`` / ``right``); () when the map has no plan file."""
    return tuple(step_from(s) for s in _doc(map_name).get(str(side)) or ())


def save(map_name: str, side: str, steps: Sequence[Any], kept: int | None = None) -> Path:
    """Write ``steps`` (:class:`Step` or their dicts) as ``side`` of ``map_name``'s plan, with the lives it keeps
    (the other side of the file is kept)."""
    path = PLANS_DIR / f"{map_name}.json"
    doc = dict(_doc(map_name))
    doc.update({"map": str(map_name), str(side): [s.to_dict() if isinstance(s, Step) else dict(s) for s in steps]})
    doc["lives"] = {k: v for k, v in (doc.get("lives") or {}).items() if k != str(side)}
    if kept is not None:
        doc["lives"][str(side)] = int(kept)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = ['"map": ' + json.dumps(doc["map"])] + [
        f'"{sd}": [\n  ' + ",\n  ".join(json.dumps(s) for s in doc[sd]) + "\n ]" for sd in ("left", "right") if sd in doc]
    rows.append('"lives": ' + json.dumps(doc["lives"]))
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


def _uses(state: Any, me: int, power: str | None) -> int:
    return next((int(t.uses) for t in state.players[int(me)].powers if str(t.power) == power), 1 << 30)


def done(steps: Sequence[Step], i: int, state: Any, me: int, sold: frozenset | set = frozenset()) -> bool:
    """Whether step ``i`` is done on ``state``. ``sold``: the indexes of the sell steps that went out (a sold tower
    and one never bought look alike on the board) and of the steps the engine refused (the plan goes on without
    them)."""
    s = steps[i]
    if s.kind == "sell":
        return i in sold  # once out, a later buy at the spot does not reopen it
    if i in sold or any(j > i and steps[j].kind == "sell" and s.spot is not None and steps[j].spot is not None
                        and math.dist(steps[j].spot, s.spot) <= SPOT_PX for j in sold):
        return True  # refused, or this tower was bought and later sold by the plan
    t = tower_at(state, me, s.tower, s.spot)
    if s.kind == "eco":
        return float(state.players[int(me)].income) + 1e-6 >= float(s.income or 0.0)
    if s.kind == "power":
        return _uses(state, me, s.what) >= sum(1 for x in steps[:i + 1] if x.kind == "power" and x.what == s.what)
    if s.kind == "buy":
        return t is not None
    if s.kind == "upgrade":
        return t is not None and tuple(t.upgrade_seq).count(int(s.path or 0)) >= int(s.tier or 0)
    return t is not None and str(t.targeting) == str(s.what)


def next_index(steps: Sequence[Step], state: Any, me: int, sold: frozenset | set = frozenset()) -> int | None:
    """The first step not done (None: the plan is played out)."""
    return next((i for i in range(len(steps)) if not done(steps, i, state, me, sold)), None)


def respot(steps: Sequence[Step], i: int, q: tuple[float, float]) -> tuple[Step, ...]:
    """``steps`` with buy step ``i`` and its tower's later steps at spot ``q``."""
    s = steps[i]
    return tuple(replace(x, spot=q) if j >= i and x.tower == s.tower and x.spot is not None
                 and math.dist(x.spot, s.spot) <= SPOT_PX else x for j, x in enumerate(steps))


def fit(steps: Sequence[Step], state: Any, me: int, gd: Any, sold: frozenset | set = frozenset(),
        only: int | None = None, skip: Any = ()) -> tuple[tuple[Step, ...], list[tuple[int, tuple[float, float]]]]:
    """(``steps`` with each buy step not done whose spot is not legal on ``state`` (``maps_ai.placement.legal``: the
    mask, a tower standing there) at the legal spot nearest it (``nearest_legal``), its tower's later steps with it
    (:func:`respot`); the (index, spot) of each step moved). ``only``: that step alone; ``skip``: the steps left as
    they are (a placement of theirs on its way). The live player and its forks place a plan tower by this one rule."""
    from bloonsim.maps_ai.placement import legal, nearest_legal

    sd, steps, moved = state.sides[int(me)], tuple(steps), []
    for i in range(len(steps)) if only is None else (only,):
        s = steps[i]
        if s.kind != "buy" or i in skip or done(steps, i, state, me, sold) or legal(sd, gd, str(s.tower), *s.spot):
            continue
        q = nearest_legal(sd, gd, str(s.tower), *s.spot)
        if q is not None:
            steps = respot(steps, i, q)
            moved.append((i, q))
    return steps, moved


def _room(state: Any, me: int) -> int:
    """The sends our queue on his side still takes."""
    from bloonsim.constants import SEND_QUEUE_SIZE

    return SEND_QUEUE_SIZE - len(state.sides[1 - int(me)].spawner.send_queue)


def actions(s: Step, state: Any, me: int, gd: Any) -> tuple:
    """The actions that play ``s`` on ``state``: one, or every send an eco step's income still needs and the send
    queue takes ((): its tower does not stand)."""
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower

    if s.kind == "buy":
        return (PlaceTower(str(s.tower), float(s.spot[0]), float(s.spot[1])),)
    if s.kind == "eco":
        from bloonsim.match.sends import quote

        up = float(quote(state, gd, int(me), str(s.what), False, False).income_change)
        need = float(s.income or 0.0) - float(state.players[int(me)].income)
        n = min(math.ceil(need / up - 1e-9) if up > 0 else 1, _room(state, me))  # the engine refuses past the queue
        return tuple(SendBloons(str(s.what)) for _ in range(max(1, n)))
    if s.kind == "power":
        return (ActivatePower(str(s.what)) if s.spot is None else ActivatePower(str(s.what), float(s.spot[0]),
                                                                               float(s.spot[1])),)
    t = tower_at(state, me, s.tower, s.spot)
    if t is None:
        return ()
    if s.kind == "upgrade":
        return (UpgradeTower(int(t.id), int(s.path or 0)),)
    return (SellTower(int(t.id)) if s.kind == "sell" else SetTargeting(int(t.id), str(s.what)),)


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


def farm(s: Step) -> bool:
    """Whether ``s`` buys or upgrades a farm."""
    from bloonsim.economy.sells import ECO_TOWERS

    return s.kind in ("buy", "upgrade") and s.tower in ECO_TOWERS


def due(s: Step, acts: Sequence[Any], state: Any, me: int, gd: Any) -> bool:
    """The plan's one timing rule: ``s`` is played at its ticks into its round (at once when its round is over; a
    farm step (:func:`farm`) from its round's start) and not before the cash covers it; an eco send not while the
    send queue is full; a power not while the engine's button check holds it back for a time (the lock after
    another power, its cooldown)."""
    from bloonsim.lab.answers import power_refused_now

    return (clock(state) >= (int(s.round), int(s.offset)) or (farm(s) and clock(state)[0] >= int(s.round))) and \
        cost(acts, state, me, gd) <= float(state.players[int(me)].cash) + 1e-6 and \
        (s.kind != "eco" or _room(state, me) > 0) and \
        (s.kind != "power" or power_refused_now(state, gd, int(me), str(s.what)) not in ("power_locked", "power_not_ready"))


def gain(s: Step, state: Any, me: int, gd: Any) -> float:
    """The money per eco payout that playing ``s`` adds: an eco step's income, a farm step's bananas a round spread
    over the round's payouts; 0 for every other step."""
    from bloonsim.constants import TICK_RATE_HZ
    from bloonsim.economy.ledger import farm_rate, round_ticks
    from bloonsim.economy.sells import ECO_TOWERS

    if s.kind == "eco":
        return max(0.0, float(s.income or 0.0) - float(state.players[int(me)].income))
    if s.kind not in ("buy", "upgrade") or s.tower not in ECO_TOWERS:
        return 0.0
    t = tower_at(state, me, s.tower, s.spot) if s.kind == "upgrade" else None
    if (t is None) != (s.kind == "buy"):
        return 0.0
    a = [0, 0] if t is None else [tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)]
    was = 0.0 if t is None else farm_rate(gd, [(s.tower, *a)])
    if t is not None:
        a[int(s.path or 0)] += 1
    return (farm_rate(gd, [(s.tower, *a)]) - was) * float(gd.rules.give_cash_timer) * TICK_RATE_HZ \
        / round_ticks(gd, max(1, clock(state)[0]))


def turn(steps: Sequence[Step], state: Any, me: int, gd: Any, sold: frozenset | set = frozenset()) -> int | None:
    """The step whose turn it is (None: the plan is played out): the first not done. When that step is a money step
    (:func:`gain` above 0), its time has come and the cash does not cover it, a later eco step that is due is played
    before it if the income it adds over the wait is at least what its cost takes from the dear step by delaying
    it: with ``need`` the cash still missing, ``gain(eco) * need >= gain(dear) * cost(eco)`` (both sides are the
    money over ``need / income`` and ``cost / income`` payouts). The first such step in plan order is returned. A
    defence step the cash does not cover is waited for: no eco step is played before it. A farm step (a farm, a
    farm upgrade) gives its turn to the first open defence step (a tower, a tower upgrade) after it whose time
    has come too: the farm is bought when the defence the plan has by now stands. When no open step's time has
    come, the first open farm step of the current round (or an earlier one) is the turn when the cash covers it,
    before the steps not yet due (:func:`due` lets a farm step go from its round's start)."""
    from bloonsim.economy.sells import ECO_TOWERS

    i = next_index(steps, state, me, sold)
    now = clock(state)
    if i is None:
        return i
    if now < (int(steps[i].round), int(steps[i].offset)):  # no open step's time has come: the first open farm
        for j in range(i, len(steps)):                     # step of this round, when the cash covers it
            s = steps[j]
            if int(s.round) > now[0] or (s.kind in ("buy", "upgrade") and not farm(s)
                                         and not done(steps, j, state, me, sold)):
                break  # a later round, or an open defence step before the farm in plan order: its cash is kept
            if farm(s) and not done(steps, j, state, me, sold):
                a = actions(s, state, me, gd)
                return j if a and cost(a, state, me, gd) <= float(state.players[int(me)].cash) + 1e-6 else i
        return i
    tower = lambda s: s.kind in ("buy", "upgrade")  # noqa: E731
    if tower(steps[i]) and steps[i].tower in ECO_TOWERS:
        for j in range(i + 1, len(steps)):
            s = steps[j]
            if now < (int(s.round), int(s.offset)):
                break
            if tower(s) and s.tower not in ECO_TOWERS and not done(steps, j, state, me, sold):
                i = j
                break
    acts = actions(steps[i], state, me, gd)
    need = (cost(acts, state, me, gd) if acts else math.inf) - float(state.players[int(me)].cash)
    lose = gain(steps[i], state, me, gd)
    if need <= 1e-6 or need == math.inf or lose <= 0:
        return i
    for j in range(i + 1, len(steps)):
        s = steps[j]
        if clock(state) < (int(s.round), int(s.offset)):
            break
        if s.kind == "eco" and not done(steps, j, state, me, sold):
            a = actions(s, state, me, gd)
            if due(s, a, state, me, gd) and gain(s, state, me, gd) * need >= lose * cost(a, state, me, gd):
                return j
    return i


def words(steps: Sequence[Step], i: int) -> str:
    """Step ``i`` as a person reads it: "farm 1/0 by round 3", "eco to 400 by round 5", "Chipper at 512,300 by
    round 4"."""
    s = steps[i]
    n = NAMES.get(str(s.tower or s.what), str(s.tower or s.what))
    at = "" if s.spot is None else f" at {s.spot[0]:.0f},{s.spot[1]:.0f}"
    if s.kind == "buy":
        txt = f"{n}{at}"
    elif s.kind == "upgrade":
        tiers = [0, 0]
        for x in steps[:i + 1]:
            if x.kind == "upgrade" and x.spot == s.spot:
                tiers[int(x.path or 0)] = max(tiers[int(x.path or 0)], int(x.tier or 0))
        txt = f"{n} {tiers[0]}/{tiers[1]}{at}"
    elif s.kind == "eco":
        txt = f"eco to {float(s.income or 0):.0f} ({s.what})"
    elif s.kind == "sell":
        txt = f"sell {n}{at}"
    elif s.kind == "target":
        txt = f"{n}{at} targets {s.what}"
    else:
        txt = f"{n}{at}"
    return f"{txt} by round {max(1, int(s.round))}"


__all__ = ["END_ROUND", "FARM_COLLECT", "HALF_LIVES", "KINDS", "MIN_ROUNDS_LEFT", "PLANS_DIR", "SPOT_PX", "Step",
           "actions", "clock", "cost", "dead", "done", "due", "economy", "fit", "gain", "load", "next_index", "respot",
           "save", "score", "spare", "step_from", "tower_at", "turn", "words"]
