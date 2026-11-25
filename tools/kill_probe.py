"""``react.kill`` in the winner's seat at recorded positions of the pool records.

  kill_probe.py [--part I/N] [--only MID,MID] [--no-controls] [--no-kills]

Positions: per recorded kill (``kill_facts``: T the loser's death, t1 the winner's first send in [T-1200, T]) t1,
t1-600, t1-1200; controls: 20 positions, rounds 10/14/18 + 300 ticks, both seats, where the other seat does not die
in the next 3000 ticks. Each position is the base validity game (``validity.RecordGame``, both seats replayed) at
that tick; the seat in the bot's chair gets the bot's powers (``game.BOT_POWERS``, fresh trackers); his loadout is
the record's (``pool.record_towers``). ``react.kill`` runs with ``wait`` False (every candidate forked). Printed per
position: the record's and the simulator's lives and cash of both seats, whether a kill is returned, the
stopping condition and the numbers of its rows, his all-in money (the money ``react._all_in`` gives him).
"""
import argparse
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kill_facts as KF  # noqa: E402
from bloonsim.constants import TICK_RATE_HZ  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from bloonsim.league.reference import ECO_TOWERS, tower_value  # noqa: E402

if "--react" in sys.argv:  # another version's react.py (a worktree of an earlier commit), run on this engine
    import importlib.util
    _spec = importlib.util.spec_from_file_location("bloonsim.decision_core.react", sys.argv[sys.argv.index("--react") + 1])
    R = importlib.util.module_from_spec(_spec)
    sys.modules["bloonsim.decision_core.react"] = R
    _spec.loader.exec_module(R)
#: a position counts only when the defender's simulated defence cost is within this share of the record's
BOARD_TOL = 0.15
from bloonsim.league import validity as V  # noqa: E402
from bloonsim.league.game import BOT_POWERS  # noqa: E402
from bloonsim.league.pool import record_towers  # noqa: E402
from bloonsim.match.match import initial_trackers  # noqa: E402
from bloonsim.match.snapshot import clone_state  # noqa: E402

N_CONTROLS = 20
CONTROL_ROUNDS = (10, 14, 18)
CONTROL_CLEAR = 3000

_ALLIN: list = []
_orig_all_in = getattr(R, "_all_in", None)  # before change A only


def _spy(state, him, gd, towers, ticks, *a, **k):
    pl = state.players[int(him)]
    out = _orig_all_in(state, him, gd, towers, ticks, *a, **k)
    farms = sum(x[1] for x in R._farm_sales(state, him, gd))
    _ALLIN.append({"ticks": int(ticks), "cash": float(pl.cash), "income": float(pl.income), "farms": farms,
                   "money": float(pl.cash) + float(pl.income) * int(ticks) / (
                       float(gd.rules.give_cash_timer) * TICK_RATE_HZ) + farms,
                   "bought": len(out[1])})
    return out


if _orig_all_in is not None:
    R._all_in = _spy


def positions(recs, kills=True, controls=True):
    """{mid: [(record tick, me, label, human killed)]}."""
    gds, out, ctl = {}, {}, []
    for rec in recs:
        m = KF.Rec(rec, gds)
        mid = rec["match_id"]
        if kills and m.winner is not None and m.end is not None:
            w, T = int(m.winner), m.end
            ws = m.sends(w, T - KF.WIN, T)
            if ws:
                t1 = int(ws[0]["tick"])
                for d in (1200, 600, 0):
                    out.setdefault(mid, []).append((t1 - d, w, f"t1-{d}" if d else "t1", d == 0))
        for s in (0, 1):
            o = 1 - s
            for r, st in m.starts[s]:
                if r not in CONTROL_ROUNDS:
                    continue
                t = st + 300
                dies = m.winner is not None and m.end is not None and int(m.winner) == s and m.end <= t + CONTROL_CLEAR
                alive = m.lives_at(o, t + CONTROL_CLEAR) not in (None, 0) and m.lives_at(s, t + CONTROL_CLEAR) not in (None, 0)
                if not dies and alive and m.lives_at(o, t):
                    ctl.append((mid, (t, s, f"ctl r{r}", False)))
    if controls:  # spread over the records: every k-th
        k = max(1, len(ctl) // N_CONTROLS)
        for mid, p in ctl[::k][:N_CONTROLS]:
            out.setdefault(mid, []).append(p)
    return {mid: sorted(v) for mid, v in out.items()}


def board_cost(m, ms, gd, s, t_rec):
    """(towers in the record, towers in the sim, the record's defence cost, the sim's) of seat ``s``: the record's
    tower list after its actions before the tick against the simulated towers, priced by ``reference.tower_value``,
    eco towers left out of the cost."""
    rec = list(m.board(s, t_rec).values())
    sim = [(t.type_name, tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1))
           for t in ms.sides[s].towers.values() if getattr(t, "kind", "tower") == "tower"]
    cost = lambda xs: sum(tower_value(gd, x[0], x[1], x[2]) for x in xs if x[0] not in ECO_TOWERS)  # noqa: E731
    return len(rec), len(sim), cost(rec), cost(sim)


