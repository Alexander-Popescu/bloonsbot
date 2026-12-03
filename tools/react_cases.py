"""The reaction against camo, lead and regrow sends: the snowy_castle plan (``decision_core/plans``) played on its
side against a silent opponent (``ladder_lib.search.Game``'s root, the reaction on) to the start of rounds 5, 7 and
9 (``--rounds``); there, one case per fork (``--kinds``), he sends one unlocked bloon set at us, as many as about $1,500 / $3,000
(``--budgets``) buy, the set with most RBE of: plain (any), camo, regrow, lead (Lead bloons), ceramic (Ceramic
bloons), moab (the MOAB class). Printed per case: every think from the first send (lives, cash, the rows of ``react.defend``,
the answer taken, the next tiers of our towers ``react.answers`` leaves out), the lives lost, our towers at the end
and which of them target camo.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/react_cases.py [--map M] [--side S] [--rounds 5 7 9]
        [--lives N]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def main() -> int:
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.league.game import BOT_POWERS, BOT_TOWERS
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.sends import quote
    from bloonsim.match.snapshot import clone_state

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--side", default="left")
    ap.add_argument("--rounds", type=int, nargs="*", default=[5, 7, 9])
    ap.add_argument("--budgets", type=float, nargs="*", default=[1500.0, 3000.0])
    ap.add_argument("--rows", action="store_true", help="every think: the track, pending actions and every row")
    ap.add_argument("--kinds", nargs="*", default=["plain", "camo", "regrow", "lead"],
                    help="of plain camo regrow lead ceramic moab")
    ap.add_argument("--set", default=None, help="send this bloon set (plain) instead of --kinds")
    ap.add_argument("--shape", action="store_true", help="play plan_vs_pros' S1 shape (round: the first of --rounds)")
    ap.add_argument("--plan", default=None, help="play this plan file's side (decision_core/plans format)")
    ap.add_argument("--recorded", action="store_true", help="per round one budget: the recorded median of the "
                    "sender-rounds of $1,000 or more of sends (pressure_facts.refs), in place of --budgets")
    ap.add_argument("--trace", action="store_true", help="every think: his sends made / queued / unsent, the "
                    "taken answer's fork (lost, ticks) and the same fork with his unsent sends, the real lives lost "
                    "by that fork's end and to the case's end; per case the thinks that waited for cash")
    ap.add_argument("--split", action="store_true", help="with --trace, at every think that buys: the real line "
                    "from there (thinks on) without his unsent sends, to the case's end")
    ap.add_argument("--out", default=None, help="also write the output to game_data/league/smoke/OUT")
    ap.add_argument("--lives", type=int, default=None, help="our lives at each case's start (default: the game's)")
    a = ap.parse_args()
    if a.out:
        out = HERE.parent / "game_data" / "league" / "smoke" / a.out
        out.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = _Tee(sys.stdout, out.open("w", encoding="utf-8"))
    g = S.Game(a.map, a.side, 1, LadderParams())
    gd, me, him = g.gd, S.ME, S.HIM
    if a.recorded:
        import pressure_facts as PF

        refs = PF.refs()
    if a.plan:
        import json

        plan = S.plan_of(json.loads(Path(a.plan).read_text(encoding="utf-8"))[a.side])
    elif a.shape:
        import plan_vs_pros as PVP

        plan = PVP.shape(a.map, a.side, min(a.rounds), "measured", {})
    else:
        plan = P.load(a.map, a.side)
    defend = R.defend
    log: list = []
    sums: dict = {}  # the cases' totals
    case: dict = {}  # --trace: the case's sends, the real lives after every chunk, the thinks
    total = {"cases": 0, "waits": 0, "wait_lost": 0, "buys": 0, "under_fork": 0, "under_end": 0}

    def probe(state, me_, gd_, towers, steps, sold, rows, *args, **kw):
        n = len(rows)
        ans = defend(state, me_, gd_, towers, steps, sold, rows, *args, **kw)
        offered = {x.label for x in R.answers(state, me_, gd_, towers, steps, sold, BOT_POWERS)}
        left = []
        for t in R._defence(state, me_):
            for path in (0, 1):
                tiers = [tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)]
                tiers[path] += 1
                label = f"{P.NAMES.get(t.type_name, t.type_name)} {tiers[0]}/{tiers[1]} at {float(t.x):.0f},{float(t.y):.0f}"
                if label not in offered and (t.type_name, tuple(t.upgrade_seq) + (path,)) in _legal(gd_, t.type_name):
                    left.append(label)
        log.append((int(state.tick), int(state.players[me_].lives), float(state.players[me_].cash), rows[n:],
                    None if ans is None else ans.label, left))
        if a.trace:
            case["thinks"].append(_think(state, me_, gd_, steps, sold, ans, rows[n:], case))
        if a.rows:  # every think: the track, what is pending, every row as the fork wrote it
            from bloonsim.decision_core.danger import bloon_rbe
            from bloonsim.match.observation import _bloon_views

            bv = _bloon_views(state, gd_, me_, False)
            moabs = [f"{b.type_name} {b.distance / b.route_length:.2f}" for b in bv
                     if bloon_rbe(b.type_name)[1] and b.route_length]
            pend = kw.get("pending", args[1] if len(args) > 1 else ())
            print(f"    [rows] t{int(state.tick)} lives {int(state.players[me_].lives)} cash "
                  f"{float(state.players[me_].cash):.0f}: track RBE {sum(bloon_rbe(b.type_name)[0] for b in bv):.0f}, "
                  f"MOAB-class {moabs}; pending {[repr(x) for x, _t in pend]} => "
                  f"{None if ans is None else ans.label}", flush=True)
            for x in rows[n:]:
                print(f"      {x}", flush=True)
            # the answers ``defend`` left unforked (a power, a farm sale, a short purchase), forked as it forks one
            done = {(x["what"], tuple(x.get("sells", ()))) for x in rows[n:] if "lost" in x}
            for b in R.answers(state, me_, gd_, towers, steps, sold, BOT_POWERS):
                if (b.label, tuple(b.sells)) in done:
                    continue
                if b.short:
                    print(f"      unforked {b.label} ${b.cost:,.0f}: short (cash and every farm sale do not pay)",
                          flush=True)
                    continue
                pl = steps
                for y in b.actions:
                    pl = P.claim(pl, state, me_, y, sold)[0]
                got = R.run(state, me_, gd_, ours=b.actions, steps=pl, sold=sold, issued=pend, money=False, sent=True)
                print(f"      unforked {b.label} ${b.cost:,.0f}" + (f", sells {', '.join(b.sells)}" if b.sells else "")
                      + f": {got[0]} lost", flush=True)
            # the chained purchase: the cash answers (no power, no sale) by the lives their fork lost, then their
            # order; the first, it and the next, ... up to 4, while the cash pays them, each forked as ``defend`` does
            # but RUSH_TICKS long
            from bloonsim.lab.answers import price_actions

            lost = {x["what"]: x["lost"] for x in rows[n:] if x.get("kind") == "answer" and "lost" in x}
            todo = [b for b in R.answers(state, me_, gd_, towers, steps, sold, BOT_POWERS)
                    if b.group not in (2, 3) and not (b.sells or b.short) and b.label in lost]
            todo.sort(key=lambda b: lost[b.label])
            acts, words = [], []
            for b in todo[:4]:
                c = price_actions(state, me_, gd_, tuple(acts + list(b.actions)))
                if c is None or c > float(state.players[me_].cash):
                    break
                acts += list(b.actions)
                words.append(b.label)
                got = R.run(state, me_, gd_, ours=acts, steps=steps, sold=sold, issued=pend, money=False,
                            ticks=R.RUSH_TICKS)
                print(f"      chain {' + '.join(words)} (${c:,.0f}): {got[0]} lost", flush=True)
            # by hand: three path-1 tiers on each 0/0 Apprentice, alone and with path 1 on every other Apprentice
            from bloonsim.match.actions import UpgradeTower

            apps = [t for t in R._defence(state, me_) if t.type_name == "MonkeyApprentice"]
            for t in [t for t in apps if not tuple(t.upgrade_seq)]:
                for extra in ([], [UpgradeTower(int(o.id), 1) for o in apps if o is not t]):
                    acts = [UpgradeTower(int(t.id), 1)] * 3 + extra
                    c = price_actions(state, me_, gd_, tuple(acts))
                    got = R.run(state, me_, gd_, ours=acts, steps=steps, sold=sold, issued=pend, money=False,
                                ticks=R.RUSH_TICKS)
                    print(f"      hand Apprentice 0/3 at {float(t.x):.0f},{float(t.y):.0f}"
                          + (" + path 1 on the others" if extra else "")
                          + f" ({'refused' if c is None else f'${c:,.0f}'}): {got[0]} lost", flush=True)
        return ans

    from bloonsim.match.sends import is_moab_class, modifier_unlock_rounds, unlock_round

    ms0 = g.root.state
    print(f"unlock rounds: camo, regrow {modifier_unlock_rounds(ms0, gd)}; "
          + ", ".join(f"{s.name} {unlock_round(gd, s)}" for s in gd.sends
                      if any(k in str(s.bloon).lower() for k in ("lead", "ceramic")) or s.name.startswith("Pink")
                      or is_moab_class(gd, s.bloon)), flush=True)
    # round by round from the root with the game's line carried (``search.Game.fwd``): a round's start does not
    # depend on which other rounds are in --rounds
    r, at, line = g.root.clone(), {}, {"dropped": set(), "hush": -1}
    for k in range(1, max(a.rounds) + 1):
        r = g.go(r, k, dict(steps=plan, line=line))
        if k in a.rounds:
            at[k] = r.clone(), set(line["dropped"]), int(line["hush"])
    R.defend = probe
    for k in sorted(at):
        st0, sold0, hush0 = at[k][0].state, at[k][1], at[k][2]
        board = ", ".join(_tower(t) for t in R._defence(st0, me))
        print(f"== round {k} start t{int(st0.tick)}: lives {int(st0.players[me].lives)} cash "
              f"{float(st0.players[me].cash):.0f}; our defence: {board}", flush=True)
        budgets = [float(refs[k]["median"])] if a.recorded else a.budgets
        for kind, budget in [(x, b) for x in ([a.set] if a.set else a.kinds) for b in budgets]:
            q0 = quote(st0, gd, int(him), kind, False, False) if a.set else None
            pick = (kind, False, False, float(q0.cost)) if q0 is not None and q0.unlocked else \
                None if a.set else _pick(st0, gd, him, kind)
            if pick is None:
                print(f"  {kind} ${budget:.0f}: no unlocked set", flush=True)
                continue
            name, camo, regrow, cost = pick
            n = max(1, round(budget / cost))
            ms = clone_state(st0)
            ms.players[him].cash = 1e9
            if a.lives is not None:
                ms.players[me].lives = a.lives
            log.clear()
            one = SendBloons(name, camo=camo, regrow=regrow)
            case.clear()
            case.update(send=one, n=n, cost=cost, n0=len(ms.action_results), him=int(him), lives=[], thinks=[],
                        split=a.split, defend=defend, t0=int(ms.tick))
            lost, _h, ticks, rr, _at, _th = R.run(ms, me, gd, stream=[one] * n, by=him, towers=BOT_TOWERS, steps=plan,
                                             sold=sold0, hush=hush0, ticks=R.RUSH_TICKS,
                                             answer=lambda r, _t: case["lives"].append((int(r.tick), int(r.lives(me)))))
            end = R._defence(rr.state, me)
            print(f"  {kind} ${budget:.0f}: {n}x {name}{' camo' * camo}{' regrow' * regrow} (${n * cost:,.0f}): "
                  f"{lost} lives lost in {ticks} ticks; our defence at the end: "
                  + ", ".join(_tower(t) + (" camo" if gd.resolved(t.type_name, tuple(t.upgrade_seq)).can_target_camo
                                           else "") for t in end), flush=True)
            kinds = {int(i): t.type_name for s in (ms, rr.state) for i, t in s.sides[me].towers.items()}
            spent, used, sales = {}, [], []
            for x in rr.state.action_results[len(ms.action_results):]:
                kind_ = type(x.action).__name__
                if int(x.player) != me or not x.accepted:
                    continue
                if kind_ in ("PlaceTower", "UpgradeTower"):
                    typ = getattr(x.action, "tower", None) or kinds.get(int(getattr(x.action, "tower_id", -1)), "?")
                    key = "farms" if typ == "BananaFarm" else "defence"
                    spent[key] = spent.get(key, 0.0) + float((x.info or {}).get("cost", 0))
                elif kind_ == "ActivatePower":
                    used.append(P.NAMES.get(x.action.power, x.action.power))
                elif kind_ == "SellTower" and kinds.get(int(x.action.tower_id)) == "BananaFarm":
                    sales.append(float((x.info or {}).get("value", 0)))
            print(f"    spent: defence ${spent.get('defence', 0):,.0f}, farms ${spent.get('farms', 0):,.0f}", flush=True)
            eco = R.economy_of(rr.state, me, gd)
            print(f"    CASE r{k} {a.map} {a.side}: lost {lost}; powers {used or 'none'}; farms sold {len(sales)} "
                  f"(${sum(sales):,.0f}); defence ${spent.get('defence', 0):,.0f}; economy at the end {eco:,.0f}",
                  flush=True)
            for key, v in (("lost", lost), ("powers", len(used)), ("farms", len(sales)), ("farm$", sum(sales)),
                           ("defence", spent.get("defence", 0.0)), ("economy", eco), ("cases", 1)):
                sums[key] = sums.get(key, 0) + v
            print(f"    cash {float(ms.players[me].cash):.0f} -> {float(rr.state.players[me].cash):.0f}; ours: "
                  + ", ".join(f"t{int(x.tick)} {type(x.action).__name__} " + str(
                      next((getattr(x.action, k) for k in ("tower", "tower_id", "power", "bloonset")
                            if getattr(x.action, k, None) is not None), ""))
                      for x in rr.state.action_results[len(ms.action_results):]
                      if int(x.player) == me and x.accepted and type(x.action).__name__ != "CollectAt"), flush=True)
            for tick, lives, cash, rows, taken, left in log:
                if len(rows) < 2 and taken is None:
                    continue
                print(f"    t{tick} lives {lives} cash {cash:.0f}: " + " | ".join(R.row_words(x) for x in rows)
                      + f" => {taken}" + (f"; not offered: {', '.join(left)}" if left else ""), flush=True)
            if a.trace:
                _table(case, total)
    R.defend = defend
    print(f"TOTAL {a.map} {a.side}: " + ", ".join(f"{k} {v:,.0f}" for k, v in sums.items()), flush=True)
    if a.trace:
        print(f"over {total['cases']} cases: {total['waits']} thinks waited for cash, {total['wait_lost']} lives "
              f"lost while waiting; {total['buys']} buys, of which the real loss was more than 5 above the "
              f"forecast by the fork's end {total['under_fork']}, by the case's end {total['under_end']}", flush=True)
    return 0


class _Tee:
    """stdout and a file."""

    def __init__(self, *outs):
        self.outs = outs

    def write(self, s):
        for o in self.outs:
            o.write(s)
        return len(s)

    def flush(self):
        for o in self.outs:
            o.flush()


def _think(state, me, gd, steps, sold, ans, rows, case) -> dict:
    """--trace: one think of the case: his sends, the taken answer's fork (the base when none) as ``react.defend``
    forks it, the same fork with his unsent sends streamed in."""
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.match import network

    him = case["him"]
    made = sum(1 for x in state.action_results[case["n0"]:]
               if int(x.player) == him and x.accepted and type(x.action).__name__ == "SendBloons")
    b = state.sides[me].bloons
    k = int(b.n)
    acts = () if ans is None else tuple(ans.actions)
    pl = steps
    for x in acts:
        pl = P.claim(pl, state, me, x, sold)[0]
    unsent = case["n"] - made
    f = R.run(state, me, gd, ours=acts, steps=pl, sold=sold, money=False, sent=True)
    g = R.run(state, me, gd, ours=acts, steps=pl, sold=sold, money=False, sent=True,
              stream=[case["send"]] * unsent, by=him) if unsent else f
    alone = None
    if case.get("split") and ans is not None:  # the real line from here (thinks on) without his unsent sends
        from bloonsim.league.game import BOT_TOWERS

        probe, R.defend = R.defend, case["defend"]
        alone = R.run(state, me, gd, ours=acts, steps=pl, sold=sold, towers=BOT_TOWERS,
                      ticks=case["t0"] + R.RUSH_TICKS - int(state.tick))[0]
        R.defend = probe
    wait = next((x for x in rows if str(x.get("what", "")).startswith("wait for the cash")), None)
    taken = next((x["what"] for x in reversed(rows) if x.get("state") == "taken"), None)
    fc = rows[0]["lost"] if taken is None else next(x["lost"] for x in rows if x["what"] == taken and "lost" in x)
    return dict(tick=int(state.tick), lives=int(state.players[me].lives), cash=float(state.players[me].cash),
                made=made, queue=len(state.sides[me].spawner.send_queue),
                flight=len(network.in_flight(state, "sent_wave", him)),
                track=int((b.sent[:k] & b.alive[:k]).sum()), unsent=unsent, base=rows[0]["lost"], taken=taken,
                forecast=fc, ticks=f[2], check=f[0], all=g[0], all_ticks=g[2], alone=alone,
                wait=None if wait is None or taken is not None or not wait.get("keep") else wait)


def _table(case, total) -> None:
    """--trace: the case's thinks with the real lives lost by each fork's end and to the case's end; the totals."""
    lives = case["lives"]
    end = lives[-1][1] if lives else None

    def at(t):
        return next((v for tk, v in reversed(lives) if tk <= t), lives[0][1] if lives else None)

    th = case["thinks"]
    total["cases"] += 1
    print(f"    trace (sends {case['n']} x ${case['cost']:,.0f}):", flush=True)
    for i, x in enumerate(th):
        by_fork, by_end = x["lives"] - at(x["tick"] + x["ticks"]), x["lives"] - end
        w = x["wait"]
        print(f"      t{x['tick']} lives {x['lives']} cash {x['cash']:.0f}: his sends made {x['made']} (queue "
              f"{x['queue']}, in flight {x['flight']}, his bloons on track {x['track']}), unsent {x['unsent']} "
              f"(${x['unsent'] * case['cost']:,.0f}); base {x['base']}; taken {x['taken']}: forecast {x['forecast']}"
              f" (re-fork {x['check']} in {x['ticks']} ticks{', capped' if x['ticks'] >= 3600 else ''}); with his "
              f"unsent sends {x['all']} in {x['all_ticks']} ticks; real lost by the fork's end {by_fork}, to the "
              f"case's end {by_end}" + ("" if x["alone"] is None else
                                        f"; thinks on, no unsent sends: {x['alone']} to the case's end")
              + (f"; WAITS: {w['what']} ${w.get('cost', 0):,.0f} forecast {w['lost']}"
                                        if w else ""), flush=True)
        if w:
            nxt = th[i + 1]["lives"] if i + 1 < len(th) else end
            total["waits"] += 1
            total["wait_lost"] += x["lives"] - nxt
        if x["taken"] is not None:
            total["buys"] += 1
            total["under_fork"] += by_fork > x["forecast"] + 5
            total["under_end"] += by_end > x["forecast"] + 5


