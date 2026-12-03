"""Named plans of one map side against the recorded pro seats where the bot sits on that side: per plan and ladder
round the plan is written as the side of the map's plan file (``plan.save``, the worktree's ``plan.PLANS_DIR``,
which the games read; the file's previous text is put back at the end), the games are played by ``ladder.py run``
(version ``worktree``, ``--out-version pvp_<tag><plan>_<map>_<side>_<round>``, only those seats) and judged by ``ladder.py table``'s
``write_table``; then per map side ONE table (rows = seats; per plan and round: lives bot/pro, economy bot/pro, the
whole verdict at T(K+2)) and per plan, round and seat one line: purchases (tick, item, price, L plan item / R
reaction answer), sends and their cost, income at the end, the tick farm 2/0 landed, lives at each round's end,
cash at the end, the first open economy item and its price, the idle-cash stretches (``mismatch.m6``: cash > $700
for > 600 ticks), the decision notes naming a spot or a refusal.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/plan_vs_pros.py [--maps M ...] [--side S]
        [--min-seats N] [--plans P2 W11] [--shape S1 --apprentice measured|first] [--search VERSION ROUND]
        [--seed RESULT.json] [--read NAME ...] --rounds 1,2 [--procs 3] [--cap-s 290] [--tag T] [--out file.md]
    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/plan_vs_pros.py --sales GLOB ... [--day YYYY-MM-DD]

A named plan is a row of :data:`PLANS` (``line_probe.py``'s notation);
``--search VERSION ROUND`` adds the plan the search saved under ``ladder/VERSION/own/rROUND/search/<map>_<side>.json``
(named ``VERSION-rROUND``); ``--shape S1`` the shape :func:`shape` builds for each map side and round (named
``S1-<apprentice>``); ``--seed`` another side's search result moved here by spot table index (:func:`seeded`, named
``seed``); ``--read NAME`` an earlier run's games of plan NAME (``pvp_<NAME>_...``, no tag), not played again. Without ``--maps``: every map of the ladder seats with ``--min-seats`` seats; without
``--side``: both sides that have seats. First printed: per map side, plan and round the seats, passes, median lives
and economy bot/pro and the worst seat, over the counted seats whose opponent used no ``SabotagePower_*`` /
``BloonPower_*`` power by T(K+2) (those are marked ``*``); then per plan and round the medians over every seat
played (bot economy / pro economy, bot lives); under each seat line the pro's purchases to T(K+2).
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

FARM, APP = "BananaFarm", "MonkeyApprentice"


def named() -> dict:
    from bloonsim.decision_core.plan import Plan, Step

    f, t1, t2 = (Step("buy", FARM, (20.0, 20.0)), Step("upgrade", FARM, (20.0, 20.0), 0, 1),
                 Step("upgrade", FARM, (20.0, 20.0), 0, 2))
    f2 = Step("buy", FARM, (116.0, 148.0))
    eco = lambda x: Step("eco", income=float(x))  # noqa: E731
    a3 = (Step("buy", APP, (182.0, 148.0), round=3),)
    a14 = (Step("buy", APP, (164.0, 196.0)), Step("upgrade", APP, (164.0, 196.0), 1, 1, round=2))
    t2b = Step("upgrade", FARM, (116.0, 148.0), 0, 1)
    return {"P2": Plan((f, t1, t2, eco(270)), (Step("buy", APP, (170.0, 160.0), round=2),)),
            "W11": Plan((f, t1, t2, f2, eco(260)), a3),
            "E1": Plan((f, eco(260), t1, t2, f2), a3),
            "E2": Plan((f, t1, eco(260), t2, f2), a3),
            "E3": Plan((f, t1, eco(280), t2, f2), a3),
            "E4": Plan((f, eco(270), t1, eco(290), t2), a3),
            "E5": Plan((f, eco(300), f2, eco(330)), a3),
            "OS13": Plan((f, eco(260), t1, f2, t2b, eco(280)), a3),
            "OS14": Plan((f, eco(270), t1, f2, t2b, eco(280)), a14),
            "OS15": Plan((f, eco(270), t1, f2, t2b, eco(300)), a14),
            "OS16": Plan((f, eco(260), t1, Step("buy", FARM, (220.0, 292.0)), eco(270),
                          Step("upgrade", FARM, (220.0, 292.0), 0, 1), eco(290)),
                         (Step("buy", APP, (164.0, 196.0), round=3), Step("upgrade", APP, (164.0, 196.0), 1, 1, round=2)))}


PLANS = ("P2", "W11", "E1", "E2", "E3", "E4", "E5", "OS13", "OS14", "OS15", "OS16")


def shape(map_name: str, side: str, k: int, where: str, apps: dict):
    """Shape S1 of one map side for ladder round ``k``: economy [farm at the first farm spot, farm 1/0, farm 2/0, farm
    at the next farm spot overlapping it not, eco to income 260], defence [Apprentice by round 2] at the Apprentice 0/0
    spot overlapping neither farm that ``spot_facts.py`` measures strongest on that side (``where`` "measured", cached in ``apps``) or the spot table's first ("first").
    The farm and Apprentice spots: the search's spot table (``search.Game``'s ``src.spots``)."""
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    with contextlib.redirect_stdout(io.StringIO()):
        g = Game(map_name, side, k, LadderParams())
        g.setup()
    f1, f2, at = s1_spots(g, where, apps)
    eco = (Step("buy", FARM, f1), Step("upgrade", FARM, f1, 0, 1), Step("upgrade", FARM, f1, 0, 2),
           Step("buy", FARM, f2), Step("eco", income=260.0))
    return Plan(eco, (Step("buy", APP, tuple(at), round=2),))


def s1_spots(g, where: str, apps: dict) -> tuple:
    """Shape S1's (first farm, second farm, Apprentice) spots on ``g``'s map side (:func:`shape`)."""
    from types import SimpleNamespace

    import spot_facts as SF

    map_name, side = g.map, g.side
    src, stand = g.src, []
    for x, y, _w in src.spots.get(FARM) or ():
        if len(stand) < 2 and not src._overlaps(FARM, (x, y), stand):
            stand.append(SimpleNamespace(type_name=FARM, x=x, y=y))
    f1, f2 = ((s.x, s.y) for s in stand)
    sps = [s for s in src.spots.get(APP) or () if not src._overlaps(APP, tuple(s[:2]), stand)]  # apart from the farms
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
    return tuple(map(float, f1)), tuple(map(float, f2)), tuple(map(float, at))


def write_plans(template: str, maps: list[str], where: str) -> int:
    """``--write-plan``: per map side, ``template``'s plan of that side with its first farm, second farm and
    Apprentice spots (in the order the plan buys them) at shape S1's spots of the map side (:func:`s1_spots`), saved
    as the map's plan file (``plan.save``); one line per side: the spots and whether each is legal on the side at the
    match's start (``placement.legal``; the Apprentice also apart from both farms, ``AtomSource._overlaps``)."""
    from dataclasses import replace
    from types import SimpleNamespace

    from bloonsim.decision_core import plan as PL
    from bloonsim.maps_ai.placement import legal

    from ladder_lib.params import LadderParams
    from ladder_lib.search import ME, Game

    apps: dict = {}
    for mp in maps:
        for side in ("left", "right"):
            tp = PL.load(template, side)
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(mp, side, 1, LadderParams())
            f1, f2, at = s1_spots(g, where, apps)
            olds = list(dict.fromkeys((s.tower, s.spot) for s in tp.all if s.kind == "buy"))
            new = dict(zip(olds, [f1, f2, at] if [t for t, _ in olds] == [FARM, FARM, APP] else []))
            if len(new) != 3:
                print(f"{mp} {side}: {template}'s plan does not buy farm, farm, Apprentice: not written")
                return 1
            PL.save(mp, side, tp.of([s if s.spot is None else replace(s, spot=new[(s.tower, s.spot)])
                                     for s in tp.all]))
            sd = g.root.state.sides[ME]
            ok = [legal(sd, g.gd, t, *p) for t, p in ((FARM, f1), (FARM, f2), (APP, at))]
            apart = not g.src._overlaps(APP, at, [SimpleNamespace(type_name=FARM, x=x, y=y) for x, y in (f1, f2)])
            print(f"{mp} {side}: farm {f1} {'legal' if ok[0] else 'NOT LEGAL'}, farm {f2} "
                  f"{'legal' if ok[1] else 'NOT LEGAL'}, Apprentice {at} {'legal' if ok[2] else 'NOT LEGAL'}"
                  f"{'' if apart else ' OVERLAPS A FARM'}", flush=True)
    return 0


