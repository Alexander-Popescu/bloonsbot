"""Fast diagnostic trace for visible-wealth push probes."""
from __future__ import annotations

import argparse
import multiprocessing as mp
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def trace_one(arg: tuple[str, str, bool, bool]) -> str:
    push_name, map_name, verbose, live_print = arg
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.match.sends import quote as send_quote
    from league_lib import arena as A
    import ladder_lib.game as LG
    from ladder_lib.search import arena as get_arena
    from net import push_specs

    ps, _ = push_specs()
    opp = next(p for p in ps if p["name"] == push_name)
    pr_round = int(opp["push_round"])
    gr_round = max(1, pr_round - 2)
    lines: list[str] = []

    def emit(msg: str) -> None:
        lines.append(msg)
        if live_print:
            print(msg, flush=True)

    emit(f"=== {push_name} on {map_name} (grant R{gr_round}, push R{pr_round}) ===")
    gd_cached = get_arena()[0]
    t_start = time.time()

    class DiagDriver(LG.Driver):
        def to_round(self, target: int) -> bool:
            ok = super().to_round(target)
            a = next((i for i, s in enumerate(self.slots) if getattr(s.player, "who", None) == "a"), 0)
            ms = self.r.r.state
            gd = getattr(self.r.r, "gd", None) or gd_cached
            if ok and target == gr_round:
                grant = sum(
                    int(it.get("n", 1))
                    * float(
                        send_quote(
                            ms, gd, 1 - a, str(it["send"]),
                            bool(it.get("camo")), bool(it.get("regrow")),
                            round=pr_round,
                        ).cost
                    )
                    for it in opp["sends"]
                )
                ms.players[1 - a].cash = float(ms.players[1 - a].cash) + float(grant)
                self.r.r.invalidate()
                if verbose:
                    emit(f"  [R{target} +{time.time()-t_start:.1f}s] GRANTED ${grant:,.0f} -> opp cash=${ms.players[1-a].cash:,.0f}")
            if ok and target == pr_round:
                sp = self.slots[1 - a].player.player
                sp.i = len(sp.spec["build"])
            if ok and verbose and (target >= max(1, gr_round - 1) or target % 5 == 0):
                pl = self.slots[a].player.player
                snap = LG.snapshot(ms, a, gd)
                tws = [f"{t[0][:4]}({t[1]}/{t[2]})" for t in snap["towers"]]
                res_val, prom = getattr(pl, "_reserve", (None, {}))[1].get("last", (None, None)) if getattr(pl, "_reserve", None) else (None, None)
                emit(
                    f"  [R{target:2d} t={ms.tick:5d} +{time.time()-t_start:.1f}s] lives={ms.players[a].lives}/{ms.players[1-a].lives} "
                    f"cash=${ms.players[a].cash:,.0f} eco={ms.players[a].income:.0f} "
                    f"opp=${ms.players[1-a].cash:,.0f} res={res_val} prom={None if prom is None else ([repr(x) for x in prom[0]], round(prom[1],0))} "
                    f"eco_w={getattr(pl, 'economy_words', '')} tw={tws}"
                )
                if target in (gr_round, gr_round + 1, pr_round):
                    _, th0 = R._threats(ms, a, gd, 0, P.DEFAULT)
                    top0 = [(c[0], round(c[1]), round(c[2])) for c in sorted(th0, key=lambda x: -x[1])[:4]]
                    him = 1 - a
                    money = float(ms.players[him].cash) + P.DEFAULT.KILL_FARM_SHARE * sum(v for _, v, _ in R._farm_sales(ms, him, gd))
                    th_pr = R.rushes(ms, him, gd, money, P.DEFAULT, rnd=pr_round)
                    top_pr = [(c[0], round(c[1]), round(c[2])) for c in sorted(th_pr, key=lambda x: -x[1])[:6]]
                    emit(f"      threats(now R{target}): {top0}")
                    emit(f"      rushes(R{pr_round}, ${money:,.0f}): {top_pr}")
            return ok

    keep, LG.Driver = LG.Driver, DiagDriver
    t0 = time.time()
    try:
        res = A.play(dict(A.BOT), opp, map_name, 0, int(opp.get("max_round") or 30))
    finally:
        LG.Driver = keep
    dt = time.time() - t0
    slow = (res.get("time") or {}).get("slowest_think_s")
    emit(
        f"  RESULT: winner={res.get('winner')} why={res.get('why')} r={res.get('round')} "
        f"lives={res.get('lives')} wall={dt:.1f}s slow={slow}"
    )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pushes", default="P2,P6")
    ap.add_argument("--maps", default="game,interchange")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--serial", action="store_true")
    a = ap.parse_args()
    jobs = [(p, m, not a.quiet, a.serial) for p in a.pushes.split(",") for m in a.maps.split(",")]
    t0 = time.time()
    if a.serial or a.workers <= 1:
        for j in jobs:
            trace_one(j)
    else:
        with mp.get_context("spawn").Pool(min(a.workers, len(jobs))) as pool:
            for out in pool.imap_unordered(trace_one, jobs):
                print(out, flush=True)
    print(f"TOTAL WALL: {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
