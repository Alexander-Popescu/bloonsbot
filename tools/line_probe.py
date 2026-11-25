"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of fixed plans on map sides, round 1 (the
horizon: round 3's end): (P2) [farm at (20,20), farm 1/0, farm 2/0, eco to 270] [Apprentice at (182,148) by
round 2]; (P2e) [farm at (20,20), farm 1/0, farm 2/0, farm at (116,148), eco to 260] [Apprentice at (182,148) by
round 2]; (os11) that with the Apprentice by round 3; (os13) [farm at (20,20), eco to 260, farm 1/0, farm at
(116,148), its 1/0, eco to 280] [Apprentice at (182,148) by round 3]; (os14) [farm at (20,20), eco to 270, farm 1/0,
farm at (116,148), its 1/0, eco to 280] [Apprentice at (164,196), its 0/1 by round 2]; (os9) [farm at (116,148),
farm at (220,292), farm at (20,20), farm 1/0, eco to 260] []. ``--shape``: only the plan ``plan_vs_pros.shape``
builds for the side (S1, the Apprentice spot ``--apprentice``); ``--shape both``: S1 and the fixed plans. Each
printed with the side's spot table, its three games, his purchases and sends in them; the map sides run ``--procs``
at a time (one process each). Then per side one table row and the flags: an exception, a round at the fail-safe
(``spot_facts.recorded_rounds``), a round more than 15% from the map's recorded median (all records of the map), his
lives lost, a rush budget under $800 or over $2,500, our side dead, a value over 8 s. ``--profile``: cProfile of the
valuations and the ticks every Rollout steps per plan; ``--dump``: per side and plan the value, forks and games as
JSON (no times). ``--rush B``: on the first map side, P2's round-3 rushes of budget B (:func:`rush`).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/line_probe.py [--map M ...] [--side S ...]
        [--shape [both] --apprentice measured|first] [--procs 3] [--profile] [--dump FILE] [--rush B]

Without ``--map``: every map of the ladder seats; without ``--side``: both; a side with no recorded seat
(``plan_vs_pros.seats``) is skipped.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import statistics
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def rush(g, plan, budget) -> int:
    """``plan``'s value-game board at round 3's start (he the eco peer before it), then rushes of ``budget`` paid
    on top of his cash, his reaction and ours on (``Game.value``'s rush games): (a) the test's chooser
    (``Game.rush``); (b) RedGroup1, as many as the budget pays, each when the queue takes it; (c) (b) with 5
    RedGroup1 sent 300 ticks before round 3's start (the queue full at the round's start). Per rush: sends taken,
    dollars landed, our lives lost from round 3's start to the end."""
    from bloonsim.decision_core import plan as P
    from bloonsim.match.actions import SendBloons

    from ladder_lib.search import HIM, ME

    r = g.play(g.start.clone(), 2, plan, True)
    base = g.play(r.clone(), 3, plan, True)
    pre = g.fwd(r, int(base.tick) - P.clock(base.state)[1] - 300 - int(r.tick), steps=plan,
                rival=(P.Plan(g.eco_step(r, HIM), ()), True))  # 300 ticks before round 3's start
    start, ticks = int(base.tick) - P.clock(base.state)[1], g.peers[3]["ticks"]
    red = SendBloons("RedGroup1")

    def play(b, sched, early=0):
        b = b.clone()
        g.fund(b, HIM, budget)
        for _ in range(early):
            b.submit(HIM, red)
        if early:
            b = g.play(b, 3, plan, True)
        lives = int(b.lives(ME))
        g.send(b, sched)
        kl = dict(steps=plan, rival=(P.Plan(), True))
        b = g.go(b, 4, kl, start + ticks - 60)
        while not b.over and (b.sent_alive(ME) or b.queue_len(ME) or b.inflight_sends(HIM)):
            b = g.fwd(b, 60, **kl)
        took = [x for x in b.state.action_results if int(x.player) == HIM and x.accepted
                and type(x.action).__name__ == "SendBloons" and int(x.tick) >= start - 300]
        return len(took), sum(float(x.info.get("cost", 0)) for x in took), lives - int(b.lives(ME))

    said, sched = g.rush(base, budget)
    n = int(budget // 25)
    for name, b, sc, early in (("chooser " + said.split(" (")[0], base, sched, 0),
                               (f"{n}x RedGroup1 from the round's start", base,
                                g.queue(base, [(0, red)] * n, ticks, start, HIM), 0),
                               (f"5x RedGroup1 300 ticks before + {n - 5}x RedGroup1", pre,
                                None, 5)):
        if sc is None:
            mid = g.play(b.clone(), 3, plan, True)
            sc = g.queue(mid, [(0, red)] * (n - 5), ticks, start, HIM)
        took, dollars, lost = play(b, sc, early)
        print(f"{name}: scheduled {len(sc) + early}, taken {took}, ${dollars:,.0f} landed, our lives lost {lost}",
              flush=True)
    return 0


def fixed(g) -> dict:
    from bloonsim.decision_core.plan import Plan, Step

    farm, app = "BananaFarm", "MonkeyApprentice"
    eco = (Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
           Step("upgrade", farm, (20.0, 20.0), 0, 2), Step("eco", what=g.eco_set, income=270.0))
    win = (*eco[:3], Step("buy", farm, (116.0, 148.0)), Step("eco", what=g.eco_set, income=260.0))
    plans = {}
    for name, e, rnd in (("P2", eco, 2), ("P2e", win, 2), ("os11", win, 3)):
        plans[name] = Plan(e, (Step("buy", app, (182.0, 148.0), round=rnd),))
    plans["os13"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", what=g.eco_set, income=260.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", what=g.eco_set, income=280.0)),
                         (Step("buy", app, (182.0, 148.0), round=3),))
    plans["os14"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", what=g.eco_set, income=270.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", what=g.eco_set, income=280.0)),
                         (Step("buy", app, (164.0, 196.0)), Step("upgrade", app, (164.0, 196.0), 1, 1, round=2)))
    plans["os15"] = Plan((*plans["os14"].economy[:-1], Step("eco", what=g.eco_set, income=300.0)),
                         plans["os14"].defence)
    plans["os9"] = Plan((Step("buy", farm, (116.0, 148.0)), Step("buy", farm, (220.0, 292.0)),
                         Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                         Step("eco", what=g.eco_set, income=260.0)))
    return plans


