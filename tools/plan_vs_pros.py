"""Named plans of one map side against the recorded pro seats where the bot sits on that side: per plan and ladder
round the plan is written as the side of the map's plan file (``plan.save``, the worktree's ``plan.PLANS_DIR``,
which the games read; the file's previous text is put back at the end), the games are played by ``ladder.py run``
(version ``worktree``, ``--out-version pvp_<plan>_<round>``, only those seats) and judged by ``ladder.py table``'s
``write_table``; then ONE table (rows = plan and seat; per round: lives bot/pro, economy bot/pro, the whole verdict
at T(K+2)), the medians over the seats per plan and round, and per plan, round and seat one line: purchases (tick,
item, price, L plan item / R reaction answer), sends and their cost, income at the end, the tick farm 2/0 landed,
lives at each round's end, cash at the end, the first open economy item and its price, the idle-cash stretches
(``mismatch.m6``: cash > $700 for > 600 ticks).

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
import statistics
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

    f, t1, t2 = (Step("buy", FARM, (20.0, 20.0)), Step("upgrade", FARM, (20.0, 20.0), 0, 1),
                 Step("upgrade", FARM, (20.0, 20.0), 0, 2))
    f2 = Step("buy", FARM, (120.13, 153.1))
    eco = lambda x: Step("eco", what=ECO_SET, income=float(x))  # noqa: E731
    a3 = (Step("buy", APP, (182.0, 148.0), round=3),)
    return {"P2": Plan((f, t1, t2, eco(270)), (Step("buy", APP, (170.0, 160.0), round=2),)),
            "W11": Plan((f, t1, t2, f2, eco(260)), a3),
            "E1": Plan((f, eco(260), t1, t2, f2), a3),
            "E2": Plan((f, t1, eco(260), t2, f2), a3),
            "E3": Plan((f, t1, eco(280), t2, f2), a3),
            "E4": Plan((f, eco(270), t1, eco(290), t2), a3),
            "E5": Plan((f, eco(300), f2, eco(330)), a3)}


PLANS = ("P2", "W11", "E1", "E2", "E3", "E4", "E5")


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


def _sale_words(r: dict) -> str:
    """The sale of a decision record's answer taken: "<what it sells> +$N for <the answer>" from its weighing rows."""
    w = r.get("weighing") or ()
    taken = next((x[len("answer taken: "):] for x in w if x.startswith("answer taken: ")), None)
    row = next((x for x in w if taken and x.startswith(f"answer {taken}") and ", sells " in x), None)
    return f"{row.split(', sells ', 1)[1].split(':', 1)[0]} for {taken}" if row else f"answer {taken}"


def purchases(g: dict, recs: list[dict], gd) -> tuple[list[str], int, float, int | None]:
    """(``t<tick> <item> $<price> L|R`` of every accepted tower placement, upgrade, sale (SOLD: what the answer taken
    sells and its proceeds, from the decision record's rows) and power; accepted sends, their
    cost (``replay.record.send_cost``); the tick of the first accepted farm upgrade to path 0 tier 2). L / R: the
    decision record that issued it has no "answer taken" row (a plan item) / has one (a reaction answer); the record
    acts and the action rows are matched in order."""
    from bloonsim.decision_core.plan import NAMES
    from bloonsim.replay.record import send_cost

    kinds = ("PlaceTower", "UpgradeTower", "ActivatePower", "SellTower")
    tags = [("R" if any(w.startswith("answer taken: ") and "called off" not in w for w in r.get("weighing") or ())
             else "L") for r in recs for a in r.get("acts") or () if a.startswith(kinds)]
    sold = [_sale_words(r) for r in recs for a in r.get("acts") or () if a.startswith("SellTower")]
    rows = [a for a in g.get("bot_actions") or () if a[2] in kinds]
    if len(tags) != len(rows):
        tags = ["?"] * len(rows)
    tier: dict = {}
    out, t20 = [], None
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
            if ok and what == FARM and int(y) == 0 and tier[key] == 2 and t20 is None:
                t20 = int(t)
        elif kind == "SellTower":
            price, item = None, f"SOLD {name} #{x} ({sold.pop(0) if sold else 'sale not in the log'})"
        else:
            price, item = None, f"power {name}"
        if ok:
            out.append(f"t{t} {item} " + ("-" if price is None else f"${float(price):.0f}") + f" {tag}")
    defs = {s.name: s for s in gd.sends}
    sends = [a for a in g.get("bot_actions") or () if a[2] == "SendBloons" and a[-1]]
    cost = sum(send_cost(gd, defs[a[3]], bool(a[4]), bool(a[5])) for a in sends if a[3] in defs)
    return out, len(sends), cost, t20