def fit_plans() -> int:
    """``--fit-plans``: every plan file's sides, each buy step whose spot is not legal at the match's start
    (``placement.legal``: the mask and the HUD, ``placement.under_hud``) moved to the nearest legal spot with its
    tower's later steps (``plan.fit``) and the file saved; one line per moved step."""
    from bloonsim.decision_core import plan as PL

    from ladder_lib.params import LadderParams
    from ladder_lib.search import ME, Game

    n = 0
    for path in sorted(PL.PLANS_DIR.glob("*.json")):
        mp = path.stem
        for side in ("left", "right"):
            pl = PL.load(mp, side)
            if not pl.all:
                continue
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(mp, side, 1, LadderParams())
            new, moved = PL.fit(pl, g.root.state, ME, g.gd)
            for i, q in moved:
                print(f"{mp} {side}: step {i} {PL.words(pl, i)} -> {q[0]:.1f},{q[1]:.1f}", flush=True)
            if moved:
                PL.save(mp, side, new)
                n += len(moved)
    print(f"{n} steps moved")
    return 0


def peer_games(maps: list[str]) -> int:
    """``--peer``: per map side, its plan file's plan played from the match's start against the eco peer to the end
    of round 3 (``search.Game.lead``: the live rules, the live reaction); per round's end the plan steps done and
    our lives, then income, cash and the steps the game dropped (refused by the engine)."""
    from bloonsim.decision_core import plan as PL

    from ladder_lib.params import LadderParams
    from ladder_lib.search import ME, Game

    for mp in maps:
        for side in ("left", "right"):
            pl = PL.load(mp, side)
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(mp, side, 1, LadderParams())
                g.setup()
            got, words, lead = set(), [], None
            for m in (2, 3, 4):
                lead = g.lead(pl, m, lead)
                r = lead[0]
                new = [i for i in range(len(pl.all)) if i not in got and PL.done(pl, i, r.state, ME, lead[3]["dropped"])]
                got |= set(new)
                words.append(f"by r{m} (t{int(r.tick)}, lives {int(r.lives(ME))}): "
                             + (", ".join(PL.words(pl, i) for i in new) or "nothing"))
            print(f"{mp} {side}: " + "; ".join(words) + f" | income {float(r.income(ME)):.0f} cash "
                  f"{float(r.cash(ME)):.0f} | dropped: "
                  + (", ".join(PL.words(pl, i) for i in sorted(lead[3]["dropped"])) or "none") + " | on the board: "
                  + ", ".join(f"{t.type_name}@{t.x:.0f},{t.y:.0f} {tuple(t.upgrade_seq)}"
                              for _i, t in sorted(r.state.sides[ME].towers.items())
                              if getattr(t, "kind", "tower") == "tower"), flush=True)
    return 0


