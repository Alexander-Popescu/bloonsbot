"""Derived tables and opponent priors from the real-match dataset (:mod:`bloonsim.trace.dataset`).

Input: the match records of ``matches.jsonl``. Output (``tables.json``, ``priors.json``), all grouped by
``"<mode>/<ruleset>"`` (``Arena/Default`` for ordinary Battles TV matches; ``Arena/Speed_Bananza`` is a different
economy and is never pooled with it):

* ``send_timing[map][round]`` (and ``"*"`` over maps): sends, sender-rounds, ticks after the round start
  (quantiles of every send and of each sender-round's first send), spacing between a player's consecutive sends in
  the round, bloonset counts, camo / regen / Bloon-Boost-covered fractions, cost per sender-round.
* ``rushes``: every rush event (definition below) with its composition, family, the sender's income and cash, the
  defender's lives before / after and whether they held, and the defender's response (defensive actions after the
  first rush bloon spawned, the reaction delay, powers used).
* ``reaction``: the human reaction delay distribution (first defensive action after a rush's first spawn) next to
  the baseline gap between defensive actions outside rushes.
* ``openings[map]``: the first ``OPENING_N`` placements per player (tower, position, tick, round), the upgrades on
  them before round ``OPENING_ROUNDS``, and counts of opening keys (first three tower types).
* ``powers``: per power, uses with round and ticks after the round start; per category.
* ``eco[map][round]``: income, cash, board value and lives at the round start, sends and eco gained per round.
* ``farms``: per player farms, tiers, banks, Monkey Farmers, farm sells, collections per round.

Rush (``RUSH_*``): a cluster of one player's sends with gaps of at most ``RUSH_GAP_TICKS`` whose total cost is at
least ``max(RUSH_MIN_COST, RUSH_INCOME_MULT x the sender's income before the first send)``. Its ``family`` is the
coarse class of the bloon that carries the largest share of its cost (:data:`FAMILIES`). The defender's lives
``before`` are those at the first send, ``after`` the minimum until ``RUSH_WINDOW_TICKS`` after the last rush wave
finished spawning (natural-round leaks in that window count too). The reaction delay is measured from the first
spawn of a rush wave on the defender's track (the wave reaching the head of the sent queue) to the defender's first
defensive action (:data:`DEFENSIVE_TYPES`; eco sends are not reactions).

Priors (``priors.json``, :class:`OpponentPriors`): ``rush_rate`` (P(a rush of family f starts in round r | the
sender's income and cash at the round start); one outcome per sender-round, the family of its costliest rush or
none; additive smoothing and back-off from (round bucket, income
bucket, cash bucket) to (round bucket, income bucket) to (round bucket) to all rounds), ``rush_size`` (rush cost
in units of the sender's income and of its cash; ``cash_over_income`` = the sender's cash at the rush over its
income; ``bank_payouts`` / ``bank_rate`` = the bank-up before the rush, extracted from the match record's sends by
:func:`_bank_up`: payouts since the sender's last eco send and the share of income banked over them; read by
``decision.bounds.OpponentCashModel.from_priors``),``reaction_delay`` (empirical quantiles plus a log-normal fit) and
``opening_clusters`` (smoothed frequencies per map). Consumers: the belief / opponent model and the priced
insurance rule (ROADMAP B6) read ``p_rush`` and ``rush_size``; evaluation and rollouts sample ``reaction_delay``.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from numpy.random import Generator  # the caller's seeded generator; this module never creates or seeds one

TABLES_VERSION = 1
RUSH_GAP_TICKS = 180
RUSH_MIN_COST = 250.0
RUSH_INCOME_MULT = 1.0
RUSH_WINDOW_TICKS = 1800
#: an eco send: income change per dollar at least this (= ``bounds.json`` lenient ``eco_send_min_ratio``; plain
#: Red..Rainbow sets 0.04, WhiteSpaced 0.033, Zebra / Lead groups and camo / regrow below)
ECO_SEND_MIN_RATIO = 0.035
#: ticks between income payouts (6 s at 60 ticks/s): the unit of ``payouts_since_eco_send``
PAYOUT_TICKS = 360
#: Bloon power uses within this many ticks of a send mark it as boosted
BOOST_WINDOW_TICKS = 720
OPENING_N = 5
OPENING_ROUNDS = 6
DEFENSIVE_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "UseAbility", "TowerCommand",
                   "ActivatePower")
#: power categories that defend (a Bloon / Economy / Sabotage power is not a reaction to a rush)
DEFENSIVE_POWER_CATEGORIES = ("Tower", "Track")
FAMILIES = ("RBG", "YP", "BWZ", "Lead", "Rainbow", "Ceramic", "Blimp")
_FAMILY_OF = {"Red": "RBG", "Blue": "RBG", "Green": "RBG", "Yellow": "YP", "Pink": "YP", "Black": "BWZ",
              "White": "BWZ", "Zebra": "BWZ", "Lead": "Lead", "Rainbow": "Rainbow", "Ceramic": "Ceramic",
              "MOAB": "Blimp", "BFB": "Blimp", "ZOMG": "Blimp", "DDT": "Blimp", "BAD": "Blimp"}
ROUND_BUCKETS = ((1, 5), (6, 10), (11, 15), (16, 20), (21, 25), (26, 30), (31, 999))
INCOME_EDGES = (300.0, 500.0, 800.0, 1200.0)
CASH_EDGES = (500.0, 1500.0, 4000.0)
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)
#: maps the decision layer plays (decision/arena.py MAPS) plus the other competitive maps (tools/diff_streams.py)
COVERAGE_MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam", "cards", "temple", "swamp", "inlets",
                 "airfield", "mine", "interchange")
#: player kinds that are real humans
HUMAN_KINDS = ("battles_tv", "private")


def family_of(bloon: str) -> str:
    return _FAMILY_OF.get(bloon, "RBG")


def group_of(rec: dict[str, Any]) -> str:
    return f"{rec.get('mode')}/{rec.get('ruleset')}"


def round_bucket(r: int) -> str:
    for lo, hi in ROUND_BUCKETS:
        if lo <= r <= hi:
            return f"{lo}-{hi}" if hi < 999 else f"{lo}+"
    return "0"


def _bucket(x: float | None, edges: Sequence[float]) -> str:
    if x is None:
        return "?"
    for i, e in enumerate(edges):
        if x < e:
            return f"<{e:g}" if i == 0 else f"{edges[i - 1]:g}-{e:g}"
    return f">={edges[-1]:g}"


def income_bucket(x: float | None) -> str:
    return _bucket(x, INCOME_EDGES)


def cash_bucket(x: float | None) -> str:
    return _bucket(x, CASH_EDGES)


def quantiles(xs: Iterable[float], qs: Sequence[float] = QUANTILES) -> dict[str, float] | None:
    a = np.asarray(list(xs), dtype=float)
    if a.size == 0:
        return None
    out = {f"p{int(round(q * 100))}": float(np.quantile(a, q)) for q in qs}
    out["mean"] = float(a.mean())
    out["n"] = int(a.size)
    return out


def _lives_at(lives: list[list[int]], tick: int) -> int | None:
    v = None
    for t, l in lives:
        if t <= tick:
            v = l
        else:
            break
    return v


def _min_lives(lives: list[list[int]], t0: int, t1: int) -> int | None:
    v = _lives_at(lives, t0)
    for t, l in lives:
        if t0 < t <= t1:
            v = l if v is None else min(v, l)
    return v


# ------------------------------------------------------------------------------------------------------------------
def rush_events(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Rush events of one match (see the module docstring)."""
    out: list[dict[str, Any]] = []
    acts = rec["actions"]
    last_tick = rec["ticks"][1]
    for p in (0, 1):
        d = 1 - p
        sends = [s for s in rec["sends"] if s["p"] == p]
        clusters: list[list[dict[str, Any]]] = []
        for s in sends:
            if clusters and s["tick"] - clusters[-1][-1]["tick"] <= RUSH_GAP_TICKS:
                clusters[-1].append(s)
            else:
                clusters.append([s])
        boosts = [a["tick"] for a in acts if a["p"] == p and a["type"] == "ActivatePower" and a.get("category") == "Bloon"]
        lives_d = rec["lives"][str(d)]
        eco_sends = [s for s in sends if s.get("cost") and s.get("eco") is not None
                     and float(s["eco"]) / float(s["cost"]) >= ECO_SEND_MIN_RATIO]
        for c in clusters:
            cost = float(sum(s["cost"] or 0.0 for s in c))
            inc = c[0].get("income_before")
            if cost < max(RUSH_MIN_COST, RUSH_INCOME_MULT * float(inc or 0.0)):
                continue
            bank_n, bank_rate = _bank_up(eco_sends, c[0])
            by_bloon: Counter[str] = Counter()
            comp: Counter[str] = Counter()
            for s in c:
                by_bloon[s["bloon"]] += float(s["cost"] or 0.0)
                comp[s["bloonset"] + ("+C" if s["camo"] else "") + ("+R" if s["regen"] else "")] += 1
            top = by_bloon.most_common(1)[0][0]
            t0, t1 = c[0]["tick"], c[-1]["tick"]
            heads = [s["head"] for s in c if s["head"] is not None]
            first_spawn = min(heads) if heads else c[0]["arrive"]
            spawn_end = max(s["end"] for s in c)
            w1 = min(last_tick, spawn_end + RUSH_WINDOW_TICKS)
            before = _lives_at(lives_d, t0)
            after = _min_lives(lives_d, t0, w1)
            lost = (before - after) if (before is not None and after is not None) else None
            resp = [a for a in acts if a["p"] == d and first_spawn <= a["tick"] <= w1 and _defensive(a)]
            powers = [a for a in resp if a["type"] == "ActivatePower"]
            boosted = any(t0 - BOOST_WINDOW_TICKS <= b <= t1 + BOOST_WINDOW_TICKS for b in boosts)
            out.append({
                "match_id": rec["match_id"], "map": rec["map"], "sender": p, "defender": d,
                "round": c[0]["r"], "dt": c[0]["dt"], "tick": t0, "span": t1 - t0, "sends": len(c),
                "cost": cost, "eco": float(sum(s["eco"] or 0.0 for s in c)),
                "family": family_of(top), "top_bloon": top,
                "camo_frac": sum(1 for s in c if s["camo"]) / len(c),
                "regen_frac": sum(1 for s in c if s["regen"]) / len(c),
                "composition": dict(sorted(comp.items())), "boosted": boosted,
                "income_before": inc, "cash_before": c[0].get("cash_before"),
                "payouts_since_eco_send": bank_n, "bank_rate": bank_rate,
                "first_spawn": first_spawn, "spawn_end": spawn_end, "window_end": w1,
                "lives_before": before, "lives_after": after, "lives_lost": lost,
                "held": lost == 0 if lost is not None else None,
                "died": (after is not None and after <= 0),
                "reaction_delay": (resp[0]["tick"] - first_spawn) if resp else None,
                "power_delay": (powers[0]["tick"] - first_spawn) if powers else None,
                "response": [_resp_entry(a, first_spawn) for a in resp[:12]],
                "responses": len(resp),
            })
    out.sort(key=lambda e: (e["tick"], e["sender"]))
    return out


