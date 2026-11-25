"""Named plans of one map side against the recorded pro seats where the bot sits on that side: per plan and ladder
round the plan is written as the side of the map's plan file (``plan.save``, the worktree's ``plan.PLANS_DIR``,
which the games read; the file's previous text is put back at the end), the games are played by ``ladder.py run``
(version ``worktree``, ``--out-version pvp_<plan>_<round>``, only those seats) and judged by ``ladder.py table``'s
``write_table``; then ONE table (rows = seats; per plan and round: lives bot/pro, economy bot/pro, the whole verdict
at T(K+2)) and per plan, round and seat one line: purchases (tick, item, price, L plan item / R reaction answer),
sends, lives at each round's end, cash at the end, the first open economy item and its price, the longest stretch
of 600+ ticks of decision records with cash over $700, the decision notes naming a spot or a refusal.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/plan_vs_pros.py [--maps M ...] [--side S]
        [--min-seats N] [--plans P2 W11] [--shape S1 --apprentice measured|first] [--search VERSION ROUND]
        --rounds 1,2 [--procs 3] [--out file.md]

A named plan is a row of :data:`PLANS` (``line_probe.py``'s notation; the eco item's set is :data:`ECO_SET`);
``--search VERSION ROUND`` adds the plan the search saved under ``ladder/VERSION/own/rROUND/search/<map>_<side>.json``
(named ``VERSION-rROUND``); ``--shape S1`` the shape :func:`shape` builds for each map side and round (named
``S1-<apprentice>``). Without ``--maps``: every map of the ladder seats with ``--min-seats`` seats; without
``--side``: both sides that have seats. First printed: per map side, plan and round the seats, passes, median lives
and economy bot/pro and the worst seat, over the counted seats whose opponent used no ``SabotagePower_*`` /
``BloonPower_*`` power by T(K+2) (those are marked ``*``); under each seat line the pro's purchases to T(K+2).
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


def shape(map_name: str, side: str, k: int, where: str, apps: dict):
    """Shape S1 of one map side for ladder round ``k``: economy [farm at the first farm spot, farm 1/0, farm 2/0, farm
    at the next farm spot overlapping it not, eco of the search's eco set (``search.Game.setup``'s ``eco_set`` for
    round ``k``) to income 260], defence [Apprentice by round 2] at the Apprentice 0/0 spot ``spot_facts.py``
    measures strongest on that side (``where`` "measured", cached in ``apps``) or the spot table's first ("first").
    The farm and Apprentice spots: the search's spot table (``search.Game``'s ``src.spots``)."""
    from types import SimpleNamespace

    from bloonsim.decision_core.plan import Plan, Step

    import spot_facts as SF
    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    with contextlib.redirect_stdout(io.StringIO()):
        g = Game(map_name, side, k, LadderParams())
        g.setup()
    src, stand = g.src, []
    for x, y, _w in src.spots.get(FARM) or ():
        if len(stand) < 2 and not src._overlaps(FARM, (x, y), stand):
            stand.append(SimpleNamespace(type_name=FARM, x=x, y=y))
    f1, f2 = ((s.x, s.y) for s in stand)
    sps = src.spots.get(APP) or []
    if where == "first":
        at = sps[0][:2]
    else:
        if (map_name, side) not in apps:
            cfg, rows = g.root.state.config, []
            for x, y, _w in sps[:20]:
                res = [SF.one(g.gd, cfg, APP, (), x, y, t) for t in SF.TESTS]
                rows.append((sum(v[0] for v in res), -sum(v[1] for v in res), (x, y)))
            apps[(map_name, side)] = min(rows)[2]
        at = apps[(map_name, side)]
    eco = (Step("buy", FARM, f1), Step("upgrade", FARM, f1, 0, 1), Step("upgrade", FARM, f1, 0, 2),
           Step("buy", FARM, f2)) + ((Step("eco", what=g.eco_set, income=260.0),) if g.eco_set else ())
    return Plan(eco, (Step("buy", APP, tuple(at), round=2),))


def his_powers(g: dict, tick: int) -> list[str]:
    """The ``SabotagePower_*`` / ``BloonPower_*`` powers the recorded opponent of the bot's slot activated by
    ``tick`` (the record's actions)."""
    from ladder_lib.precord import load_record

    rec, _why = load_record(str(g.get("seat") or g["fid"]).split("/")[0])
    q = int(g.get("bot_slot") if g.get("bot_slot") is not None else -1)
    return sorted({str(a.get("power")) for a in (rec or {}).get("actions") or () if a.get("type") == "ActivatePower"
                   and int(a.get("p", -1)) == 1 - q and int(a.get("tick") or 0) <= tick
                   and str(a.get("power")).startswith(("SabotagePower_", "BloonPower_"))})


def pro_line(g: dict, tick: int) -> str:
    """The pro's (the record's player in the bot's slot) towers, upgrades and sells to ``tick``."""
    from ladder_lib.precord import load_record

    rec, why = load_record(str(g.get("seat") or g["fid"]).split("/")[0])
    q = int(g.get("bot_slot") if g.get("bot_slot") is not None else -1)
    return "; ".join(f"t{a['tick']} {a['type']} {a.get('tower_type') or ''}" for a in (rec or {}).get("actions") or ()
                     if int(a.get("p", -1)) == q and int(a["tick"]) <= tick
                     and a.get("type") in ("PlaceTower", "UpgradeTower", "SellTower")) or f"none ({why or '-'})"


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
    """(``t<tick> <item> $<price> L|R`` of every tower placement, upgrade, sell and power, ``REFUSED`` before one the
    engine refused; accepted sends). L / R:
    the decision record that issued it has no "answer taken" row (a plan item) / has one (a reaction answer); the
    record acts and the action rows are matched in order."""
    from bloonsim.decision_core.plan import NAMES

    kinds = ("PlaceTower", "UpgradeTower", "ActivatePower", "SellTower")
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
        out.append(f"t{t} {'' if ok else 'REFUSED '}{kind[:-5] + ' ' if kind == 'SellTower' else ''}{item} "
                   + ("-" if price is None else f"${float(price):.0f}") + f" {tag}")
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
    # the longest stretch of decision records with cash over $700 (records are written on a change only)
    run0, best = None, (0, 0, 0)
    for r in recs:
        c, t = float(((r.get("state") or {}).get("me") or {}).get("cash") or 0.0), int(r.get("tick") or 0)
        run0 = (t if run0 is None else run0) if c > 700.0 else None
        if run0 is not None and t - run0 > best[0]:
            best = (t - run0, run0, t)
    rich = f" | cash over $700 t{best[1]}-t{best[2]}" if best[0] >= 600 else ""
    notes = sorted({str(n) for r in recs for n in r.get("notes") or () if any(w in str(n) for w in ("spot", "refus", "stands at"))})[:3]
    rich += (" | notes: " + " / ".join(notes)) if notes else ""
    return (f"{g['fid']}: " + ("; ".join(buys) or "no purchase") + f" | sends {sends}" + (f" ({kills} kills)" if kills
            else "") + f" | lives at round ends {lives or '-'} | cash at the end {cash} | first open economy item: "
            + first + rich + (f" | CRASH {str(g['crash']).splitlines()[0]}" if g.get("crash") else ""))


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

    from statistics import median

    from bloonsim.league import pool as P

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--maps", nargs="*", default=None, help="these maps (default: every map of the ladder seats)")
    ap.add_argument("--side", default=None, choices=("left", "right"), help="default: both sides with seats")
    ap.add_argument("--min-seats", type=int, default=1, help="only maps with this many ladder seats")
    ap.add_argument("--plans", nargs="*", default=[], choices=PLANS)
    ap.add_argument("--shape", nargs="*", default=[], choices=("S1",))
    ap.add_argument("--apprentice", default="measured", choices=("measured", "first"))
    ap.add_argument("--search", nargs=2, action="append", default=[], metavar=("VERSION", "ROUND"))
    ap.add_argument("--rounds", required=True, help="ladder rounds, comma separated")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    table, apps = named(), {}
    rounds = [int(x) for x in a.rounds.split(",")]
    n_map: dict = {}
    for s in P.ladder_seats(P.load_pool()):
        n_map[str(s["map"])] = n_map.get(str(s["map"]), 0) + 1
    maps = [m for m in (a.maps or sorted(n_map)) if n_map.get(m, 0) >= a.min_seats]
    print(f"maps ({len(maps)}): " + " ".join(f"{m}:{n_map[m]}" for m in maps), flush=True)
    gd = arena()[0]
    before = {m: (PL.PLANS_DIR / f"{m}.json").read_text(encoding="utf-8")
              if (PL.PLANS_DIR / f"{m}.json").is_file() else None for m in maps}
    out, lines, summary = [], [], ["## Summary per map side and round (at T(K+2); * = his power used on the bot, "
                                   "not counted)", "", "| map side | K | seats | pass | lives bot/pro | economy bot/pro "
                                   "| worst seat (lives, economy bot/pro) |", "|---|---|---|---|---|---|---|"]
    try:
        for mp in maps:
            for side in [a.side] if a.side else ["left", "right"]:
                fids = seats(mp, side)
                if not fids:
                    continue
                cells: dict = {}
                make = {**{n: lambda k, n=n: table[n] for n in a.plans},
                        **{f"{v}-r{j}": lambda k, v=v, j=j: searched(v, int(j), mp, side) for v, j in a.search},
                        **{f"{s}-{a.apprentice}": lambda k: shape(mp, side, k, a.apprentice, apps) for s in a.shape}}
                names = list(make)
                for name in names:
                    for k in rounds:
                        plan = make[name](k)
                        PL.save(mp, side, plan)
                        vid = f"pvp_{name}_{mp}_{side}_{k}"
                        buf = io.StringIO()
                        with contextlib.redirect_stdout(buf):
                            rc = LG.main_run(["--version", "worktree", "--round", str(k), "--procs", str(a.procs),
                                              "--out-version", vid, "--fids", *fids])
                            _, vk = write_table(vid, "own", k)
                        if rc:
                            print(buf.getvalue())
                            return rc
                        games = {g["fid"]: g for g in load_games(vid, "own", k)}
                        lines.append(f"### {mp} {side} {name} r{k} {words(plan)}")
                        rows = []
                        for v in vk:
                            g = games[v["fid"]]
                            w = v.get("whole") or {}
                            b, p = w.get("B") or {}, w.get("P") or {}
                            pw = his_powers(g, int(b.get("tick") or p.get("T") or 10 ** 9))
                            cells[(v["fid"], name, k)] = verdict_cell(v)
                            if pw:
                                cells[(v["fid"], name, k)] = (*cells[(v["fid"], name, k)][:2], "* " + ",".join(pw))
                            lines.append(seat_line(g, plan, gd) + (f" | his powers {','.join(pw)}" if pw else ""))
                            if w.get("counted") and not pw and b.get("eco") is not None and p.get("eco") is not None:
                                rows.append((v["fid"], b["lives"], p["lives"], b["eco"], p["eco"], not w.get("fail")))
                                lines.append(f"    pro {v['fid']}: " + pro_line(g, int(p.get("T") or b.get("tick")
                                                                                       or 10 ** 9)))
                        lines.append("")
                        if rows:
                            m2 = lambda i: f"{median(r[i] for r in rows):,.0f}"  # noqa: E731
                            wr = min(rows, key=lambda r: (r[1] - r[2], r[3] - r[4]))
                            summary.append(f"| {mp} {side} {name} | {k} | {len(fids)} ({len(rows)} counted) | "
                                           f"{sum(r[5] for r in rows)} | {m2(1)}/{m2(2)} | {m2(3)}/{m2(4)} | {wr[0]} "
                                           f"({wr[1]}/{wr[2]}, {wr[3]:,.0f}/{wr[4]:,.0f}) |")
                        else:
                            summary.append(f"| {mp} {side} {name} | {k} | {len(fids)} (0 counted) | - | - | - | - |")
                cols = [(n, k) for n in names for k in rounds]
                out += [f"## {mp} {side}: plans against the recorded pros (lives and economy bot/pro at T(K+2))", "",
                        "| seat | " + " | ".join(f"{n} r{k} lives | {n} r{k} economy | {n} r{k} verdict"
                                                for n, k in cols) + " |", "|---|" + "---|---|---|" * len(cols)]
                out += [f"| {fid} | " + " | ".join(" | ".join(cells.get((fid, n, k), ("-", "-", "not played")))
                                                   for n, k in cols) + " |" for fid in fids] + [""]
                print(f"{mp} {side} done, {time.perf_counter() - t0:.0f} s", flush=True)
    finally:
        for mp, txt in before.items():
            f = PL.PLANS_DIR / f"{mp}.json"
            if txt is None:
                f.unlink(missing_ok=True)
            else:
                f.write_text(txt, encoding="utf-8")
        PL._doc.cache_clear()
    text = "\n".join(summary + [""] + out + lines + [f"{len(maps)} maps, {time.perf_counter() - t0:.0f} s"])
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