def seeded(path: str, map_name: str, side: str, k: int):
    """The plan of search result ``path`` (another map side's) on this map side (``search.seeded``)."""
    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game, seeded as moved

    with contextlib.redirect_stdout(io.StringIO()):
        g = Game(map_name, side, k, LadderParams())
    return moved(g, json.loads(Path(path).read_text(encoding="utf-8")))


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


def _sale_words(r: dict) -> str:
    """The sale of a decision record's answer taken: "<what it sells> +$N for <the answer>" from its weighing rows."""
    w = r.get("weighing") or ()
    taken = next((x[len("answer taken: "):] for x in w if x.startswith("answer taken: ")), None)
    row = next((x for x in w if taken and x.startswith(f"answer {taken}") and ", sells " in x), None)
    return f"{row.split(', sells ', 1)[1].split(':', 1)[0]} for {taken}" if row else f"answer {taken}"


def purchases(g: dict, recs: list[dict], gd) -> tuple[list[str], int, float, int | None]:
    """(``t<tick> <item> $<price> L|R`` of every tower placement, upgrade, sale (SOLD: what the answer taken sells and
    its proceeds, from the decision record's rows) and power, ``REFUSED`` before one the engine refused; accepted
    sends, their cost (``replay.record.send_cost``); the tick of the first accepted farm upgrade to path 0 tier 2).
    L / R: the decision record that issued it has no "answer taken" row (a plan item) / has one (a reaction answer);
    the record acts and the action rows are matched in order."""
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
        out.append(f"t{t} {'' if ok else 'REFUSED '}{item} " + ("-" if price is None else f"${float(price):.0f}")
                   + f" {tag}")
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
    notes = sorted({str(n) for r in recs for n in r.get("notes") or ()
                    if any(w in str(n) for w in ("spot", "refus", "stands at"))})[:3]
    return (f"{g['fid']}: " + ("; ".join(buys) or "no purchase") + f" | sends {sends} ${cost:,.0f}"
            + (f" ({kills} kills)" if kills else "") + f" | income at the end {inc} | farm 2/0 "
            + (f"t{t20}" if t20 is not None else "not bought") + f" | lives at round ends {lives or '-'} | cash at "
            f"the end {cash} | first open economy item: " + first + " | idle cash > $700 for > 600 ticks: "
            + ("; ".join(idle) or "none") + (" | notes: " + " / ".join(notes) if notes else "")
            + (f" | CRASH {str(g['crash']).splitlines()[0]}" if g.get("crash") else ""))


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

    from bloonsim.league import pool as P

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sales", nargs="+", metavar="GLOB", help="only list the farm sales of the ladder games under "
                                                                "ladder/<GLOB>/own/r*/ written on --day")
    ap.add_argument("--day", default=None, help="YYYY-MM-DD for --sales (default today)")
    ap.add_argument("--maps", nargs="*", default=None, help="these maps (default: every map of the ladder seats)")
    ap.add_argument("--side", default=None, choices=("left", "right"), help="default: both sides with seats")
    ap.add_argument("--min-seats", type=int, default=1, help="only maps with this many ladder seats")
    ap.add_argument("--plans", nargs="*", default=[], choices=PLANS)
    ap.add_argument("--shape", nargs="*", default=[], choices=("S1",))
    ap.add_argument("--apprentice", default="measured", choices=("measured", "first"))
    ap.add_argument("--search", nargs=2, action="append", default=[], metavar=("VERSION", "ROUND"))
    ap.add_argument("--seed", default=None, metavar="FILE", help="add the plan of this search result moved to each "
                                                                  "map side by spot table index (named seed)")
    ap.add_argument("--read", nargs="*", default=[], metavar="NAME", help="plans not played: their games of an "
                    "earlier run, pvp_<NAME>_<map>_<side>_<round>, read into the tables")
    ap.add_argument("--rounds", help="ladder rounds, comma separated")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--cap-s", type=float, default=290.0, help="wall seconds a game may take")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tag", default="", help="out versions pvp_<TAG><plan>_<map>_<side>_<round> (a second run that does not "
                                              "reuse the first's games)")
    ap.add_argument("--write-plan", default=None, metavar="TEMPLATE",
                    help="only write the plan files of --maps (default: every arena map, maps_ai/arena_maps.json "
                         "'search', but TEMPLATE): TEMPLATE's plan with shape S1's spots (--apprentice)")
    ap.add_argument("--lines", nargs=2, default=None, metavar=("VERSION", "ROUND"),
                    help="only print the seat line (with the plan the game played) of every game of "
                         "ladder/VERSION/own/rROUND, by map and the bot's side")
    ap.add_argument("--peer", action="store_true", help="only play each --maps side's plan file against the eco peer "
                                                        "to the end of round 3 (search.Game.lead)")
    ap.add_argument("--fit-plans", action="store_true", help="only move every plan file's buy steps that are not "
                                                             "legal at the match's start (the HUD too) and save them")
    a = ap.parse_args(argv)
    if a.fit_plans:
        return fit_plans()
    if a.peer:
        return peer_games(a.maps or [])
    if a.lines:
        pool, gd = P.load_pool(), arena()[0]
        for g in sorted(load_games(a.lines[0], "own", int(a.lines[1])), key=lambda g: (g["map"], g["fid"])):
            pro = str(P.fixture(pool, g["fid"])["seat_row"]["side"])
            pl = PL.Plan(*(tuple(map(PL.step_from, (g.get("plan") or {}).get(x) or ())) for x in ("economy", "defence")))
            e = g.get("end") or {}
            print(f"{g['map']} {'right' if pro == 'left' else 'left'} end r{e.get('round')} t{e.get('tick')} lives "
                  f"{e.get('bot_lives')}-{e.get('opp_lives')} | " + seat_line(g, pl, gd, int(a.lines[1])), flush=True)
        return 0
    if a.write_plan:
        from bloonsim import maps_ai

        allm = json.loads(Path(maps_ai.__file__).with_name("arena_maps.json").read_text(encoding="utf-8"))["search"]
        return write_plans(a.write_plan, [m for m in a.maps or allm if m != a.write_plan], a.apprentice)
    if a.sales:
        import datetime

        return farm_sales(a.sales, a.day or datetime.date.today().isoformat())
    if not a.rounds:
        ap.error("--rounds is required")
    head = (f"plan_vs_pros: {LG.plans_words(LG.plans_id())} at the start (each plan played is saved there for its "
            f"games, each game stores its plan_sha256; the files are put back at the end)")
    print(head, flush=True)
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
    meds: dict = {}
    cnt: dict = {}  # (plan, round) -> the counted seats' rows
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
                        **{f"{s}-{a.apprentice}": lambda k: shape(mp, side, k, a.apprentice, apps) for s in a.shape},
                        **({"seed": lambda k: seeded(a.seed, mp, side, k)} if a.seed else {}),
                        **{n: lambda k: None for n in a.read}}
                names = list(make)
                for name in names:
                    for k in rounds:
                        plan, rc = make[name](k), 0
                        vid, t1 = f"pvp_{'' if plan is None else a.tag}{name}_{mp}_{side}_{k}", time.perf_counter()
                        buf = io.StringIO()
                        with contextlib.redirect_stdout(buf):
                            if plan is not None:
                                PL.save(mp, side, plan)
                                rc = LG.main_run(["--version", "worktree", "--round", str(k), "--procs", str(a.procs),
                                                  "--cap-s", str(a.cap_s), "--out-version", vid, "--fids", *fids])
                            _, vk = write_table(vid, "own", k)
                        if rc:
                            print(buf.getvalue())
                            return rc
                        games = {g["fid"]: g for g in load_games(vid, "own", k)}
                        lines.append(f"### {mp} {side} {name} r{k} " + ("(read)" if plan is None else words(plan)))
                        rows = []
                        for v in vk:
                            g = games[v["fid"]]
                            w = v.get("whole") or {}
                            b, p = w.get("B") or {}, w.get("P") or {}
                            pw = his_powers(g, int(b.get("tick") or p.get("T") or 10 ** 9))
                            cells[(v["fid"], name, k)] = verdict_cell(v)
                            meds.setdefault((name, k), []).append((b.get("eco"), p.get("eco"), b.get("lives")))
                            if pw:
                                cells[(v["fid"], name, k)] = (*cells[(v["fid"], name, k)][:2], "* " + ",".join(pw))
                            if plan is not None:
                                lines.append(seat_line(g, plan, gd, k) + (f" | his powers {','.join(pw)}" if pw else ""))
                            if w.get("counted") and not pw and b.get("eco") is not None and p.get("eco") is not None:
                                rows.append((v["fid"], b["lives"], p["lives"], b["eco"], p["eco"], not w.get("fail")))
                                cnt.setdefault((name, k), []).append(rows[-1])
                                lines.append(f"    pro {v['fid']}: " + pro_line(g, int(p.get("T") or b.get("tick")
                                                                                       or 10 ** 9)))
                        lines += [f"({time.perf_counter() - t1:.0f} s)", ""]
                        if rows:
                            m2 = lambda i: f"{statistics.median(r[i] for r in rows):,.0f}"  # noqa: E731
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

    def med(xs: list) -> str:
        xs = [x for x in xs if x is not None]
        return f"{statistics.median(xs):,.0f}" if xs else "-"

    names = list(dict.fromkeys(n for n, _k in meds))
    summ = ["", "## Medians over the seats (bot economy / pro economy, bot lives) at T(K+2)", "",
            "| plan | " + " | ".join(f"r{k} economy bot / pro | r{k} lives" for k in rounds) + " |",
            "|---|" + "---|---|" * len(rounds)]
    for n in names:
        summ.append(f"| {n} | " + " | ".join(
            f"{med([x[0] for x in meds.get((n, k), ())])} / {med([x[1] for x in meds.get((n, k), ())])} | "
            f"{med([x[2] for x in meds.get((n, k), ())])}" for k in rounds) + " |")
    summ += ["", "## Counted seats pooled over every map side: pass / counted, median bot lives, median bot economy - "
             "pro economy", "", "| plan | " + " | ".join(f"r{k} pass | r{k} lives | r{k} eco - pro" for k in rounds)
             + " |", "|---|" + "---|---|---|" * len(rounds)]
    for n in names:
        rs = {k: cnt.get((n, k), []) for k in rounds}
        summ.append(f"| {n} | " + " | ".join(
            f"{sum(r[5] for r in rs[k])}/{len(rs[k])} | {med([r[1] for r in rs[k]])} | {med([r[3] - r[4] for r in rs[k]])}"
            for k in rounds) + " |")
    text = "\n".join([head, ""] + summary + summ + [""] + out + lines + [f"{len(maps)} maps, {time.perf_counter() - t0:.0f} s"])
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