def game(mp: str, side: str):
    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    with contextlib.redirect_stdout(io.StringIO()):
        g = S.Game(mp, side, 1, LadderParams())
        g.setup()
    return g


def task(job: tuple) -> dict:
    """One map side: its plans' values, (name, value, plan words, seconds, forks, games) each, or the exception."""
    from bloonsim.decision_core import react as R

    import plan_vs_pros as PV
    from ladder_lib import search as S

    mp, side, shape, where, profile = job
    out = {"map": mp, "side": side, "plans": []}
    try:
        t0 = time.perf_counter()
        g = game(mp, side)
        out["spots"] = "; ".join(f"{t} " + " ".join(f"{s[0]:.0f},{s[1]:.0f}" for s in v)
                                 for t, v in g.src.spots.items())
        plans = {f"S1-{where}": PV.shape(mp, side, 1, where, {})} if shape else fixed(g)
        if shape == "both":
            plans.update(fixed(g))
        out["setup_s"] = round(time.perf_counter() - t0, 1)
        prof = ticks = None
        if profile:
            import cProfile

            from bloonsim.fast.rollout import Rollout

            prof, ticks, step = cProfile.Profile(), [0], Rollout.step

            def counted(self, n=1, **kw):  # the ticks every Rollout steps
                done = step(self, n, **kw)
                ticks[0] += done
                return done

            Rollout.step = counted
        for name, p in plans.items():
            t, n, n0 = time.perf_counter(), R.FORKS[0], ticks[0] if ticks else 0
            if prof:
                prof.enable()
            v, games = g.value(p)
            if prof:
                prof.disable()
            out["plans"].append((name, v, S.words(p), round(time.perf_counter() - t, 1), R.FORKS[0] - n, games))
            if ticks:
                out.setdefault("ticks", []).append((name, ticks[0] - n0))
        if prof:
            import pstats

            for key in ("cumulative", "tottime"):
                s = io.StringIO()
                pstats.Stats(prof, stream=s).sort_stats(key).print_stats(25)
                out.setdefault("profile", []).append(s.getvalue())
    except Exception:  # noqa: BLE001 - reported per side
        out["error"] = traceback.format_exc()
    return out


_SHARE: dict = {}