def seat_line(g: dict, plan, gd, k: int) -> str:
    import mismatch as MM
    from bloonsim.live.declog import iter_log

    log = Path(g["log"])
    recs = [r for r in iter_log(log) if r.get("type") == "plan"] if log.is_file() else []
    buys, sends, cost, t20 = purchases(g, recs, gd)
    idle = [s.split(" ", 2)[2] for _, s in MM.m6({**g, "recs": [r for r in recs if r["round"] <= k + 1]}, k)]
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
    inc = f"${snaps[max(snaps)]['income']:.0f}" if snaps else "-"
    kills = int((g.get("kill") or {}).get("kills") or 0)
    return (f"{g['fid']}: " + ("; ".join(buys) or "no purchase") + f" | sends {sends} ${cost:,.0f}"
            + (f" ({kills} kills)" if kills else "") + f" | income at the end {inc} | farm 2/0 "
            + (f"t{t20}" if t20 is not None else "not bought") + f" | lives at round ends {lives or '-'} | cash at "
            f"the end {cash} | first open economy item: " + first + " | idle cash > $700 for > 600 ticks: "
            + ("; ".join(idle) or "none") + (f" | CRASH {str(g['crash']).splitlines()[0]}" if g.get("crash") else ""))


def farm_sales(globs: list[str], day: str) -> int:
    """``--sales``: the farm sales of the ladder games under ``ladder/<glob>/own/r*/`` whose ``.ladder.json`` was
    written on ``day`` (YYYY-MM-DD, local time): per sale the game, round, tick, the lives and the rows of the think
    that issued it, what it sold, and the next farm placement of the bot within 600 ticks after it."""
    import datetime
    import math
    import re

    from bloonsim.live.declog import iter_log
    from ladder_lib.params import out_dir

    root = out_dir("x", "own", 1).parents[2]
    files = sorted({f for g in globs for f in root.glob(f"{g}/own/r*/*.ladder.json")
                    if datetime.date.fromtimestamp(f.stat().st_mtime).isoformat() == day})
    n = with_sale = 0
    by: dict = {}
    for f in files:
        g = json.loads(f.read_text(encoding="utf-8"))
        n += 1
        acts = g.get("bot_actions") or []
        sales = [a for a in acts if a[2] == "SellTower" and a[3] == FARM and a[6]]
        if not sales:
            continue
        with_sale += 1
        log = Path(g["log"])
        recs = [r for r in iter_log(log) if r.get("type") == "plan"
                for x in r.get("acts") or () if x.startswith("SellTower")] if log.is_file() else []
        for i, a in enumerate(sales):
            by[a[1]] = by.get(a[1], 0) + 1
            r = recs[i] if i < len(recs) else {}
            rb = next((b for b in acts if b[2] == "PlaceTower" and b[3] == FARM and b[6] and 0 < b[0] - a[0] <= 600),
                      None)
            w = [x for x in r.get("weighing") or () if x.startswith(("what is on our side", "answer"))
                 or (x.startswith("send ") and "no kill" not in x)]
            lv = (r.get("state") or {}).get("me", {}).get("lives")
            # the sale rule (react.defend, 026e55a7): the fewest lives lost of every fork without a sale (the fork
            # with no answer, the cash answers, the waiting fork, the powers) ends below half after the margin
            lost = [int(m.group(1)) for x in w if ", sells " not in x
                    for m in [re.search(r"\((\d+) (?:lives )?lost", x)] if m]
            rule = "-" if lv is None or not lost or any(x.startswith("send ") for x in w) else (
                "met" if lv - math.ceil(min(lost) * 1.25) < 75 else
                f"NOT met (fewest lost without a sale {min(lost)}: {lv - math.ceil(min(lost) * 1.25)} left)")
            print(f"{f.parent.parent.parent.name} {g['fid']} commit {g.get('commit')} r{a[1]} t{a[0]} lives {lv} "
                  f"sale rule {rule}; sold farm #{a[4]} "
                  f"({_sale_words(r) if r else '-'}); farm re-bought within 600 ticks: "
                  + (f"t{rb[0]} at {rb[4]:.0f},{rb[5]:.0f}" if rb else "no") + " | " + " | ".join(w))
    print(f"games written on {day}: {n}; with a farm sale: {with_sale}; sales by round: "
          + ", ".join(f"r{k} {v}" for k, v in sorted(by.items())))
    return 0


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
    ap.add_argument("--sales", nargs="+", metavar="GLOB", help="only list the farm sales of the ladder games under "
                                                                "ladder/<GLOB>/own/r*/ written on --day")
    ap.add_argument("--day", default=None, help="YYYY-MM-DD for --sales (default today)")
    ap.add_argument("--map", required=False)
    ap.add_argument("--side", required=False, choices=("left", "right"))
    ap.add_argument("--plans", nargs="*", default=[], choices=PLANS)
    ap.add_argument("--search", nargs=2, action="append", default=[], metavar=("VERSION", "ROUND"))
    ap.add_argument("--rounds", help="ladder rounds, comma separated")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--cap-s", type=float, default=290.0, help="wall seconds a game may take")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tag", default="", help="out versions pvp_<TAG><plan>_<round> (a second run that does not "
                                              "reuse the first's games)")
    a = ap.parse_args(argv)
    if a.sales:
        import datetime

        return farm_sales(a.sales, a.day or datetime.date.today().isoformat())
    if not (a.map and a.side and a.rounds):
        ap.error("--map, --side and --rounds are required")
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
    meds: dict = {}
    lines: list[str] = []
    try:
        for name, plan in plans.items():
            PL.save(a.map, a.side, plan)
            for k in rounds:
                vid, t1 = f"pvp_{a.tag}{name}_{k}", time.perf_counter()
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = LG.main_run(["--version", "worktree", "--round", str(k), "--procs", str(a.procs),
                                      "--cap-s", str(a.cap_s), "--out-version", vid, "--fids", *fids])
                    _, vk = write_table(vid, "own", k)
                if rc:
                    print(buf.getvalue())
                    return rc
                games = {g["fid"]: g for g in load_games(vid, "own", k)}
                lines.append(f"### {name} r{k} {words(plan)}")
                for v in vk:
                    cells[(v["fid"], name, k)] = verdict_cell(v)
                    w = v.get("whole") or {}
                    meds.setdefault((name, k), []).append(((w.get("B") or {}).get("eco"), (w.get("P") or {}).get("eco"),
                                                           (w.get("B") or {}).get("lives")))
                    lines.append(seat_line(games[v["fid"]], plan, gd, k))
                lines.append(f"({time.perf_counter() - t1:.0f} s)")
                lines.append("")
    finally:
        if before is None:
            f.unlink(missing_ok=True)
        else:
            f.write_text(before, encoding="utf-8")
        PL._doc.cache_clear()
    head = f"## {a.map} {a.side}: plans against the recorded pros (lives and economy bot/pro at T(K+2))"
    out = [head, "", "| plan | seat | " + " | ".join(f"r{k} lives | r{k} economy | r{k} verdict" for k in rounds)
           + " |", "|---|---|" + "---|---|---|" * len(rounds)]
    for n in plans:
        for fid in fids:
            out.append(f"| {n} | {fid} | " + " | ".join(" | ".join(cells.get((fid, n, k), ("-", "-", "not played")))
                                                        for k in rounds) + " |")

    def med(xs: list) -> str:
        xs = [x for x in xs if x is not None]
        return f"{statistics.median(xs):,.0f}" if xs else "-"

    summ = ["", "## Medians over the seats (bot economy / pro economy, bot lives) at T(K+2)", "",
            "| plan | " + " | ".join(f"r{k} economy bot / pro | r{k} lives" for k in rounds) + " |",
            "|---|" + "---|---|" * len(rounds)]
    for n in plans:
        summ.append(f"| {n} | " + " | ".join(
            f"{med([x[0] for x in meds.get((n, k), ())])} / {med([x[1] for x in meds.get((n, k), ())])} | "
            f"{med([x[2] for x in meds.get((n, k), ())])}" for k in rounds) + " |")
    text = "\n".join(out + summ + [""] + lines + [f"{len(fids)} seats, {time.perf_counter() - t0:.0f} s"])
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
