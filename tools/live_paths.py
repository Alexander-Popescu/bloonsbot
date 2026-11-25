"""The live player's paths offline: one headless game per scenario, the bot's actions passing through a wrapper that
does to them what the live loop does (``live.loop``: results only as ``live.enact.ActionResult`` handed to
``enact_results`` before the next act, ``Observation.action_results`` empty; an action never sent reported by
``not_enacted`` / ``not_run`` at the next decision), to the start of round 4.

Scenarios: ``base`` (``react.delay``), ``late`` (a panel action lands 150 ticks after its decision), ``lost`` (one
placement in three never sent, reported as the loop reports it), ``silent`` (the same, never reported),
``dropped`` (one panel action in three never attempted: a ``dropped`` result), ``failed`` (one placement and one
upgrade in three reported ``failed`` at their landing, their effect 120 ticks later), ``cashwait`` / ``permanent``
(the first placement refused ``insufficient_cash`` by the enactor's check at every issue, for 600 ticks / for good),
``refused`` (one upgrade in three refused by the enactor's game-rule check: ``refused`` with ``detail["rejected"]``),
``badspot`` (the first placement's spot, and any placement issued again at it, refused ``invalid_placement`` by
the enactor's placement check),
``shift`` (a placement lands 6 px off its issued spot, the first legal of +x, -x, +y, -y; the result carries the
issued action), ``stale`` (the player sees the state of 30 ticks before), ``slow`` (a think takes 90 ticks: the next
call is 90 ticks on and the think's actions go out then).

    tools/live_paths.py [scenario ...] [--fid FID]   (default: every scenario, the first snowy_castle survival seat)
"""
from __future__ import annotations

import argparse
import dataclasses
import math
import sys
import traceback
from collections import deque
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:  # ladder_lib, as tools/ladder.py
    sys.path.append(str(Path(__file__).resolve().parent))

SCENARIOS = ("base", "late", "lost", "silent", "dropped", "failed", "refused", "cashwait", "permanent", "badspot",
             "shift", "stale", "slow")
LATE_TICKS = 150
FAILED_LATE_TICKS = 120
CASHWAIT_TICKS = 600
STALE_TICKS = 30
THINK_TICKS = 90
SHIFT_PX = 6.0
CLICKS = ("CollectAt", "HoverCollect")


def key_of(a: Any, step: Any) -> tuple:
    n = type(a).__name__
    if n == "PlaceTower":
        return ("place", a.tower, step if step is not None else (round(a.x), round(a.y)))
    if n == "UpgradeTower":
        return ("upgrade", int(a.tower_id), int(a.path))
    if n == "SendBloons":
        return ("send", a.bloonset)
    if n == "ActivatePower":
        return ("power", a.power)
    return (n, getattr(a, "tower_id", None))


def live_result(a: Any, tick: int, status: str, reason: str = "", rejected: str | None = None) -> Any:
    from bloonsim.live.enact import ActionResult, Ticket

    return ActionResult(Ticket(0, a, int(tick), 0.0), a, status, reason, 0.0,
                        detail={"rejected": rejected} if rejected else {})


