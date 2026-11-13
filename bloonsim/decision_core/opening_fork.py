"""B1 of ``docs/league/ROUND1_READING.md`` §7 with the coordinator's decisions (2026-11-13): the opening chosen by
fork among candidate lines (``RuleCoreV2.opening_by_fork``).

**Candidates** (:func:`opening_candidates`): the openings of the pro seats on the map whose towers are all in our
loadout (``opening_lines.json``, ``tools/build_opening_lines.py``: each seat's first three purchases of the pre-game
and round 1 as an ordered list of steps, no ticks; deduplicated, winners' lines first, then the most frequent), at most
``max_pro``; today's stored opening line (``opening.opening_plan`` without the spikes) as one candidate; "farm then
the cheapest popping tower" and "the cheapest popping tower then farm" when not already there.

**A step is done** when our board has it, matched by type (``opening.step_done``: the k-th tower of the type stands;
an upgrade: that tower's tier on the path is reached), never by spot. Only a candidate's first undone step is ever
enacted (:func:`first_step`, bound by ``opening.bind_step``: the lab's spot list as today), re-chosen every decision.

**In the fork** (:class:`OpeningLinePolicy`): the candidate's undone steps are bought in order as soon as the cash
covers the next one (the policy of our side inside the DefenceLab's natural fork; nothing anchored to recorded
ticks). The core values a candidate from its fork's end state (``RuleCoreV2._opening_value``).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from bloonsim.decision_core.opening import OpeningStep, _farm_type, _main_loadout, bind_step, opening_plan, step_done

OPENING_LINES_PATH = Path(__file__).resolve().parent / "opening_lines.json"
#: the reject reasons after which the fork's policy tries the same step again (the cash, a cooldown)
RETRY = frozenset({"insufficient_cash", "power_not_ready", "power_locked", "ability_not_ready"})
#: an issued step whose result has not come back after this many ticks is issued again
PENDING_MAX_TICKS = 120


@lru_cache(maxsize=1)
def _lines() -> dict:
    try:
        return dict(json.loads(OPENING_LINES_PATH.read_text(encoding="utf-8")).get("maps") or {})
    except (OSError, ValueError):
        return {}


def _sig(steps: Sequence[OpeningStep]) -> tuple:
    return tuple((s.kind, s.tower, int(s.nth), int(s.path), int(s.tier)) for s in steps)


def cheapest_popper(gd: Any, loadout: Sequence[str]) -> str | None:
    """The cheapest tower of our main loadout that pops (not an eco tower, not a support tower, resolvable)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.loadout.targeting import NO_TARGET_TYPES
    from bloonsim.opponent.instant import tower_pops

    best = None
    for t in _main_loadout(loadout):
        if t in ECO_TOWERS or t in NO_TARGET_TYPES or t not in gd.towers:
            continue
        try:
            if tower_pops(gd, t, 0, 0) is None:
                continue
        except Exception:  # noqa: BLE001 - a tower the data cannot resolve
            continue
        c = float(gd.towers[t].base_cost)
        if best is None or (c, t) < best:
            best = (c, t)
    return None if best is None else best[1]


@dataclass(frozen=True)
class Candidate:
    """One opening line: ``key`` (the ANSWER row key), ``cls`` (pro / line / farm+pop / pop+farm), its steps."""

    key: str
    cls: str
    steps: tuple[OpeningStep, ...]
    note: str = ""


def opening_candidates(map_name: str, loadout: Sequence[str], gd: Any, *, max_pro: int = 6,
                       rounds: int = 2) -> list[Candidate]:
    """The candidate lines of (map, loadout) (module docstring), in order: the pros' lines, today's line, the two
    farm / popping-tower lines; a line equal to an earlier one (by steps) is left out."""
    main = _main_loadout(loadout)
    out: list[Candidate] = []
    seen: set[tuple] = set()

    def add(c: Candidate) -> None:
        s = _sig(c.steps)
        if c.steps and s not in seen:
            seen.add(s)
            out.append(c)

    n = 0
    for i, row in enumerate(_lines().get(str(map_name)) or ()):
        if n >= int(max_pro):
            break
        steps = tuple(OpeningStep(kind=str(s[0]), tower=str(s[1]), nth=int(s[2]), path=int(s[3]), tier=int(s[4]))
                      for s in row.get("steps") or ())
        if not steps or any(s.tower not in main for s in steps):
            continue
        before = len(out)
        add(Candidate(key=f"open:pro{i + 1}", cls="pro", steps=steps,
                      note=f"pro line {i + 1}: {int(row.get('n', 0))} seats, {int(row.get('won', 0))} won"))
        n += len(out) - before
    add(Candidate(key="open:line", cls="line", steps=tuple(s for s in opening_plan(map_name, loadout, rounds=rounds)
                                                            if s.kind != "power"), note="today's stored line"))
    farm, pop = _farm_type(main), cheapest_popper(gd, loadout)
    if farm is not None and pop is not None:
        f = OpeningStep(kind="place", tower=farm, nth=1)
        p = OpeningStep(kind="place", tower=pop, nth=1)
        add(Candidate(key="open:farm+pop", cls="farm+pop", steps=(f, p), note=f"{farm} then {pop}"))
        add(Candidate(key="open:pop+farm", cls="pop+farm", steps=(p, f), note=f"{pop} then {farm}"))
    return out


