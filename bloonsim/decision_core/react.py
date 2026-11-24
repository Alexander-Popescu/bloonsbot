"""What the bot does off its plan: forks of the real position (:func:`run`), the short list of defensive answers
(:func:`answers`), the one that holds and leaves most economy (:func:`defend`), the sends a player can pay for
(:func:`rushes`) and the guaranteed kill (:func:`kill`).

Every question is one fork: a copy of the real position stepped on the engine with our plan followed in it (the same
:mod:`~bloonsim.decision_core.plan` functions the live player uses), bananas collected, and optionally a list of our
actions, a list of his, and a stream of sends by one side. A fork returns the lives each side lost. A fork's end
is read with the one score (``plan.score`` of :func:`economy_of`): nothing here has a price.

Named numbers (each a parameter, nothing else is tuned): :data:`HOLD_TICKS`, :data:`RUSH_TICKS`, :data:`RUSH_N`,
:data:`KILL_MARGIN`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

from bloonsim.decision_core import plan as P

#: how far a hold fork looks ahead (ticks): what is on the field and in the queue now has passed by then
HOLD_TICKS = 1200
#: the player thinks this often; an answer that holds as well when bought one think later is not bought yet
THINK_TICKS = 60
#: the cap of a fork with a send stream (it ends earlier once the stream is out and its bloons are gone)
RUSH_TICKS = 3600
#: the bloon sets tried per budget: the largest by total RBE, each plain, camo, regrow and camo regrow
RUSH_N = 3
#: a kill is guaranteed only when the fork's damage is at least his lives times this (latency, fork error)
KILL_MARGIN = 1.25
#: a defence holds only if it would still hold with this many times the lives the fork loses
DEFEND_MARGIN = 1.25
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
    """One answer: its actions in order (sales first), the cash its purchase takes (the order they are tried in,
    never a term of the score), what it sells (words), its place in the order (0 bought from cash, and Red Hot
    Spikes; 1 Tower Boost; 2 paid by farm sales)."""

    label: str
    actions: tuple
    cost: float
    sells: tuple[str, ...] = ()
    group: int = 0


def bananas(ms: Any, me: int) -> list[tuple[float, float]]:
    from bloonsim.engine.collectables import collectables_of

    return [(float(c.x), float(c.y)) for c in collectables_of(ms.sides[int(me)], int(me))]


def run(state: Any, me: int, gd: Any, *, ours: Sequence[Any] = (), his: Sequence[Any] = (), stream: Sequence[Any] = (),
        by: int | None = None, steps: Sequence[P.Step] = (), sold: Any = (), ticks: int = HOLD_TICKS,
        late: int = 0, towers: Sequence[str] | None = None) -> tuple[int, int, int, Any]:
    """One fork of ``state``: (lives we lost, lives he lost, ticks it ran: to the death when a side dies, the fork's
    rollout at its end). ``ours`` / ``his``: actions landing after the enact
    delay (ours ``late`` ticks later still); ``stream``: player ``by``'s sends (and a Bloon Boost after them), each issued when the queue takes it;
    ``steps`` / ``sold``: our plan, followed as live (``plan.due``). With a stream the fork ends when its bloons are
    gone. ``towers``: our loadout; given, we defend in the fork as live (on every
    think the answer of :func:`defend` to what is on our side) and keep our real lives."""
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
        r.submit(me, a, t0 + DELAY_TICKS + int(late))
    for a in his:
        r.submit(him, a, t0 + DELAY_TICKS)
    left, sold, wait, think = list(stream), set(sold), 0, 0
    while int(r.tick) < t0 + int(ticks) and not r.over:
        now = int(r.tick)
        ms = r.state
        for x, y in bananas(ms, me):
            r.submit(me, CollectAt(x, y))
        if towers is not None and now >= think:
            a = defend(ms, me, gd, towers, steps, sold, [])
            think = now + (THINK_TICKS if a is None else DELAY_TICKS + 6)
            for x in () if a is None else a.actions:
                r.submit(me, x, now + DELAY_TICKS)
        if steps and now >= wait:
            i = P.next_index(steps, ms, me, sold)
            acts = () if i is None else P.actions(steps[i], ms, me, gd)
            if acts and P.due(steps[i], acts, ms, me, gd):
                for a in acts:
                    r.submit(me, a, now + DELAY_TICKS)
                wait = now + DELAY_TICKS + 1
                if steps[i].kind == "sell":
                    sold.add(i)
        if left and now >= t0 + DELAY_TICKS:
            room = SEND_QUEUE_SIZE - int(r.queued_against(by))
            while left and (room > 0 or type(left[0]).__name__ != "SendBloons"):
                room -= type(left[0]).__name__ == "SendBloons"
                r.submit(by, left.pop(0))
        elif by is not None and not left and not r.sent_alive(1 - by) and not r.queue_len(1 - by) \
                and not r.inflight_sends(by):
            break
        r.step(CHUNK_TICKS)
    return lives0[0] - int(r.lives(me)), lives0[1] - int(r.lives(him)), int(r.tick) - t0, r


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


def answers(ms: Any, side: int, gd: Any, towers: Sequence[str], spots: dict[str, tuple[float, float]] | None = None
            ) -> list[Answer]:
    """The short list for ``side``: the next tier of each standing defence tower, a new tower of each defence type
    (``spots``: where, else the map's spot), each defensive power it holds and the engine takes now (ours: Tower
    Boost, Red Hot Spikes); a purchase the cash does not cover is funded by farm sales. In the order they are
    tried: what the cash buys and the free Red Hot Spikes, cheapest first (a tower sells back a fixed share of its
    price, so the cheapest that holds is the one that leaves most economy); then Tower Boost (3 uses a match, kept
    for when no purchase holds); then what needs a farm sold."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import power_refused_now, price_actions
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UpgradeTower
    from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES, track_point

    side = int(side)
    buys: list[tuple[str, Any]] = []
    for t in _defence(ms, side):
        for path in (0, 1):
            tiers = [tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)]
            tiers[path] += 1
            buys.append((f"{P.NAMES.get(t.type_name, t.type_name)} {tiers[0]}/{tiers[1]}", UpgradeTower(int(t.id), path)))
    for typ in dict.fromkeys(towers):
        if typ in gd.towers and typ not in ECO_TOWERS and typ not in MANUAL_AIM_TOWERS:
            xy = (spots or {}).get(typ) or _spot(ms, side, gd, towers, typ)
            if xy is not None:
                buys.append((f"new {P.NAMES.get(typ, typ)} at {xy[0]:.0f},{xy[1]:.0f}", PlaceTower(typ, xy[0], xy[1])))
    cash = float(ms.players[side].cash)
    farms = _farm_sales(ms, side, gd)
    out: list[Answer] = []
    for label, a in buys:
        c = price_actions(ms, side, gd, (a,))
        if c is None:
            continue
        sells: list[tuple[int, float, str]] = []
        while cash + sum(x[1] for x in sells) < c and len(sells) < len(farms):
            sells.append(farms[len(sells)])
        if cash + sum(x[1] for x in sells) >= c:
            out.append(Answer(label, tuple(SellTower(x[0]) for x in sells) + (a,), float(c),
                              tuple(x[2] for x in sells), 2 if sells else 0))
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
                              group=int(name != "TrackPower_RedHotSpikes")))
    return sorted(out, key=lambda x: (x.group, x.cost))