def words(stream):
    c = Counter(a.bloonset + " camo" * bool(a.camo) + " regrow" * bool(a.regrow)
                for a in stream if type(a).__name__ == "SendBloons")
    boost = " + boost" if any(type(a).__name__ != "SendBloons" for a in stream) else ""
    return ", ".join(f"{n}x {k}" for k, n in c.most_common()) + boost


def judge(ms, me, gd, his_towers):
    rows: list = []
    _ALLIN.clear()
    t0 = time.time()
    seen: dict = {}
    res = R.kill(ms, me, gd, his_towers, rows, seen, wait=False)
    if not (res and res[1]):  # a second think on the same position: what the first one's forks opened (a pair)
        res = R.kill(ms, me, gd, his_towers, rows, seen, wait=False)
    lives, need, top = R._top(ms, me, gd, 0)
    krows = [r for r in rows if r.get("kind") == "kill"]
    best = max(krows, key=lambda r: r.get("damage") or 0, default=None)
    ai = max(_ALLIN, key=lambda x: x["money"], default=None)
    o = {"kill": bool(res and res[1]), "need": need, "lives": lives, "n_top": len(top), "rows": len(krows),
         "wall": round(time.time() - t0, 1), "allin": ai}
    if o["kill"]:
        o["res"] = res
        g = next((r for r in krows if r.get("state") == "GUARANTEED KILL"), {})
        o.update(stop="-", package=words(res[1]), cost=g.get("cost"), sells=g.get("sells"),
                 damage=g.get("damage"), his_rush=g.get("his_rush"))
    elif not top:
        o["stop"] = "candidate"
    elif any(r.get("his_rush") for r in krows):
        r = max((r for r in krows if r.get("his_rush")), key=lambda r: r.get("damage") or 0)
        o.update(stop="race", what=r["what"], damage=r.get("damage"), his_rush=r["his_rush"],
                 his_answer=r.get("his_answer"))
    elif any(r.get("his_answer") is not None for r in krows):
        r = max((r for r in krows if r.get("his_answer") is not None), key=lambda r: r.get("damage") or 0)
        o.update(stop="all-in", what=r["what"], damage=r.get("damage"), his_answer=r.get("his_answer"))
    else:
        o.update(stop="board", what=best and best["what"], damage=best and best.get("damage"))
    return o


def debug(ms, me, gd):
    """The first candidate's fork with everything sold: its numbers and the actions the engine refused."""
    lives, need, top = R._top(ms, me, gd, 0)
    if not top:
        return
    c = top[0]
    full = R.funds(ms, me, gd)[-1]
    lost, hurt, n, r, _at = R.run(ms, me, gd, ours=_sales(full), stream=c[3], by=me, lag=R.KILL_LAG, foe=True,
                                  ticks=R.KILL_LAG + R.RUSH_TICKS)
    rej = Counter(f"p{e.player} {dict(e.data)}"[:160] for e in r.state.events.events
                  if str(getattr(e.kind, "value", e.kind)) == "action_rejected")
    print(f"  debug {c[0]} cost {c[2]:,.0f} cash {float(ms.players[me].cash):,.0f} sales {full[1]:,.0f}: lost {lost} "
          f"hurt {hurt} ticks {n} his lives {int(r.state.players[1 - me].lives)}; refused {dict(rej)}", flush=True)


def replay(rec, t, me, res):
    """The base game of ``rec`` to sim tick ``t``, then the bot's package (``res``: sales, stream) in seat ``me`` on
    top of both seats' recorded actions (his answer is his recorded one; ours that are refused after the sales are
    refused), the bot's powers given to ``me``: whether he dies within KILL_LAG + RUSH_TICKS + 1200 ticks."""
    from bloonsim.constants import SEND_QUEUE_SIZE
    game = V.RecordGame(rec, "base")
    r = game.r
    while r.tick < t and game.advance(min(60, t - int(r.tick))):
        pass
    r.state.players[me].powers = initial_trackers(game.gd, tuple(BOT_POWERS))
    r.invalidate()
    t0 = int(r.tick)
    for a in res[0]:
        r.submit(me, a, t0 + R.delay(a))
    q = list(res[1])
    end = t0 + R.KILL_LAG + R.RUSH_TICKS + 1200
    while int(r.tick) < end and not r.over:
        if int(r.tick) >= t0 + R.KILL_LAG + R.DELAY_TICKS:
            room = SEND_QUEUE_SIZE - int(r.queued_against(me))
            while q and (room > 0 or type(q[0]).__name__ != "SendBloons"):
                room -= type(q[0]).__name__ == "SendBloons"
                r.submit(me, q.pop(0))
        if not game.advance(30):
            break
    lv = (int(r.state.players[me].lives), int(r.state.players[1 - me].lives))
    return f"after {int(r.tick) - t0} ticks lives us/him {lv[0]}/{lv[1]}: {'HE DIES' if lv[1] <= 0 else 'he survives'}"