def undone(c: Candidate, state: Any, me: int, rnd: int, skip_types: Sequence[str] = ()) -> list[OpeningStep]:
    """The steps of ``c`` not done on ``state`` (in order); a step of a type in ``skip_types`` (B4 (b)) is done."""
    skip = {str(t) for t in skip_types}
    out = []
    for s in c.steps:
        if s.tower in skip:
            continue
        d = step_done(s, state, me, rnd=rnd)
        if d:
            continue
        out.append(s)
    return out


def first_step(c: Candidate, state: Any, me: int, gd: Any, loadout: Sequence[str], rnd: int,
               bad_spots: Sequence[Any] = (), skip_types: Sequence[str] = ()) -> tuple[OpeningStep, Any, float] | None:
    """(step, action, cash cost) of the first undone step of ``c`` on ``state``; None: every step done, or the first
    undone one cannot be bound (no spot, an upgrade of a tower not standing, an illegal tier)."""
    rest = undone(c, state, me, rnd, skip_types)
    if not rest:
        return None
    b = bind_step(rest[0], state, me, gd, loadout, bad_spots)
    return None if b is None else (rest[0], b[0], float(b[1]))


def _est_price(gd: Any, s: OpeningStep) -> float:
    td = gd.towers.get(s.tower)
    pm = float(getattr(gd.rules, "price_modifier", 1.0) or 1.0)
    if td is None:
        return 0.0
    if s.kind == "place":
        return round(float(td.base_cost) * pm / 5.0) * 5.0
    try:
        return round(float(td.upgrade_prices[int(s.path)][int(s.tier) - 1]) * pm / 5.0) * 5.0
    except (IndexError, TypeError):
        return 0.0


def _with_placed(state: Any, me: int, gd: Any, act: Any) -> Any | None:
    """A clone of ``state`` with the placement ``act`` on our board (the engine's action path; the clone's cash
    raised so the price never refuses it), so that the line's next placement is bound around it (doubt 6 of the B1
    report: two placements of one line bound on the same root collided in the fork). None: refused."""
    from bloonsim.fast.rollout import Rollout

    try:
        r = Rollout(state, gd, require_native=False)
        ms = r.state
        before = {int(t) for t in ms.sides[int(me)].towers}
        ms.players[int(me)].cash = float(ms.players[int(me)].cash) + 1.0e6
        r.invalidate()
        r.submit(int(me), act, at_tick=int(r.tick))
        r.step(2)
        out = r.state
        if not any(int(t) not in before for t in out.sides[int(me)].towers):
            return None
        return out
    except Exception:  # noqa: BLE001 - no clone: the root's board (as before)
        return None


def line_policy(c: Candidate, state: Any, me: int, gd: Any, loadout: Sequence[str], rnd: int,
                bad_spots: Sequence[Any] = (), skip_types: Sequence[str] = ()) -> "OpeningLinePolicy | None":
    """The fork policy of ``c`` on ``state``: its undone steps with their spots (each placement bound on ``state``
    by ``opening.bind_step``) and price estimates (the exact price on ``state`` where it can be read). None when the
    first undone step cannot be bound."""
    rest = undone(c, state, me, rnd, skip_types)
    if not rest:
        return None
    sd = state.sides[int(me)]
    board: dict[str, list[list[int]]] = {}
    for tid, t in sorted(sd.towers.items()):
        if getattr(t, "kind", "tower") == "tower":
            board.setdefault(str(t.type_name), []).append(
                [int(tid), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))])
    steps: list[tuple] = []
    cur = state  # the board with the line's earlier placements on it (a later one is bound around them)
    virt = [0, 0]  # placements put on the virtual board / refused there
    for i, s in enumerate(rest):
        xy = None
        price = _est_price(gd, s)
        if s.kind == "place":
            b = bind_step(s, cur, me, gd, loadout, bad_spots)
            if b is None:
                if i == 0:
                    return None
                continue
            a = b[0]
            xy = (float(a.x), float(a.y))
            price = float(b[1])
            if any(x.kind == "place" for x in rest[i + 1:]):
                nxt = _with_placed(cur, me, gd, a)
                virt[0 if nxt is not None else 1] += 1
                if nxt is not None:
                    cur = nxt
        elif i == 0:
            b = bind_step(s, state, me, gd, loadout, bad_spots)
            if b is None:
                return None
            price = float(b[1])
        steps.append((s.kind, s.tower, int(s.nth), int(s.path), int(s.tier), xy, float(price)))
    known = sorted(int(t) for t in sd.towers)
    pol = OpeningLinePolicy(steps=steps, board=board, known=known)
    pol.virtual = tuple(virt)
    return pol