def defend(state: Any, me: int, gd: Any, towers: Sequence[str], steps: Sequence[P.Step], sold: Any, rows: list,
           stream: Sequence[Any] = (), what: str = "what is on our side") -> Answer | None:
    """Fork the position. It holds when the fork ends with at least half the starting lives (``plan.HALF_LIVES``;
    below half already: with no life lost). When it does not, fork the answers in their order (:func:`answers`) up
    to the first that holds and return the one whose fork ends best by the one score (``plan.score`` of the
    economy and lives at the fork's end: a tower costs what it does to the position, a sold farm its output; when
    nothing holds, the most lives, or dead, the longest survival). None: it holds, no answer ends better than
    doing nothing, or the answer does as well bought one think later (defence is bought at the last think).

    ``stream``: a rush of his that is anticipated (he sold, or his cash pays it) and not on the track. Against it
    the answers are placements of base towers paid from cash: no upgrade, no power, no sale of a farm. The full
    list is for what is on our side and seen. Every fork is a row of ``rows`` (the overlay's list)."""
    by = None if not stream else 1 - int(me)
    kw = dict(stream=stream, by=by, steps=steps, sold=sold, ticks=RUSH_TICKS if stream else HOLD_TICKS)
    lives = int(state.players[int(me)].lives)
    need = min(lives, P.HALF_LIVES)

    def fork(ours: Sequence[Any] = (), late: int = 0) -> tuple[int, float, int]:
        """(the lives left if the real game leaks ``DEFEND_MARGIN`` times the fork's, the score, the fork's own
        lives left) at the fork's end. Holding is judged on the first: the simulator may leak less than the game."""
        lost, _his, ticks, r = run(state, me, gd, ours=ours, late=late, **kw)
        left = lives - lost
        return (lives - math.ceil(lost * DEFEND_MARGIN),
                P.score(economy_of(r.state, me, gd) if left > 0 else 0.0, left, ticks), left)

    def row(kind: str, label: str, f: tuple[int, float, int], **kv: Any) -> None:
        rows.append({"kind": kind, "what": label, "lost": lives - f[2],
                     "state": "holds" if f[0] >= need else "does not hold", **kv})

    base = fork()
    row("attack", what, base)
    if base[0] >= need:
        return None
    spots = {s.tower: s.spot for i, s in reversed(list(enumerate(steps)))
             if s.kind == "buy" and not P.done(steps, i, state, me, sold)}
    best: tuple[tuple[int, float], Answer] | None = None
    for a in answers(state, me, gd, towers, spots):
        if stream and (a.group or type(a.actions[0]).__name__ != "PlaceTower"):
            continue
        f = fork(a.actions)
        row("answer", a.label, f, cost=a.cost, sells=list(a.sells))
        if best is None or f[1] > best[0][1]:
            best = (f, a)
        if f[0] >= need:
            break
    if best is None or best[0][1] <= base[1]:
        return None
    late = fork(best[1].actions, THINK_TICKS)
    if late[0] >= need or late[1] >= best[0][1]:  # as good at the next think: bought last
        rows.append({"kind": "answer", "what": best[1].label, "state": "can wait"})
        return None
    rows.append({"kind": "answer", "what": best[1].label, "state": "taken"})
    return best[1]