def _legal(gd, typ):
    out = set()
    for a, b in gd.towers[typ].legal_combos:
        hi, lo = (0, 1) if a >= b else (1, 0)
        seq = (hi,) * max(a, b) + (lo,) * min(a, b)
        out |= {(typ, seq[:i]) for i in range(len(seq) + 1)}
    return {(t, s) for t, s in out} | {(typ, ())}


def _tower(t) -> str:
    from bloonsim.decision_core import plan as P

    s = tuple(t.upgrade_seq)
    return f"{P.NAMES.get(t.type_name, t.type_name)} {s.count(0)}/{s.count(1)}"


def _pick(ms, gd, him, kind):
    """(set, camo, regrow, the price of one) of ``kind`` he can send now, or None."""
    from bloonsim.decision_core.danger import bloon_rbe
    from bloonsim.match.sends import is_moab_class, quote

    rows = []
    for s in gd.sends:
        camo, regrow = kind == "camo", kind == "regrow"
        if (camo or regrow) and is_moab_class(gd, s.bloon):
            continue
        if kind in ("lead", "ceramic") and kind not in str(s.bloon).lower() or kind == "moab" \
                and not is_moab_class(gd, s.bloon):
            continue
        q = quote(ms, gd, int(him), s.name, camo, regrow)
        if q.unlocked and q.modifiers_allowed and float(q.cost) > 0:
            rows.append((int(s.quantity) * float(bloon_rbe(s.bloon)[0]), s.name, camo, regrow, float(q.cost)))
    if not rows:
        return None
    x = max(rows)
    return x[1], x[2], x[3], x[4]


if __name__ == "__main__":
    raise SystemExit(main())
