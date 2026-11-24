"""What the bot does off its plan: forks of the real position (:func:`run`), the defensive answers in their order
(:func:`answers`), the one that holds and is back on the plan soonest (:func:`defend`), the sends a player can pay
for (:func:`rushes`) and the guaranteed kill (:func:`kill`).

Every question is one fork: a copy of the real position stepped on the engine with our plan followed in it (the same
:mod:`~bloonsim.decision_core.plan` functions the live player uses), bananas collected, and optionally a list of our
actions, a list of his, and a stream of sends by one side. A fork returns the lives each side lost and when the
plan's checkpoint was reached. Nothing here has a price.

Named numbers (each a parameter, nothing else is tuned): :data:`HOLD_TICKS`, :data:`HOLD_N`, :data:`GOAL_N`,
:data:`RUSH_TICKS`, :data:`RUSH_N`, :data:`KILL_MARGIN`, :data:`DEFEND_MARGIN`, :data:`SALE_MARGIN`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

from bloonsim.decision_core import plan as P

#: how far a hold fork looks ahead (ticks): what is on the field and in the queue now has passed by then
HOLD_TICKS = 1200
#: the player thinks this often
THINK_TICKS = 60
#: the answers that hold are forked on with the plan and compared; the list is cut after this many
HOLD_N = 3
#: the checkpoint when the plan has no open step due by the next round's end: this many of its next open steps
GOAL_N = 3
#: the cap of a fork with a send stream (it ends earlier once the stream is out and its bloons are gone)
RUSH_TICKS = 3600
#: the bloon sets tried per budget: the largest by total RBE, each plain, camo, regrow and camo regrow
RUSH_N = 3
#: a kill is guaranteed only when the fork's damage is at least his lives times this (latency, fork error)
KILL_MARGIN = 1.25
#: a defence holds only if it would still hold with this many times the lives the fork loses
DEFEND_MARGIN = 1.25
#: a farm is sold only when the fork with no answer, and the fork that waits for the cash, each end too low: the
#: lives left, counting this many times the lives the fork loses, are under (2 - this) times the lives a hold needs
#: (half the starting lives; below half already, the lives we have). Death is the same case.
SALE_MARGIN = 1.10
#: a fork is stepped in chunks of this many ticks; our actions land this many ticks after they are decided
CHUNK_TICKS = 30
DELAY_TICKS = 9
#: lives added to the receiver of our stream, so the damage past his death is counted
_EXTRA_LIVES = 1_000_000
BLOON_BOOST = "BloonPower_Boost"
#: the forks run in this process (the players report their share)
FORKS = [0]


@dataclass(frozen=True)
class Answer:
    """One answer: its actions in order (sales first), the cash its purchase takes (never a term of the score),
    what it sells (words), its place in the order (0 a step of the plan, 1 an upgrade of a standing tower, 2 Red
    Hot Spikes, 3 Tower Boost, 4 a tower the plan does not have; one paid by farm sales comes after all of
    those)."""

    label: str
    actions: tuple
    cost: float
    sells: tuple[str, ...] = ()
    group: int = 0


def money(s: P.Step) -> bool:
    """Whether ``s`` is a money step of the plan: an eco send, a farm, a farm upgrade."""
    from bloonsim.economy.sells import ECO_TOWERS

    return s.kind == "eco" or (s.kind in ("buy", "upgrade") and s.tower in ECO_TOWERS)


def keeps(rows: Sequence[dict]) -> bool:
    """Whether the think that wrote ``rows`` (:func:`defend`) waits for the cash of a purchase (its ``keep`` row)."""
    return any(r.get("keep") for r in rows)


def money_step(thought: bool, keep: Any, think: Any) -> list | None:
    """The one rule of a due money step of the plan (:func:`money`), for the live player and the defended fork
    (:func:`run` with ``towers``): it is played only after a think that bought nothing and waits for no cash.
    ``thought``: a think ran on this call (and bought nothing); ``keep()``: the last think waits for cash;
    ``think()``: run a think now, its actions. None: play the step; else the actions played instead of it (the
    think's answer; []: the step waits)."""
    acts = [] if thought or keep() else think()
    return acts if acts or keep() else None


def bananas(ms: Any, me: int) -> list[tuple[float, float]]:
    from bloonsim.engine.collectables import collectables_of

    return [(float(c.x), float(c.y)) for c in collectables_of(ms.sides[int(me)], int(me))]


def run(state: Any, me: int, gd: Any, *, ours: Sequence[Any] = (), his: Sequence[Any] = (), stream: Sequence[Any] = (),
        by: int | None = None, steps: Sequence[P.Step] = (), sold: Any = (), ticks: int = HOLD_TICKS,
        towers: Sequence[str] | None = None, goal: int | None = None, least: int = 0, late: Sequence[Any] = ()
        ) -> tuple[int, int, int, Any, int | None]:
    """One fork of ``state``: (lives we lost, lives he lost, ticks it ran: to the death when a side dies, the fork's
    rollout at its end, the ticks after which every step of ``steps`` up to index ``goal`` was done: None, not within
    ``ticks``). With ``goal`` the fork ends once that is reached and ``least`` ticks have run.
    ``ours`` / ``his``: actions landing after the enact
    delay; ``late``: ours, issued at the first chunk our cash covers them; until then no money step
    (:func:`money`) of the plan is played, as live; ``stream``: player ``by``'s sends (and a Bloon Boost after them), each issued when the queue takes it;
    ``steps`` / ``sold``: our plan, followed as live (``plan.turn``, ``plan.due``). With a stream the fork ends when its bloons are
    gone. ``towers``: our loadout; given, we defend in the fork as live (on every
    think the answer of :func:`defend` to what is on our side, played before any plan step; a money step by
    :func:`money_step`) and keep our real lives."""
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.snapshot import clone_state

    FORKS[0] += 1
    me, him = int(me), 1 - int(me)
    ms = clone_state(state)
    if by is not None and towers is None:
        ms.players[1 - by].lives += _EXTRA_LIVES
    lives0 = (int(ms.players[me].lives), int(ms.players[him].lives))
    r = Rollout(ms, gd, copy=False, require_native=False)
    t0 = int(r.tick)
    for a in ours:
        r.submit(me, a, t0 + DELAY_TICKS)
    for a in his:
        r.submit(him, a, t0 + DELAY_TICKS)
    left, sold, wait, think, at, late, keep = list(stream), set(sold), 0, 0, None, tuple(late), False
    hurt, was = 0, lives0[1]  # his losses summed by chunk: a life pickup that cuts his lives to the game's limit is none

    def ponder(ms: Any, now: int) -> list:
        """A think of the defended fork: its answer's actions."""
        nonlocal think, keep
        rows: list = []
        a = defend(ms, me, gd, towers, steps, sold, rows)
        keep = keeps(rows)
        think = now + (THINK_TICKS if a is None else DELAY_TICKS + 6)
        return [] if a is None else list(a.actions)

    while int(r.tick) < t0 + int(ticks) and not r.over:
        now = int(r.tick)
        ms = r.state
        if goal is not None:
            i = P.next_index(steps, ms, me, sold)
            if at is None and (i is None or i > goal):
                at = now - t0
            if at is not None and now - t0 >= least:
                break
        for x, y in bananas(ms, me):
            r.submit(me, CollectAt(x, y))
        thought = towers is not None and now >= think
        play = ponder(ms, now) if thought else []  # the think's answer comes before any plan step, as live
        if late and P.cost(late, ms, me, gd) <= float(ms.players[me].cash) + 1e-6:
            for a in late:
                r.submit(me, a, now + DELAY_TICKS)
            late, wait = (), now + DELAY_TICKS + 1
        if not play and steps and now >= wait:
            i = P.turn(steps, ms, me, gd, sold)
            acts = () if i is None else P.actions(steps[i], ms, me, gd)
            if acts and P.due(steps[i], acts, ms, me, gd) and not (late and money(steps[i])):
                held = money_step(thought, lambda: keep, lambda: ponder(ms, now)) \
                    if towers is not None and money(steps[i]) else None
                play = list(acts) if held is None else held
                if held is None and steps[i].kind == "sell":
                    sold.add(i)
        for a in play:
            r.submit(me, a, now + DELAY_TICKS)
        if play:
            wait = now + DELAY_TICKS + 1
        if left and now >= t0 + DELAY_TICKS:
            room = SEND_QUEUE_SIZE - int(r.queued_against(by))
            while left and (room > 0 or type(left[0]).__name__ != "SendBloons"):
                room -= type(left[0]).__name__ == "SendBloons"
                r.submit(by, left.pop(0))
        elif by is not None and not left and not r.sent_alive(1 - by) and not r.queue_len(1 - by) \
                and not r.inflight_sends(by):
            break
        r.step(CHUNK_TICKS)
        now = int(r.lives(him))
        hurt, was = hurt + (was - now if 0 < was - now < _EXTRA_LIVES // 2 else 0), now
    return lives0[0] - int(r.lives(me)), hurt, int(r.tick) - t0, r, at


def economy_of(ms: Any, side: int, gd: Any) -> float:
    """``plan.economy`` of ``side`` on ``ms``: its cash, what every tower sells for, its income and its farms."""
    from bloonsim.economy.ledger import farm_rate
    from bloonsim.economy.sells import ECO_TOWERS

    side = int(side)
    tw = [t for t in ms.sides[side].towers.values() if getattr(t, "kind", "tower") == "tower"]
    pl = ms.players[side]
    farms = [(str(t.type_name), tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1))
             for t in tw if t.type_name in ECO_TOWERS]
    rnd, into = P.clock(ms)
    return P.economy(float(pl.cash) + sum(_sale(t, ms, side, gd) for t in tw), float(pl.income),
                     farm_rate(gd, farms), rnd, gd, into)


# ---- the answers ----
def _defence(ms: Any, side: int) -> list[Any]:
    from bloonsim.economy.sells import ECO_TOWERS

    return [t for _i, t in sorted(ms.sides[int(side)].towers.items())
            if getattr(t, "kind", "tower") == "tower" and t.type_name not in ECO_TOWERS]


def _farm_sales(ms: Any, side: int, gd: Any) -> list[tuple[int, float, str]]:
    """(tower id, what its sale pays, words) of ``side``'s eco towers, the one with the least in it first."""
    from bloonsim.economy.sells import sell_values

    tw = ms.sides[int(side)].towers
    return [(int(i), float(v), f"{P.NAMES.get(tw[i].type_name, tw[i].type_name)} +${v:,.0f}")
            for i, v in sorted(sell_values(ms, gd, int(side)), key=lambda x: (x[1], x[0]))]


def _spot(ms: Any, side: int, gd: Any, towers: Sequence[str], typ: str) -> tuple[float, float] | None:
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import best_spot, can_place, pro_spot

    env = _spot_env(ms, side, gd, towers)
    for fn in (pro_spot, best_spot):
        try:
            p = fn(env, typ)
        except Exception:  # noqa: BLE001 - no book for this map side
            p = None
        if p is not None and can_place(env, typ, float(p[0]), float(p[1])):
            return float(p[0]), float(p[1])
    return None


def answers(ms: Any, side: int, gd: Any, towers: Sequence[str], steps: Sequence[P.Step] = (), sold: Any = ()
            ) -> list[Answer]:
    """The answers of ``side`` in the order they are tried: (0) the defence steps of its plan (``steps``) that are
    not done and can be played now, in plan order: a tower's placement, the next tier of a standing tower; (1) the
    next tier of each standing defence tower, cheapest first; (2) Red Hot Spikes; (3) Tower Boost (the powers it
    holds and the engine takes now); (4) a new tower of each defence type at the map's spot; then the purchases
    of (0), (1) and (4) the cash does not cover, paid by farm sales, in the same order."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import power_refused_now, price_actions
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UpgradeTower
    from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES, track_point

    side = int(side)
    buys: list[tuple[int, str, Any]] = []
    for i, s in enumerate(steps):
        if s.kind not in ("buy", "upgrade") or s.tower in ECO_TOWERS or P.done(steps, i, ms, side, sold):
            continue
        t = P.tower_at(ms, side, s.tower, s.spot)
        if s.kind == "buy" or (t is not None and tuple(t.upgrade_seq).count(int(s.path or 0)) == int(s.tier or 0) - 1):
            buys.append((0, "plan step " + P.words(steps, i), P.actions(s, ms, side, gd)[0]))
    for t in _defence(ms, side):
        for path in (0, 1):
            tiers = [tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)]
            tiers[path] += 1
            a = UpgradeTower(int(t.id), path)
            if all(a != b[2] for b in buys):
                buys.append((1, f"{P.NAMES.get(t.type_name, t.type_name)} {tiers[0]}/{tiers[1]}", a))
    for typ in dict.fromkeys(towers):
        if typ in gd.towers and typ not in ECO_TOWERS and typ not in MANUAL_AIM_TOWERS:
            xy = _spot(ms, side, gd, towers, typ)
            if xy is not None:
                buys.append((4, f"new {P.NAMES.get(typ, typ)} at {xy[0]:.0f},{xy[1]:.0f}", PlaceTower(typ, xy[0], xy[1])))
    cash = float(ms.players[side].cash)
    farms = _farm_sales(ms, side, gd)
    out: list[Answer] = []
    for group, label, a in buys:
        c = price_actions(ms, side, gd, (a,))
        if c is None:
            continue
        sells: list[tuple[int, float, str]] = []
        while cash + sum(x[1] for x in sells) < c and len(sells) < len(farms):
            sells.append(farms[len(sells)])
        if cash + sum(x[1] for x in sells) >= c:
            out.append(Answer(label, tuple(SellTower(x[0]) for x in sells) + (a,), float(c),
                              tuple(x[2] for x in sells), group))
    sd = ms.sides[side]
    for name in [str(t.power) for t in ms.players[side].powers]:
        pd = gd.powers.get(name)
        if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", "") \
                or pd.placement_mode not in ("Tower", "InstantUse", "") or power_refused_now(ms, gd, side, name):
            continue
        xy = track_point(gd, sd.map_name, sd.map_side, name) if pd.placement_mode == "Tower" else None
        if pd.placement_mode != "Tower" or xy is not None:
            a = ActivatePower(name) if xy is None else ActivatePower(name, float(xy[0]), float(xy[1]))
            out.append(Answer(P.NAMES.get(name, name.split("_", 1)[-1]), (a,), 0.0,
                              group=2 + int(name != "TrackPower_RedHotSpikes")))
    return sorted(out, key=lambda x: (bool(x.sells), x.group, x.cost * (x.group != 0)))  # stable: (0) in plan order


def _resort(a: Answer) -> tuple:
    """The resort ``a`` belongs to, in the order they are gone through: plan steps, upgrades and Red Hot Spikes from
    cash; Tower Boost; a new tower from cash; plan steps and upgrades paid by farm sales; a new tower paid by farm
    sales."""
    return bool(a.sells), max(a.group, 2)


def defend(state: Any, me: int, gd: Any, towers: Sequence[str], steps: Sequence[P.Step], sold: Any, rows: list
           ) -> Answer | None:
    """Fork the position :data:`HOLD_TICKS` ahead with the plan followed. It holds when the fork ends with at least
    half the starting lives (``plan.HALF_LIVES``; below half already: with no life lost), counting
    :data:`DEFEND_MARGIN` times the lives the fork loses. When it does not, fork the answers in their order
    (:func:`answers`) until :data:`HOLD_N` of them hold or the resort (:func:`_resort`) of the first that holds
    ends. The answers paid by farm sales are tried only when the fork with no answer ends too low
    (:data:`SALE_MARGIN`) and so does the fork that buys the first of them from cash as soon as the cash covers it
    (``late``, no money step of the plan played before it); else nothing is sold and the leak is taken, and when
    that waiting fork loses fewer lives than the fork with no answer its row says ``keep``: the player plays no
    money step until the cash has bought it, and an answer that does not hold is bought only if its fork ends
    better than the waiting one. An answer paid by farm sales holds when its fork does not end too low (the bar
    that allowed the sale). Those that hold are forked on with the plan
    played after the answer as the bot plays it (each step when due and when
    the cash covers it) until every open plan step up to the checkpoint is done: the open steps due by the end of
    the next round, or, with none, the next :data:`GOAL_N` open steps. A fork runs at least to the next round's end
    and at most to the end of the round after it. The answer returned is the one with fewest lives below half, then
    the one that reaches the checkpoint soonest; of those that do not reach it, the one with most checkpoint steps
    done, then most cash; dead is last (the longest survival); the earlier in the order on a tie. With no open plan
    step (no plan: the search's test rush) they are compared by ``plan.score`` at the next round's end. When nothing
    holds: the answer
    whose hold fork ends best (most lives; dead, the longest survival), if it ends better than doing nothing. None:
    the position holds, or no answer helps. An answer is bought at the think that finds it. Every fork is a row of
    ``rows`` (the overlay's list).

    At most 2 + the answers + :data:`HOLD_N` forks."""
    from bloonsim.economy.ledger import round_ticks

    lives = int(state.players[int(me)].lives)
    need = min(lives, P.HALF_LIVES)
    after = lambda lost: lives - math.ceil(lost * DEFEND_MARGIN) if lost < lives else 0  # noqa: E731
    low = lambda lost: lives - lost * SALE_MARGIN < (2 - SALE_MARGIN) * need  # noqa: E731

    def fork(ours: Sequence[Any] = (), ticks: int = HOLD_TICKS) -> tuple[int, float, int, float]:
        """(the lives left if the real game leaks ``DEFEND_MARGIN`` times the fork's, the score with those lives,
        the lives the fork lost, the economy) at the fork's end."""
        lost, _his, n, r, _at = run(state, me, gd, ours=ours, steps=steps, sold=sold, ticks=ticks)
        left = after(lost)
        eco = economy_of(r.state, me, gd) if left > 0 else 0.0
        return left, P.score(eco, left, n), lost, eco

    def row(kind: str, label: str, f: tuple, state: str | None = None, **kv: Any) -> None:
        rows.append({"kind": kind, "what": label, "lost": f[2],
                     "state": state or ("holds" if f[0] >= need else "does not hold"), **kv})

    base = fork()
    row("attack", "what is on our side", base)
    if base[0] >= need:
        return None
    held: list[Answer] = []
    best: tuple[float, Answer | None] = (base[1], None)
    sale: bool | None = None
    for a in answers(state, me, gd, towers, steps, sold):
        if held and _resort(a) != _resort(held[0]):
            break
        if a.sells and sale is None:  # a farm is sold only when no answer and waiting for the cash both end too low
            buy = tuple(x for x in a.actions if type(x).__name__ != "SellTower")
            sale = low(base[2])
            if sale:
                lost, _his, n, r, _at = run(state, me, gd, late=buy, steps=steps, sold=sold)
                sale = low(lost)
                w = P.score(economy_of(r.state, me, gd) if after(lost) > 0 else 0.0, after(lost), n)
                if not sale and w > best[0]:  # waiting ends better than the answers the cash pays now
                    best = (w, None)
                row("answer", "wait for the cash, then " + a.label, (after(lost), 0.0, lost),
                    "too low: farm sales are tried" if sale else "nothing is sold", cost=a.cost,
                    keep=not sale and lost < base[2])
            else:
                row("answer", "farm sales", base, "not tried: the fork with no answer is not too low", cost=0.0)
            if not sale:
                break
        f = fork(a.actions)
        ok = not low(f[2]) if a.sells else f[0] >= need  # a sale is judged by the bar that allowed it
        row("answer", a.label, f, "holds" if ok else "does not hold", cost=a.cost, sells=list(a.sells))
        if ok:
            held.append(a)
            if len(held) == HOLD_N:
                break
        elif f[1] > best[0]:
            best = (f[1], a)
    pick = held[0] if held else best[1]
    if len(held) > 1:
        rnd, into = P.clock(state)
        far = max(HOLD_TICKS, round_ticks(gd, max(1, rnd)) - into * (rnd > 0) + round_ticks(gd, max(1, rnd) + 1))
        todo = [i for i in range(len(steps)) if not P.done(steps, i, state, me, sold)]
        goal = max((i for i in todo if steps[i].round <= rnd + 1), default=todo[:GOAL_N][-1]) if todo else None
        ends = []
        for a in held:
            if goal is None:
                f = fork(a.actions, far)
                ends.append((f[1],))
                said = f"at the next round's end: economy {f[3]:,.0f}, lives {f[0]}"
            else:
                lost, _his, n, r, at = run(state, me, gd, ours=a.actions, steps=steps, sold=sold, goal=goal,
                                           least=far, ticks=far + round_ticks(gd, max(1, rnd) + 2))
                f = (after(lost), 0.0, lost)
                k = sum(P.done(steps, i, r.state, me, sold) for i in todo if i <= goal)
                cash = float(r.state.players[int(me)].cash)
                ends.append((0, n) if f[0] <= 0 else (1, min(0, f[0] - P.HALF_LIVES), at is not None, -(at or 0), k, cash))
                said = "dead" if f[0] <= 0 else f"lives {f[0]}, " + (
                    f"back on the plan after {at} ticks" if at is not None else
                    f"not back on the plan in {n} ticks ({k} of {sum(i <= goal for i in todo)} steps, cash {cash:,.0f})")
            row("answer", a.label, f, said, cost=a.cost, sells=list(a.sells))
        pick = held[max(range(len(held)), key=lambda i: (ends[i], -i))]
    if pick is not None:
        rows.append({"kind": "answer", "what": pick.label, "state": "taken"})
    return pick


# ---- sends ----
def rushes(ms: Any, sender: int, gd: Any, budget: float) -> list[tuple[str, int, float, list]]:
    """(words, total RBE, cost, the stream) of the sends ``budget`` pays for ``sender``, the one candidate list of
    the test rush, the anticipated rush and our kill: as many of one unlocked bloon set as it buys and as the queue
    lets out within :data:`RUSH_TICKS` (a send takes its quantity times its interval), then Bloon Boost
    when it is ready; of the :data:`RUSH_N` sets with most RBE, each plain, camo, regrow and camo regrow where the
    game sells it now (never for the MOAB class: the flags do nothing there). At most ``4 * RUSH_N`` rows; which
    one hurts most is for a fork to say."""
    from bloonsim.constants import TICK_RATE_HZ
    from bloonsim.fork.features import bloon_rbe
    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower, SendBloons
    from bloonsim.match.sends import is_moab_class, quote

    sets = []
    boost = [ActivatePower(BLOON_BOOST)] if power_refused_now(ms, gd, int(sender), BLOON_BOOST) is None else []
    for s in gd.sends:
        rows = []
        for camo, regrow in ((False, False), (True, False), (False, True), (True, True)):
            if (camo or regrow) and is_moab_class(gd, s.bloon):
                break
            q = quote(ms, gd, int(sender), s.name, camo, regrow)
            n = int(budget // float(q.cost)) if q.unlocked and q.modifiers_allowed and float(q.cost) > 0 else 0
            n = min(n, max(1, int(RUSH_TICKS / TICK_RATE_HZ / max(1e-9, int(s.quantity) * float(s.interval)))))
            if n > 0:
                rows.append((f"{n}x {s.name}" + " camo" * camo + " regrow" * regrow,
                             n * int(s.quantity) * float(bloon_rbe(s.bloon)[0]), n * float(q.cost),
                             [SendBloons(s.name, camo=camo, regrow=regrow) for _ in range(n)] + boost))
        if rows:
            sets.append(rows)
    return [x for rows in sorted(sets, key=lambda v: -v[0][1])[:RUSH_N] for x in rows]


def funds(state: Any, me: int, gd: Any) -> list[tuple[tuple, float, list]]:
    """What a player can add to his cash for a send, least first: (the towers sold, what the sales pay, words) with
    nothing sold, with the farms sold, with every tower sold. The one budget rule: our kill, and the rush a board is
    tested against in the plan search (the last entry of the richest line)."""
    farms = _farm_sales(state, me, gd)
    rest = [(int(t.id), _sale(t, state, me, gd), P.NAMES.get(t.type_name, t.type_name)) for t in _defence(state, me)]
    out = [((), 0.0, [])]
    if farms:
        out.append((tuple(x[0] for x in farms), sum(x[1] for x in farms), [x[2] for x in farms]))
    if rest:
        out.append((out[-1][0] + tuple(x[0] for x in rest), out[-1][1] + sum(x[1] for x in rest),
                    out[-1][2] + [f"{x[2]} +${x[1]:,.0f}" for x in rest]))
    return out


def _name(c: tuple) -> str:
    """The bloon set and its flags of a row of :func:`rushes`."""
    return c[0].split("x ", 1)[1]


def _top(state: Any, me: int, gd: Any, offset: int) -> tuple[int, float, list]:
    """(his lives, the damage a kill needs: his lives times :data:`KILL_MARGIN`, the kill's candidates: the sends
    our cash plus every tower's sale pays (:func:`funds`, :func:`rushes`) whose RBE is at least that damage)."""
    lives = int(state.players[1 - int(me)].lives)
    lives -= int(offset) * (lives > int(offset))  # a life pickup cut his raised lives to the game's limit: no offset
    need = lives * KILL_MARGIN
    budget = float(state.players[int(me)].cash) + funds(state, me, gd)[-1][1]
    return lives, need, [c for c in rushes(state, me, gd, budget) if c[1] >= need] if lives > 0 else []


def watch(state: Any, me: int, gd: Any, offset: int = 0) -> dict[str, Any]:
    """What decides a kill, read off ``state`` with no fork: the round, his lives, his cash, his towers and the
    kill's candidates (bloon set, flags, whether Bloon Boost goes with them)."""
    him = 1 - int(me)
    lives, _need, top = _top(state, me, gd, offset)
    return {"round": P.clock(state)[0], "lives": lives, "cash": float(state.players[him].cash),
            "towers": tuple((i, tuple(t.upgrade_seq)) for i, t in sorted(state.sides[him].towers.items())
                            if getattr(t, "kind", "tower") == "tower"),
            "sends": frozenset(_name(c) + " + boost" * (type(c[3][-1]).__name__ != "SendBloons") for c in top)}


def changed(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    """The changes from ``old`` to ``new`` (:func:`watch`) that call for a kill check, in words; none: no check."""
    if old is None:
        return ["the first look"]
    return [w for w, hit in (("a new round", new["round"] != old["round"]),
                             ("his lives dropped", new["lives"] < old["lives"]),
                             ("his cash fell", new["cash"] < old["cash"] - 1e-6),
                             ("his towers changed", new["towers"] != old["towers"]),
                             ("a send our cash now pays, a new send or Bloon Boost", bool(new["sends"] - old["sends"])))
            if hit]


def _race(state: Any, me: int, gd: Any, sales: Sequence[Any], stream: Sequence[Any], start: int,
          counter: Sequence[Any], need: float) -> tuple[int | None, int | None, int, int]:
    """One kill fork of ``state`` (the round's own bloons run on both sides as in the game): our ``sales`` and then
    our ``stream`` go out ``start`` ticks from now, his ``counter`` stream at us from now, each send when the queue
    takes it; we buy nothing. (The ticks after which he has lost ``need`` lives: None, never; the ticks after which
    we have lost our lives, counting :data:`DEFEND_MARGIN` times the lives the fork loses: None, never; the lives
    he lost; the ticks the fork ran: until both streams are out and their bloons gone, at most ``start`` +
    :data:`RUSH_TICKS`.)"""
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.snapshot import clone_state

    FORKS[0] += 1
    me, him, start = int(me), 1 - int(me), int(start)
    ms = clone_state(state)
    ms.players[him].lives += _EXTRA_LIVES
    lives = int(ms.players[me].lives)
    r = Rollout(ms, gd, copy=False, require_native=False)
    t0 = int(r.tick)
    for a in sales:
        r.submit(me, a, t0 + start + DELAY_TICKS)
    left = {me: list(stream), him: list(counter)}
    hurt, was, he, we = 0, int(r.lives(him)), None, None
    while int(r.tick) < t0 + start + RUSH_TICKS and not r.over:
        now = int(r.tick)
        for x, y in bananas(r.state, me):
            r.submit(me, CollectAt(x, y))
        for by, at in ((me, start), (him, 0)):
            q, room = left[by], SEND_QUEUE_SIZE - int(r.queued_against(by))
            while q and now >= t0 + at + DELAY_TICKS and (room > 0 or type(q[0]).__name__ != "SendBloons"):
                room -= type(q[0]).__name__ == "SendBloons"
                r.submit(by, q.pop(0))
        if not left[me] and not left[him] and not any(
                r.sent_alive(s) or r.queue_len(s) or r.inflight_sends(s) for s in (0, 1)):
            break
        r.step(CHUNK_TICKS)
        now = int(r.lives(him))
        hurt, was = hurt + (was - now if 0 < was - now < _EXTRA_LIVES // 2 else 0), now
        if he is None and hurt >= need:
            he = int(r.tick) - t0
        if we is None and (lives - int(r.lives(me))) * DEFEND_MARGIN >= lives:
            we = int(r.tick) - t0
    return he, we, hurt, int(r.tick) - t0


def _counter(state: Any, me: int, gd: Any, sales: Sequence[Any]) -> tuple[str, list]:
    """(words, the stream) of the send his cash pays (:func:`rushes` from his side) that takes most lives from our
    board after ``sales``, of those whose RBE times :data:`DEFEND_MARGIN` reaches our lives; ("", []) with none.
    A fork a candidate."""
    him = 1 - int(me)
    lives = int(state.players[int(me)].lives)
    cs = [c for c in rushes(state, him, gd, float(state.players[him].cash)) if c[1] * DEFEND_MARGIN >= lives]
    return max(((c[0], c[3]) for c in cs), default=("", []),
               key=lambda c: run(state, me, gd, ours=sales, stream=c[1], by=him, ticks=RUSH_TICKS)[0])


def kill(state: Any, me: int, gd: Any, his_towers: Sequence[str], rows: list, offset: int = 0, wait: bool = True
         ) -> tuple[tuple, list, int] | None:
    """The guaranteed kill, if there is one: (our sales, the stream, 0), or ((), [], the ticks to wait before the
    check is run again with ``wait`` False). The forks (:func:`_race`) run on the real position, so the round's own
    bloons are on his track with ours. Every candidate (:func:`_top`) is forked with everything sold
    (:func:`funds`), starting now, on his board as it stands. Those whose damage is at least his lives times the
    margin are gone through, most damage first, until one still does that damage against the board he has after
    spending all he has on defence (:func:`_all_in`, with the income of the fork's length). For that one his other
    answer is forked: he sends at us the strongest rush his cash pays (:func:`_counter`) while ours runs; it is a
    kill when he is dead in that fork before we are. The same bloons are then forked with less sold (nothing, then
    the farms), and the kill with the least sold is returned; the one with everything sold only when none of those
    is a kill. When no candidate does the damage starting now, the one with most damage is forked starting at the
    next round's start and half the next round later (``wait`` False: not); the one of those with most damage, if
    it is there on both boards, is returned as the wait. The candidates forked past the first fork are rows of
    ``rows``. Forks: one a candidate; one more for each with the damage; ``4 * RUSH_N`` + 1 a level for the race of
    one, and 2 a level kept; or 4 for the later starts.
    ``offset``: the lives of his in ``state`` that are not his (a harness that keeps a recorded seat alive)."""
    from bloonsim.economy.ledger import round_ticks
    from bloonsim.match.actions import SellTower

    me, him = int(me), 1 - int(me)
    lives, need, top = _top(state, me, gd, offset)
    if not top:
        return None
    cash = float(state.players[me].cash)
    levels = funds(state, me, gd)
    rnd, into = P.clock(state)
    nxt = max(0, round_ticks(gd, max(1, rnd)) - into * (rnd > 0))  # 0: the round runs past its length
    starts = tuple(dict.fromkeys((0, nxt, nxt + round_ticks(gd, max(1, rnd) + 1) // 2))) if wait else (0,)

    sold = lambda level: tuple(SellTower(i) for i in level[0])  # noqa: E731
    fork = lambda level, c, start=0, board=state, counter=(): _race(  # noqa: E731
        board, me, gd, sold(level), c[3], start, counter, need)

    def check(level: tuple, c: tuple, start: int = 0, f: tuple | None = None) -> tuple[int, dict, tuple]:
        """A row of ``rows``: (the damage of send ``c`` paid with ``level``'s sales and started in ``start`` ticks,
        on his board as it stands (``f``: that fork) and, when it is there, on his board after his all-in; the
        row; the fork on his board as it stands)."""
        row = {"kind": "kill", "what": c[0], "cost": c[2], "sells": level[2], "lives": lives, "need": need,
               "start": int(start)}
        rows.append(row)
        f = f or fork(level, c, start)
        dmg = f[2]
        if dmg >= need:
            board, his = _all_in(state, him, gd, his_towers, f[3])
            dmg = fork(level, c, start, board)[2]
            row["his_answer"] = " + ".join(his)
        row.update(damage=dmg, state="no kill: short of the margin")
        return dmg, row, f

    def first(level: tuple, c: tuple, row: dict, f: tuple) -> bool:
        """Whether he is dead before we are when he answers send ``c`` with his own rush (:func:`_counter`)."""
        words, counter = _counter(state, me, gd, sold(level))
        if counter:
            f = fork(level, c, counter=counter)
            row["his_rush"] = f"{words}: he is dead after {f[0]} ticks, we after {f[1]}"
        won = f[0] is not None and (f[1] is None or f[0] < f[1])
        row["state"] = "GUARANTEED KILL" if won else "no kill: we die first"
        return won

    full = levels[-1]
    forks = sorted(((fork(full, c), c) for c in top), key=lambda x: -x[0][2])
    for f, c in forks:
        if f[2] < need:
            break
        dmg, row, f = check(full, c, 0, f)
        if dmg < need:
            continue
        won = first(full, c, row, f)
        for level in levels[:-1]:
            less = next((x for x in rushes(state, me, gd, cash + level[1]) if _name(x) == _name(c) and x[1] >= need),
                        None)
            if less is not None:
                dmg, row, f = check(level, less)
                if dmg >= need and first(level, less, row, f):
                    return sold(level), less[3], 0
        return (sold(full), c[3], 0) if won else None
    f, c = forks[0]
    if f[2] < need:
        check(full, c, 0, f)
    later = max(((check(full, c, s), s) for s in starts[1:]), key=lambda x: (x[0][0], -x[1]), default=None)
    if later is not None and later[0][0] >= need:
        later[0][1]["state"] = "waits: the start with most damage"
        return (), [], later[1]
    return None


def _all_in(state: Any, him: int, gd: Any, towers: Sequence[str], ticks: int) -> tuple[Any, list[str]]:
    """(a copy of ``state``, the words) in which ``him`` has spent on defence all he has: his cash, the income of
    the next ``ticks`` paid now, and his farms' sales. He buys the first answer of his list (:func:`answers`, listed
    again on the new board after each purchase) until the list is empty; one the engine refuses is not tried again."""
    from bloonsim.constants import TICK_RATE_HZ
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.snapshot import clone_state

    ms = clone_state(state)
    pl = ms.players[int(him)]
    pl.cash = float(pl.cash) + float(pl.income) * int(ticks) / (float(gd.rules.give_cash_timer) * TICK_RATE_HZ)
    r = Rollout(ms, gd, copy=False, require_native=False)
    board = lambda s: ([(i, tuple(t.upgrade_seq)) for i, t in sorted(s.sides[int(him)].towers.items())],  # noqa: E731
                       [int(t.uses) for t in s.players[int(him)].powers])
    refused: list[tuple] = []
    said: list[str] = []
    while True:
        was = board(r.state)
        a = next((a for a in answers(r.state, him, gd, towers) if a.actions not in refused), None)
        if a is None:
            return r.state, said
        for x in a.actions:
            r.submit(int(him), x)
        r.step(2)
        if board(r.state) == was:
            refused.append(a.actions)
        else:
            said.append(a.label)


def _sale(t: Any, ms: Any, side: int, gd: Any) -> float:
    from bloonsim.engine.towers import sale_proceeds

    return float(sale_proceeds(t, gd, int(ms.sides[int(side)].round.round), unknowns=ms.config.unknowns))


def row_words(r: dict) -> str:
    """One row of the weighing list as a person reads it."""
    sells = f", sells {' and '.join(r['sells'])}" if r.get("sells") else ""
    if r["kind"] == "attack":
        return f"{r['what']}: {r['state']}" + (f" ({r['lost']} lives lost in the fork)" if r["lost"] > 0 else "")
    if r["kind"] == "answer":
        if r["state"] == "taken":
            return f"answer {r['state']}: {r['what']}"
        return f"answer {r['what']} ${r['cost']:,.0f}{sells}: {r['state']}" + (f" ({r['lost']} lost)" if r["lost"] > 0 else "")
    dmg = "" if r["damage"] is None else f": damage {r['damage']} against {r['lives']} lives (needs {r['need']:.0f})"
    his = f", he answers with {r['his_answer']}" if r.get("his_answer") else ""
    his += f", his rush {r['his_rush']}" if r.get("his_rush") else ""
    start = f" started in {r['start']} ticks" if r.get("start") else ""
    why = f" [checked for: {', '.join(r['why'])}]" if r.get("why") else ""
    return f"send {r['what']} ${r['cost']:,.0f}{sells}{start}{dmg}: {r['state']}{his}{why}"


__all__ = ["Answer", "HOLD_N", "HOLD_TICKS", "KILL_MARGIN", "RUSH_N", "RUSH_TICKS", "answers", "bananas", "changed",
           "defend", "economy_of", "funds", "keeps", "kill", "money", "money_step", "row_words", "run", "rushes",
           "watch"]
