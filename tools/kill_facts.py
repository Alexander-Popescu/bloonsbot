"""How the pool records' matches were won: the recorded facts of each kill, next to the conditions of ``react.kill``.

  kill_facts.py [--out FILE.md]

Reads the records of ``pool.json``'s ``records`` from ``paths.PRO_RECORDS_DATASET`` (record fields only: ``lives``,
``series``, ``actions``, ``rounds``, ``result``); prices and RBE from the game data (``reference.tower_value``,
``danger.bloon_rbe``, the send table). Ticks are record ticks. W = the 1200 ticks before the loser's lives reach 0;
t1 = the winner's first send in W.
"""
import argparse
import bisect
import json
import statistics as S
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.constants import TICK_RATE_HZ  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from bloonsim.decision_core.danger import bloon_rbe  # noqa: E402
from bloonsim.decision_core.plan import spare  # noqa: E402
from bloonsim.league import paths  # noqa: E402
from bloonsim.league.reference import ECO_TOWERS, tower_value  # noqa: E402
from bloonsim.league.validity import _gd_of  # noqa: E402
from bloonsim.match.sends import unlock_round  # noqa: E402

WIN = 1200
BURST_GAP = 180  # sends of one player less than this many ticks apart are one burst
NAMES = {"MonkeyApprentice": "App", "Bloonchipper": "Chip", "BananaFarm": "Farm", "MonkeyBank": "Bank",
         "MonkeyVillage": "Vill", "SuperMonkey": "Super", "SpikeFactory": "Spike", "GlueGunner": "Glue",
         "NinjaMonkey": "Ninja", "SniperMonkey": "Sniper", "BombTower": "Bomb", "IceTower": "Ice",
         "TackTower": "Tack", "DartMonkey": "Dart", "BoomerangThrower": "Boom", "MonkeyBuccaneer": "Bucc",
         "MonkeyAce": "Ace", "HeliPilot": "Heli", "MonkeyEngineer": "Eng", "MonkeyFarmer": "Farmer",
         "CobraMonkey": "Cobra", "MonkeySub": "Sub"}


def load():
    ids = json.loads(paths.path(paths.POOL, "pool.json").read_text())["records"]
    out = {}
    with open(paths.records_dir() / "matches.jsonl") as f:
        for line in f:
            r = json.loads(line)
            if r["match_id"] in ids:
                out[r["match_id"]] = r
    return [out[i] for i in ids if i in out], [i for i in ids if i not in out]