def _bank_up(eco_sends: Sequence[dict[str, Any]], first: dict[str, Any]) -> tuple[int | None, float | None]:
    """The bank-up before a rush (extracted from the match record's ``sends``: ``tick``, ``cost``, ``eco``,
    ``cash_before``, ``income_before``): ``payouts_since_eco_send`` = whole payout periods (``PAYOUT_TICKS``) between
    the sender's last eco send (:data:`ECO_SEND_MIN_RATIO`) before the rush's first send and that send (None
    without an earlier eco send), and ``bank_rate`` = the cash gained over that stretch (``cash_before`` at the rush
    minus the cash left after the eco send) over ``income_before`` x those payouts (None when a value is missing or
    no payout passed). Payout ticks are not in the record: the count is ``(t_rush - t_eco) // PAYOUT_TICKS``."""
    t0 = int(first["tick"])
    prev = [s for s in eco_sends if int(s["tick"]) < t0]
    if not prev:
        return None, None
    e = prev[-1]
    n = (t0 - int(e["tick"])) // PAYOUT_TICKS
    rate = None
    cb, ecb, inc = first.get("cash_before"), e.get("cash_before"), first.get("income_before")
    if n > 0 and cb is not None and ecb is not None and inc:
        rate = (float(cb) - (float(ecb) - float(e["cost"]))) / (float(inc) * n)
    return int(n), rate


