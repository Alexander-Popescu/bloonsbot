"""Fast Qualia-integrated benchmark for bloonsBot decision core evaluation.

Runs either a high-signal ~60-120s ``triage`` suite (36 games: 12 hardest recorded human seats,
8 real-loadout opponents, and 16 visible-wealth push stress tests across 4 maps) or the ``full``
suite (149 main games + 64 visible-wealth pushes + 64 legacy pushes) using up to 14 local CPU workers.

Computes aligned metrics:
- ``survival_win_score``: ``main_wins - 5.0 * main_losses - 1.5 * push_deaths_vis``
- ``main_wins``, ``main_losses``, ``main_draws``
- ``push_deaths_vis`` (cash granted 2 rounds before ``push_round`` so readiness can actually react)
- ``push_deaths_legacy`` (in ``full`` mode)
- ``r10_total_money_6s``, ``r15_total_money_6s``: eco income + Banana Farm output normalized to $/6s
- ``r15_eco``, ``r15_farms``, ``p95_slowest_think_s``, ``wall_s``

With ``--task-id T-...``, writes one row directly to ``qualia.table(table_name)`` and binds all
declared required outputs for that task.

Usage:
    PYTHONHASHSEED=0 python3 tools/venv_run.py "<worktree>" tools/fast_eval.py --mode triage --workers 14 \\
        --approach "Baseline main" --layer 0 --task-id T-...
"""

from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing as mp
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

#: Historically failing or tough human seats prioritized for the fast triage suite
HARD_SEATS = (
    "DUDODGU/0",
    "DUEKWVA/0",
    "DUDOFVR/0",
    "DVVHYXB/0",
    "DUEKFFT/1",
    "DUDOLAP/0",
    "DUEKFRG/1",
    "DUEKKBG/1",
    "DUEKHHY/0",
    "DUDOCEM/0",
)

#: Diverse 4-map subset for fast push triage (2 farm-rich, 2 farm-tight / short)
TRIAGE_PUSH_MAPS = ("game", "in_ruins", "sprinkler", "interchange")
#: 4 push tiers covering R13 regrow Rainbows (P2), R13 camo Rainbows (P3), R22 3x BFB (P6), R24 ZOMG (P7)
TRIAGE_PUSH_NAMES = ("P2", "P3", "P6", "P7")

TEST_ROUNDS = (10, 15, 20)
CUT_S = 180
LONG_CUT_S = 300


def _git_info(root: Path) -> tuple[str, str]:
    try:
        commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], text=True).strip()
        branch = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"], text=True).strip()
        return branch, commit
    except Exception:
        return "unknown", "unknown"


def _total_money_6s(snap: dict[str, Any], rnd: int, gd: Any) -> tuple[float, float, int]:
    from bloonsim.decision_core import plan as P
    from bloonsim.economy.ledger import farm_rate, round_ticks

    eco = float(snap["income"])
    farms = [(str(t[0]), int(t[1]), int(t[2])) for t in snap["towers"] if t[0] == "BananaFarm"]
    if not farms:
        return eco, eco, 0
    rt = max(60.0, float(round_ticks(gd, max(1, int(rnd)))))
    bananas_per_6s = P.DEFAULT.FARM_COLLECT * float(farm_rate(gd, farms)) * (360.0 / rt)
    return eco + bananas_per_6s, eco, len(farms)