def play(fid: str, sc: str, trace: bool = False) -> dict[str, Any]:
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.decision_core.player import RETRY_TICKS, token_of
    from bloonsim.league import game as G
    from bloonsim.live.actuate import REFUSED_PREFIX
    from bloonsim.maps_ai.placement import legal
    from bloonsim.match.actions import PlaceTower

    from ladder_lib.game import _fixture, setup_game

    gs = setup_game(_fixture(fid), G.resolve_version("worktree"), "fast", "own", None)
    r, b, p, gd, bot, slots = gs.r, gs.b, gs.p, gs.gd, gs.bot, gs.slots
    vis = r.config.visibility
    view = type("View", (), {"state": None})()
    bot.bind_match(view, b)
    recs: list[dict] = []  # every non-click action the player issued
    by_seq: dict[int, dict] = {}
    due: list[tuple[int, Any]] = []  # (tick, fn) the wrapper runs at that tick
    results: list[Any] = []  # live results not handed to the player yet
    lost_reports: list[tuple[str, list]] = []
    hist: deque = deque()  # stale: (tick, clone)
    n: dict[str, Any] = {"place": 0, "upgrade": 0, "bad": None}
    thinks: list[dict] = []
    idle: list[str] = []
    exc: list[str] = []
    lives0 = int(r.lives(b))
    last_issue, next_call, lives_prev = -10**9, 0, lives0

    def submit(rec: dict, a: Any, at: int) -> None:
        sa = r.submit(b, a, at_tick=max(at, int(r.tick)))
        rec["sub"] = int(r.tick)
        by_seq[int(sa.seq)] = rec

    def send_out(rec: dict, t: int) -> None:
        a = rec["a"]
        k = type(a).__name__
        land = t + (LATE_TICKS if sc == "late" and k in R.PANEL_KINDS else R.delay(a))
        if sc in ("lost", "silent") and k == "PlaceTower":
            n["place"] += 1
            if n["place"] % 3 == 1:
                rec["fate"] = "lost"
                if sc == "lost":
                    lost_reports.append((rec["token"], [a]))
                return
        if sc == "refused" and k == "UpgradeTower":
            n["upgrade"] += 1
            if n["upgrade"] % 3 == 1:
                rec["fate"], rec["why"] = "refused", "insufficient_cash"
                due.append((land, lambda: results.append(live_result(
                    a, land, "refused", f"{REFUSED_PREFIX}insufficient_cash: live_paths", "insufficient_cash"))))
                return
        if sc == "failed" and k in ("PlaceTower", "UpgradeTower"):
            n[k] = n.get(k, 0) + 1
            if n[k] % 3 == 1:  # reported failed at its landing, its effect 120 ticks later (no result of its own)
                rec["failed"] = True
                due.append((land, lambda: results.append(live_result(a, land, "failed", "verify failed: live_paths"))))
                due.append((land + FAILED_LATE_TICKS, lambda: submit(rec, a, land + FAILED_LATE_TICKS)))
                return
        if sc == "dropped" and k in R.PANEL_KINDS:
            n["panel"] = n.get("panel", 0) + 1
            if n["panel"] % 3 == 1:
                rec["fate"], rec["why"] = "lost", "dropped"
                at = t + R.DELAY_TICKS
                due.append((at, lambda: results.append(live_result(a, at, "dropped", "dropped: queue full"))))
                return
        if sc in ("cashwait", "permanent") and k == "PlaceTower":
            n.setdefault("held", rec["key"])
            n.setdefault("t0", t)
            if n["held"] == rec["key"] and (sc == "permanent" or t - n["t0"] < CASHWAIT_TICKS):
                why = "insufficient_cash"
                rec["fate"], rec["why"] = "refused", why
                due.append((land, lambda: results.append(live_result(
                    a, land, "refused", f"{REFUSED_PREFIX}{why}: live_paths", why))))
                return
        if sc == "badspot" and k == "PlaceTower" and (n["bad"] is None or n["bad"] == (a.x, a.y)):
            n["bad"] = (a.x, a.y)
            rec["fate"], rec["why"] = "refused", "invalid_placement"
            due.append((land, lambda: results.append(live_result(
                a, land, "refused", f"{REFUSED_PREFIX}invalid_placement: live_paths", "invalid_placement"))))
            return
        if sc == "shift" and k == "PlaceTower":
            sd = r.state.sides[b]
            for dx, dy in ((SHIFT_PX, 0), (-SHIFT_PX, 0), (0, SHIFT_PX), (0, -SHIFT_PX)):
                if legal(sd, gd, str(a.tower), a.x + dx, a.y + dy):
                    rec["shifted"] = (dx, dy)
                    submit(rec, PlaceTower(a.tower, a.x + dx, a.y + dy), land)
                    return
        submit(rec, a, land)

    while not r.over and int(r.round) < 4:
        t = int(r.tick)
        for x in [x for x in due if x[0] <= t]:
            due.remove(x)
            x[1]()
        lives = int(r.lives(b))
        if lives < lives_prev:
            quiet = t - last_issue > 120 and not bot._pending
            cash = float(r.cash(b))
            afford = [w for w in bot.weighing if w.get("kind") == "answer" and w.get("cost") is not None
                      and float(w["cost"]) <= cash and w.get("state") != "taken"]
            if quiet and afford:
                idle.append(f"t{t} lives {lives_prev}->{lives} cash {cash:.0f}, nothing issued for {t - last_issue} "
                            f"ticks; affordable: {[w.get('what') for w in afford][:3]}")
            lives_prev = lives
        if sc == "stale" and (not hist or t >= hist[-1][0] + G.BOT_PERIOD_TICKS):
            hist.append((t, r.clone()))
        while hist and hist[0][0] < t - STALE_TICKS:
            hist.popleft()
        if t >= next_call:
            src = hist[0][1] if sc == "stale" else r
            obs = src.observe(b, vis[b], slots[b].last_observed_tick)
            slots[b].last_observed_tick = int(obs.tick)
            obs = dataclasses.replace(obs, action_results=())
            view.state = src.state
            for tok, acts in lost_reports:  # the loop's _flush_unsent at the next decision
                same = [x for x in recs if x["token"] == tok and x["fate"] != "lost"]
                bot.not_run(tok, acts) if same else bot.not_enacted(tok)
            lost_reports.clear()
            bot.enact_results(results)  # LivePlayer._hand_results
            results.clear()
            th0, tp0, pend = bot.n_thinks, bot.thinks_pending, [repr(x[0]) for x in bot._pending]
            try:
                acts = list(bot.act(obs))
            except Exception as e:  # noqa: BLE001
                exc.append(f"t{t}: {type(e).__name__}: {e}\n{traceback.format_exc()[-800:]}")
                acts = []
            view.state = None
            thought = bot.n_thinks > th0
            if trace and thought and int(r.round) >= 3:
                nx = P.next(bot.steps, src.state, b, gd, bot.dropped)
                op = P.open_steps(bot.steps, src.state, b, bot.dropped)[:1]
                c = P.cost(list(P.actions(bot.steps.all[op[0]], src.state, b, gd)), src.state, b, gd) if op else None
                print(f"   trace t{t} r{int(r.round)} cash {float(src.state.players[b].cash):.0f}: first open "
                      f"{[(i, P.words(bot.steps, i)) for i in op]} its price {c}, plan.next "
                      f"{None if nx is None else nx[0]} | held "
                      f"{not bot._short} ({bot.weighing[0].get('state') if bot.weighing else None}) | pending "
                      f"{len(bot._pending)} | acts {[repr(a) for a in acts if type(a).__name__ not in CLICKS]} | "
                      f"queue {bot.queue[:3]}")
            delay_out = THINK_TICKS if sc == "slow" and thought else 0
            ours = [a for a in acts if type(a).__name__ not in CLICKS]
            if bot.thinks_pending > tp0:
                thinks.append({"tick": t, "pending": pend, "chose": [repr(a) for a in ours]})
            st = r.state
            inflight = [x for x in recs if x["fate"] is None]
            for a in acts:
                if type(a).__name__ in CLICKS:
                    r.submit(b, a, at_tick=t + R.delay(a))
                    continue
                step = bot._of.get(id(a))
                c = P.cost([a], st, b, gd)
                owed = sum(P.cost([x["a"]], st, b, gd) for x in inflight if P.cost([x["a"]], st, b, gd) < math.inf)
                rec = {"a": a, "kind": type(a).__name__, "key": key_of(a, step), "step": step, "issue": t,
                       "ptick": int(obs.tick), "token": token_of(a), "fate": None, "land": None, "why": None,
                       "sub": None, "reserved": c < math.inf and float(st.players[b].cash) - owed < c - 1e-6,
                       "cash": float(st.players[b].cash), "owed": owed, "cost": c}
                recs.append(rec)
                inflight.append(rec)
                last_issue = t
                if delay_out:
                    due.append((t + delay_out, lambda rec=rec, at=t + delay_out: send_out(rec, at)))
                else:
                    send_out(rec, t)
            next_call = t + max(G.BOT_PERIOD_TICKS, delay_out)
        if t >= slots[p].next_decision_tick:
            o = r.observe(p, vis[p], slots[p].last_observed_tick)
            slots[p].last_observed_tick = t
            for a in slots[p].player.act(o) or ():
                r.submit(p, a, at_tick=t)
            slots[p].next_decision_tick = t + 1
        r.step(1)
        for seq, ok, why in r.poll_results():
            rec = by_seq.get(int(seq))
            if rec is None:
                continue
            tk = int(r.tick)
            if ok:
                rec["fate"], rec["land"] = "landed", tk
                if not rec.get("failed"):
                    results.append(live_result(rec["a"], tk, "ok"))
            else:
                rec["fate"], rec["why"] = "refused", why
                results.append(live_result(rec["a"], tk, "refused", f"{REFUSED_PREFIX}{why}: engine", why))
    ms = r.state
    # retries / abandonment
    for i, x in enumerate(recs):
        if x["fate"] in ("lost", "refused"):
            nx = next((y for y in recs[i + 1:] if y["key"] == x["key"]), None)
            x["retry"] = None if nx is None else nx["issue"] - x["issue"]
    doubles, storms, stormy = [], [], set()
    for i, x in enumerate(recs):
        for y in recs[i + 1:]:
            if y["key"] != x["key"]:
                continue
            if x["kind"] in ("PlaceTower", "UpgradeTower") and x["fate"] == "landed" and y["ptick"] < x["land"]:
                # issued again on a view without the first's effect (an eco step's sends repeat by design)
                doubles.append(f"{x['kind']} {x['key']} issued t{x['issue']} and t{y['issue']} (seeing t{y['ptick']}; "
                               f"the first landed t{x['land']}; the second {y['fate']} {y['why'] or ''})")
            break
        # a storm: the same action issued 3 times or more within RETRY_TICKS, none of them landed
        win = [y for y in recs[i:] if y["key"] == x["key"] and y["issue"] - x["issue"] < RETRY_TICKS]
        if len(win) >= 3 and not any(y["fate"] == "landed" for y in win) and x["key"] not in stormy:
            stormy.add(x["key"])
            storms.append(f"{x['key']} issued {len(win)} times t{x['issue']}..t{win[-1]['issue']}, "
                          f"none landed ({x['fate']} {x['why'] or ''})")
    stuck = []
    for x in recs:
        if x["fate"] in ("lost", "refused") and x.get("retry") is None:
            s = x["step"]
            open_ = s is not None and s not in bot.dropped and not P.done(bot.steps, s, ms, b, bot.dropped)
            stuck.append(f"{x['kind']} {x['key']} t{x['issue']} {x['fate']}: never reissued"
                         + ("; its plan step is still open" if open_ else "")
                         + ("; its plan step is dropped" if s is not None and s in bot.dropped else ""))
    towers: dict[str, int] = {}
    for tw in ms.sides[b].towers.values():
        towers[tw.type_name] = towers.get(tw.type_name, 0) + 1
    return {"sc": sc, "tick": int(ms.tick), "round": int(r.round), "lives": int(ms.players[b].lives),
            "lives0": lives0, "cash": round(float(ms.players[b].cash)), "income": round(float(ms.players[b].income)),
            "economy": round(R.economy_of(ms, b, gd)), "towers": towers, "recs": recs, "doubles": doubles,
            "storms": storms, "stuck": stuck, "reserved": [x for x in recs if x["reserved"]], "thinks": thinks,
            "idle": idle, "exc": exc, "dropped": sorted(bot.dropped), "notes": list(bot.notes),
            "n_thinks": bot.n_thinks, "thinks_pending": bot.thinks_pending}