class Rec:
    def __init__(self, rec, gds):
        self.r = rec
        key = (rec.get("mode"), rec.get("ruleset"))
        if key not in gds:
            gds[key] = _gd_of(rec)
        self.gd = gd = gds[key]
        self.sell = float(gd.rules.sell_price_modifier)
        self.pay_ticks = float(gd.rules.give_cash_timer) * TICK_RATE_HZ
        self.lives = {s: [(int(a), int(b)) for a, b in rec["lives"][str(s)] if b is not None] for s in (0, 1)}
        self.series = {s: [(int(x[0]), float(x[1]), float(x[2])) for x in rec["series"][str(s)]] for s in (0, 1)}
        self.starts = {s: [(int(x["round"]), int(x["start"][s])) for x in rec["rounds"] if x["start"][s] is not None]
                       for s in (0, 1)}
        self.acts = sorted(rec["actions"], key=lambda a: int(a["tick"]))
        res = rec["result"]
        self.winner = res.get("winner")
        self.end = None
        if self.winner is not None:
            lo = 1 - int(self.winner)
            self.end = next((t for t, v in self.lives[lo] if v <= 0), None)

    @staticmethod
    def _at(tl, t, i=1, default=None):
        k = bisect.bisect_right([x[0] for x in tl], t) - 1
        return tl[k][i] if k >= 0 else default

    def lives_at(self, s, t):
        return self._at(self.lives[s], t, 1, self.lives[s][0][1] if self.lives[s] else None)

    def lives_min(self, s, t0, t1):
        return min([self.lives_at(s, t0)] + [v for t, v in self.lives[s] if t0 <= t <= t1])

    def cash(self, s, t):
        return self._at(self.series[s], t, 1, 0.0), self._at(self.series[s], t, 2, 0.0)

    def round_at(self, s, t):
        k = bisect.bisect_right([x[1] for x in self.starts[s]], t) - 1
        return self.starts[s][k] if k >= 0 else (0, 0)

    def board(self, s, t):
        """{ordinal: [type, p1, p2]} of player ``s`` after his actions before ``t``."""
        b = {}
        for a in self.acts:
            if int(a["tick"]) >= t:
                break
            if int(a.get("p", -1)) != s or a.get("tower") is None:
                continue
            k, typ = int(a["tower"]), a.get("type")
            if typ == "PlaceTower":
                b[k] = [a.get("tower_type"), 0, 0]
            elif typ == "UpgradeTower" and k in b and a.get("path") in (0, 1):
                b[k][1 + int(a["path"])] += 1
            elif typ == "SellTower":
                b.pop(k, None)
        return b

    def value(self, t):
        return tower_value(self.gd, t[0], t[1], t[2])

    def sends(self, s, t0, t1):
        return [a for a in self.acts if a.get("type") == "SendBloons" and int(a.get("p", -1)) == s
                and t0 <= int(a["tick"]) <= t1]

    def of(self, s, t0, t1, types):
        return [a for a in self.acts if a.get("type") in types and int(a.get("p", -1)) == s
                and t0 <= int(a["tick"]) <= t1]

    def best_stream(self, s, t, budget):
        """(RBE, words) of the plain one-set stream ``budget`` buys (``react.rushes`` without the flags): as many
        sends of one unlocked set as it pays and the queue lets out in ``RUSH_TICKS``."""
        rnd = self.round_at(s, t)[0]
        best = (0.0, "")
        for d in self.gd.sends:
            if float(d.cost) <= 0 or rnd < unlock_round(self.gd, d):
                continue
            n = min(int(budget // float(d.cost)),
                    max(1, int(R.RUSH_TICKS / TICK_RATE_HZ / max(1e-9, int(d.quantity) * float(d.interval)))))
            rbe = n * int(d.quantity) * bloon_rbe(d.bloon)[0]
            best = max(best, (rbe, f"{n}x {d.name}"))
        return best


def sets_words(sends):
    c = Counter(a["bloonset"] + " camo" * bool(a.get("camo")) + " regrow" * bool(a.get("regen")) for a in sends)
    return ", ".join(f"{n}x {k}" for k, n in c.most_common())


def rbe_of(sends):
    return sum(int(a.get("count") or 1) * bloon_rbe(a.get("bloon") or "")[0] for a in sends)


def tw_words(b):
    return " ".join(f"{NAMES.get(t[0], t[0])}{t[1]}/{t[2]}" for t in b.values())


def band(r):
    return "1-6" if r <= 6 else "7-12" if r <= 12 else "13+"


def med(xs):
    xs = [x for x in xs if x is not None]
    return (f"{S.median(xs):,.0f} ({min(xs):,.0f}-{max(xs):,.0f})" if xs else "-")


def facts(recs):
    gds = {}
    kills, ends, bursts = [], [], []
    for rec in recs:
        m = Rec(rec, gds)
        mid = rec["match_id"]
        res = rec["result"]
        w = m.winner
        if w is None or m.end is None:
            ends.append({"mid": mid, "map": rec.get("map"), "note": f"no death: {res.get('end_reason')} "
                         f"{res.get('ended')}, lives {res.get('final_lives')}, round {res.get('final_round')}"})
        else:
            w, lo, T = int(w), 1 - int(w), m.end
            rT = m.round_at(lo, T)
            l6, l3, l1 = (m.lives_at(lo, T - d) for d in (600, 300, 120))
            l36 = m.lives_at(lo, T - 3600)
            burst = l6 > (l36 - 0) / 2
            ends.append({"mid": mid, "map": rec.get("map"), "round": rT[0], "T": T, "into": T - rT[1],
                         "l600": l6, "l300": l3, "l120": l1, "l3600": l36, "burst": burst, "w": w})
            ws = m.sends(w, T - WIN, T)
            before = m.sends(w, 0, T - WIN - 1)
            k = {"mid": mid, "map": rec.get("map"), "w": w, "T": T, "round": rT[0], "ws": ws,
                 "last": (int(before[-1]["tick"]) - T, sets_words(m.sends(w, int(before[-1]["tick"]) - WIN,
                                                                           int(before[-1]["tick"])))) if before else None}
            if ws:
                t1 = int(ws[0]["tick"])
                r1 = m.round_at(lo, t1)
                wb, lb = m.board(w, t1), m.board(lo, t1)
                lcash, linc = m.cash(lo, t1)
                wcash, winc = float(ws[0].get("cash_before") or 0), float(ws[0].get("income_before") or 0)
                wsale = sum(m.value(t) for t in wb.values()) * m.sell
                farms = {i: t for i, t in lb.items() if t[0] in ECO_TOWERS}
                fsale = sum(m.value(t) for t in farms.values()) * m.sell
                ldef = sum(m.value(t) for t in lb.values() if t[0] not in ECO_TOWERS)
                ldefT = sum(m.value(t) for t in m.board(lo, T + 1).values() if t[0] not in ECO_TOWERS)
                wfsale = sum(m.value(t) for t in wb.values() if t[0] in ECO_TOWERS) * m.sell
                resp = m.of(lo, t1, T, ("PlaceTower", "UpgradeTower", "SellTower", "ActivatePower"))
                ls = m.sends(lo, T - WIN, T)
                livl = m.lives_at(lo, t1)
                livw = m.lives_at(w, t1)
                wlost_h = livw - m.lives_min(w, t1, t1 + R.HOLD_TICKS)
                fork_ticks = R.KILL_LAG + R.RUSH_TICKS
                allin = lcash + linc * fork_ticks / m.pay_ticks + fsale
                k.update(
                    t1=t1, r1=r1[0], dt1=t1 - r1[1], cost=sum(float(a.get("cost") or 0) for a in ws),
                    rbe=rbe_of(ws), sets=sets_words(ws), nsets=len({a["bloonset"] for a in ws}),
                    wcash=wcash, winc=winc, wsale=wsale,
                    wpow=[(int(a["tick"]) - T, a.get("power")) for a in m.of(w, T - WIN, T, ("ActivatePower",))],
                    wsold=len(m.of(w, T - WIN, T, ("SellTower",))),
                    llives=livl, lcash=lcash, linc=linc, ltw=tw_words(lb), ldef=ldef, ldefT=ldefT, wfsale=wfsale,
                    cand_cash=m.best_stream(w, t1, wcash), cand_farms=m.best_stream(w, t1, wcash + wfsale),
                    payouts=fork_ticks / m.pay_ticks,
                    lfarms=tw_words(farms), fsale=fsale, allin=allin,
                    resp=[(int(a["tick"]) - T, a["type"].replace("Tower", "").replace("Activate", ""),
                           NAMES.get(a.get("tower_type"), a.get("tower_type") or a.get("power")),
                           a.get("path")) for a in resp],
                    respcost=sum(1 for _ in resp),
                    wlivesT=m.lives_at(w, T), wlivest1=livw, wlostW=m.lives_at(w, T - WIN) - m.lives_min(w, T - WIN, T),
                    wlost_h=wlost_h,
                    ls=len(ls), lscost=sum(float(a.get("cost") or 0) for a in ls), lsrbe=rbe_of(ls),
                    lssets=sets_words(ls),
                    bot_best=m.best_stream(w, t1, wcash + wsale),
                    counter=m.best_stream(lo, t1, lcash),
                    nat=R._natural(m.gd, r1[0]))
            kills.append(k)
        # bursts of both players over the match
        for s in (0, 1):
            ss = m.sends(s, 0, 1 << 40)
            groups, cur = [], []
            for a in ss:
                if cur and int(a["tick"]) - int(cur[-1]["tick"]) > BURST_GAP:
                    groups.append(cur)
                    cur = []
                cur.append(a)
            if cur:
                groups.append(cur)
            for g in groups:
                t0 = int(g[0]["tick"])
                c0, i0 = float(g[0].get("cash_before") or 0), float(g[0].get("income_before") or 0)
                cost = sum(float(a.get("cost") or 0) for a in g)
                if cost <= (c0 + i0) / 3:
                    continue
                o = 1 - s
                killed = m.winner == s and m.end is not None and t0 <= m.end <= t0 + WIN
                si0, oi0 = m.cash(s, t0)[1], m.cash(o, t0)[1]
                si1, oi1 = m.cash(s, t0 + WIN)[1], m.cash(o, t0 + WIN)[1]
                bursts.append({"mid": rec["match_id"], "s": s, "round": m.round_at(o, t0)[0], "cost": cost,
                               "share": cost / max(1.0, c0 + i0), "killed": killed,
                               "lives": m.lives_at(o, t0) - m.lives_min(o, t0, t0 + WIN),
                               "rank0": 1 if si0 >= oi0 else 2, "rank1": 1 if si1 >= oi1 else 2,
                               "inc0": si0, "inc1": si1})
    return ends, kills, bursts


def tables(recs, missing):
    ends, kills, bursts = facts(recs)
    out = []
    p = out.append
    p("# Kill facts of the 35 pool records (2026-11-25)\n")
    p(f"Records: `pool.json` `records` ({len(recs)} read from `{paths.PRO_RECORDS_DATASET}`"
      + (f"; missing {missing}" if missing else "") + "). Written by `tools/kill_facts.py --out`. Ticks are record "
      "ticks (60 a second). T = the tick the loser's lives reach 0 (the record's `lives` timeline). "
      "W = [T-1200, T]. t1 = the winner's first `SendBloons` in W. Cash and income: a send's `cash_before` / "
      "`income_before`, else the record's `series` sample at or before the tick. Tower values: game-data prices "
      "(`reference.tower_value`), sale = value x `SellPriceModifier`. RBE: `danger.bloon_rbe` x the send's count. "
      "Income is the amount of one payout.\n")
    dead = [e for e in ends if "T" in e]
    p("## 1. How each match ended\n")
    p("burst: the lives at T-600 are more than half the lives at T-3600 (most of the last minute's loss in its "
      "final 600 ticks).\n")
    p("| match | map | round | T | ticks into round | lives T-3600 | T-600 | T-300 | T-120 | end |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    for e in ends:
        if "T" not in e:
            p(f"| {e['mid']} | {e['map']} | {e['note']} | | | | | | | |")
            continue
        p(f"| {e['mid']} | {e['map']} | {e['round']} | {e['T']} | {e['into']} | {e['l3600']} | {e['l600']} | "
          f"{e['l300']} | {e['l120']} | {'burst' if e['burst'] else 'bleed'} |")
    p(f"\n{len(dead)} of {len(ends)} records end with lives 0; burst {sum(e['burst'] for e in dead)}, bleed "
      f"{sum(not e['burst'] for e in dead)}. Death round median {med([e['round'] for e in dead])}; lives at T-600 "
      f"{med([e['l600'] for e in dead])}, T-300 {med([e['l300'] for e in dead])}, T-120 {med([e['l120'] for e in dead])}.\n")

    ks = [k for k in kills if k.get("ws")]
    p("## 2. The winner's sends in W\n")
    p("| match | round | sends | sets | RBE | cost | t1-T | t1 into round | with round's bloons (<300) | "
      "winner cash / income before t1 | winner towers' sale | winner powers in W (tick-T) | winner sales in W |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k in kills:
        if not k.get("ws"):
            last = f"none in W; last send at T{k['last'][0]}: {k['last'][1]} (with the 1200 ticks before it)" \
                if k["last"] else "none in the match"
            p(f"| {k['mid']} | {k['round']} | 0 | {last} | | | | | | | | | |")
            continue
        p(f"| {k['mid']} | {k['r1']} | {len(k['ws'])} | {k['sets']} | {k['rbe']:,.0f} | {k['cost']:,.0f} | "
          f"{k['t1'] - k['T']} | {k['dt1']} | {'yes' if k['dt1'] < 300 else 'no'} | {k['wcash']:,.0f} / "
          f"{k['winc']:,.0f} | {k['wsale']:,.0f} | {k['wpow'] or '-'} | {k['wsold']} |")
    p(f"\n{len(ks)} of {len(kills)} kills have winner sends in W. Cost {med([k['cost'] for k in ks])}; RBE "
      f"{med([k['rbe'] for k in ks])}; sets per kill {med([k['nsets'] for k in ks])}; one set only "
      f"{sum(k['nsets'] == 1 for k in ks)}; t1-T {med([k['t1'] - k['T'] for k in ks])}; started in the first 300 ticks "
      f"of a round {sum(k['dt1'] < 300 for k in ks)}; Bloon Boost in W "
      f"{sum(any('Boost' in str(p_) and 'Bloon' in str(p_) for _t, p_ in k['wpow']) for k in ks)}; any power in W "
      f"{sum(bool(k['wpow']) for k in ks)}; cost / (cash + one payout) at t1 "
      f"{med([100 * k['cost'] / max(1, k['wcash'] + k['winc']) for k in ks])} %.\n")

    p("## 3. The loser at t1, and his answer in [t1, T]\n")
    p("all-in money: his cash + his income over KILL_LAG + RUSH_TICKS ticks + his farms' sale (what `react._all_in` "
      "gives him). Defence value at T: his board after his actions to T.\n")
    p("| match | lives | cash | income | towers and farms (type p1/p2) | defence value | farms | farm sale | "
      "all-in money | defence value at T | his actions t1..T (tick-T, kind, tower, path) |")
    p("|---|---|---|---|---|---|---|---|---|---|---|")
    for k in ks:
        r = "; ".join(f"{t} {a} {n}" + (f" p{pa}" if pa is not None else "") for t, a, n, pa in k["resp"][:12])
        r += f" (+{len(k['resp']) - 12})" if len(k["resp"]) > 12 else ""
        tw = k["ltw"] if len(k["ltw"]) < 160 else k["ltw"][:160] + " ..."
        p(f"| {k['mid']} | {k['llives']} | {k['lcash']:,.0f} | {k['linc']:,.0f} | {tw} | {k['ldef']:,.0f} | "
          f"{k['lfarms'] or '-'} | {k['fsale']:,.0f} | {k['allin']:,.0f} | {k['ldefT']:,.0f} | {r or 'nothing'} |")
    p(f"\nLoser at t1: lives {med([k['llives'] for k in ks])}; cash {med([k['lcash'] for k in ks])}; income "
      f"{med([k['linc'] for k in ks])}; defence value {med([k['ldef'] for k in ks])}; farm sale "
      f"{med([k['fsale'] for k in ks])}; all-in money {med([k['allin'] for k in ks])} (income counted for "
      f"{ks[0]['payouts']:.1f} payouts); defence value added t1..T {med([k['ldefT'] - k['ldef'] for k in ks])}; "
      f"all-in money / winner's package cost {med([100 * k['allin'] / max(1, k['cost']) for k in ks])} %; actions t1..T {med([len(k['resp']) for k in ks])}; with no action "
      f"{sum(not k['resp'] for k in ks)}; with a sale {sum(any(a == 'Sell' for _t, a, _n, _p in k['resp']) for k in ks)}; "
      f"with a power {sum(any(a == 'Power' for _t, a, _n, _p in k['resp']) for k in ks)}.\n")

    p("## 4. The winner's own safety\n")
    p("| match | winner lives at t1 | at T | lost in W | loser's sends in W | their cost | their RBE | sets |")
    p("|---|---|---|---|---|---|---|---|")
    for k in ks:
        p(f"| {k['mid']} | {k['wlivest1']} | {k['wlivesT']} | {k['wlostW']} | {k['ls']} | {k['lscost']:,.0f} | "
          f"{k['lsrbe']:,.0f} | {k['lssets'] or '-'} |")
    p(f"\nWinner lives at T {med([k['wlivesT'] for k in ks])}; lost in W {med([k['wlostW'] for k in ks])}; loser "
      f"sent in W in {sum(k['ls'] > 0 for k in ks)} of {len(ks)}; cost {med([k['lscost'] for k in ks if k['ls']])}.\n")

    p("## 5. Send bursts over a third of the sender's cash + one payout\n")
    p(f"A burst: one player's sends less than {BURST_GAP} ticks apart. Failed: the receiver is not dead within 1200 "
      "ticks of its first send. Lives: the receiver's lives at the first send minus his lowest in the next 1200 "
      "ticks (the round's own bloons included). Income rank: 1 when the sender's income is at least the "
      "receiver's, at the first send and 1200 ticks later.\n")
    p("| band | bursts | failed | killed | failed: cost | failed: cost / (cash+payout) % | failed: lives taken | "
      "failed: took 0 lives | failed: rank 1->1 / 1->2 / 2->1 / 2->2 | killed: cost |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    for b in ("1-6", "7-12", "13+"):
        bs = [x for x in bursts if band(x["round"]) == b]
        f = [x for x in bs if not x["killed"]]
        kk = [x for x in bs if x["killed"]]
        rk = Counter((x["rank0"], x["rank1"]) for x in f)
        q = S.quantiles([100 * x["share"] for x in f], n=4) if len(f) > 1 else [0, 0, 0]
        p(f"| {b} | {len(bs)} | {len(f)} | {len(kk)} | {med([x['cost'] for x in f])} | "
          f"{q[1]:,.0f} (quartiles {q[0]:,.0f}-{q[2]:,.0f}) | {med([x['lives'] for x in f])} | {sum(x['lives'] == 0 for x in f)} | "
          f"{rk[(1, 1)]} / {rk[(1, 2)]} / {rk[(2, 1)]} / {rk[(2, 2)]} | {med([x['cost'] for x in kk])} |")
    p("")

    p("## 6. By round band: the cheapest package that killed\n")
    p("| band | kills | package cost | cheapest: match, cost, sets, RBE | loser defence value then | loser lives then |")
    p("|---|---|---|---|---|---|")
    for b in ("1-6", "7-12", "13+"):
        bk = [k for k in ks if band(k["round"]) == b]
        if not bk:
            p(f"| {b} | 0 | - | - | - | - |")
            continue
        c = min(bk, key=lambda k: k["cost"])
        p(f"| {b} | {len(bk)} | {med([k['cost'] for k in bk])} | {c['mid']}, {c['cost']:,.0f}, {c['sets']}, "
          f"{c['rbe']:,.0f} | {c['ldef']:,.0f} (band {med([k['ldef'] for k in bk])}) | {c['llives']} |")
    p("")

    # the conditions of react.kill at t1, the winner in the bot's chair
    hold = [k for k in ks if k["wlost_h"] * R.DEFEND_MARGIN <= spare(k["wlivest1"])]
    cand = [k for k in ks if k["bot_best"][0] >= R.KILL_MARGIN * k["llives"]]
    own = [k for k in ks if k["rbe"] >= R.KILL_MARGIN * k["llives"]]
    one = [k for k in ks if k["nsets"] == 1]
    cashonly = [k for k in ks if k["wcash"] + k["winc"] >= k["cost"]]
    cfarm = [k for k in ks if k["wcash"] + k["wfsale"] >= k["cost"]]
    ccash = [k for k in ks if k["cand_cash"][0] >= R.KILL_MARGIN * k["llives"]]
    cfarms = [k for k in ks if k["cand_farms"][0] >= R.KILL_MARGIN * k["llives"]]
    ctr = [k for k in ks if k["counter"][0] * R.DEFEND_MARGIN >= k["wlivest1"]]
    race = [k for k in ks if k["wlostW"] * R.DEFEND_MARGIN < k["wlivest1"]]
    lag = [k for k in ks if k["T"] - k["t1"] >= R.KILL_LAG + R.DELAY_TICKS]
    allin = [k for k in ks if k["allin"] < k["cost"]]
    n = len(ks)
    p("## 7. The conditions of `react.kill`, at t1 of each recorded kill (the winner in the bot's chair)\n")
    p("| condition (code) | constant | records: met at t1 | how counted |")
    p("|---|---|---|---|")
    rows = [
        ("checked only when the think's defence fork holds as is: the fork of the next HOLD_TICKS loses lost lives "
         "with lost x DEFEND_MARGIN <= plan.spare(lives) = (lives-75)//3, 0 at or below 75 (player.py:486, "
         "react.py:408-431, plan.py:83)", f"HOLD_TICKS {R.HOLD_TICKS}, DEFEND_MARGIN {R.DEFEND_MARGIN}, HALF_LIVES 75, "
         "BUFFER_RUSHES 3", len(hold), "the winner's recorded lives lost in [t1, t1+1200] x 1.25 <= spare(his lives at t1)"),
        ("checked every think, THINK_TICKS apart, no kill stream under way (player.py:38, 486, 494)",
         f"THINK_TICKS {R.THINK_TICKS}", "-", "not a property of the record"),
        ("a candidate exists: one bloon set x n (plain/camo/regrow) + Bloon Boost whose RBE >= his lives x "
         "KILL_MARGIN, paid by our cash + every tower's sale, n capped by the queue within RUSH_TICKS "
         "(react.py:575-582, 505-537, 540-552)", f"KILL_MARGIN {R.KILL_MARGIN}, RUSH_TICKS {R.RUSH_TICKS}, RUSH_N "
         f"{R.RUSH_N}", len(cand), "the plain one-set stream of the send table that the winner's cash + all tower "
         "sales at t1 buy (queue cap) has RBE >= 1.25 x the loser's lives at t1"),
        ("(same bound, the recorded package) RBE sent >= his lives x KILL_MARGIN", f"KILL_MARGIN {R.KILL_MARGIN}",
         len(own), "the RBE of the winner's sends in W >= 1.25 x the loser's lives at t1"),
        ("one bloon set per kill (rushes: each candidate is one set repeated) (react.py:521-532)", "-", len(one),
         "the winner's sends in W are of one bloonset"),
        ("our money: the first forks sell every tower (funds()[-1], react.py:717-720); a kill with less sold "
         "(nothing, then the farms) is taken first, with the same bloon set as many as cash + that level's sales pay "
         "and RBE >= need (react.py:747-754)", "-", f"{len(ccash)} (cash) / {len(cfarms)} (cash + farms)",
         "the plain one-set stream the winner's cash at t1 (then cash + his farms' sale) buys has RBE >= 1.25 x "
         "the loser's lives"),
        ("(the recorded package) paid without selling defence", "-",
         f"{len(cashonly)} (cash + one payout) / {len(cfarm)} (cash + farm sale)",
         "the package cost <= the winner's cash + one payout at t1, or <= his cash + his farms' sale value"),
        ("the first send lands KILL_LAG + DELAY_TICKS after the decision; start now or at the next round's start "
         "(react.py:44, 155, 672-673)", f"KILL_LAG {R.KILL_LAG}, DELAY_TICKS {R.DELAY_TICKS}", len(lag),
         "T - t1 >= 459 (the recorded package ran at least that long before the death)"),
        ("fork damage on his board as it stands >= his lives x KILL_MARGIN, his defensive powers used when sent "
         "bloons are on his track (react.py:720, 734-736, 213-218)", f"KILL_MARGIN {R.KILL_MARGIN}", "-",
         "records show damage only up to his lives (1.0x); the 0.25 above is not in a record"),
        ("damage still >= need after his all-in: his cash + income of KILL_LAG+RUSH_TICKS ticks + farm sales "
         "spent on his answer list (react.py:700-702, 777-806)", f"{R.KILL_LAG + R.RUSH_TICKS} ticks", len(allin),
         "proxy only: the loser's all-in money at t1 < the winner's package cost (the fork itself is not run); "
         f"his all-in money counts {ks[0]['payouts']:.1f} payouts of income, the recorded T - t1 is "
         f"{med([k['T'] - k['t1'] for k in ks])} ticks; the defence value he really added t1..T "
         f"{med([k['ldefT'] - k['ldef'] for k in ks])} against all-in money {med([k['allin'] for k in ks])}"),
        ("his counter-rush: the one-set stream his cash buys with RBE x DEFEND_MARGIN >= our lives that takes most "
         "lives from our board after the kill's sales is sent at us from decision + DELAY_TICKS, ours lands from "
         "decision + KILL_LAG + DELAY_TICKS; with everything sold our board is empty (react.py:614-622, 155-157, "
         "710-711)", f"DEFEND_MARGIN {R.DEFEND_MARGIN}, head start {R.KILL_LAG} ticks", f"{len(ctr)} of {n} had "
         "such a counter in cash", "the plain one-set stream the loser's cash at t1 buys has RBE x 1.25 >= the "
         "winner's lives at t1 (then the race is forked)"),
        ("race: he has lost need before we have lost our lives / DEFEND_MARGIN, we buy nothing (react.py:707-715, "
         "220)", f"DEFEND_MARGIN {R.DEFEND_MARGIN}", len(race), "recorded: the winner's lives lost in W x 1.25 < his "
         f"lives at t1; the loser sent anything in W in {sum(k['ls'] > 0 for k in ks)} of {n}"),
        ("a candidate is forked only when its inputs moved (_open), within KILL_FORKS forks a think (react.kill)",
         f"KILL_FORKS {R.KILL_FORKS}, KILL_AHEAD {R.KILL_AHEAD}", "-", "not a property of the record"),
        ("the kill goes on only while stands(): the damage done since it started plus the rest of the stream's, "
         "forked with nothing bought, reaches the need before we are dead (react.stands)", f"KILL_MARGIN {R.KILL_MARGIN}", "-", "not a property of the record"),
    ]
    for a, b, c, d in rows:
        p(f"| {a} | {b} | {c} of {n} | {d} |" if c != "-" and not isinstance(c, str) else f"| {a} | {b} | {c} | {d} |")
    p("\nPer kill (1 = met): hold / candidate (all sold) / candidate (cash) / candidate (cash + farms) / package "
      "RBE / one set / package paid by cash + farms / lag / all-in proxy / counter in his cash / race; the bot's "
      "best stream at t1 (all sold); his counter stream at t1; the round's own RBE.\n")
    p("| match | lives W/L at t1 | hold | cand all | cand cash | cand farms | RBE | one set | paid c+f | lag | "
      "all-in | counter | race | bot stream (RBE) | his counter (RBE) | round RBE |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k in ks:
        f = lambda xs: int(k in xs)  # noqa: E731
        c = f"{k['counter'][1]} ({k['counter'][0]:,.0f})" if k["counter"][0] > 0 else "-"
        p(f"| {k['mid']} | {k['wlivest1']}/{k['llives']} | {f(hold)} | {f(cand)} | {f(ccash)} | {f(cfarms)} | "
          f"{f(own)} | {f(one)} | {f(cfarm)} | {f(lag)} | {f(allin)} | {f(ctr)} | {f(race)} | {k['bot_best'][1]} "
          f"({k['bot_best'][0]:,.0f}) | {c} | {k['nat']:,.0f} |")
    allm = [k for k in ks if k in hold and k in cand and k in race and k in lag]
    p(f"\nMet together (hold, candidate, lag, recorded race): {len(allm)} of {n}. Also with a cash-only candidate: "
      f"{len([k for k in allm if k in ccash])}; with the package paid by cash + farm sale: "
      f"{len([k for k in allm if k in cfarm])}; with one set: {len([k for k in allm if k in one])}; with the all-in "
      f"proxy: {len([k for k in allm if k in allin])}; with one set and the all-in proxy: "
      f"{len([k for k in allm if k in one and k in allin])}.\n")
    p("## What the records do not show\n")
    p("- The damage a package would do beyond the loser's lives (the 1.25 margin), and the damage on the board "
      "`react._all_in` would give him: no fork is run here.\n"
      "- Which lives were taken by the sends and which by the round's own bloons: the record's `lives` timeline "
      "has no source per life lost.\n"
      "- Sends issued before W that were still on the track at T (6 kills have no winner send in W; their last "
      "sends are listed in table 2).\n"
      "- The 4 records without a death (one disconnect, three surrenders).\n"
      "- What a counter-rush would have done: the losers sent in W in 3 of 25 kills; the race column is the "
      "recorded one, not the bot's fork (his counter from decision + 9 ticks, our sends from decision + 459, "
      "everything sold in the first fork).\n"
      "- Powers: the records' loadouts hold powers the bot does not have (Sell Freeze, Knock Out, Eco Choke, "
      "Lightning Bolts, Damage Boost, Improved/Super Boost and others); the plain `BloonPower_Boost` was used in "
      "no W.\n"
      "- Tower values are game-data prices (no placement discounts or Village price changes); farm sale values "
      "omit bank balances.")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    recs, missing = load()
    text = tables(recs, missing)
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n")