def _run_one(job: dict[str, Any]) -> dict[str, Any]:
    """Run one deterministic match with optional visible-wealth or legacy push cash grant."""
    from bloonsim.decision_core import plan as P
    from bloonsim.match.actions import SendBloons
    from league_lib import arena as A
    import ladder_lib.game as LG
    from ladder_lib.search import arena as get_arena

    rec: dict[str, Any] = {"at": {}, "last": None}
    push_round = job.get("push_round")
    grant_round = job.get("grant_round")
    cut_s = int(job.get("cut_s") or CUT_S)
    params_override = job.get("params") or None

    class FastDriver(LG.Driver):
        def to_round(self, target: int) -> bool:
            ok = super().to_round(target)
            a = next((i for i, s in enumerate(self.slots) if getattr(s.player, "who", None) == "a"), 0)
            if ok:
                rec["last"] = (int(target), [int(self.r.r.lives(a)), int(self.r.r.lives(1 - a))])
            if ok and grant_round is not None and target == grant_round:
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
                            round=int(push_round),
                        ).cost
                    )
                    for it in job["opp"]["sends"]
                )
                ms.players[1 - a].cash = float(ms.players[1 - a].cash) + float(grant)
                self.r.r.invalidate()
            if ok and push_round is not None and target == push_round:
                sp = self.slots[1 - a].player.player
                sp.i = len(sp.spec["build"])
            if ok and target in TEST_ROUNDS:
                gd = getattr(self.r.r, "gd", None) or get_arena()[0]
                snap = LG.snapshot(self.r.r.state, a, gd)
                tot6, eco, nf = _total_money_6s(snap, target, gd)
                rec["at"][target] = {
                    "total_6s": round(tot6, 2),
                    "eco": round(eco, 2),
                    "farms": nf,
                    "cash": round(float(snap["cash"]), 1),
                    "sell_total": round(float(snap["sell_total"]), 1),
                }
            return ok

    def on_cut(*_a: Any) -> None:
        rec["cut"] = True
        signal.alarm(1)
        raise TimeoutError(f"cut after {cut_s} s")

    keep_drv, LG.Driver = LG.Driver, FastDriver
    bot_spec = dict(A.BOT)
    if params_override:
        bot_spec["params"] = params_override
    t0 = time.time()
    signal.signal(signal.SIGALRM, on_cut)
    signal.alarm(cut_s)
    try:
        if job["how"] == "seat":
            res = A.seat_game(bot_spec, job["opp"], int(job["seed"]))
        else:
            res = A.play(bot_spec, job["opp"], job["map"], int(job["seed"]), int(job["opp"].get("max_round") or 30))
    except TimeoutError:
        res = {"winner": None, "why": "cut", "lives": None, "seconds": round(time.time() - t0, 1)}
    finally:
        signal.alarm(0)
        LG.Driver = keep_drv

    if rec.get("cut") or any("cut after" in str(e) for e in res.get("errors") or []):
        res = {**res, "winner": None, "why": "cut", "errors": []}
    if res["why"] == "cut" and rec["last"] is not None:
        res = {**res, "round": rec["last"][0], "lives": rec["last"][1]}

    why = res.get("why")
    winner = res.get("winner")
    result = ("win" if winner == 0 else "loss") if why == "death" and winner in (0, 1) else "draw"
    timing = res.get("time") or {}
    slow = (timing.get("slowest_think_s") or [None])[0]
    return {
        "id": job["id"],
        "group": job["group"],
        "result": result,
        "why": why,
        "round": res.get("round"),
        "lives": res.get("lives"),
        "seconds": round(float(res.get("seconds") or (time.time() - t0)), 2),
        "slowest_think_s": None if slow is None else float(slow),
        "errors": (res.get("errors") or [])[:1],
        "at": rec["at"],
    }


