"""The ``openings`` table (ROUND1_READING.md brief T2(a)): ``OPENINGS_r<K>.md`` beside ``TABLE_r<K>.md``.

Per seat: the pro in the seat's first three purchases (``PlaceTower`` / ``UpgradeTower`` the engine accepted,
rounds 0..K, from run P's action rows of his slot in the reference file; the record's when there is no run P), with
ticks; his class; whether he won the match (the pool seat row's ``won``); and the bot's first three purchases and
class from its ladder game. Class over the first three purchases, the :data:`NEUTRAL` towers (the Monkey Farmer:
it collects, it neither farms nor pops) left out: ``farm-first`` (an eco type of :data:`ECO_TYPES` and no defence
tower), ``tower-first`` (a defence tower and no eco type), ``both``, ``nothing``. Only the seats of the rooms of
``LadderParams.ROOMS`` (the caller filters).
"""

from __future__ import annotations

import statistics
from typing import Any, Mapping, Sequence

ECO_TYPES = frozenset({"BananaFarm", "MonkeyBank"})
#: towers that neither farm nor pop (the Monkey Farmer collects bananas): listed, left out of the class
NEUTRAL = frozenset({"MonkeyFarmer"})
BUYS = ("PlaceTower", "UpgradeTower")


def _first3(rows: Sequence[Sequence[Any]], t_max: int | None) -> list[tuple[int, str, str]]:
    """(tick, kind, tower type) of the first three accepted purchases at or before ``t_max``."""
    out = []
    for r in rows or ():
        if len(r) < 7 or r[2] not in BUYS or r[6] is False:
            continue
        if t_max is not None and int(r[0]) > int(t_max):
            continue
        out.append((int(r[0]), "place" if r[2] == "PlaceTower" else "up", str(r[3])))
        if len(out) >= 3:
            break
    return out


def classify(buys: Sequence[tuple[int, str, str]]) -> str:
    buys = [b for b in buys if b[2] not in NEUTRAL]
    if not buys:
        return "nothing"
    eco = [b for b in buys if b[2] in ECO_TYPES]
    dfn = [b for b in buys if b[2] not in ECO_TYPES]
    first_eco = buys[0][2] in ECO_TYPES
    if first_eco and not dfn:
        return "farm-first"
    if not first_eco and not eco:
        return "tower-first"
    return "both"


def _record_rows(ref: Mapping[str, Any], q: int, k: int) -> list[list[Any]]:
    """The record's own actions of slot ``q`` in rounds 0..k as ``[engine tick, round, type, tower type, ...]``."""
    off = int(ref.get("tick_offset") or 0)
    acts = ((ref.get("recorded") or {}).get(str(q)) or {}).get("actions") or {}
    rows = []
    for rr in range(0, int(k) + 1):
        for a in acts.get(str(rr)) or []:
            rows.append([int(a[0]) - off, rr, a[1], a[2], a[3], a[4], True])
    rows.sort(key=lambda r: r[0])
    return rows


def openings(games: Sequence[Mapping[str, Any]], refs: Mapping[str, Mapping[str, Any]], k: int) -> list[dict]:
    from bloonsim.league import pool as PL

    won = {str(s["seat"]): s.get("won") for s in PL.ladder_seats(PL.load_pool())}  # [pool-roles] P seats only too
    out = []
    for g in games:
        if g.get("crash") or g.get("bot_slot") is None:
            continue
        q = int(g["bot_slot"])
        mid = str(g.get("seat") or "").split("/")[0]
        ref = refs.get(mid) or {}
        sim = ref.get("sim") or {}
        if sim:
            t_max = (sim.get("round_ticks") or {}).get(str(int(k) + 1))
            pro = _first3(((sim.get("actions") or {}).get(str(q))) or [], t_max)
            src = "run P"
        else:
            pro = _first3(_record_rows(ref, q, k), None)
            src = "record"
        t_b = (g.get("round_ticks") or {}).get(str(int(k) + 1))
        bot = _first3(g.get("bot_actions") or [], t_b)
        out.append({"fid": g.get("fid"), "map": g.get("map"), "pro_seat": f"{mid}/{q}", "pro_won": won.get(f"{mid}/{q}"),
                    "pro": pro, "pro_class": classify(pro), "pro_src": src, "bot": bot, "bot_class": classify(bot),
                    "pro_towers": (ref.get("towers") or {}).get(str(q)), "bot_towers": g.get("bot_towers")})
    return out


def openings_md(rows: Sequence[Mapping[str, Any]], k: int, title: str) -> str:
    def fmt(b: Sequence[tuple[int, str, str]]) -> str:
        return ", ".join(f"t{t} {kind} {typ}" for t, kind, typ in b) or "-"

    classes = ("farm-first", "tower-first", "both", "nothing")
    lines = [f"# Openings, round {k}: {title}", "",
             "First three accepted purchases to the end of the round (pro in the seat from run P, else the record; "
             "the bot from its ladder game). Eco types: " + ", ".join(sorted(ECO_TYPES)) + "; left out of the class: "
             + ", ".join(sorted(NEUTRAL)) + f". Seats: {len(rows)}.", "",
             "## Totals", "", "| class | pro winners | pro losers | pro all | bot |", "|---|---|---|---|---|"]
    for c in classes:
        w = sum(1 for r in rows if r["pro_class"] == c and r["pro_won"] is True)
        lo = sum(1 for r in rows if r["pro_class"] == c and r["pro_won"] is False)
        lines.append(f"| {c} | {w} | {lo} | {sum(1 for r in rows if r['pro_class'] == c)} | "
                     f"{sum(1 for r in rows if r['bot_class'] == c)} |")
    for who in ("pro", "bot"):
        firsts = [r[who][0][0] for r in rows if r[who]]
        if firsts:
            lines.append(f"- {who}: first purchase tick median {statistics.median(firsts):.0f} (n {len(firsts)})")
        placed: dict[str, int] = {}
        for r in rows:
            for typ in sorted({b[2] for b in r[who] if b[1] == "place"}):
                placed[typ] = placed.get(typ, 0) + 1
        lines.append(f"- {who}: seats placing each type among the first three purchases: "
                     + ", ".join(f"{t} {n}" for t, n in sorted(placed.items(), key=lambda x: -x[1])))
    owned: dict[str, int] = {}
    unused: dict[str, int] = {}
    for r in rows:
        bought = {b[2] for b in r["bot"]}
        for t in r.get("bot_towers") or ():
            owned[t] = owned.get(t, 0) + 1
            if t not in bought:
                unused[t] = unused.get(t, 0) + 1
    lines.append("- bot loadout towers held / not bought in the first three: "
                 + ", ".join(f"{t} {owned[t]} / {unused.get(t, 0)}" for t in sorted(owned, key=lambda x: -owned[x])))
    lines += ["", "| fixture | map | pro seat | won | pro class | pro first three | bot class | bot first three |",
              "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['fid']} | {r['map']} | {r['pro_seat']} | {r['pro_won']} | {r['pro_class']} | "
                     f"{fmt(r['pro'])} | {r['bot_class']} | {fmt(r['bot'])} |")
    return "\n".join(lines) + "\n"


__all__ = ["ECO_TYPES", "classify", "openings", "openings_md"]