def _defensive(a: dict[str, Any]) -> bool:
    if a["type"] not in DEFENSIVE_TYPES:
        return False
    if a["type"] == "ActivatePower":
        return a.get("category") in DEFENSIVE_POWER_CATEGORIES and not a.get("tracker_only")
    return True


def _resp_entry(a: dict[str, Any], t0: int) -> dict[str, Any]:
    e = {"dt": a["tick"] - t0, "type": a["type"]}
    for k in ("tower_type", "upgrade", "power", "mode"):
        if k in a:
            e[k] = a[k]
    return e


def baseline_gaps(rec: dict[str, Any], rushes: Sequence[dict[str, Any]]) -> dict[int, list[int]]:
    """Per player: ticks between consecutive defensive actions that both lie outside every rush window against
    that player (from round 1 on)."""
    out: dict[int, list[int]] = {0: [], 1: []}
    for p in (0, 1):
        wins = [(e["first_spawn"], e["window_end"]) for e in rushes if e["defender"] == p]
        ticks = [a["tick"] for a in rec["actions"] if a["p"] == p and a["r"] >= 1 and _defensive(a)
                 and not any(lo <= a["tick"] <= hi for lo, hi in wins)]
        out[p] = [b - a for a, b in zip(ticks, ticks[1:])]
    return out


