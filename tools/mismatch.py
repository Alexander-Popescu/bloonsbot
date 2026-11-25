"""Print the behavioural mismatches M1-M11 (``docs/league/SEARCH_LOOPS.md``) of a ladder round from its files on disk:
one line each, then ``round K: clean`` or ``round K: N mismatches (ids)``; exit 0 clean, 1 not. Nothing is played.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/mismatch.py --version V --round K [--to K2] [--map M]

Sends received by the bot: the ladder json's ``pro_actions`` SendBloons rows (the recorded opponent's sends, at
their tick). The sends of the last 600 ticks are eco when the game's send queue (6 sets held, one taken per 40
ticks) takes each of them, filled from empty at the window's start, whatever the colour; a rush when one finds it
full. M1 counts the search log's "the plan alone keeps" lives below 150 by more than the log's spare, and a game's
"does not hold" with no send at all in the last 600 ticks; M2 is excused only by a rush in the last 600 ticks.
A seat where the pro used a power not in ``BOT_POWERS`` that acts on the bot (``ON_BOT``) is outside the bot's
rules: its lines are printed marked and none counts (M5 and M8 are taken over the other seats). A pro's own economy
power (``EconomyPower_*``) leaves the seat out of M5 only; his own track or tower power leaves out nothing.
"""

from __future__ import annotations

import argparse
import json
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


def read_plans(d: Path, map_name: str | None) -> dict:
    """(map, side) -> the stored plan's steps of round K (``search/<map>_<side>.json``, as ``search-show`` reads it),
    with the line's eco counts beside them."""
    plans = {}
    for f in sorted((d / "search").glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        if map_name and r["map"] != map_name:
            continue
        for side, steps in r["steps"].items():
            for st, ln in zip(steps, r["line"]):
                st["n"] = (ln[6][1] or 1) if st["kind"] == "eco" and isinstance(ln[6], list) else 1
            plans[(r["map"], side)] = steps
    return plans


def read_verdict(d: Path, k: int, map_name: str | None) -> list[dict]:
    f = d / f"verdict_r{k}.json"
    vs = json.loads(f.read_text(encoding="utf-8"))["verdicts"] if f.is_file() else []
    return [v for v in vs if not map_name or v.get("map") == map_name]


def read_search_logs(d: Path, map_name: str | None) -> list[tuple[str, float, int, int, str]]:
    """(map side, seconds, lives the plan alone keeps, spare (0 when the log has none), the line) of each search
    log's result line."""
    out = []
    for f in sorted((d / "search" / "_proc").glob("*.log")):
        text = f.read_text(encoding="utf-8", errors="replace")
        sp = re.search(r"spare (\d+)", text)
        for ln in text.splitlines():
            m = re.match(r"(\S+) (\S+) r\d+: value .*?the plan alone keeps (\d+) lives, ([\d.]+) s, ", ln)
            if m and (not map_name or m[1] == map_name):
                out.append((f"{m[1]} {m[2]}", float(m[4]), int(m[3]), int(sp[1]) if sp else 0, ln[:160]))
    return out


def read_clock(d: Path) -> dict:
    """(map, side) -> {round M: tick} from each search log's "round N over" lines: the first fork end of the best
    line, "ends r<M>+<o> (t<tick>", round M starting (round M-1 ending) at tick - o."""
    out: dict = {}
    for f in sorted((d / "search" / "_proc").glob("*.log")):
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"^round \d+ over:.*?ends r(\d+)\+(\d+) \(t(\d+)", text, re.M):
            out.setdefault(tuple(f.stem.rsplit("_", 1)), {})[int(m[1])] = int(m[3]) - int(m[2])
    return out


