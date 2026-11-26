"""``react.kill`` in the winner's seat at recorded positions of the pool records.

  kill_probe.py [--part I/N] [--only MID,MID] [--no-controls] [--no-kills]
  kill_probe.py --scale N [--wait] [--limit K] [--part I/N] [--only MID,MID]

``--scale``: every recorded kill's t1 and both seats at every N-th round start + 300 from round 7 (none in the
1200 ticks before a recorded death; at most K a record), one JSON row each: the position, whether the kill fires
(``wait`` False, and with ``--wait`` also True), its funding level, package, damage against need, and what the
record did next (his lives lost in 1200 / 3000 ticks, the game's end, the match winner).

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


def scale_positions(recs, step, first_round=7):
    """{mid: [(record tick, me, label, human killed)]}: every recorded kill's t1; and both seats at every
    ``step``-th round start + 300 from ``first_round`` on, except in the WIN ticks before a recorded death."""
    gds, out = {}, {}
    for rec in recs:
        m = KF.Rec(rec, gds)
        mid = rec["match_id"]
        if m.winner is not None and m.end is not None:
            ws = m.sends(int(m.winner), m.end - KF.WIN, m.end)
            if ws:
                out.setdefault(mid, []).append((int(ws[0]["tick"]), int(m.winner), "t1", True))
        for s in (0, 1):
            for r, st in m.starts[s]:
                t = st + 300
                if r < first_round or (r - first_round) % step or (m.end is not None and t > m.end - KF.WIN):
                    continue
                out.setdefault(mid, []).append((t, s, f"ctl r{r}", False))
    return {mid: sorted(v) for mid, v in out.items()}


def level_of(ms, me, gd, sells):
    """The funding level of a kill's sales words (``react.funds``): cash, farms (the farms sold) or all (every
    tower)."""
    return "cash" if not sells else "farms" if list(sells) == [x[2] for x in R._farm_sales(ms, me, gd)] else "all"


def judge(ms, me, gd, his_towers, wait=False):
    rows: list = []
    _ALLIN.clear()
    t0 = time.time()
    seen: dict = {}
    res = R.kill(ms, me, gd, his_towers, rows, seen, wait=wait)
    if not (res and res[1]):  # a second think on the same position: what the first one's forks opened (a pair)
        res = R.kill(ms, me, gd, his_towers, rows, seen, wait=wait) or res
    lives, need, top = R._top(ms, me, gd, 0)
    krows = [r for r in rows if r.get("kind") == "kill"]
    best = max(krows, key=lambda r: r.get("damage") or 0, default=None)
    ai = max(_ALLIN, key=lambda x: x["money"], default=None)
    o = {"kill": bool(res and res[1]), "need": need, "lives": lives, "n_top": len(top), "rows": len(krows),
         "wall": round(time.time() - t0, 1), "allin": ai}
    if res and not res[1] and res[2]:
        g = next((r for r in krows if str(r.get("state", "")).startswith("waits")), {})
        o.update(stop="waits", wait=res[2], package=g.get("what"), cost=g.get("cost"), sells=g.get("sells"),
                 damage=g.get("damage"))
    elif o["kill"]:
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
    lost, hurt, n, r, _at, _th = R.run(ms, me, gd, ours=_sales(full), stream=c[3], by=me, lag=R.KILL_LAG, foe=True,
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


def setup(game, m, t, t_rec, me):
    """The base game advanced to sim tick ``t``: (a clone with the bot's powers in seat ``me`` and both seats'
    lives, cash and income set to the record's at ``t_rec``, the simulator's (lives, cash) of me/him, ``board_cost``
    of both seats, whether the position counts); None when the simulated game is over before ``t``."""
    gd = game.gd
    while game.r.tick < t and game.advance(min(60, t - int(game.r.tick))):
        pass
    if game.r.tick < t:
        return None
    him = 1 - me
    ms = clone_state(game.r.state)
    ms.players[me].powers = initial_trackers(gd, tuple(BOT_POWERS))
    sim = ((int(ms.players[me].lives), int(ms.players[him].lives)),
           (float(ms.players[me].cash), float(ms.players[him].cash)))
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
    return ms, sim, dist, rd > 0 and abs(sd - rd) <= BOARD_TOL * rd


def scale(recs, a, i, n):
    """``--scale``: one JSON row a position (``scale_positions``), then the counts of this part."""
    import json
    import re
    pos = scale_positions(recs, a.scale)
    if a.redo:  # only the positions of earlier rows whose first fork did the damage (his answer can change them)
        import json as J
        keep = {(r["mid"], r["t"], r["me"]) for f in a.redo for line in Path(f).read_text().splitlines()
                if line.startswith("ROW ") for r in [J.loads(line[4:])] if r["now"]["stop"] in ("-", "all-in", "race")}
        pos = {mid: [p for p in v if (mid, p[0], p[1]) in keep] for mid, v in pos.items()}
        pos = {mid: v for mid, v in pos.items() if v}
    byid = {r["match_id"]: r for r in recs}
    gds, tally = {}, Counter()
    window = R.KILL_LAG + R.RUSH_TICKS
    for mid in sorted(pos)[i::n]:
        rec = byid[mid]
        m = KF.Rec(rec, gds)
        off = int(rec.get("tick_offset") or 0)
        game = V.RecordGame(rec, "base")
        gd = game.gd
        ps = pos[mid] if not a.limit else [p for p in pos[mid] if p[3]] + [p for p in pos[mid] if not p[3]][:a.limit]
        for t_rec, me, label, human in sorted(ps):
            him = 1 - me
            s = setup(game, m, t_rec - off, t_rec, me)
            kind = "t1" if human else "ctl"
            if s is None:
                tally[(kind, "unreached")] += 1
                continue
            ms, sim, dist, counted = s
            rnd = m.round_at(me, t_rec)[0]
            row = {"mid": mid, "pos": label, "me": me, "t": t_rec, "round": rnd, "counted": counted,
                   "our_lives": int(ms.players[me].lives), "his_lives": int(ms.players[him].lives),
                   "our_cash": round(float(ms.players[me].cash)), "his_cash": round(float(ms.players[him].cash)),
                   "his_income": round(float(ms.players[him].income)), "his_def": round(dist[him][3]),
                   "his_money_window": round(float(ms.players[him].cash) + float(ms.players[him].income) * window
                                             / m.pay_ticks),
                   "winner_is_me": None if m.winner is None else int(m.winner) == me,
                   "sim_lives": list(sim[0])}
            t0 = m.lives_at(him, t_rec)
            for w in (1200, 3000):
                row[f"his_lost_{w}"] = t0 - m.lives_min(him, t_rec, t_rec + w)
                row[f"ended_{w}"] = m.end is not None and t_rec < m.end <= t_rec + w
            for wait in (False, True) if a.wait else (False,):
                o = judge(clone_state(ms), me, gd, record_towers(dict(rec), him), wait)
                fired = o["kill"] or o.get("stop") == "waits"
                lost = re.search(r"we (\d+)$", str(o.get("his_rush") or ""))
                sells = o.get("sells") or ()
                key = "wait" if wait else "now"
                row[key] = {"fired": fired, "stop": o["stop"], "wait": o.get("wait"),
                            "level": level_of(ms, me, gd, sells) if fired else None,
                            "sold": sum(float(w.split("+$")[1].replace(",", "")) for w in sells) if fired else None,
                            "package": o.get("package") or o.get("what"), "cost": o.get("cost"),
                            "damage": o.get("damage"), "need": round(o["need"], 1),
                            "ratio": round(o["damage"] / o["need"], 2) if o.get("damage") and o["need"] else None,
                            "our_lives_after": row["our_lives"] - int(lost.group(1)) if lost else None,
                            "wall": o["wall"]}
                if counted:
                    tally[(kind, key, rnd // 6, row[key]["level"] or "-")] += 1
            if counted:
                tally[(kind, "counted")] += 1
            else:
                tally[(kind, "board differs")] += 1
            print("ROW " + json.dumps(row), flush=True)
    print("# tally:", dict(tally), flush=True)


def summary(files):
    """``--sum``: the counts and the fired rows of ``--scale`` outputs."""
    import ast
    import json
    rows, tally = [], Counter()
    for f in files:
        for line in Path(f).read_text().splitlines():
            if line.startswith("ROW "):
                rows.append(json.loads(line[4:]))
            elif line.startswith("# tally:"):
                tally.update(ast.literal_eval(line.split(":", 1)[1].strip()))
    rows = list({(r["mid"], r["t"], r["me"]): r for r in rows}.values())  # a position run twice: its last row
    print("reach:", {k: v for k, v in tally.items() if len(k) == 2}, "rows:",
          dict(Counter((r["pos"] == "t1", r["counted"]) for r in rows)), "(t1, counted)")
    recs, gds = {r["match_id"]: r for r in KF.load()[0]}, {}
    ms = {mid: KF.Rec(recs[mid], gds) for mid in {r["mid"] for r in rows}}

    def sent(r):
        """The human's sends in the bot's seat in the next 3000 ticks: (cost, RBE)."""
        ws = ms[r["mid"]].sends(r["me"], r["t"], r["t"] + 3000)
        return round(sum(float(x.get("cost") or 0) for x in ws)), round(KF.rbe_of(ws)) if ws else 0
    band = lambda r: "7-12" if r < 13 else "13-18" if r < 19 else "19-24" if r < 25 else "25+"  # noqa: E731
    for mode in ("now", "wait"):
        t = Counter()
        for r in rows:
            if r["counted"] and mode in r:
                k = "t1" if r["pos"] == "t1" else "ctl"
                lv = r[mode]["level"] if r[mode]["fired"] else "-"
                t[(k, band(r["round"]), lv)] += 1
        print(f"{mode}: (kind, round band, level fired or -): n", dict(sorted(t.items())))
        walls = sorted(r[mode]["wall"] for r in rows if mode in r)
        if walls:
            print(f"{mode}: seconds per kill check (two calls): mean {sum(walls) / len(walls):.1f}, median "
                  f"{walls[len(walls) // 2]:.1f}, max {walls[-1]:.1f}")
        drift = Counter((band(r["round"]), r["his_lives"] - r["sim_lives"][1] > 20) for r in rows
                        if r["counted"] and r.get(mode, {}).get("fired") and r["pos"] != "t1" and "sim_lives" in r)
        print(f"{mode}: fired controls (round band, his simulated lives more than 20 below the record's): n",
              dict(sorted(drift.items())))
        for r in rows:
            o = r.get(mode)
            if r["counted"] and o and (o["fired"] or r["pos"] == "t1"):
                print(f"  {mode} {r['pos']:8} {r['mid']} me {r['me']} r{r['round']} | {o['stop']} {o['level']} sold {o.get('sold')} "
                      f"{o['package']} cost {o['cost']} our cash {r['our_cash']} | dmg/need {o['damage']}/{o['need']} = {o['ratio']} | wait {o['wait']} | "
                      f"lives us {r['our_lives']} after {o['our_lives_after']} him {r['his_lives']} | his cash "
                      f"{r['his_cash']} inc {r['his_income']} window {r['his_money_window']} def {r['his_def']} | "
                      f"rec: he lost {r['his_lost_1200']}/{r['his_lost_3000']} ended {r['ended_1200']}/"
                      f"{r['ended_3000']} | he sent (cost, RBE) {sent(r)} | I win match {r['winner_is_me']}")


def trace(recs, spec):
    """``--trace MID,SEAT,ROUND``: the kill of seat SEAT at ROUND's start + 300 (``wait`` False) and its fork with
    his all-in answer, every 60 ticks: his lives lost, the bloons on his track (type, sent or not), his towers and
    their damage so far; then the same fork without our stream over as many ticks: the kill's own damage is the
    difference."""
    from bloonsim.decision_core import plan as P
    mid, seat, rnd = spec.split(",")
    me, rnd = int(seat), int(rnd)
    him = 1 - me
    rec = next(r for r in recs if r["match_id"] == mid)
    m = KF.Rec(rec, {})
    t_rec = next(s for r_, s in m.starts[me] if r_ == rnd) + 300
    game = V.RecordGame(rec, "base")
    gd = game.gd
    off = int(rec.get("tick_offset") or 0)
    for r_, s in m.starts[him]:  # his lives in the simulation against the record's, at each round start to the tick
        if s >= t_rec:
            break
        while game.r.tick < s - off and game.advance(min(60, s - off - int(game.r.tick))):
            pass
        print(f"  r{r_} start: his lives sim {int(game.r.state.players[him].lives)} rec {m.lives_at(him, s)}; "
              f"his board rec ${board_cost(m, game.r.state, gd, him, s)[2]:,.0f} sim "
              f"${board_cost(m, game.r.state, gd, him, s)[3]:,.0f}")
    print("his recorded action types before the tick:", dict(Counter(
        x.get("type") for x in m.acts if int(x.get("p", -1)) == him and int(x["tick"]) < t_rec)))
    print("our recorded sends before the tick (tick, set, his lives then, his lowest in the next 1200):",
          [(int(x["tick"]), x["bloonset"], m.lives_at(him, int(x["tick"])),
            m.lives_min(him, int(x["tick"]), int(x["tick"]) + 1200)) for x in m.sends(me, 0, t_rec)])
    print("our recorded sends in the next 6000 ticks:", [(int(x["tick"]) - t_rec, x["bloonset"], m.lives_at(him, int(
        x["tick"]))) for x in m.sends(me, t_rec, t_rec + 6000)], "his lives at +6000:", m.lives_at(him, t_rec + 6000))
    ms, sim, dist, counted = setup(game, m, t_rec - off, t_rec, me)
    print(f"{mid} seat {me} r{rnd} rec tick {t_rec}: rec lives me/him {m.lives_at(me, t_rec)}/{m.lives_at(him, t_rec)}"
          f" sim {sim[0]}; cash rec {float(ms.players[me].cash):,.0f}/{float(ms.players[him].cash):,.0f} sim "
          f"{sim[1][0]:,.0f}/{sim[1][1]:,.0f}; income him {float(ms.players[him].income):,.0f}; boards (rec n/sim n "
          f"rec $/sim $) me {dist[me]} him {dist[him]}; clock {P.clock(ms)} side rounds "
          f"{[int(s.round.round) for s in ms.sides]}; his powers {[(getattr(p, 'name', p), getattr(p, 'uses', None)) for p in ms.players[him].powers]}")
    tw = lambda s: {i: f"{t.type_name} {tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)}"  # noqa: E731
                    for i, t in s.sides[him].towers.items()}
    print("his towers:", tw(ms), "rec board:", m.board(him, t_rec), "defence sale values:",
          [(t.type_name, round(R._sale(t, ms, him, gd))) for t in R._defence(ms, him)])
    b0 = ms.sides[him].bloons
    print("on his track at the start:", dict(Counter((gd.bloon_order[b0.type_idx[k]], bool(b0.sent[k]))
                                                    for k in range(b0.n) if b0.alive[k])))
    towers = record_towers(dict(rec), him)
    t0, f0 = time.time(), R.FORKS[0]
    res = R.kill(clone_state(ms), me, gd, towers, [], {}, wait=False)
    print("kill:", res and (res[0], words(res[1])), f"({time.time() - t0:.1f} s, {R.FORKS[0] - f0} forks)")
    if not (res and res[1]):
        return
    ticks = R.KILL_LAG + R.RUSH_TICKS
    for label, stream in (("with our stream", res[1]), ("without it", [])):
        buy, said = R._answer(him, gd, towers, R.KILL_LAG + R.DELAY_TICKS)
        log = []

        def spy(r, t, buy=buy, log=log):
            buy(r, t)
            s, ln = r.state.sides[him], int(r.lives(him)) - R._EXTRA_LIVES
            if t % 60 == 0 or not log or ln != log[-1][1]:
                b = s.bloons
                log.append((t, ln, dict(Counter(gd.bloon_order[b.type_idx[k]] + "*" * bool(b.sent[k])
                                                for k in range(b.n) if b.alive[k])), len(s.towers),
                            {i: round(v) for i, v in (s.stats.get("damage_by_tower") or {}).items()}))
        lost, hurt, n, r, _, _th = R.run(ms, me, gd, ours=res[0],
                                    stream=stream, by=me, lag=R.KILL_LAG, foe=True, answer=spy,
                                    ticks=ticks if stream else ticks_with, whole=not stream)
        if stream:
            ticks_with = n
        print(f"--- {label}: ran {n} ticks, he lost {hurt}, we {lost}; his answer bought: {said}; towers now "
              f"{tw(r.state)}")
        for t, ln, bl, ntw, dmg in log:
            print(f"  t{t} his lives {ln} towers {ntw} bloons {bl} damage by tower {dmg}")


def _sales(level):
    from bloonsim.match.actions import SellTower
    return tuple(SellTower(i) for i in level[0])


def calloff(spec):
    """FID,TICK: the league game against the reacting seat to the first kill call-off at or after TICK; there the
    forks of ``react.stands`` once more with what each sent and what the engine refused."""
    from bloonsim.league import pool as PO
    from bloonsim.league.game import resolve_version, run_game

    fid, at = spec.split(",")
    seen = {}
    orig = R.stands

    class Stop(Exception):
        pass

    def spy(state, me, gd, stream, his0, his_towers, offset=0, log=None, pending=()):
        why = orig(state, me, gd, stream, his0, his_towers, offset, log, pending)
        if why and int(state.tick) >= int(at):
            seen.update(state=clone_state(state), args=(me, gd, list(stream), his0, tuple(his_towers), offset,
                                                        list(pending)), why=why)
            raise Stop
        return why

    okill = R.kill

    def kspy(state, *a, **k):
        res = okill(state, *a, **k)
        if res and res[1]:
            seen["start"], seen["kill"] = clone_state(state), res
        return res

    R.stands, R.kill = spy, kspy
    pool = PO.load_pool()
    fx = dict(PO.fixture(pool, fid), opp_kind="pro_reacting", dataset=(pool.get("dataset") or {}).get("path"))
    run_game(fx, resolve_version("worktree"), "full", None)
    R.stands, R.kill = orig, okill
    if "why" not in seen:
        print("no call-off")
        return
    ms, (me, gd, stream, his0, towers, offset, pending) = seen["state"], seen["args"]
    print(f"t{int(ms.tick)}: {seen['why']}\n  stream {len(stream)}: {words(stream)}; pending "
          f"{[(type(a).__name__, t) for a, t in pending]}; cash {float(ms.players[me].cash):,.0f}")
    board = lambda s: sorted(f"{t.type_name} {tuple(t.upgrade_seq)}" for t in s.sides[1 - me].towers.values()  # noqa: E731
                             if getattr(t, "kind", "tower") == "tower")
    s0 = seen["start"]
    print(f"  at the start t{int(s0.tick)} his cash {float(s0.players[1 - me].cash):,.0f}, now "
          f"{float(ms.players[1 - me].cash):,.0f}; his towers gone since {sorted(set(board(s0)) - set(board(ms)))}, "
          f"new {sorted(set(board(ms)) - set(board(s0)))}")
    for label, st, kw in (("as stands", ms, {}), ("with pending", ms, {"issued": pending}),
                          ("from the start's position, the start's stream", s0,
                           {"lag": R.KILL_LAG, "ours": seen["kill"][0], "stream": seen["kill"][1]}),
                          ("from the start's position, the stream left", s0,
                           {"lag": R.KILL_LAG, "ours": seen["kill"][0]})):
        kw = dict(kw)
        sm = kw.pop("stream", stream)
        lag = kw.get("lag", 0)
        lost, hurt, n, r, _, _th = R.run(st, me, gd, stream=sm, by=me, ticks=R.RUSH_TICKS + lag, foe=True,
                                    answer=R._answer(1 - me, gd, towers, lag + R.DELAY_TICKS * bool(lag))[0], **kw)
        res = [x for x in r.state.action_results if int(x.player) == me]
        rej = Counter(str(x.reason) for x in res if not x.accepted)
        print(f"  {label}: lost {lost} hurt {hurt} ticks {n} ours accepted {sum(x.accepted for x in res)} "
              f"refused {dict(rej)} his lives {int(r.state.players[1 - me].lives)}")


def thinks(fid, out=None):
    """The reacting game FID: per call of ``react.kill`` (a think's kill check), its forks and seconds; the totals,
    the five heaviest and the last five."""
    from bloonsim.league import pool as PO
    from bloonsim.league.game import resolve_version, run_game

    okill, rows = R.kill, []

    def kspy(state, *a, **k):
        f0, t0 = R.FORKS[0], time.time()
        res = okill(state, *a, **k)
        if R.FORKS[0] > f0:
            rows.append((int(state.tick), R.FORKS[0] - f0, round(time.time() - t0, 2), bool(res and res[1])))
        return res

    R.kill = kspy
    pool = PO.load_pool()
    fx = dict(PO.fixture(pool, fid), opp_kind="pro_reacting", dataset=(pool.get("dataset") or {}).get("path"))
    row = run_game(fx, resolve_version("worktree"), "full", None)
    R.kill = okill
    text = (f"{fid}: {row.get('result')} r{row.get('end_round')} lives {row.get('lives')}; kill checks that forked "
            f"{len(rows)}, forks {sum(r[1] for r in rows)}, seconds {sum(r[2] for r in rows):.1f}, kills "
            f"{sum(r[3] for r in rows)}\n  heaviest (tick, forks, s, kill): {sorted(rows, key=lambda r: -r[1])[:5]}\n"
            f"  last: {rows[-5:]}\n")
    print(text, end="")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thinks", help="FID: forks and seconds of each kill check in that reacting game")
    ap.add_argument("--out", help="with --thinks: a text file the summary is appended to")
    ap.add_argument("--calloff", help="FID,TICK: the first kill call-off of that reacting game at or after TICK")
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--only")
    ap.add_argument("--no-controls", action="store_true")
    ap.add_argument("--no-kills", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--react")
    ap.add_argument("--scale", type=int, help="every recorded t1 and both seats every N-th round from 7 (JSON rows)")
    ap.add_argument("--wait", action="store_true", help="with --scale: also react.kill with wait=True")
    ap.add_argument("--limit", type=int, help="with --scale: at most this many positions a record")
    ap.add_argument("--redo", nargs="+", help="with --scale: only the positions of these outputs' rows whose first "
                                              "fork did the damage (stop -, all-in or race)")
    ap.add_argument("--trace", help="MID,SEAT,ROUND: the kill's fork there, every 60 ticks, with and without it")
    ap.add_argument("--sum", nargs="+", help="the counts and fired rows of --scale outputs")
    a = ap.parse_args()
    if a.calloff:
        return calloff(a.calloff)
    if a.thinks:
        return thinks(a.thinks, a.out)
    if a.sum:
        return summary(a.sum)
    i, n = (int(x) for x in a.part.split("/"))
    recs, _missing = KF.load()
    if a.only:
        recs = [r for r in recs if r["match_id"] in a.only.split(",")]
    if a.scale:
        return scale(recs, a, i, n)
    if a.trace:
        return trace(recs, a.trace)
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
            s = setup(game, m, t, t_rec, me)
            if s is None:
                st, te = game.r.state, int(game.r.tick)
                print(f"{mid} | {label} | {me} | game over at sim tick {te} before {t}: sim lives "
                      f"{int(st.players[0].lives)}/{int(st.players[1].lives)}, record lives at that tick "
                      f"{m.lives_at(0, te + off)}/{m.lives_at(1, te + off)} (seat 0/1)", flush=True)
                continue
            him = 1 - me
            ms, ((sl0, sl1), (sc0, sc1)), dist, counted = s
            sl, sc = (sl0, sl1), (sc0, sc1)
            rd, sd = dist[him][2], dist[him][3]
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
