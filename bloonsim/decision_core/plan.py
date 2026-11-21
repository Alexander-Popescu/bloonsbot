"""The bot's plan: one file per map, ``decision_core/plans/<map>.json``, written by the optimiser, read here.

    {"map": "park", "left": [step, ...], "right": [step, ...], "lives": {"left": 120, "right": 150}}

``lives`` (:func:`lives`): the lives the side's plan keeps through the rounds it was searched over, on its worst
seat; what the plan gives away is no attack. The steps of a map side are in the order they are played. A step is an object with only the fields its kind needs:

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
step its board does not satisfy.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

PLANS_DIR = Path(__file__).resolve().parent / "plans"
KINDS = ("buy", "upgrade", "sell", "target", "eco", "power")
#: a tower is "at the spot" within this many pixels
SPOT_PX = 4.0
#: what lives are worth, the two named numbers: dollars per life from full down to ``HALF_LIVES``, and that point
LIFE_PRICE, HALF_LIVES = 20.0, 75


def lives_worth(n: int) -> float:
    """What ``n`` lives are worth in dollars, the one price of lives (the verdict, the plan search, the reactions):
    ``LIFE_PRICE * n`` down to ``HALF_LIVES``; below, ``LIFE_PRICE * HALF_LIVES * (1 + ln(n / HALF_LIVES))`` (the
    next life costs ``LIFE_PRICE * HALF_LIVES / n``: continuous at half, without bound toward 0); dead: below every
    live position."""
    if n <= 0:
        return -1e9
    return LIFE_PRICE * (n if n >= HALF_LIVES else HALF_LIVES * (1.0 + math.log(n / HALF_LIVES)))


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


def lives(map_name: str, side: str) -> int:
    """The lives the side's plan keeps on its worst searched seat (no number: every life counts)."""
    return int((_doc(map_name).get("lives") or {}).get(str(side), 1 << 30))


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


def actions(s: Step, state: Any, me: int, gd: Any) -> tuple:
    """The actions that play ``s`` on ``state``: one, or every send an eco step's income still needs ((): its tower
    does not stand)."""
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower

    if s.kind == "buy":
        return (PlaceTower(str(s.tower), float(s.spot[0]), float(s.spot[1])),)
    if s.kind == "eco":
        from bloonsim.match.sends import quote

        up = float(quote(state, gd, int(me), str(s.what), False, False).income_change)
        need = float(s.income or 0.0) - float(state.players[int(me)].income)
        return tuple(SendBloons(str(s.what)) for _ in range(max(1, math.ceil(need / up - 1e-9) if up > 0 else 1)))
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


def due(s: Step, acts: Sequence[Any], state: Any, me: int, gd: Any) -> bool:
    """The plan's one timing rule: ``s`` is played at its ticks into its round (at once when its round is over) and
    not before the cash covers it."""
    return clock(state) >= (int(s.round), int(s.offset)) and \
        cost(acts, state, me, gd) <= float(state.players[int(me)].cash) + 1e-6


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


__all__ = ["HALF_LIVES", "KINDS", "LIFE_PRICE", "PLANS_DIR", "SPOT_PX", "Step", "actions", "clock", "cost", "done",
           "due", "lives", "lives_worth", "load",
           "next_index", "save", "step_from", "tower_at", "words"]
