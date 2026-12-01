"""Temporary diagnostic script for visible-wealth pushes P2/P3/P6/P7."""
from __future__ import annotations

import multiprocessing as mp
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import fast_eval as FE


def run_diag(job: dict[str, Any]) -> dict[str, Any]:
    from bloonsim.decision_core import react as R
    from league_lib import arena as A
    import ladder_lib.game as LG
    from ladder_lib.search import arena as get_arena

    push_round = int(job["push_round"])
    grant_round = int(job["grant_round"])
    events: list[str] = []

    class DiagDriver(LG.Driver):
        def to_round(self, target: int) -> bool:
            ok = super().to_round(target)
            a = next((i for i, s in enumerate(self.slots) if getattr(s.player, "who", None) == "a"), 0)
            if ok and target == grant_round:
                from bloonsim.match.sends import quote as send_quote

                ms = self.r.r.state
                gd = getattr(self.r.r, "gd", None) or get_arena()[0]
                grant = sum(
                    int(it.get("n", 1))
                    * float(
                        send_quote(
                            ms,
                            gd,
                            1 - a,
                            str(it["send"]),
                            bool(it.get("camo")),
                            bool(it.get("regrow")),
                            round=push_round,
                        ).cost
                    )
                    for it in job["opp"]["sends"]
                )
                ms.players[1 - a].cash = float(ms.players[1 - a].cash) + float(grant)
                self.r.r.invalidate()
                snap = LG.snapshot(ms, a, gd)
                events.append(
                    f"GRANT r{target} t{ms.tick}: grant={grant:.0f} my_cash={snap['cash']:.0f} "
                    f"eco={snap['income']:.0f} farms={snap['farms']} sell={snap['sell_total']:.0f} "
                    f"towers={[(t[0][:4], t[1], t[2]) for t in snap['towers']]}"
                )
            if ok and target == push_round:
                ms = self.r.r.state
                gd = getattr(self.r.r, "gd", None) or get_arena()[0]
                snap = LG.snapshot(ms, a, gd)
                sp = self.slots[1 - a].player.player
                sp.i = len(sp.spec["build"])
                events.append(
                    f"PUSH_START r{target} t{ms.tick}: my_cash={snap['cash']:.0f} "
                    f"eco={snap['income']:.0f} farms={snap['farms']} sell={snap['sell_total']:.0f} "
                    f"lives={snap['lives']} towers={[(t[0][:4], t[1], t[2]) for t in snap['towers']]}"
                )
                # Hook PlanPlayer._show / _think to log decisions during push
                pl = self.slots[a].player.player
                orig_think = pl._think

                def logged_think(st, me, tick):
                    acts = orig_think(st, me, tick)
                    if acts or any(r.get("lost", 0) > 0 for r in pl.weighing[:1]):
                        w0 = pl.weighing[0] if pl.weighing else {}
                        taken = [r for r in pl.weighing if r.get("state") == "taken"]
                        bundles = [r for r in pl.weighing if "bundle:" in str(r.get("what", "")) or "no bundle" in str(r.get("what", ""))]
                        pwrs = [f"{p.power.split('_')[-1]}:{p.uses}/{p.max_uses}" for p in st.players[me].powers]
                        events.append(
                            f"  THINK t{tick} r{st.round.current} lives={st.players[me].lives} "
                            f"cash={st.players[me].cash:.0f} pwrs={pwrs} base_lost={w0.get('lost')}({w0.get('his')}) "
                            f"acts={[type(x).__name__ + ':' + str(getattr(x, 'tower', getattr(x, 'tower_id', getattr(x, 'power', '')))) + ('' if not hasattr(x, 'path') else '/' + str(x.path)) for x in acts]}"
                        )
                        for b in bundles[:10]:
                            events.append(f"    B: {b.get('what')} -> lost={b.get('lost')}({b.get('his')}) state={b.get('state')} cost={b.get('cost')} sells={b.get('sells')}")
                        if not bundles and taken:
                            events.append(f"    TAKEN: {taken[-1].get('what')} (rows={len(pl.weighing)})")
                    return acts

                pl._think = logged_think
            return ok

    keep_drv, LG.Driver = LG.Driver, DiagDriver
    try:
        res = A.play(dict(A.BOT), job["opp"], job["map"], int(job["seed"]), int(job["opp"].get("max_round") or 30))
    finally:
        LG.Driver = keep_drv
    why = res.get("why")
    winner = res.get("winner")
    result = ("win" if winner == 0 else "loss") if why == "death" and winner in (0, 1) else "draw"
    return {
        "id": job["id"],
        "result": result,
        "why": why,
        "round": res.get("round"),
        "lives": res.get("lives"),
        "events": events,
    }


def main() -> None:
    targets = set(sys.argv[1:]) if len(sys.argv) > 1 else {"push_vis|P2|game|0"}
    print(f"Building jobs for {targets}...", flush=True)
    jobs = [j for j in FE.build_jobs("triage") if j["id"] in targets]
    print(f"Found {len(jobs)} jobs", flush=True)
    for j in jobs:
        print(f"Starting {j['id']}...", flush=True)
        r = run_diag(j)
        print(f"=== {r['id']} -> {r['result']} ({r['why']}) r{r['round']} lives={r['lives']} ===", flush=True)
        for e in r["events"]:
            print(e, flush=True)


if __name__ == "__main__":
    main()
