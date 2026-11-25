"""Print the behavioural mismatches M1-M11 (``docs/league/SEARCH_LOOPS.md``) of a ladder round from its files on disk:
one line each, then ``round K: clean`` or ``round K: N mismatches (ids)``; exit 0 clean, 1 not. Nothing is played.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/mismatch.py --version V --round K [--to K2] [--map M]
        [--plan-from VERSION]

Sends received by the bot: the ladder json's ``pro_actions`` SendBloons rows (the recorded opponent's sends, at
their tick). The sends of the last 600 ticks are eco when the game's send queue (6 sets held, one taken per 40
ticks) takes each of them, filled from empty at the window's start, whatever the colour; a rush when one finds it
full. M1 counts a search result's stream game (no rush) past the hold bar, and a game's "does not hold" with no send
at all in the last 600 ticks; M2 is excused only by a rush in the last 600 ticks. The plan is the round's search
result (``search/<map>_<side>.json``: ``steps`` {side: {economy, defence}}, ``games``, ``wall_s``) in the round
folder of ``--plan-from`` (default ``--version``); a map side with no search result there: the map's plan file
the plan the ladder json records (``plan``; a game written before it: the map's plan file, ``plan.PLANS_DIR``, when
its sha256 is the game's ``plan_sha256``), else "plan unknown: M8 not checked".
A seat where the pro used a power not in ``BOT_POWERS`` that acts on the bot (``ON_BOT``) is outside the bot's
rules: its lines are printed marked and none counts (M5 and M8 are taken over the other seats). A pro's own economy
power (``EconomyPower_*``) leaves the seat out of M5 only; his own track or tower power leaves out nothing.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.append(str(p))

WINDOW = 600  # ticks: sends received, cash idle, eco stall
QUEUE, QUEUE_TICKS = 6, 40  # the game's send queue: sets held, ticks per set taken
# the power categories whose definitions (game_data/Assets/JSON/PowerDefinitions) target the opponent and act on his
# side: sabotage, and bloon powers on the bloons sent at him
ON_BOT = ("SabotagePower_", "BloonPower_")
NAMES = {"Chipper": "Bloonchipper", "Apprentice": "MonkeyApprentice", "Farm": "BananaFarm"}


# ---- readers, one per file kind ----
def read_games(d: Path, k: int, map_name: str | None) -> list[dict]:
    """Per seat: the ladder json, its decision-log plan records to round K+1, the plan side from the log's note."""
    from bloonsim.live.declog import iter_log

    games = []
    for f in sorted(d.glob("*.ladder.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        if map_name and g["map"] != map_name:
            continue
        log = f.with_name(f.name.replace(".ladder.json", ".jsonl.gz"))
        g["recs"] = [r for r in iter_log(log) if r.get("type") == "plan" and r["round"] <= k + 1] if log.is_file() else []
        notes = [n for r in g["recs"][:3] for n in r.get("notes") or () if n.startswith("plan ")]
        g["side"] = notes[0].split()[2].rstrip(":") if notes else "left"
        g["sends"] = [a for a in g.get("pro_actions") or () if a[2] == "SendBloons" and a[-1]]
        games.append(g)
    return games


def read_results(d: Path, map_name: str | None) -> list[dict]:
    """The round's search results (``search/<map>_<side>.json``)."""
    rs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((d / "search").glob("*.json"))]
    return [r for r in rs if not map_name or r["map"] == map_name]


def read_plans(res: list[dict]) -> dict:
    """(map, side) -> the round's plan, ``{"economy": [item], "defence": [item]}`` (as ``search-show`` reads it)."""
    return {(r["map"], side): lists for r in res for side, lists in r["steps"].items()}


def read_verdict(d: Path, k: int, map_name: str | None) -> list[dict]:
    f = d / f"verdict_r{k}.json"
    vs = json.loads(f.read_text(encoding="utf-8"))["verdicts"] if f.is_file() else []
    return [v for v in vs if not map_name or v.get("map") == map_name]


def read_clock(res: list[dict]) -> dict:
    """(map, side) -> the search's stream game (``games[0]``: ``rounds``, its round lengths from round 1; ``lives``,
    ours at each round's end) of the result that holds the side's plan."""
    return {(r["map"], side): r["games"][0] for r in res for side in r["steps"] if r.get("games")}


def clock(g: dict, srch: dict) -> list:
    """One line, not counted: per round the game's length (``round_ticks``) and our lives at its end (``snaps``)
    beside the search's stream game's."""
    st = {int(r): int(t) for r, t in (g.get("round_ticks") or {}).items()}
    glen = {r: st[r + 1] - st[r] for r in st if r + 1 in st}
    glives = {int(j): s["bot"]["lives"] for j, s in (g.get("snaps") or {}).items()}
    x = srch.get((g["map"], g["side"]))
    if not x:
        return [(None, f"clock {g['fid']} {g['side']}: no search result {g['map']}_{g['side']}")]
    slen, slives = dict(enumerate(x.get("rounds") or (), 1)), dict(enumerate(x.get("lives") or (), 1))
    rs = sorted(set(glen) & set(slen))
    far = any(abs(slen[r] - glen[r]) > 150 for r in rs)
    return [(None, f"clock {g['fid']} {g['side']}: round length game/search, lives at its end game/search: "
             + (", ".join(f"r{r} {glen[r]}/{slen[r]} ({slen[r] - glen[r]:+d}) lives {glives.get(r, '-')}/"
                          f"{slives.get(r, '-')}" for r in rs) or "none in common")
             + ("; round clock differs" if far else ""))]


# ---- helpers ----
def attack(r: dict) -> bool:
    return any(x.get("kind") == "attack" and x.get("state") == "does not hold" for x in r.get("rows") or ())


def window(g: dict, t: int) -> tuple[int, bool, str]:
    """The sends received in the last WINDOW ticks: (count, rush, text). A rush when one of them finds the send queue
    full: the queue filled by the window's sends from empty, holding QUEUE sets, taking one set per QUEUE_TICKS."""
    ws, level, last = [a for a in g["sends"] if t - WINDOW <= a[0] <= t], 0.0, t - WINDOW
    rush = False
    for a in ws:
        level, last = max(0.0, level - (a[0] - last) / QUEUE_TICKS) + 1, a[0]
        rush |= level > QUEUE
    sets = Counter(str(a[3]) + " camo" * bool(a[4]) + " regrow" * bool(a[5]) for a in ws)
    return len(ws), rush, (f"{len(ws)} sets in {WINDOW} ticks: " + ", ".join(f"{s} x{n}" for s, n in sets.items())
                           + (": rush" if rush else ": eco")) if ws else f"no sets in {WINDOW} ticks"


def line(mid: str, g: dict, t: int, rnd: int, what: str) -> tuple[str, str]:
    return mid, f"{mid} {g['fid']} t{t} r{rnd}: {what}"


def head(r: dict) -> str:
    """The record's next plan item: its queue's first line without the list's name ("economy: ")."""
    return (r.get("queue") or ["-"])[0].split(": ", 1)[-1]


def item(s: dict) -> str:
    at = f" at {s['spot'][0]:.0f},{s['spot'][1]:.0f}" if s.get("spot") else ""
    what = {"eco": f"eco {s.get('what')} to {float(s.get('income') or 0):.0f}",
            "upgrade": f"{s.get('tower')} path {s.get('path')} tier {s.get('tier')}{at}"}.get(s["kind"])
    return (what or f"{s['kind']} {s.get('tower') or s.get('what')}{at}") + (
        f" by r{s['round']}" if s.get("round") is not None else "")


# ---- checks: each returns (id, line) pairs that count, and lines printed but not counted ----
def m1(g: dict, k: int) -> list:
    """A run of "does not hold" records (gaps up to 120 ticks): counted when no send at all (eco or not) was
    received in the last 600 ticks, else printed marked."""
    out, last = [], None
    for r in g["recs"]:
        if attack(r):
            w = next(x for x in r["weighing"] if "does not hold" in x)
            if last is not None and r["round"] == last[2] and r["tick"] - last[1] <= 120:
                last[1], last[3] = r["tick"], last[3] + 1
                continue
            last = [r, r["tick"], r["round"], 1, w, window(g, r["tick"])]
            out.append(last)
    return [(None if a[5][0] else "M1", line("M1", g, a[0]["tick"], a[2], a[4] + (f" ({a[3]} records to t{a[1]})" if a[3] > 1 else "")
             + f" ({a[5][2]}" + (": sends on track, not counted)" if a[5][0] else ")"))[1]) for a in out]


def m1_search(res: list[dict]) -> list:
    """A search game that ends dead or below half lives: counted in the stream game (no rush), printed in a rush
    game."""
    from bloonsim.decision_core.plan import HALF_LIVES

    return [("M1" if i == 0 else None, f"M1 search {r['map']} {r['side']} t0 r0: game {x['name']} {x['rush']}: "
             f"{x['lost']} lives lost, lives at round ends {x.get('lives')}"
             + ("" if i == 0 else " (a rush game: not counted)"))
            for r in res for i, x in enumerate(r.get("games") or ()) if x.get("dead") or x["scored"] < HALF_LIVES]


def m2(g: dict, k: int) -> list:
    out = []
    for r in g["recs"]:
        taken = [x for x in r["weighing"] if x.startswith("answer taken: new ") or x == "answer taken: Tower Boost"]
        taken += ["ActivatePower Tower Boost" for a in r.get("acts") or () if "TowerPower_Boost" in a
                  and "answer taken: Tower Boost" not in taken]
        for x in taken:
            mid, s = line("M2", g, r["tick"], r["round"], x)
            _, rush, why = window(g, r["tick"])
            out.append((None if rush else mid, s + f" ({why}" + (": not a mismatch)" if rush else ")")))
    return out


def m3(g: dict, k: int) -> list:
    return [line("M3", g, r["tick"], r["round"], a) for r in g["recs"] for a in r.get("acts") or ()
            if a.startswith("SellTower")]


def m4(g: dict, k: int, v: dict | None) -> list:
    """Counted: dead; lives under 75 at any snapshot; under 100 at a snapshot before round 7; under the pro's by more
    than 5 at a round end while the economy there is not above the pro's (behind on both). Behind on lives only:
    printed, not counted."""
    out = []
    v = v or {}
    for at, src in (("T(K+1)", v), ("T(K+2)", v.get("whole") or {})):
        b, p = src.get("B") or {}, src.get("P") or {}
        if b.get("lives") is not None and p.get("lives") is not None and b["lives"] < p["lives"] - 5:
            ahead = b.get("eco") is not None and p.get("eco") is not None and b["eco"] > p["eco"]
            mid, s = line("M4", g, b.get("tick", 0), b.get("round", 0), f"lives {b['lives']} vs pro {p['lives']} at {at}")
            out.append((None, s + f" (economy {b['eco']:.0f} above the pro's {p['eco']:.0f}: behind on lives only, "
                                  "not counted)") if ahead else (mid, s))
    low = [(s["bot"]["lives"], s["bot"]["tick"], s["bot"]["round"]) for s in (g.get("snaps") or {}).values()]
    low += [(r["state"]["me"]["lives"], r["tick"], r["round"]) for r in g["recs"]]
    lo = min(low, default=None)
    if lo is not None and lo[0] < 75:
        out.append(line("M4", g, lo[1], lo[2], f"lives {lo[0]} < 75"))
    early = min((x for x in low if x[2] < 7), default=None)
    if early is not None and 75 <= early[0] < 100:
        out.append(line("M4", g, early[1], early[2], f"lives {early[0]} < 100 before round 7"))
    if (g.get("end") or {}).get("bot_dead"):
        out.append(line("M4", g, g["end"]["tick"], g["end"]["round"], "dead"))
    return out


def m5(vs: list[dict], k: int) -> list:
    """Over the counted verdicts, less those where the pro used his own economy power (``p_powers`` EconomyPower_*)."""
    eco = {v["fid"]: [p for p in v["whole"].get("p_powers") or () if p.startswith("EconomyPower_")] for v in vs}
    rows = [(v["fid"], v["whole"]["B"]["eco"], v["whole"]["P"]["eco"]) for v in vs
            if v.get("counted") and not eco[v["fid"]] and v["whole"].get("B", {}).get("eco") is not None
            and v["whole"].get("P", {}).get("eco")]
    under = [(f, b / p) for f, b, p in rows if b < 0.97 * p]
    left = [f"{f} {'+'.join(p)}" for f, p in eco.items() if p]
    out = [(None, f"M5 r{k + 1}: left out, the pro's own economy power: " + ", ".join(left))] if left else []
    out += [("M5" if len(under) > 1 else None,
            f"M5 {f} r{k + 1}: economy {x:.3f} of the pro's" + ("" if len(under) > 1 else " (one seat: not counted)"))
           for f, x in under]
    if len(rows) > 1 and statistics.median(b for _, b, _ in rows) < statistics.median(p for _, _, p in rows):
        out.append(("M5", f"M5 all r{k + 1}: economy median {statistics.median(b for _, b, _ in rows):.0f} "
                          f"< pros' {statistics.median(p for _, _, p in rows):.0f}"))
    return out


_GD: list = []


def price(head: str) -> float | None:
    """The price of the plan step a queue line names ("farm 2/0 at 20,20 by round 4": the upgrade to it, the
    cheaper path when both tiers are up; "Chipper at ..": the tower), from the arena's game data; None for others."""
    m = re.match(r"(\w+)( (\d)/(\d))? at ", head)
    typ = m and next((v for n, v in NAMES.items() if n.lower() == m.group(1).lower()), None)
    if not typ:
        return None
    if not _GD:
        from ladder_lib.search import arena

        _GD.append(arena()[0])
    t = _GD[0].towers[typ]
    if not m.group(2):
        return float(t.base_cost)
    tiers = (int(m.group(3)), int(m.group(4)))
    return min((float(t.upgrade_prices[p][n - 1]) for p, n in enumerate(tiers) if n > 0), default=None)


def m6(g: dict, k: int) -> list:
    """A stretch of records with cash > $700 for more than WINDOW ticks; not counted when at every record of it the
    queue's next step is eco (sent as the queue takes it), costs more than the cash held (saving for the next plan
    step) or is played there."""
    out, run = [], []
    recs = g["recs"] + [{"tick": (g.get("end") or {}).get("tick", 0), "round": k + 1, "state": {"me": {"cash": 0}},
                         "queue": [], "end": True}]
    for r in recs:
        c = r["state"]["me"]["cash"]
        if c > 700:
            run.append(r)
            continue
        if run and r["tick"] - run[0]["tick"] > WINDOW:
            mid, s = line("M6", g, run[0]["tick"], run[0]["round"],
                          f"cash {run[0]['state']['me']['cash']:.0f} > 700 for {r['tick'] - run[0]['tick']} ticks")
            heads = [(head(x), x["state"]["me"]["cash"]) for x in run]
            saving = [(h, price(h)) for h, cash in heads if (price(h) or 0) > cash]
            if saving and all(h.startswith("eco ") or (price(h) or 0) > cash or x.get("acts")
                              for x, (h, cash) in zip(run, heads)):
                out.append((None, s + f" (saving for the next plan step: {saving[-1][0]}, ${saving[-1][1]:.0f}: "
                                      "not counted)"))
            else:
                out.append((mid, s))
        run = []
    return out


def m7(g: dict, k: int) -> list:
    """A stretch of records from round 2 with cash >= $100 and no "does not hold", ended by an eco send, by a record
    outside it or by the game's end; the plan's next step at its start is shown."""
    out, since = [], None
    end = {"tick": (g.get("end") or {}).get("tick", 0), "round": k + 1, "state": {"me": {"cash": 0}}, "acts": [],
           "rows": []}
    for r in g["recs"] + [end]:
        ok = (r is not end and r["round"] >= 2 and r["state"]["me"]["cash"] >= 100 and not attack(r)
              and not any("SendBloons" in a for a in r.get("acts") or ()))
        if ok and since is None:
            since = r
        elif not ok and since is not None:
            if r["tick"] - since["tick"] > WINDOW:
                h = head(since)
                mid, s = line("M7", g, since["tick"], since["round"], f"no eco send for {r['tick'] - since['tick']} "
                              f"ticks, cash {since['state']['me']['cash']:.0f}, the position holds; next plan step: {h}")
                eco = h.startswith("eco ")
                out.append((mid if eco else None, s + ("" if eco else " (the plan's next step is not eco: not counted)")))
            since = None
    return out


def items_of(lists: dict) -> list[dict]:
    """A plan's items, economy then defence (``plan.Plan.all``'s order)."""
    return [*(lists.get("economy") or ()), *(lists.get("defence") or ())]


def on_board(items: list[dict], snap: dict) -> list[bool]:
    """Per plan item (economy then defence) whether it is done on a snapshot (``towers`` [type, p1, p2, x, y],
    ``income``): a buy item takes the nearest tower of its type no earlier item took, an upgrade item's tower is its
    buy item's, an eco item's income is reached."""
    free, at, out = [list(t) for t in snap.get("towers") or ()], {}, []
    for s in items:
        if s["kind"] == "eco":
            out.append(float(snap.get("income") or 0) + 1e-6 >= float(s.get("income") or 0))
            continue
        key = (s.get("tower"), tuple(s.get("spot") or ()))
        if s["kind"] == "buy":
            t = min((t for t in free if t[0] == s["tower"]), key=lambda t: math.dist(t[3:5], s["spot"]), default=None)
            if t is not None:
                free.remove(t)
            at[key] = t
        t = at.get(key)
        out.append(t is not None and (s["kind"] == "buy" or t[1 + int(s.get("path") or 0)] >= int(s.get("tier") or 0)))
    return out


def out_of_order(g: dict) -> list:
    """An economy item that leaves the record's queue (done) while an item listed before it stays open; an open eco
    item the bot has sent no set of yet is passed over by ``plan.next`` (its send not allowed yet) and is not one.
    A record whose queue window moved (an item new to it listed before one that stays: an item open again) or whose
    notes move a plan spot (the item's words change) is skipped."""
    out, prev, sent = [], None, set()
    for r in g["recs"]:
        q = [x.split(": ", 1)[1] for x in r.get("queue") or () if x.startswith("economy: ")]
        stay = [j for j, x in enumerate(q) if prev and x in prev]
        moved = any(" moved to " in n or "the tower stands at" in n for n in r.get("notes") or ())
        if prev is not None and not moved and not any(x not in prev and stay and j < stay[-1] for j, x in enumerate(q)):
            for j, x in enumerate(prev):
                before = [y for y in prev[:j] if y in q and not (y.startswith("eco ") and y.split("(")[-1][:-1] not in sent)]
                if x not in q and before:
                    out.append(line("M8", g, r["tick"], r["round"], f"economy item {x} bought while {before[0]}, "
                                    "before it in the list, is open"))
        sent |= {m[1] for a in r.get("acts") or () if (m := re.match(r"SendBloons\(bloonset='(\w+)'", a))}
        prev = q
    return out


def twice(g: dict, lists: dict) -> list:
    """A tower type placed (accepted, ``bot_actions``) more times than the answers that placed a new one of it
    ("answer taken: new <tower>" in a record that issued a placement) and the plan's buy items of it."""
    placed = Counter(a[3] for a in g.get("bot_actions") or () if a[2] == "PlaceTower" and a[-1])
    new = Counter(next((v for n, v in NAMES.items() if x.split()[3].lower() == n.lower()), x.split()[3])
                  for r in g["recs"] if any(a.startswith("PlaceTower") for a in r.get("acts") or ())
                  for x in r.get("weighing") or () if x.startswith("answer taken: new "))
    items = Counter(s["tower"] for s in items_of(lists) if s["kind"] == "buy")
    end = g.get("end") or {}
    return [line("M8", g, end.get("tick", 0), end.get("round", 0), f"{t} placed {n} times: {new[t]} answers placed a "
                 f"new one, the plan has {items[t]} of it") for t, n in placed.items() if n - new[t] > items[t]]


def item_price(s: dict) -> float | None:
    """A buy or upgrade item's price from the arena's game data; None for an eco item."""
    if s["kind"] == "eco":
        return None
    if not _GD:
        from ladder_lib.search import arena

        _GD.append(arena()[0])
    t = _GD[0].towers[s["tower"]]
    return float(t.base_cost) if s["kind"] == "buy" else float(t.upgrade_prices[int(s["path"])][int(s["tier"]) - 1])


def m8(games: list[dict], plans: dict, k: int) -> list:
    """Per seat: each plan item not done on the board at the game's end (a defence item with round r: at the start
    of round r when the game has that snapshot), counted when so in half the side's seats or more. Printed only: a
    defence item without a round (the reaction's); an economy item from the first one not done on, when that one is
    an eco item or costs more than the cash at the game's end (the executor is saving for it, the list behind it
    waits). Then the economy list bought out of order and a tower type bought twice for one item."""
    bad: dict = {}
    for g in games:
        lists = plans.get((g["map"], g["side"])) or {}
        items, ne = items_of(lists), len(lists.get("economy") or ())
        snaps = {int(j): s["bot"] for j, s in (g.get("snaps") or {}).items()}
        if not items or not snaps:
            continue
        last = on_board(items, snaps[max(snaps)])
        first = next((i for i in range(ne) if not last[i]), None)
        p = None if first is None else item_price(items[first])
        saving = first is not None and (p is None or p > snaps[max(snaps)]["cash"])
        for i, s in enumerate(items):
            r = s.get("round") if i >= ne else None
            if not (on_board(items, snaps[r - 1])[i] if r is not None and r - 1 in snaps else last[i]):
                why = ("the reaction's item" if i >= ne and r is None else
                       f"saving: item {first} {item(items[first])} costs {'an eco send' if p is None else f'${p:.0f}'}, "
                       f"cash ${snaps[max(snaps)]['cash']:.0f} at the end" if i < ne and saving else None)
                bad.setdefault((g["map"], g["side"], i), []).append((g, why))
    n = Counter((g["map"], g["side"]) for g in games)
    out = []
    for (mp, sd, i), gs in sorted(bad.items(), key=lambda x: x[0]):
        s, m = items_of(plans[(mp, sd)])[i], sum(1 for _, why in gs if not why)
        for g, why in gs:
            mid = "M8" if not why and 2 * m >= n[(mp, sd)] else None
            end = g.get("end") or {}
            out.append((mid, line("M8", g, end.get("tick", 0), end.get("round", 0), f"item {i} {item(s)}: not bought "
                                  f"({len(gs)} of {n[(mp, sd)]} seats)")[1]
                        + (f" ({why}: not counted)" if why else "" if mid else " (under half the seats: not counted)")))
    for g in games:
        out += out_of_order(g) + twice(g, plans.get((g["map"], g["side"])) or {})
    return out


def m9(g: dict, k: int) -> list:
    rhs = [r for r in g["recs"] for a in r.get("acts") or () if "TrackPower_RedHotSpikes" in a and r["round"] < 3]
    return [line("M9", g, rhs[2]["tick"], rhs[2]["round"], f"Red Hot Spikes x{len(rhs)} before round 3 (t"
                 + ", t".join(str(r["tick"]) for r in rhs) + ")")] if len(rhs) >= 3 else []


def m10(plans: dict) -> list:
    """A plan item that is a sale, a boost or a power (any kind but buy / upgrade / eco, or a power's name)."""
    return [("M10", f"M10 plan {mp} {sd} t0 r0: {k} item {i} {item(s)}")
            for (mp, sd), lists in plans.items() for k in ("economy", "defence") for i, s in enumerate(lists.get(k) or ())
            if s["kind"] not in ("buy", "upgrade", "eco") or re.search(r"Power|Boost|Spikes", str(s.get("tower") or s.get("what")))]


def m11(res: list[dict]) -> list:
    return [("M11", f"M11 search {r['map']} {r['side']} t0 r0: {r['wall_s']:.0f} s > 180, {r['nodes']} plans valued")
            for r in res if float(r.get("wall_s") or 0) > 180]


def off_rules(g: dict) -> list[str]:
    """The powers the pro used in the seat (``pro_actions`` ActivatePower rows) that act on the bot (``ON_BOT``) and
    that ``BOT_POWERS`` does not have."""
    from bloonsim.league.game import BOT_POWERS

    return sorted({str(a[3]) for a in g.get("pro_actions") or () if a[2] == "ActivatePower" and a[3] not in BOT_POWERS
                   and str(a[3]).startswith(ON_BOT)})


def seat_lines(games: list[dict], vs: dict, plans: dict, k: int, ends: dict) -> list:
    """The checks of these seats: per game (its clock line first), then M5 over their verdicts and M8 over their
    plan sides."""
    found: list = []
    for g in games:
        found += clock(g, ends)
        for f in (m1, m2, m3, m6, m7, m9):
            found += f(g, k)
        found += m4(g, k, vs.get(g["fid"]))
    fids = {g["fid"] for g in games}
    known = [g for g in games if not g.get("plan_unknown")]
    found += [(None, line("M8", g, 0, 0, "plan unknown: M8 not checked")[1]) for g in games if g not in known]
    return found + m5([v for f, v in vs.items() if f in fids], k) + m8(known, plans, k)


def file_plan(g: dict) -> dict | None:
    """The plan the game played, ``{"economy": [item], "defence": [item]}``: the ladder json's ``plan``; a game
    written before that key: the map's plan file (``plan.PLANS_DIR``) when its sha256 is the game's ``plan_sha256``;
    None otherwise."""
    from ladder_lib.game import plan_lists, plan_sha256

    if g.get("plan") is not None:
        return g["plan"]
    if not g.get("plan_sha256") or plan_sha256(g["map"]) != g["plan_sha256"]:
        return None
    return plan_lists(g["map"], g["side"])


def check(version: str, k: int, map_name: str | None, plan_from: str | None = None) -> int:
    from ladder_lib.params import out_dir

    d = out_dir(version, "own", k)
    if not d.is_dir():
        print(f"round {k}: no results at {d}")
        return 1
    res = read_results(out_dir(plan_from, "own", k) if plan_from else d, map_name)
    games, plans = read_games(d, k, map_name), read_plans(res)
    searched = set(plans)
    for g in games:
        if (g["map"], g["side"]) not in searched:
            p = file_plan(g)
            g["plan_unknown"] = p is None
            if p is not None:
                plans[(g["map"], g["side"])] = p
    vs = {v["fid"]: v for v in read_verdict(d, k, map_name)}
    off, ends = {g["fid"]: p for g in games if (p := off_rules(g))}, read_clock(res)
    for r in res:
        print(f"search {r['map']} {r['side']} r{r['k']}: value {r['val']} (empty plan {r.get('empty', '-')}), {r['nodes']} plans "
              f"valued, {r['wall_s']} s; stream game round lengths {r['games'][0].get('rounds')}, lives at their ends "
              f"{r['games'][0].get('lives')}")
    for f, v in vs.items():
        w = v.get("whole") or {}
        b, p = w.get("B") or {}, w.get("P") or {}
        print(f"seat {f}: {'fail ' + ','.join(w.get('failed') or ()) if w.get('fail') else 'pass'}, lives {b.get('lives')}/"
              f"{p.get('lives')}, economy {b.get('eco') or 0:.0f}/{p.get('eco') or 0:.0f} (bot/pro at T({k + 2}))")
    found = seat_lines([g for g in games if g["fid"] not in off], vs, plans, k, ends)
    for g in games:
        if g["fid"] in off:
            mark = f" (pro used {', '.join(off[g['fid']])}: seat outside the rules, not counted)"
            found += [(None, s + mark) for _, s in seat_lines([g], vs, plans, k, ends)]
    found += m10(plans) + m1_search(res) + m11(res)
    for _, s in found:
        print(s)
    ids = sorted({m for m, _ in found if m}, key=lambda x: int(x[1:]))
    n = sum(1 for m, _ in found if m)
    left = (f"; {len(off)} seats left out: the pro used a power outside the bot's rules ("
            + ", ".join(f"{f} {'+'.join(p)}" for f, p in off.items()) + ")") if off else ""
    print((f"round {k}: clean" if not n else f"round {k}: {n} mismatches ({', '.join(ids)})") + left)
    return 1 if n else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--to", type=int, default=None, help="rounds K..TO, stopping at the first that is not clean")
    ap.add_argument("--map", default=None)
    ap.add_argument("--plan-from", default=None, metavar="VERSION", help="the version whose round folder holds the "
                    "search results (default --version)")
    a = ap.parse_args(argv)
    for k in range(a.k, (a.to or a.k) + 1):
        if check(a.version, k, a.map, a.plan_from):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