def _sales(level):
    from bloonsim.match.actions import SellTower
    return tuple(SellTower(i) for i in level[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--only")
    ap.add_argument("--no-controls", action="store_true")
    ap.add_argument("--no-kills", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--react")
    a = ap.parse_args()
    i, n = (int(x) for x in a.part.split("/"))
    recs, _missing = KF.load()
    if a.only:
        recs = [r for r in recs if r["match_id"] in a.only.split(",")]
    pos = positions(recs, not a.no_kills, not a.no_controls)
    mids = [m for m in sorted(pos)][i::n]
    byid = {r["match_id"]: r for r in recs}
    gds, tally = {}, {}
    print("match | position | me | human killed | rec lives me/him | sim lives me/him | rec cash me/him | sim cash "
          "me/him | bot kills | stop | need | damage | what / package | cost | sells | his all-in (ticks, money, "
          "bought) | his rush | his answer | forks rows | wall s", flush=True)
    for mid in mids:
        rec = byid[mid]
        m = KF.Rec(rec, gds)
        off = int(rec.get("tick_offset") or 0)
        t_start = time.time()
        game = V.RecordGame(rec, "base")
        gd = game.gd
        for t_rec, me, label, human in pos[mid]:
            t = t_rec - off
            while game.r.tick < t and game.advance(min(60, t - int(game.r.tick))):
                pass
            if game.r.tick < t:
                st, te = game.r.state, int(game.r.tick)
                print(f"{mid} | {label} | {me} | game over at sim tick {te} before {t}: sim lives "
                      f"{int(st.players[0].lives)}/{int(st.players[1].lives)}, record lives at that tick "
                      f"{m.lives_at(0, te + off)}/{m.lives_at(1, te + off)} (seat 0/1)", flush=True)
                continue
            him = 1 - me
            ms = clone_state(game.r.state)
            ms.players[me].powers = initial_trackers(gd, tuple(BOT_POWERS))
            sl = (int(ms.players[me].lives), int(ms.players[him].lives))
            sc = (float(ms.players[me].cash), float(ms.players[him].cash))
            for s in (0, 1):  # the record's lives, cash and income at the tick (an action's own in the next 60 ticks)
                ms.players[s].lives = int(m.lives_at(s, t_rec))
                c, i = m.cash(s, t_rec)
                x = next((x for x in m.acts if int(x.get("p", -1)) == s and t_rec <= int(x["tick"]) <= t_rec + 60
                          and x.get("cash_before") is not None), None)
                if x is not None:
                    c, i = x["cash_before"], x.get("income_before") or i
                ms.players[s].cash, ms.players[s].income = float(c), float(i)
            dist = {s: board_cost(m, ms, gd, s, t_rec) for s in (me, him)}
            rd, sd = dist[him][2], dist[him][3]
            counted = rd > 0 and abs(sd - rd) <= BOARD_TOL * rd
            if a.debug:
                debug(ms, me, gd)
            o = judge(ms, me, gd, record_towers(dict(rec), him))
            rl = (m.lives_at(me, t_rec), m.lives_at(him, t_rec))
            rc = (float(ms.players[me].cash), float(ms.players[him].cash))
            kind = "t1" if label == "t1" else label if label.startswith("t1") else "ctl"
            tally.setdefault(kind, [0, 0, 0])
            tally[kind][0] += 1
            tally[kind][1] += counted
            tally[kind][2] += counted and o["kill"]
            label = f"{label} {'COUNTED' if counted else 'board differs'} (towers rec/sim me {dist[me][0]}/{dist[me][1]} "\
                    f"def ${dist[me][2]:,.0f}/${dist[me][3]:,.0f}, him {dist[him][0]}/{dist[him][1]} def ${rd:,.0f}/${sd:,.0f})"
            ai = o["allin"]
            ais = f"{ai['ticks']}, {ai['money']:,.0f}, {ai['bought']}" if ai else "-"
            if o["kill"] and not human:
                o["his_rush"] = f"{o.get('his_rush')}; REPLAY: {replay(rec, t, me, o['res'])}"
            print(f"{mid} | {label} | {me} | {'yes' if human else 'no'} | {rl[0]}/{rl[1]} | {sl[0]}/{sl[1]} | "
                  f"{rc[0]:,.0f}/{rc[1]:,.0f} | {sc[0]:,.0f}/{sc[1]:,.0f} | {'YES' if o['kill'] else 'no'} | "
                  f"{o['stop']} | {o['need']:.0f} | {o.get('damage')} | {o.get('package') or o.get('what') or '-'} | "
                  f"{o.get('cost') or '-'} | {o.get('sells') or '-'} | {ais} | {o.get('his_rush') or '-'} | "
                  f"{(o.get('his_answer') or '-')[:120]} | {o['n_top']} {o['rows']} | {o['wall']}", flush=True)
        print(f"# {mid} done in {time.time() - t_start:.0f} s", flush=True)
    print("# tally (positions reached, counted, bot kills among counted):", tally, flush=True)


if __name__ == "__main__":
    main()