def show(res: dict[str, Any]) -> None:
    recs = res["recs"]
    cnt = lambda f: sum(x["fate"] == f for x in recs)  # noqa: E731
    retried = sum(x.get("retry") is not None for x in recs)
    print(f"== {res['sc']}: round {res['round']} t{res['tick']} lives {res['lives']}/{res['lives0']} cash "
          f"{res['cash']} income {res['income']} economy {res['economy']} towers {res['towers']}")
    print(f"   issued {len(recs)} landed {cnt('landed')} refused {cnt('refused')} lost {cnt('lost')} "
          f"unresolved {cnt(None)} retried {retried} not reissued {len(res['stuck'])} | thinks {res['n_thinks']} "
          f"with pending {res['thinks_pending']} | dropped steps {res['dropped']}")
    for x in recs:
        extra = (f" shifted {x['shifted']}" if x.get("shifted") else "") + (" (reported failed)" if x.get("failed")
                                                                            else "")
        land = f" landed t{x['land']} (+{x['land'] - x['issue']})" if x["land"] is not None else ""
        retry = f" retried +{x['retry']}" if x.get("retry") is not None else ""
        res_ = " RESERVED-CASH" if x["reserved"] else ""
        print(f"   t{x['issue']} (sees t{x['ptick']}) {x['kind']} {x['key']} -> {x['fate']}"
              f"{' ' + x['why'] if x['why'] else ''}{land}{retry}{extra}{res_}")
    for name in ("doubles", "storms", "stuck", "idle", "exc"):
        for line in res[name]:
            print(f"   {name.upper()}: {line}")
    for x in res["reserved"]:
        print(f"   RESERVED: t{x['issue']} {x['kind']} {x['key']} cost {x['cost']:.0f} cash {x['cash']:.0f} "
              f"in flight {x['owed']:.0f}")
    for th in res["thinks"]:
        print(f"   think t{th['tick']} with pending {th['pending']}: chose {th['chose']}")
    for note in res["notes"]:
        print(f"   note: {note}")


def main(argv: list[str] | None = None) -> int:
    from ladder_lib.game import survival_fids

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scenarios", nargs="*", default=list(SCENARIOS))
    ap.add_argument("--fid", default=None)
    ap.add_argument("--trace", action="store_true", help="from round 3: the first open plan item at each think")
    a = ap.parse_args(argv)
    fid = a.fid or survival_fids(["snowy_castle"])[0]
    print(f"seat {fid}")
    for sc in a.scenarios:
        if sc not in SCENARIOS:
            raise SystemExit(f"unknown scenario {sc!r} (one of {SCENARIOS})")
        try:
            show(play(fid, sc, a.trace))
        except Exception as e:  # noqa: BLE001
            print(f"== {sc}: CRASH {type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