def trace(job: tuple) -> tuple:
    """``--share``: plan ``i`` of the search's enumerated list on its map side valued with every ``Game.fwd`` call
    (the value games' 60-tick steps, the saver's included) recorded: (the engine state hash at the call's start,
    the hash of the plan's steps not done on that state (economy, defence), the ticks every Rollout stepped in the
    call, forks included); (i, value, forks, calls, the ticks stepped in all)."""
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast.rollout import Rollout

    from ladder_lib import search as S

    mp, side, i = job
    if not _SHARE:
        g = game(mp, side)
        _SHARE["g"], _SHARE["plans"], _SHARE["ticks"] = g, [*S.candidates(g), g.prev], [0]
        step = Rollout.step

        def counted(self, n=1, **kw):
            done = step(self, n, **kw)
            _SHARE["ticks"][0] += done
            return done

        Rollout.step = counted
        fwd = S.Game.fwd

        def fwd_traced(self, r, ticks, **kw):
            st, pl = r.state, kw.get("steps") or P.Plan()
            rest = tuple(tuple(repr(pl.all[j]) for j in range(a, b) if not P.done(pl, j, st, S.ME))
                         for a, b in ((0, len(pl.economy)), (len(pl.economy), len(pl.all))))
            t0, h = _SHARE["ticks"][0], int(r.state_hash())
            out = fwd(self, r, ticks, **kw)
            _SHARE["calls"].append((h, rest, _SHARE["ticks"][0] - t0))
            return out

        S.Game.fwd = fwd_traced
    g, plan = _SHARE["g"], _SHARE["plans"][i]
    _SHARE["calls"], t0, n = [], _SHARE["ticks"][0], R.FORKS[0]
    v, _games = g.value(plan)
    return i, v, R.FORKS[0] - n, _SHARE["calls"], _SHARE["ticks"][0] - t0


def share(mp: str, side: str, n: int, procs: int) -> int:
    """``--share N``: the first ``N`` plans the search values on the map side (``search.candidates`` and the
    previous result, in the search's order), each traced (:func:`trace`); per plan, against the plans before it:
    the first call whose key is new, as a share of the plan's stepped ticks, and the ticks of the calls whose key
    was seen (a cache at the calls' starts would skip them), for two keys: (state hash) alone (an upper bound:
    a cache must also know the plan's later reads agree) and (state hash, the plan's steps not done)."""
    import multiprocessing

    from ladder_lib import search as S

    t0 = time.perf_counter()
    with multiprocessing.get_context("spawn").Pool(procs) as ex:
        n = min(n, len([*S.candidates(game(mp, side)), 0]))
        res = sorted(ex.imap_unordered(trace, [(mp, side, i) for i in range(n)]))
    print(f"{n} plans traced in {time.perf_counter() - t0:.0f} s", flush=True)
    for name, key in (("state", lambda c: c[0]), ("state + open steps", lambda c: (c[0], c[1]))):
        seen, firsts, saved, total, dup = set(), [], 0, 0, 0
        for _i, _v, _f, calls, ticks in res:
            ks = [key(c) for c in calls]
            new = next((j for j, k in enumerate(ks) if k not in seen), None)
            firsts.append(1.0 if new is None else sum(c[2] for c in calls[:new]) / max(1, ticks))
            saved += sum(c[2] for c, k in zip(calls, ks) if k in seen)
            total += ticks
            dup += new is None
            seen.update(ks)
        q = statistics.quantiles(firsts, n=10) if len(firsts) > 1 else firsts
        print(f"key {name}: saved {saved:,} of {total:,} ticks ({saved / max(1, total):.1%}); plans whose every call "
              f"was seen: {dup} of {len(res)}; the first new call at (share of the plan's ticks) deciles "
              + " ".join(f"{x:.2f}" for x in q) + f", mean {statistics.mean(firsts):.2f}", flush=True)
    return 0


def flags(res: dict, med: dict, fail: dict) -> list[str]:
    out = [f"exception: {res['error'].strip().splitlines()[-1]}"] if res.get("error") else []
    for name, _v, _w, secs, _f, games in res["plans"]:
        if secs > 8:
            out.append(f"{name}: value {secs} s")
        for i, x in enumerate(games):
            tag = f"{name} {x['name']}"
            for r, n in enumerate(x["rounds"], 1):
                if i and r < len(x["rounds"]):  # the rounds before the last are the games' common start
                    continue
                tag = f"{name} {x['name'] if r == len(x['rounds']) else 'every game'}"
                if n >= fail[r] - 1:
                    out.append(f"{tag}: r{r} {n} ticks at the fail-safe {fail[r]}")
                if med.get(r) and abs(n - med[r]) > 0.15 * med[r]:
                    out.append(f"{tag}: r{r} {n} ticks vs the recorded median {med[r]:.0f} "
                               f"({(n - med[r]) / med[r]:+.0%})")
            if x["his_lost"]:
                out.append(f"{tag}: he lost {x['his_lost']} lives")
            m = re.search(r"budget (\d+)", x["rush"] or "")
            if m and not 800 <= int(m.group(1)) <= 2500:
                out.append(f"{tag}: rush budget ${m.group(1)}")
            if x["dead"]:
                out.append(f"{tag}: our side dead at t{x['tick']}")
    return out