def clock(g: dict, ends: dict) -> list:
    """One line, not counted: the game's round starts (``round_ticks``) beside the search's for the rounds both have."""
    game = {int(r): int(t) for r, t in (g.get("round_ticks") or {}).items()}
    srch = ends.get((g["map"], g["side"])) or {}
    rs = sorted(set(game) & set(srch))
    far = any(abs(srch[r] - game[r]) > 150 for r in rs)
    return [(None, f"clock {g['fid']} {g['side']}: round starts game/search (search log fork ends) "
             + (", ".join(f"r{r} {game[r]}/{srch[r]} ({srch[r] - game[r]:+d})" for r in rs)
                or ("none in common" if srch else f"no search log {g['map']}_{g['side']}"))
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


def m1_search(logs: list) -> list:
    return [("M1", f"M1 search {side} t0 r0: the plan alone loses {150 - kept} lives, spare {spare}: {ln}")
            for side, _, kept, spare, ln in logs if 150 - kept > spare]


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
            heads = [((x.get("queue") or ["-"])[0], x["state"]["me"]["cash"]) for x in run]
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
                head = (since.get("queue") or ["-"])[0]
                mid, s = line("M7", g, since["tick"], since["round"], f"no eco send for {r['tick'] - since['tick']} "
                              f"ticks, cash {since['state']['me']['cash']:.0f}, the position holds; next plan step: {head}")
                eco = head.startswith("eco ")
                out.append((mid if eco else None, s + ("" if eco else " (the plan's next step is not eco: not counted)")))
            since = None
    return out


def m8(games: list[dict], plans: dict, k: int) -> list:
    """Each plan step matched in order to the first unused bot action of its kind and name (eco: its count of sends)."""
    kinds = {"buy": "PlaceTower", "upgrade": "UpgradeTower", "eco": "SendBloons", "power": "ActivatePower"}
    bad: dict = {}
    for g in games:
        steps = plans.get((g["map"], g["side"])) or []
        acts, used = g.get("bot_actions") or [], set()
        starts = {int(r): int(t) for r, t in (g.get("round_ticks") or {}).items()}
        end = (g.get("end") or {}).get("tick", 0)
        for i, st in enumerate(steps):
            due = (0 if st["round"] == 0 else starts.get(st["round"], 10 ** 9)) + st["offset"]
            name = st.get("tower") or st.get("what")
            hit = [j for j, a in enumerate(acts) if j not in used and a[2] == kinds.get(st["kind"]) and a[3] == name]
            hit = hit[:st.get("n", 1)]
            used.update(hit)
            if not hit:
                why = "never played" if end > due + 300 else None
            elif acts[hit[0]][-1] is False:
                why = f"refused at t{acts[hit[0]][0]}"
            elif acts[hit[0]][0] > due + 300:
                why = f"played at t{acts[hit[0]][0]}, {acts[hit[0]][0] - due} ticks late"
            else:
                why = None
            if why:
                bad.setdefault((g["map"], g["side"], i), []).append((g, due, st, why))
    n = {(g["map"], g["side"]): sum(1 for x in games if (x["map"], x["side"]) == (g["map"], g["side"])) for g in games}
    per: dict = {}  # seat -> [(step, due, st, why, counted)], a line per run of consecutive steps
    for (mp, sd, i), rows in sorted(bad.items(), key=lambda x: x[0]):
        for g, due, st, why in rows:
            per.setdefault(g["fid"], (g, []))[1].append((i, due, st, why, 2 * len(rows) >= n[(mp, sd)], len(rows)))
    out = []
    for g, rows in per.values():
        runs: list = []
        for r in rows:
            if runs and r[0] == runs[-1][-1][0] + 1 and r[3].split()[0] == runs[-1][-1][3].split()[0]:
                runs[-1].append(r)
            else:
                runs.append([r])
        for run in runs:
            i, due, st, why, _, m = run[0]
            mid = "M8" if any(x[4] for x in run) else None
            s = line("M8", g, due, st["round"], f"step {i} r{st['round']}+{st['offset']} {st['kind']} "
                     f"{st.get('tower') or st.get('what')}: {why} ({m} of {n[(g['map'], g['side'])]} seats)"
                     + (f", to step {run[-1][0]} ({len(run)} steps)" if len(run) > 1 else ""))[1]
            out.append((mid, s + ("" if mid else " (under half the seats: not counted)")))
    return out


def m9(g: dict, k: int) -> list:
    rhs = [r for r in g["recs"] for a in r.get("acts") or () if "TrackPower_RedHotSpikes" in a and r["round"] < 3]
    return [line("M9", g, rhs[2]["tick"], rhs[2]["round"], f"Red Hot Spikes x{len(rhs)} before round 3 (t"
                 + ", t".join(str(r["tick"]) for r in rhs) + ")")] if len(rhs) >= 3 else []


def m10(plans: dict) -> list:
    return [("M10", f"M10 plan {mp} {sd} t0 r{st['round']}: step {i} {st['kind']} {st.get('tower') or st.get('what')}")
            for (mp, sd), steps in plans.items() for i, st in enumerate(steps)
            if st["kind"] == "sell" or "Boost" in str(st.get("what"))]


def m11(logs: list) -> list:
    return [("M11", f"M11 search {side} t0 r0: {s:.0f} s > 180: {ln}") for side, s, _, _, ln in logs if s > 180]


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
    return found + m5([v for f, v in vs.items() if f in fids], k) + m8(games, plans, k)


def check(version: str, k: int, map_name: str | None) -> int:
    from ladder_lib.params import out_dir

    d = out_dir(version, "own", k)
    if not d.is_dir():
        print(f"round {k}: no results at {d}")
        return 1
    games, plans = read_games(d, k, map_name), read_plans(d, map_name)
    vs = {v["fid"]: v for v in read_verdict(d, k, map_name)}
    off, ends = {g["fid"]: p for g in games if (p := off_rules(g))}, read_clock(d)
    found = seat_lines([g for g in games if g["fid"] not in off], vs, plans, k, ends)
    for g in games:
        if g["fid"] in off:
            mark = f" (pro used {', '.join(off[g['fid']])}: seat outside the rules, not counted)"
            found += [(None, s + mark) for _, s in seat_lines([g], vs, plans, k, ends)]
    logs = read_search_logs(d, map_name)
    found += m10(plans) + m1_search(logs) + m11(logs)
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
    a = ap.parse_args(argv)
    for k in range(a.k, (a.to or a.k) + 1):
        if check(a.version, k, a.map):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