# ---- sends ----
def rushes(ms: Any, sender: int, gd: Any, budget: float) -> list[tuple[str, int, float, list]]:
    """(words, total RBE, cost, the stream) of the sends ``budget`` pays for ``sender``, the one candidate list of
    the test rush, the anticipated rush and our kill: as many of one unlocked bloon set as it buys, then Bloon Boost
    when it is ready; of the :data:`RUSH_N` sets with most RBE, each plain, camo, regrow and camo regrow where the
    game sells it now (never for the MOAB class: the flags do nothing there). At most ``4 * RUSH_N`` rows; which
    one hurts most is for a fork to say."""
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


def kill(state: Any, me: int, gd: Any, his_towers: Sequence[str], rows: list) -> tuple[tuple, list] | None:
    """The guaranteed kill, if there is one: (our sales, the stream). The money counted is our cash, then cash plus
    the farms' sales, then plus every tower's (:func:`funds`). A send is forked on his field only when its RBE could take his lives
    times :data:`KILL_MARGIN`; it is a kill when the damage is at least that against his board as it stands and
    still is after he has added, one at a time, the answer of his own short list that saves him most, for as long as
    one helps (the engine refuses what his cash and farm sales do not pay). Every candidate is a row of ``rows``."""
    from bloonsim.match.actions import SellTower

    me, him = int(me), 1 - int(me)
    need = int(state.players[him].lives) * KILL_MARGIN
    cash = float(state.players[me].cash)
    for ids, extra, sells in funds(state, me, gd):
        sales = tuple(SellTower(i) for i in ids)
        for label, rbe, cost, stream in rushes(state, me, gd, cash + extra):
            row = {"kind": "kill", "what": label, "cost": cost, "sells": sells, "lives": int(state.players[him].lives),
                   "need": need, "damage": None, "state": "forking"}
            rows.append(row)
            if rbe < need:
                row.update(damage=int(rbe), state="cannot kill: its bloons are too few")
                continue
            kw = dict(ours=sales, stream=stream, by=me, ticks=RUSH_TICKS)
            dmg, his, said = run(state, me, gd, **kw)[1], (), []
            left = answers(state, him, gd, his_towers) if dmg >= need else []
            while dmg >= need and left:  # he answers as often as his money lets him, each time with his best
                d, i = min((run(state, me, gd, his=his + a.actions, **kw)[1], i) for i, a in enumerate(left))
                if d >= dmg:
                    break
                a = left.pop(i)
                dmg, his = d, his + a.actions
                said.append(a.label)
            if said:
                row["his_answer"] = " + ".join(said)
            row.update(damage=dmg, state="GUARANTEED KILL" if dmg >= need else "no kill: short of the margin")
            if dmg >= need:
                return sales, stream
    return None


def _sale(t: Any, ms: Any, side: int, gd: Any) -> float:
    from bloonsim.engine.towers import sale_proceeds

    return float(sale_proceeds(t, gd, int(ms.sides[int(side)].round.round), unknowns=ms.config.unknowns))


def row_words(r: dict) -> str:
    """One row of the weighing list as a person reads it."""
    sells = f", sells {' and '.join(r['sells'])}" if r.get("sells") else ""
    if r["kind"] == "attack":
        return f"{r['what']}: {r['state']}" + (f" ({r['lost']} lives lost in the fork)" if r["lost"] > 0 else "")
    if r["kind"] == "answer":
        if r["state"] in ("taken", "can wait"):
            return f"answer {r['state']}: {r['what']}"
        return f"answer {r['what']} ${r['cost']:,.0f}{sells}: {r['state']}" + (f" ({r['lost']} lost)" if r["lost"] > 0 else "")
    dmg = "" if r["damage"] is None else f": damage {r['damage']} against {r['lives']} lives (needs {r['need']:.0f})"
    his = f", he answers with {r['his_answer']}" if r.get("his_answer") else ""
    return f"send {r['what']} ${r['cost']:,.0f}{sells}{dmg}: {r['state']}{his}"


__all__ = ["Answer", "HOLD_TICKS", "KILL_MARGIN", "RUSH_N", "RUSH_TICKS", "answers", "bananas", "defend",
           "economy_of", "funds", "kill", "row_words", "run", "rushes"]