def main() -> int:
    import multiprocessing

    from bloonsim.league import pool as P

    import plan_vs_pros as PV
    import spot_facts as SF

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", nargs="*", default=None, help="default: every map of the ladder seats")
    ap.add_argument("--side", nargs="*", default=["left", "right"], choices=("left", "right"))
    ap.add_argument("--shape", nargs="?", const="only", default=None, choices=("only", "both"),
                    help="the S1 plan of plan_vs_pros.shape (only; both: and the fixed plans)")
    ap.add_argument("--apprentice", default="measured", choices=("measured", "first"))
    ap.add_argument("--profile", action="store_true", help="cProfile of the valuations, the ticks stepped per plan")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--dump", default=None, help="per side and plan the value, forks and games as JSON (no times)")
    ap.add_argument("--rush", type=float, default=0.0, help="P2's round-3 rushes of this budget (rush())")
    ap.add_argument("--share", type=int, default=0, help="the first N plans the search values: shared work (share())")
    a = ap.parse_args()
    maps = a.map or sorted({str(s["map"]) for s in P.ladder_seats(P.load_pool())})
    if a.share:
        return share(maps[0], a.side[0], a.share, a.procs)
    if a.rush:
        g = game(maps[0], a.side[0])
        return rush(g, fixed(g)["P2"], a.rush)
    dump = []
    jobs = [(m, s, a.shape, a.apprentice, a.profile) for m in maps for s in a.side if PV.seats(m, s)]
    by, _nrec, fail = SF.recorded_rounds()
    print(f"{len(jobs)} map sides: " + " ".join(f"{m}:{s}" for m, s, *_ in jobs), flush=True)
    rows = ["| map side | plan | value | s | forks | game: rounds (median) | his buys | his lost | saver | rush "
            "| our lost |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    flagged = []
    with multiprocessing.get_context("spawn").Pool(a.procs) as ex:
        for res in ex.imap(task, jobs):
            mp, side = res["map"], res["side"]
            med = {r: statistics.median(v[0]) for r, v in by[mp].items() if v[0]}
            print(f"\n## {mp} {side} (setup {res.get('setup_s', '-')} s)\nspot table: {res.get('spots', '-')}",
                  flush=True)
            if res.get("error"):
                print(res["error"], flush=True)
                rows.append(f"| {mp} {side} | - | ERROR | - | - | - | - | - | - | - | - |")
            for name, v, words, secs, forks, games in res["plans"]:
                dump.append({"side": f"{mp} {side}", "plan": name, "value": v, "forks": forks, "games": games})
                print(f"({name}) {v:.0f} {words}; {secs} s, {forks} forks", flush=True)
                for x in games:
                    print(f"    {x['name']} {x['rush']}: rounds {x['rounds']}, {x['lost']} lost, lives at round ends "
                          f"{x['lives']}, eco mean {x['eco']} (first {x['eco_first']}, last {x['eco_last']}), "
                          f"{x['terms']}, bought {x['bought']}\n      he: bought {x['his_bought']}, sends {x['his']} "
                          f"at {x['his_sends']}, lives lost {x['his_lost']}; the saver {x['saver']}", flush=True)
                rush_w = "; ".join(f"{x['name']}: {(x['rush'] or '-').split('; candidates')[0]})" for x in games[1:])
                rows.append(f"| {mp} {side} | {name} | {v:.0f} | {secs} | {forks} | "
                            + "; ".join(f"{x['name']} {x['rounds']}" for x in games)
                            + f" ({', '.join(f'{med.get(r, 0):.0f}' for r in (1, 2, 3))}) | "
                            + "; ".join(f"{x['name']}: {', '.join(x['his_bought']) or '-'}" for x in games)
                            + f" | {'/'.join(str(x['his_lost']) for x in games)} | {games[0]['saver']} | {rush_w} | "
                            + "/".join(str(x["lost"]) for x in games) + " |")
            for name, n in res.get("ticks") or ():
                ends = [x["tick"] for p in res["plans"] if p[0] == name for x in p[5]]
                print(f"({name}) ticks stepped {n:,}; the three games' ends {ends}; ratio {n / max(ends):.1f}",
                      flush=True)
            for s in res.get("profile") or ():
                print(s, flush=True)
            fl = flags(res, med, fail)
            flagged += [f"{mp} {side}: {f}" for f in fl]
            print("flags: " + ("; ".join(fl) or "none"), flush=True)
    if a.dump:
        import json

        Path(a.dump).write_text(json.dumps(dump, indent=1, default=str), encoding="utf-8")
    print("\n" + "\n".join(rows))
    print("\n## Flags\n\n" + ("\n".join(f"- {f}" for f in flagged) or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