def build_jobs(mode: str, params_override: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from net import _check_jobs, gate_maps, push_specs
    from net_lib import ppo
    from net_lib.data import PASSIVE

    gm = gate_maps(False)
    pl = ppo.pools()  # (maps, train_humans, held_humans, real_league, seed_league)
    jobs: list[dict[str, Any]] = []

    if mode == "triage":
        # 1. Hardest recorded human seats (12 seats: up to 10 historically tough seats + held-out seats)
        all_humans = {e["name"]: e for e in (*pl[1], *pl[2])}
        chosen: list[dict[str, Any]] = []
        for nm in HARD_SEATS:
            if nm in all_humans:
                chosen.append(all_humans[nm])
        for e in pl[2]:
            if len(chosen) >= 12:
                break
            if e["name"] not in {x["name"] for x in chosen}:
                chosen.append(e)
        for e in chosen[:12]:
            jobs.append(
                {
                    "id": f"human|{e['name']}|seat|0",
                    "group": "main",
                    "how": "seat",
                    "opp": e,
                    "seed": 0,
                    "cut_s": CUT_S,
                    "params": params_override,
                }
            )
        # 2. 8 real-loadout opponents (pl[4]) on 4 diverse gate maps
        real_opps = pl[4][:8]
        for idx, opp in enumerate(real_opps):
            m = gm[idx % 4]
            jobs.append(
                {
                    "id": f"real|{opp['name']}|{m}|0",
                    "group": "main",
                    "how": "arena",
                    "opp": opp,
                    "map": m,
                    "seed": 0,
                    "cut_s": CUT_S,
                    "params": params_override,
                }
            )
        # 3. 16 visible-wealth push stress tests (4 push tiers x 4 maps, cash granted 2 rounds early)
        ps, _pm = push_specs()
        for p in ps:
            if p["name"] not in TRIAGE_PUSH_NAMES:
                continue
            pr = int(p["push_round"])
            for m in TRIAGE_PUSH_MAPS:
                jobs.append(
                    {
                        "id": f"push_vis|{p['name']}|{m}|0",
                        "group": "push_vis",
                        "how": "arena",
                        "opp": p,
                        "map": m,
                        "seed": 0,
                        "push_round": pr,
                        "grant_round": max(1, pr - 2),
                        "cut_s": LONG_CUT_S,
                        "params": params_override,
                    }
                )
        return jobs

    # Full mode: 149 main games + 64 push_visible + 64 push_legacy
    for j in _check_jobs("", gm[::2]):
        jobs.append(
            {
                "id": f"{j['kind']}|{j['opp'].get('name', '?')}|{j.get('map') or 'seat'}|{j['seed']}",
                "group": "main",
                "how": j["how"],
                "opp": j["opp"],
                "map": j.get("map"),
                "seed": j["seed"],
                "cut_s": CUT_S,
                "params": params_override,
            }
        )
    for m in pl[0][:8]:
        for c in (0, 1):
            jobs.append(
                {
                    "id": f"long|passive|{m}|{c}",
                    "group": "main",
                    "how": "arena",
                    "opp": dict(PASSIVE),
                    "map": m,
                    "seed": c,
                    "cut_s": LONG_CUT_S,
                    "params": params_override,
                }
            )
    for e in pl[1]:
        jobs.append(
            {
                "id": f"humans_train|{e['name']}|seat|0",
                "group": "main",
                "how": "seat",
                "opp": e,
                "seed": 0,
                "cut_s": CUT_S,
                "params": params_override,
            }
        )
    ps, pm = push_specs()
    for p in ps:
        pr = int(p["push_round"])
        for m in pm:
            jobs.append(
                {
                    "id": f"push_vis|{p['name']}|{m}|0",
                    "group": "push_vis",
                    "how": "arena",
                    "opp": p,
                    "map": m,
                    "seed": 0,
                    "push_round": pr,
                    "grant_round": max(1, pr - 2),
                    "cut_s": LONG_CUT_S,
                    "params": params_override,
                }
            )
            jobs.append(
                {
                    "id": f"push_leg|{p['name']}|{m}|0",
                    "group": "push_leg",
                    "how": "arena",
                    "opp": p,
                    "map": m,
                    "seed": 0,
                    "push_round": pr,
                    "grant_round": pr,
                    "cut_s": LONG_CUT_S,
                    "params": params_override,
                }
            )
    return jobs


def summarize(rows: list[dict[str, Any]], wall_s: float) -> dict[str, Any]:
    main_rows = [r for r in rows if r["group"] == "main"]
    vis_rows = [r for r in rows if r["group"] == "push_vis"]
    leg_rows = [r for r in rows if r["group"] == "push_leg"]

    main_wins = sum(r["result"] == "win" for r in main_rows)
    main_losses = sum(r["result"] == "loss" for r in main_rows)
    main_draws = sum(r["result"] == "draw" for r in main_rows)
    push_deaths_vis = sum(r["result"] == "loss" for r in vis_rows)
    push_deaths_leg = sum(r["result"] == "loss" for r in leg_rows) if leg_rows else None

    r10_vals = [r["at"][10]["total_6s"] for r in rows if 10 in r["at"]]
    r15_vals = [r["at"][15]["total_6s"] for r in rows if 15 in r["at"]]
    r15_ecos = [r["at"][15]["eco"] for r in rows if 15 in r["at"]]
    r15_farms = [r["at"][15]["farms"] for r in rows if 15 in r["at"]]
    thinks = [r["slowest_think_s"] for r in rows if r["slowest_think_s"] is not None]

    r10_tot = float(np.mean(r10_vals)) if r10_vals else 0.0
    r15_tot = float(np.mean(r15_vals)) if r15_vals else 0.0
    r15_eco = float(np.mean(r15_ecos)) if r15_ecos else 0.0
    r15_frm = float(np.mean(r15_farms)) if r15_farms else 0.0
    p95_think = float(np.percentile(thinks, 95)) if thinks else 0.0

    # Composite objective: reward wins, strongly penalize real losses and visible-push deaths
    score = float(main_wins) - 5.0 * float(main_losses) - 1.5 * float(push_deaths_vis)

    out: dict[str, Any] = {
        "survival_win_score": round(score, 3),
        "main_wins": float(main_wins),
        "main_losses": float(main_losses),
        "main_draws": float(main_draws),
        "push_deaths_vis": float(push_deaths_vis),
        "r10_total_money_6s": round(r10_tot, 2),
        "r15_total_money_6s": round(r15_tot, 2),
        "r15_eco": round(r15_eco, 2),
        "r15_farms": round(r15_frm, 2),
        "p95_slowest_think_s": round(p95_think, 3),
        "wall_s": round(float(wall_s), 1),
    }
    if push_deaths_leg is not None:
        out["push_deaths_legacy"] = float(push_deaths_leg)
    return out


async def record_to_qualia(
    table_name: str,
    task_id: str,
    record: dict[str, Any],
    bind_fields: list[str],
) -> dict[str, Any]:
    import qualia

    tbl = qualia.table(table_name)
    receipt = await tbl.write([record], row_ids=[task_id])
    for col in bind_fields:
        if col in record and record[col] is not None:
            await tbl.bind_output(task_id, col, row_ids=[task_id], columns=[col])
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fast Qualia-integrated bloonsBot benchmark")
    ap.add_argument("--mode", choices=("triage", "full"), default="triage")
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--approach", default="main")
    ap.add_argument("--layer", type=int, default=0)
    ap.add_argument("--table", default="bot-eval")
    ap.add_argument("--task-id", default=None, help="If set, write row to qualia.table and bind required outputs")
    ap.add_argument("--params-json", default=None, help="Optional JSON string or path overriding plan.Params fields")
    ap.add_argument("--out", default=None, help="Optional path to save detailed per-game JSON")
    args = ap.parse_args(argv)

    params_override = None
    if args.params_json:
        p = Path(args.params_json)
        params_override = json.loads(p.read_text(encoding="utf-8") if p.is_file() else args.params_json)

    jobs = build_jobs(args.mode, params_override)
    branch, commit = _git_info(ROOT)
    print(f"fast_eval [{args.mode}] {len(jobs)} games on {args.workers} workers | {branch}@{commit} | {args.approach}", flush=True)

    t0 = time.time()
    rows: list[dict[str, Any]] = []
    with mp.get_context("spawn").Pool(args.workers) as pool:
        for idx, r in enumerate(pool.imap_unordered(_run_one, jobs), 1):
            rows.append(r)
            tag = "!" if r["result"] == "loss" else ("+" if r["result"] == "win" else ".")
            print(
                f"  [{idx:03d}/{len(jobs):03d}] {tag} {r['id']}: {r['result']} ({r['why']}) r{r['round']} "
                f"lives={r['lives']} {r['seconds']:.1f}s slow={r['slowest_think_s']}",
                flush=True,
            )

    rows.sort(key=lambda x: x["id"])
    wall_s = time.time() - t0
    summary = summarize(rows, wall_s)
    record = {
        **summary,
        "layer": int(args.layer),
        "approach": str(args.approach),
        "mode": str(args.mode),
        "branch": branch,
        "commit": commit,
    }

    print("\n=== SUMMARY ===", flush=True)
    for k, v in record.items():
        print(f"  {k}: {v}", flush=True)

    losses = [r for r in rows if r["result"] == "loss"]
    if losses:
        print(f"\nLosses ({len(losses)}):", flush=True)
        for r in losses:
            print(f"  - {r['id']} (r{r['round']}, lives={r['lives']}, slow={r['slowest_think_s']})", flush=True)

    out_path = Path(args.out) if args.out else ROOT / "game_data" / "test" / f"fast_{args.mode}_{commit}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"record": record, "games": rows}, indent=1), encoding="utf-8")
    print(f"Saved details -> {out_path}", flush=True)

    if args.task_id:
        bind_cols = [
            "survival_win_score",
            "main_wins",
            "main_losses",
            "push_deaths_vis",
            "r15_total_money_6s",
            "p95_slowest_think_s",
        ]
        receipt = asyncio.run(record_to_qualia(args.table, args.task_id, record, bind_cols))
        print(f"Qualia table receipt: {receipt}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
