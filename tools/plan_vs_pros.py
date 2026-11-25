"""Named plans of one map side against the recorded pro seats where the bot sits on that side: per plan and ladder
round the plan is written as the side of the map's plan file (``plan.save``, the worktree's ``plan.PLANS_DIR``,
which the games read; the file's previous text is put back at the end), the games are played by ``ladder.py run``
(version ``worktree``, ``--out-version pvp_<plan>_<round>``, only those seats) and judged by ``ladder.py table``'s
``write_table``; then ONE table (rows = seats; per plan and round: lives bot/pro, economy bot/pro, the whole verdict
at T(K+2)) and per plan, round and seat one line: purchases (tick, item, price, L plan item / R reaction answer),
sends, lives at each round's end, cash at the end, the first open economy item and its price.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/plan_vs_pros.py --map M --side S [--plans P2 W11]
        [--search VERSION ROUND] --rounds 1,2 [--procs 3] [--out file.md]

A named plan is a row of :data:`PLANS` (``line_probe.py``'s notation; the eco item's set is :data:`ECO_SET`);
``--search VERSION ROUND`` adds the plan the search saved under ``ladder/VERSION/own/rROUND/search/<map>_<side>.json``
(named ``VERSION-rROUND``).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

#: the eco set of the named plans' eco items (the search's eco items on snowy_castle carry it)
ECO_SET = "RedGroup1"
FARM, APP = "BananaFarm", "MonkeyApprentice"


def named() -> dict:
    from bloonsim.decision_core.plan import Plan, Step

    f0 = (Step("buy", FARM, (20.0, 20.0)), Step("upgrade", FARM, (20.0, 20.0), 0, 1),
          Step("upgrade", FARM, (20.0, 20.0), 0, 2))
    return {"P2": Plan((*f0, Step("eco", what=ECO_SET, income=270.0)), (Step("buy", APP, (170.0, 160.0), round=2),)),
            "W11": Plan((*f0, Step("buy", FARM, (120.13, 153.1)), Step("eco", what=ECO_SET, income=260.0)),
                        (Step("buy", APP, (182.0, 148.0), round=3),))}


PLANS = ("P2", "W11")


def searched(version: str, k: int, map_name: str, side: str):
    from bloonsim.decision_core.plan import Plan, step_from

    from ladder_lib.params import out_dir

    f = out_dir(version, "own", k) / "search" / f"{map_name}_{side}.json"
    lists = json.loads(f.read_text(encoding="utf-8"))["steps"][side]
    return Plan(*(tuple(step_from(s) for s in lists.get(x) or ()) for x in ("economy", "defence")))


def seats(map_name: str, side: str) -> list[str]:
    """The survival fids on ``map_name`` where the bot plays ``side`` (the side other than the pro's)."""
    from bloonsim.league import pool as P

    from ladder_lib.game import survival_fids

    pool = P.load_pool()
    return [f for f in survival_fids([map_name]) if str(P.fixture(pool, f)["seat_row"]["side"]) != side]


def purchases(g: dict, recs: list[dict], gd) -> tuple[list[str], int]:
    """(``t<tick> <item> $<price> L|R`` of every accepted tower placement, upgrade and power, accepted sends). L / R:
    the decision record that issued it has no "answer taken" row (a plan item) / has one (a reaction answer); the
    record acts and the action rows are matched in order."""
    from bloonsim.decision_core.plan import NAMES

    kinds = ("PlaceTower", "UpgradeTower", "ActivatePower")
    tags = [("R" if any(w.startswith("answer taken: ") and "called off" not in w for w in r.get("weighing") or ())
             else "L") for r in recs for a in r.get("acts") or () if a.startswith(kinds)]
    rows = [a for a in g.get("bot_actions") or () if a[2] in kinds]
    if len(tags) != len(rows):
        tags = ["?"] * len(rows)
    tier: dict = {}
    out = []
    for a, tag in zip(rows, tags):
        t, _, kind, what, x, y, ok = a
        name = NAMES.get(what, what)
        if kind == "PlaceTower":
            price, item = gd.towers[what].base_cost, f"{name}@{x:.0f},{y:.0f}"
        elif kind == "UpgradeTower":
            key = (x, y)
            tier[key] = tier.get(key, 0) + bool(ok)
            price = gd.towers[what].upgrade_prices[int(y)][max(0, tier[key] - 1)] if what in gd.towers else None
            item = f"{name} #{x} path {y} tier {tier[key]}"
        else:
            price, item = None, name
        if ok:
            out.append(f"t{t} {item} " + ("-" if price is None else f"${float(price):.0f}") + f" {tag}")
    sends = sum(1 for a in g.get("bot_actions") or () if a[2] == "SendBloons" and a[-1])
    return out, sends


def seat_line(g: dict, plan, gd) -> str:
    import mismatch as MM
    from bloonsim.live.declog import iter_log

    log = Path(g["log"])
    recs = [r for r in iter_log(log) if r.get("type") == "plan"] if log.is_file() else []
    buys, sends = purchases(g, recs, gd)
    snaps = {int(j): s["bot"] for j, s in (g.get("snaps") or {}).items()}
    lives = ", ".join(f"r{j} {s['lives']}" for j, s in sorted(snaps.items()))
    items = [s.to_dict() for s in plan.all]
    ne = len(plan.economy)
    first = "-"
    if snaps:
        last = MM.on_board(items, snaps[max(snaps)])
        i = next((i for i in range(ne) if not last[i]), None)
        if i is not None:
            p = MM.item_price(items[i])
            first = f"{MM.item(items[i])} " + ("(an eco send)" if p is None else f"${p:.0f}")
    cash = f"${snaps[max(snaps)]['cash']:.0f}" if snaps else "-"
    kills = int((g.get("kill") or {}).get("kills") or 0)
    return (f"{g['fid']}: " + ("; ".join(buys) or "no purchase") + f" | sends {sends}" + (f" ({kills} kills)" if kills
            else "") + f" | lives at round ends {lives or '-'} | cash at the end {cash} | first open economy item: "
            + first + (f" | CRASH {str(g['crash']).splitlines()[0]}" if g.get("crash") else ""))


def verdict_cell(v: dict) -> tuple[str, str, str]:
    w = v.get("whole") or {}
    b, p = w.get("B") or {}, w.get("P") or {}
    lv = f"{b.get('lives', '-')}/{p.get('lives', '-')}"
    eco = f"{b['eco']:,.0f}/{p['eco']:,.0f}" if b.get("eco") is not None and p.get("eco") is not None else "-"
    if not w.get("counted"):
        return lv, eco, f"not counted: {w.get('why')}"
    return lv, eco, ("fail " + ",".join(w["failed"]) if w.get("fail") else "pass") + f" (behind: {w.get('cls')})"


def main(argv: list[str] | None = None) -> int:
    from bloonsim.decision_core import plan as PL

    from ladder_lib import game as LG
    from ladder_lib.search import arena, words
    from ladder_lib.table import load_games, write_table

    ap =argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", required=True, choices=("left", "right"))
    ap.add_argument("--plans", nargs="*", default=[], choices=PLANS)
    ap.add_argument("--search", nargs=2, action="append", default=[], metavar=("VERSION", "ROUND"))
    ap.add_argument("--rounds", required=True, help="ladder rounds, comma separated")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    table = named()
    plans = {n: table[n] for n in a.plans}
    plans.update({f"{v}-r{k}": searched(v, int(k), a.map, a.side) for v, k in a.search})
    rounds = [int(x) for x in a.rounds.split(",")]
    fids = seats(a.map, a.side)
    gd = arena()[0]
    f = PL.PLANS_DIR / f"{a.map}.json"
    before = f.read_text(encoding="utf-8") if f.is_file() else None
    cells: dict = {}
    lines: list[str] = []
    try:
        for name, plan in plans.items():
            PL.save(a.map, a.side, plan)
            for k in rounds:
                vid = f"pvp_{name}_{k}"
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = LG.main_run(["--version", "worktree", "--round", str(k), "--procs", str(a.procs),
                                      "--out-version", vid, "--fids", *fids])
                    _, vk = write_table(vid, "own", k)
                if rc:
                    print(buf.getvalue())
                    return rc
                games = {g["fid"]: g for g in load_games(vid, "own", k)}
                lines.append(f"### {name} r{k} {words(plan)}")
                for v in vk:
                    cells[(v["fid"], name, k)] = verdict_cell(v)
                    lines.append(seat_line(games[v["fid"]], plan, gd))
                lines.append("")
    finally:
        if before is None:
            f.unlink(missing_ok=True)
        else:
            f.write_text(before, encoding="utf-8")
        PL._doc.cache_clear()
    cols = [(n, k) for n in plans for k in rounds]
    head = f"## {a.map} {a.side}: plans against the recorded pros (lives and economy bot/pro at T(K+2))"
    out = [head, "", "| seat | " + " | ".join(f"{n} r{k} lives | {n} r{k} economy | {n} r{k} verdict"
                                             for n, k in cols) + " |",
           "|---|" + "---|---|---|" * len(cols)]
    for fid in fids:
        out.append(f"| {fid} | " + " | ".join(" | ".join(cells.get((fid, n, k), ("-", "-", "not played")))
                                              for n, k in cols) + " |")
    text = "\n".join(out + [""] + lines + [f"{len(fids)} seats, {time.perf_counter() - t0:.0f} s"])
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