# ------------------------------------------------------------------------------------------------------------------
def send_timing(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    cells: dict[tuple[str, int], dict[str, Any]] = {}

    def cell(m: str, r: int) -> dict[str, Any]:
        return cells.setdefault((m, r), {"dts": [], "first": [], "spacing": [], "sets": Counter(), "camo": 0,
                                         "regen": 0, "boosted": 0, "n": 0, "sender_rounds": 0, "cost": []})

    for rec in recs:
        boosts = {p: [a["tick"] for a in rec["actions"] if a["p"] == p and a["type"] == "ActivatePower"
                      and a.get("category") == "Bloon"] for p in (0, 1)}
        by: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for s in rec["sends"]:
            by[(s["p"], s["r"])].append(s)
        # round 0 = before round 1 starts (sends allowed from the match start; dt is negative)
        rounds = [0] + [e["round"] for e in rec["rounds"]]
        for p in (0, 1):
            for r in rounds:
                ss = by.get((p, r), [])
                for m in (rec["map"], "*"):
                    c = cell(m, r)
                    c["sender_rounds"] += 1
                    c["cost"].append(float(sum(s["cost"] or 0.0 for s in ss)))
                    if ss:
                        c["first"].append(ss[0]["dt"])
                    for i, s in enumerate(ss):
                        c["n"] += 1
                        c["dts"].append(s["dt"])
                        c["sets"][s["bloonset"]] += 1
                        c["camo"] += bool(s["camo"])
                        c["regen"] += bool(s["regen"])
                        c["boosted"] += any(abs(b - s["tick"]) <= BOOST_WINDOW_TICKS for b in boosts[p])
                        if i:
                            c["spacing"].append(s["tick"] - ss[i - 1]["tick"])
    out: dict[str, dict[str, Any]] = {}
    for (m, r), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        n = c["n"]
        out.setdefault(m, {})[str(r)] = {
            "sends": n, "sender_rounds": c["sender_rounds"],
            "sends_per_sender_round": n / c["sender_rounds"] if c["sender_rounds"] else 0.0,
            "dt": quantiles(c["dts"]), "first_dt": quantiles(c["first"]), "spacing": quantiles(c["spacing"]),
            "cost_per_sender_round": quantiles(c["cost"]),
            "bloonsets": dict(c["sets"].most_common()),
            "camo_frac": c["camo"] / n if n else 0.0, "regen_frac": c["regen"] / n if n else 0.0,
            "boosted_frac": c["boosted"] / n if n else 0.0,
        }
    return out


def openings(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for rec in recs:
        m = out.setdefault(rec["map"], {"players": [], "keys": Counter(), "first_farm_tick": [],
                                        "farms_by_round": defaultdict(list)})
        for p in (0, 1):
            pl = [a for a in rec["actions"] if a["p"] == p and a["type"] == "PlaceTower"]
            first = pl[:OPENING_N]
            ords = {a["tower"] for a in first}
            ups = [{"tower": a["tower"], "tower_type": a.get("tower_type"), "tick": a["tick"], "r": a["r"],
                    "path": a.get("path"), "tier": a.get("tier"), "upgrade": a.get("upgrade")}
                   for a in rec["actions"] if a["p"] == p and a["type"] == "UpgradeTower" and a.get("tower") in ords
                   and a["r"] < OPENING_ROUNDS]
            key = ">".join(a["tower_type"] for a in pl[:3])
            m["keys"][key] += 1
            farms = [a for a in pl if a["tower_type"] == "BananaFarm"]
            if farms:
                m["first_farm_tick"].append(farms[0]["tick"])
            for r in range(1, OPENING_ROUNDS + 1):
                m["farms_by_round"][str(r)].append(sum(1 for a in farms if a["r"] <= r))
            m["players"].append({
                "match_id": rec["match_id"], "slot": p, "side": rec["sides"][p], "key": key,
                "placements": [{"tower": a["tower_type"], "x": a["x"], "y": a["y"], "tick": a["tick"], "r": a["r"],
                                "dt": a["dt"]} for a in first],
                "upgrades": ups,
            })
    for m in out.values():
        m["keys"] = dict(m["keys"].most_common())
        m["first_farm_tick"] = quantiles(m["first_farm_tick"])
        m["farms_by_round"] = {r: quantiles(v) for r, v in sorted(m["farms_by_round"].items(), key=lambda kv: int(kv[0]))}
    return out


def power_usage(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    per: dict[str, dict[str, Any]] = {}
    cats: Counter[str] = Counter()
    for rec in recs:
        for a in rec["actions"]:
            if a["type"] != "ActivatePower":
                continue
            e = per.setdefault(a["power"], {"category": a.get("category", ""), "uses": [], "loadouts": 0})
            e["uses"].append({"match_id": rec["match_id"], "map": rec["map"], "p": a["p"], "r": a["r"], "dt": a["dt"],
                              "tick": a["tick"], "tracker_only": bool(a.get("tracker_only"))})
            cats[a.get("category", "")] += 1
        for pl in rec["players"]:
            for pw in pl.get("powers", []):
                per.setdefault(pw, {"category": "", "uses": [], "loadouts": 0})["loadouts"] += 1
    for name, e in per.items():
        u = e["uses"]
        e["n"] = len(u)
        e["uses_per_loadout"] = len(u) / e["loadouts"] if e["loadouts"] else None
        e["round"] = quantiles([x["r"] for x in u])
        e["dt"] = quantiles([x["dt"] for x in u])
        firsts: dict[tuple[str, int], int] = {}
        for x in u:
            k = (x["match_id"], x["p"])
            firsts[k] = min(firsts.get(k, 10**9), x["r"])
        e["first_use_round"] = quantiles(list(firsts.values()))
    return {"powers": dict(sorted(per.items())), "categories": dict(cats.most_common())}


def eco_curves(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    cells: dict[tuple[str, int], dict[str, list[float]]] = {}
    for rec in recs:
        for p in (0, 1):
            rs = rec["round_state"][str(p)]
            for rk, st in rs.items():
                r = int(rk)
                ss = [s for s in rec["sends"] if s["p"] == p and s["r"] == r]
                for m in (rec["map"], "*"):
                    c = cells.setdefault((m, r), defaultdict(list))
                    c["income"].append(st["income"])
                    c["cash"].append(st["cash"])
                    c["board_spent"].append(st["board_spent"])
                    c["lives"].append(st["lives"])
                    c["farms"].append(st["farms"])
                    c["sends"].append(len(ss))
                    c["eco_gained"].append(float(sum(s["eco"] or 0.0 for s in ss)))
                    c["send_cost"].append(float(sum(s["cost"] or 0.0 for s in ss)))
    out: dict[str, Any] = {}
    for (m, r), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        out.setdefault(m, {})[str(r)] = {k: quantiles(v) for k, v in sorted(c.items())}
    return out


def farm_usage(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    players = []
    for rec in recs:
        for p in (0, 1):
            acts = [a for a in rec["actions"] if a["p"] == p]
            farms = {a["tower"] for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "BananaFarm"}
            tiers: dict[int, list[int]] = {k: [0, 0] for k in farms}
            banks = 0
            for a in acts:
                if a["type"] == "UpgradeTower" and a.get("tower") in farms and a.get("tiers"):
                    tiers[a["tower"]] = a["tiers"]
                    if "Bank" in (a.get("upgrade") or "") and a.get("tier") == 3:
                        banks += 1
            first = next((a for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "BananaFarm"), None)
            cnt = rec["counts"].get(str(p), {})
            coll = {r: v.get("CollectAt", 0) + v.get("HoverCollect", 0) for r, v in cnt.items()}
            players.append({
                "match_id": rec["match_id"], "map": rec["map"], "slot": p,
                "farms": len(farms), "farm_tiers": sorted((f"{t[0]}/{t[1]}" for t in tiers.values()), reverse=True),
                "banks": banks,
                "farmers": sum(1 for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "MonkeyFarmer"),
                "farm_sells": sum(1 for a in acts if a["type"] == "SellTower" and a.get("tower") in farms),
                "first_farm": {"tick": first["tick"], "r": first["r"]} if first else None,
                "collections_per_round": quantiles(list(coll.values())),
                "withdrawals": sum(1 for a in acts if a["type"] == "WithdrawBank"),
            })
    return {"players": players,
            "farms": quantiles([x["farms"] for x in players]),
            "first_farm_round": quantiles([x["first_farm"]["r"] for x in players if x["first_farm"]]),
            "bank_users": sum(1 for x in players if x["banks"]), "players_n": len(players)}


# ------------------------------------------------------------------------------------------------------------------
def build_tables(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Every table, per ``mode/ruleset`` group, human matches only."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in recs:
        if rec.get("kind") in HUMAN_KINDS:
            groups[group_of(rec)].append(rec)
    out: dict[str, Any] = {"version": TABLES_VERSION, "params": params(), "groups": {}}
    for g, rs in sorted(groups.items()):
        rs = sorted(rs, key=lambda r: r["match_id"])
        rushes = [e for rec in rs for e in rush_events(rec)]
        base: list[int] = []
        for rec in rs:
            bg = baseline_gaps(rec, [e for e in rushes if e["match_id"] == rec["match_id"]])
            base += bg[0] + bg[1]
        delays = [e["reaction_delay"] for e in rushes if e["reaction_delay"] is not None]
        pdelays = [e["power_delay"] for e in rushes if e["power_delay"] is not None]
        out["groups"][g] = {
            "matches": [r["match_id"] for r in rs],
            "send_timing": send_timing(rs),
            "rushes": rushes,
            "reaction": {"delay": quantiles(delays), "power_delay": quantiles(pdelays),
                         "baseline_gap": quantiles(base),
                         "no_response": sum(1 for e in rushes if e["reaction_delay"] is None),
                         "samples": sorted(delays)},
            "openings": openings(rs),
            "powers": power_usage(rs),
            "eco": eco_curves(rs),
            "farms": farm_usage(rs),
        }
    return out


def params() -> dict[str, Any]:
    return {"rush_gap_ticks": RUSH_GAP_TICKS, "rush_min_cost": RUSH_MIN_COST, "rush_income_mult": RUSH_INCOME_MULT,
            "rush_window_ticks": RUSH_WINDOW_TICKS, "boost_window_ticks": BOOST_WINDOW_TICKS,
            "eco_send_min_ratio": ECO_SEND_MIN_RATIO, "payout_ticks": PAYOUT_TICKS,
            "opening_n": OPENING_N, "opening_rounds": OPENING_ROUNDS, "families": list(FAMILIES),
            "round_buckets": [round_bucket(lo) for lo, _ in ROUND_BUCKETS], "income_edges": list(INCOME_EDGES),
            "cash_edges": list(CASH_EDGES), "defensive_types": list(DEFENSIVE_TYPES),
            "defensive_power_categories": list(DEFENSIVE_POWER_CATEGORIES)}


# ------------------------------------------------------------------------------------------------------------------
# priors
def build_priors(recs: Sequence[dict[str, Any]], tables: dict[str, Any]) -> dict[str, Any]:
    """Opponent priors per group (see the module docstring)."""
    out: dict[str, Any] = {"version": TABLES_VERSION, "params": params(), "groups": {}}
    for g, tg in tables["groups"].items():
        rs = [r for r in recs if r["match_id"] in set(tg["matches"])]
        rushes = tg["rushes"]
        # exposure: every (match, sender, round) with the sender's income / cash at its round start
        cells: dict[str, dict[str, Any]] = {}

        def bump(key: str, fam: str | None) -> None:
            c = cells.setdefault(key, {"exposure": 0, "rushes": {}})
            if fam is None:
                c["exposure"] += 1
            else:
                c["rushes"][fam] = c["rushes"].get(fam, 0) + 1

        # one outcome per sender-round: the family of its costliest rush, or none
        top: dict[tuple[str, int, int], dict[str, Any]] = {}
        for e in rushes:
            k3 = (e["match_id"], e["sender"], e["round"])
            if k3 not in top or e["cost"] > top[k3]["cost"]:
                top[k3] = e
        for rec in rs:
            for p in (0, 1):
                for rk, st in rec["round_state"][str(p)].items():
                    r = int(rk)
                    e = top.get((rec["match_id"], p, r))
                    for k in _rate_keys(r, st.get("income"), st.get("cash")):
                        bump(k, None)
                        if e is not None:
                            bump(k, e["family"])
        delays = tg["reaction"]["samples"]
        size_inc = [e["cost"] / e["income_before"] for e in rushes if e.get("income_before")]
        size_cash = [e["cost"] / e["cash_before"] for e in rushes if e.get("cash_before")]
        # what the sender HAD at the rush (the cash model's rush_income_mult) and the bank-up before it (bank_k,
        # bank_frac); rushes from tables built before these columns simply lack them
        had = [e["cash_before"] / e["income_before"] for e in rushes
               if e.get("cash_before") is not None and e.get("income_before")]
        bank_n = [e["payouts_since_eco_send"] for e in rushes if e.get("payouts_since_eco_send") is not None]
        bank_r = [e["bank_rate"] for e in rushes if e.get("bank_rate") is not None]
        open_c: dict[str, Any] = {}
        for m, o in tg["openings"].items():
            tot = sum(o["keys"].values())
            k = len(o["keys"]) + 1
            open_c[m] = {"n": tot, "freq": {key: (n + 0.5) / (tot + 0.5 * k) for key, n in o["keys"].items()},
                         "unseen": 0.5 / (tot + 0.5 * k)}
        out["groups"][g] = {
            "matches": len(rs),
            "rush_rate": dict(sorted(cells.items())),
            "rush_size": {"cost_over_income": quantiles(size_inc), "cost_over_cash": quantiles(size_cash),
                          "cash_over_income": quantiles(had), "bank_payouts": quantiles(bank_n),
                          "bank_rate": quantiles(bank_r)},
            "reaction_delay": {"quantiles": quantiles(delays), "lognormal": _lognormal(delays),
                               "power": tg["reaction"]["power_delay"], "baseline_gap": tg["reaction"]["baseline_gap"],
                               "no_response": tg["reaction"]["no_response"], "samples": delays},
            "opening_clusters": open_c,
            "held": {"rushes": len(rushes), "held": sum(1 for e in rushes if e["held"]),
                     "died": sum(1 for e in rushes if e["died"])},
        }
    return out


def _rate_keys(r: int, income: float | None, cash: float | None) -> list[str]:
    rb = round_bucket(r)
    ib, cb = income_bucket(income), cash_bucket(cash)
    return [f"r={r}", f"rb={rb}", f"rb={rb}|inc={ib}", f"rb={rb}|inc={ib}|cash={cb}", "all"]


def _lognormal(xs: Sequence[float]) -> dict[str, float] | None:
    a = np.asarray([x for x in xs if x > 0], dtype=float)
    if a.size < 2:
        return None
    lg = np.log(a)
    return {"mu": float(lg.mean()), "sigma": float(lg.std(ddof=1)), "n": int(a.size), "unit": "ticks"}


class OpponentPriors:
    """Read side of ``priors.json`` for one group (default ``Arena/Default``; an Assault group once recorded).

    >>> pri = OpponentPriors.load(path)
    >>> pri.p_rush(13, income=550, cash=2000)      # {"none": 0.71, "BWZ": 0.08, ...}
    >>> pri.reaction_delay(0.5)                     # median ticks from first rush spawn to the first defensive action
    """

    def __init__(self, data: dict[str, Any], group: str) -> None:
        self.group = group
        self.data = data
        self.families = list(data.get("params", {}).get("families", FAMILIES))

    @classmethod
    def load(cls, path: str | Path, group: str = "Arena/Default") -> "OpponentPriors":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if group not in d["groups"]:
            raise KeyError(f"no priors for group {group!r} (have {sorted(d['groups'])})")
        return cls(d["groups"][group], group)

    def p_rush(self, round_: int, income: float | None = None, cash: float | None = None, *,
               alpha: float = 0.5, min_exposure: int = 4) -> dict[str, float]:
        """P(no rush / a rush of each family starts in round ``round_`` of one sender), from the most specific
        cell with at least ``min_exposure`` sender-rounds (round bucket x income x cash, then round bucket x income,
        round bucket, the exact round, all rounds), additive smoothing ``alpha`` per outcome."""
        rate = self.data["rush_rate"]
        rb = round_bucket(round_)
        cands = []
        if income is not None and cash is not None:
            cands.append(f"rb={rb}|inc={income_bucket(income)}|cash={cash_bucket(cash)}")
        if income is not None:
            cands.append(f"rb={rb}|inc={income_bucket(income)}")
        cands += [f"rb={rb}", f"r={round_}", "all"]
        cell = None
        for k in cands:
            c = rate.get(k)
            if c is not None and c["exposure"] >= min_exposure:
                cell = c
                break
        if cell is None:
            cell = rate.get("all", {"exposure": 0, "rushes": {}})
        n = cell["exposure"]
        fam = {f: cell["rushes"].get(f, 0) for f in self.families}
        none = max(0, n - sum(fam.values()))
        k = len(self.families) + 1
        tot = n + alpha * k
        out = {"none": (none + alpha) / tot}
        out.update({f: (v + alpha) / tot for f, v in fam.items()})
        return out

    def reaction_delay(self, q: float) -> float | None:
        """Quantile ``q`` of the reaction delay in ticks (empirical; None without samples)."""
        s = self.data["reaction_delay"]["samples"]
        if not s:
            return None
        return float(np.quantile(np.asarray(s, dtype=float), q))

    def sample_reaction_delay(self, rng: Generator) -> float | None:
        ln = self.data["reaction_delay"]["lognormal"]
        if ln is None:
            return self.reaction_delay(float(rng.random()))
        return float(math.exp(rng.normal(ln["mu"], ln["sigma"])))

    def opening_frequencies(self, map_name: str) -> dict[str, float]:
        return dict(self.data["opening_clusters"].get(map_name, {}).get("freq", {}))


# ------------------------------------------------------------------------------------------------------------------
def coverage(recs: Sequence[dict[str, Any]], tables: dict[str, Any]) -> dict[str, Any]:
    """What the dataset covers: matches per group / map / kind, rounds per map, rush events, reaction samples,
    and the competitive maps with no match yet."""
    by_map: dict[str, dict[str, Any]] = {}
    for rec in recs:
        m = by_map.setdefault(rec["map"], {"matches": 0, "max_round": 0, "groups": Counter(), "kinds": Counter()})
        m["matches"] += 1
        m["max_round"] = max(m["max_round"], rec["result"]["final_round"])
        m["groups"][group_of(rec)] += 1
        m["kinds"][rec["kind"]] += 1
    for m in by_map.values():
        m["groups"], m["kinds"] = dict(m["groups"]), dict(m["kinds"])
    groups = {}
    for g, tg in tables["groups"].items():
        rushes = tg["rushes"]
        groups[g] = {"matches": len(tg["matches"]), "rush_events": len(rushes),
                     "rush_families": dict(Counter(e["family"] for e in rushes).most_common()),
                     "rush_rounds": dict(sorted(Counter(e["round"] for e in rushes).items())),
                     "reaction_samples": len(tg["reaction"]["samples"]),
                     "sender_rounds": sum(c["sender_rounds"] for r, c in tg["send_timing"].get("*", {}).items())}
    return {"matches": len(recs), "maps": dict(sorted(by_map.items())), "groups": groups,
            "missing_maps": [m for m in COVERAGE_MAPS if m not in by_map],
            "assault_matches": sum(1 for r in recs if r.get("mode") == "Assault")}


# ------------------------------------------------------------------------------------------------------------------
# [pro-priors] the leave-one-match-out fit (docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md section 4.2)
def loo_fit(recs: Sequence[dict[str, Any]], group: str | None = None, *, base: Any = None, fit: Any = None,
            priors_of: Any = None, tables_kw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Leave-one-match-out fit of the opponent cash model (DESIGN §9.4; ``decision.bounds.FITTED``).

    For each human match ``m`` of ``group`` (sorted by ``match_id``): the priors of every other match of the group
    (``priors_of(train) -> group dict | None``; default :func:`build_tables` (with ``tables_kw``) then
    :func:`build_priors`, that group's entry), the model fitted on them (``fit(group_dict, base) -> model``; default
    ``OpponentCashModel.from_priors``; a fold without training priors keeps ``base``), and ``m``'s rushes
    (:func:`rush_events`) scored against it:

    * **covered**: ``cash_before <= rush_income_mult x income_before x (1 + slack_frac)`` (``rush_income_mult``
      None: covered); rushes without ``cash_before`` / a positive ``income_before`` are not scored;
    * **bank predicted**: ``payouts_since_eco_send >= bank_k`` implies ``bank_rate >= 0.5 x bank_frac``; scored for
      rushes with both bank-up columns.

    ``group`` None: the first ``Assault/*`` group of the human matches, else the first (the ``bounds fit`` rule).
    Returns ``{"group", "matches", "rushes" (scored), "covered", "coverage" (pooled over folds; None without a scored
    rush), "bank_scored", "bank_predicted", "bank_prediction", "slack_frac", "fit" (the parameters fitted on every
    match of the group), "spread" ({param: (max - min) / |median| over the folds that had training priors; None
    with fewer than two such folds or a zero median}), "folds" (per held-out match: its parameters, training rushes,
    scored / covered counts)}``. Deterministic: no RNG, fold order by match id."""
    params_ = ("rush_income_mult", "bank_k", "bank_k_full", "bank_frac")  # decision.bounds.FITTED
    if base is None or fit is None:
        from bloonsim.decision.bounds import OpponentCashModel

        if base is None:
            base = OpponentCashModel.preset("lenient")
        if fit is None:
            def fit(gp: dict[str, Any], b: Any) -> Any:
                return OpponentCashModel.from_priors(OpponentPriors(gp, str(group)), b)
    human = [r for r in recs if r.get("kind") in HUMAN_KINDS]
    if group is None:
        names = sorted({group_of(r) for r in human})
        group = next((g for g in names if g.startswith("Assault")), names[0] if names else None)
    rs = sorted((r for r in human if group_of(r) == group), key=lambda r: r["match_id"])
    if priors_of is None:
        def priors_of(train: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
            if not train:
                return None
            t = build_tables(train, **(tables_kw or {}))
            return build_priors(train, t)["groups"].get(group)

    def values(m: Any) -> dict[str, float | None]:
        return {k: (None if getattr(m, k) is None else float(getattr(m, k))) for k in params_}

    def train_n(gp: dict[str, Any] | None) -> int:
        q = ((gp or {}).get("rush_size") or {}).get("cash_over_income") or {}
        return int(q.get("n", 0) or 0)

    folds: list[dict[str, Any]] = []
    tot = cov = bank_n = bank_ok = 0
    slack = float(getattr(base, "slack_frac", 0.0))
    for m in rs:
        gp = priors_of([r for r in rs if r["match_id"] != m["match_id"]])
        model = fit(gp, base) if gp else base
        mult = getattr(model, "rush_income_mult", None)
        bank_k, bank_frac = float(model.bank_k), float(model.bank_frac)
        slack = float(getattr(model, "slack_frac", slack))
        n = c = bn = bk = 0
        for e in rush_events(m):
            cb, inc = e.get("cash_before"), e.get("income_before")
            if cb is not None and inc:
                n += 1
                c += mult is None or float(cb) <= float(mult) * float(inc) * (1.0 + slack)
            pn, rate = e.get("payouts_since_eco_send"), e.get("bank_rate")
            if pn is not None and rate is not None:
                bn += 1
                bk += float(pn) < bank_k or float(rate) >= 0.5 * bank_frac
        tot, cov, bank_n, bank_ok = tot + n, cov + c, bank_n + bn, bank_ok + bk
        folds.append({"match_id": m["match_id"], "params": values(model), "trained": bool(gp),
                      "train_rushes": train_n(gp), "rushes": n, "covered": c,
                      "coverage": (c / n) if n else None, "bank_scored": bn, "bank_predicted": bk})
    spread: dict[str, float | None] = {}
    for k in params_:
        xs = [f["params"][k] for f in folds if f["trained"] and f["params"][k] is not None]
        med = float(np.median(xs)) if xs else 0.0
        spread[k] = (max(xs) - min(xs)) / abs(med) if len(xs) >= 2 and med != 0.0 else None
    gp_all = priors_of(rs)
    full = fit(gp_all, base) if gp_all else base
    return {"group": group, "matches": len(rs), "rushes": tot, "covered": cov,
            "coverage": (cov / tot) if tot else None, "bank_scored": bank_n, "bank_predicted": bank_ok,
            "bank_prediction": (bank_ok / bank_n) if bank_n else None, "slack_frac": slack,
            "fit": values(full), "fit_rushes": train_n(gp_all), "spread": spread, "folds": folds}