class OpeningLinePolicy:
    """Our side's policy inside an opening fork (the ``plan_free`` path of ``VulnForker.run_plan``): at each decision
    the first step not done and not skipped is issued when the cash covers its price; a refusal for the cash is
    retried, any other refusal skips the step. A placement's tower id is read from the board's ids at the next
    decision (``wants_towers``). Plain data: pickled to the fork workers."""

    plan_free = True

    def __init__(self, steps: Sequence[tuple], board: dict, known: Sequence[int]) -> None:
        self.steps = [tuple(s) for s in steps]
        self.board = {k: [list(x) for x in v] for k, v in board.items()}
        self.known = set(int(t) for t in known)
        self.skipped: set[int] = set()
        self.pending: tuple[int, Any] | None = None
        self.pending_at = 0
        self.awaiting: str | None = None
        self.issued: list[tuple[int, str]] = []
        #: (placements bound on the line's virtual board, refused there): line_policy's count, for the row
        self.virtual: tuple[int, int] = (0, 0)
        #: the spots the steps were bound to (the row shows them)
        self.spots = [s[5] for s in self.steps]

    # ---- the ReactionPolicy surface run_vuln reads ----
    @property
    def wants_towers(self) -> bool:
        return self.awaiting is not None

    @property
    def idle(self) -> bool:
        return self.pending is None and self.awaiting is None and self._next() is None

    def fork_copy(self, *_a: Any, **_k: Any) -> "OpeningLinePolicy":
        return copy.deepcopy(self)

    # ---- the steps ----
    def _done(self, i: int) -> bool:
        kind, typ, nth, path, tier, _xy, _p = self.steps[i]
        have = self.board.get(typ) or []
        if kind == "place":
            return len(have) >= nth
        if len(have) < nth:
            return False
        return int(have[nth - 1][1 + path]) >= tier

    def _next(self) -> int | None:
        for i in range(len(self.steps)):
            if i in self.skipped or self._done(i):
                continue
            kind, typ, nth, _path, _tier, xy, _p = self.steps[i]
            if kind == "upgrade" and len(self.board.get(typ) or []) < nth:
                # its tower was never placed (a placement skipped): the step can never be taken
                self.skipped.add(i)
                continue
            if kind == "place" and xy is None:
                self.skipped.add(i)
                continue
            return i
        return None

    def decide(self, view: Any) -> list[Any]:
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        for res in getattr(view, "results", ()) or ():
            act, ok, why = res[0], bool(res[1]), (res[2] if len(res) > 2 else None)
            if self.pending is None or not (act is self.pending[1] or act == self.pending[1]):
                continue
            i = self.pending[0]
            kind, typ, nth, path, _tier, _xy, _p = self.steps[i]
            self.pending = None
            if ok:
                if kind == "place":
                    self.awaiting = typ
                else:
                    self.board[typ][nth - 1][1 + path] += 1
            elif str(getattr(why, "value", why)) not in RETRY:
                self.skipped.add(i)
        now = int(getattr(view, "tick", 0) or 0)
        if self.pending is not None and now - int(self.pending_at) > PENDING_MAX_TICKS:
            self.pending = None  # no result came back: issue it again
        if self.awaiting is not None:
            tw = getattr(view, "towers", None)
            if tw is None:
                return []
            new = sorted(int(t) for t in tw if int(t) not in self.known)
            self.known |= set(int(t) for t in tw)
            if new:
                self.board.setdefault(self.awaiting, []).append([new[0], 0, 0])
            self.awaiting = None
        if self.pending is not None:
            return []
        i = self._next()
        if i is None:
            return []
        kind, typ, nth, path, _tier, xy, price = self.steps[i]
        cash = getattr(view, "cash", None)
        if cash is not None and float(cash) + 1e-6 < float(price):
            return []
        if kind == "place":
            act: Any = PlaceTower(typ, float(xy[0]), float(xy[1]))
        else:
            act = UpgradeTower(int(self.board[typ][nth - 1][0]), int(path))
        self.pending = (i, act)
        self.pending_at = now
        self.issued.append((now, f"{kind}:{typ}#{nth}"))
        return [act]


__all__ = ["Candidate", "OpeningLinePolicy", "cheapest_popper", "first_step", "line_policy", "opening_candidates",
           "undone"]
