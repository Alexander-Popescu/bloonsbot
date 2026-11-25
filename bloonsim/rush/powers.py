"""When the pros use their powers (``power_use.json``, built from the real-match dataset by :func:`build`): the data
behind the survival scan's power reserve (``SearchPlayer._power_reserve``) and the Eco Boost rule
(``SearchPlayer._eco_boost``).

Owner, 2026-11-04 (on branch dec-powers' ``scan.powers``, which spent all three Monkey Glue uses in rounds 1-3 of the
E10 match-4 replay): the scan must keep powers for the rushes they answer; and "it should always know current powers
and have a decision on when to use them" (Eco Boost was never fired in match 4).

``python -m bloonsim.rush.powers build`` (the pro rooms of ``trace.propos.select_records``; a rush =
``dataset_tables.rush_events``, its window first spawn .. ``window_end``):

* ``defensive``: per defensive power (category Tower / Track, self-targeted) and pooled: holders (player-matches with
  it in the loadout), uses, the round of each use (all and by ordinal: first / second / third use of that player),
  the share of uses inside a rush window against the user (``in_rush``), the user's cash on hand and lives at the use,
  the share of holders with a use left at rounds 5 / 10 / 15 / 20;
* ``rushes``: the share of rush events the defender answered with a defensive power (overall, by rush family, and
  among defenders holding one); ``defence_spend``: the defender's purchases inside the window (list prices, by round
  bucket), split by whether a power answered it, and the same over the defender's income (``_over_income``);
* ``eco_boost``: the Eco Boost family (EcoBoost / Improved / Super / Dual: income += 4 / 5 / 6 / 3 x the round, for
  good): holders, uses, the round / cash / income at each use by ordinal, the seconds between uses, the share inside a
  rush window against the user.

Quantiles: p10 p25 p50 p75 p90 (linear), plus n.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES

DATA_FILE = Path(__file__).with_name("power_use.json")
ECO_BOOSTS: tuple[str, ...] = ("EconomyPower_EcoBoost", "EconomyPower_ImprovedEcoBoost", "EconomyPower_SuperEcoBoost",
                               "EconomyPower_DualEcoBoost")
RESERVE_ROUNDS: tuple[int, ...] = (5, 10, 15, 20)
ROUND_BUCKETS: tuple[tuple[int, int], ...] = ((1, 5), (6, 10), (11, 15), (16, 20), (21, 99))


def _bucket(r: int) -> str:
    for a, b in ROUND_BUCKETS:
        if a <= r <= b:
            return f"{a}-{b}" if b < 99 else f"{a}+"
    return "0"


def _list_price(gd: Any, a: dict[str, Any]) -> float:
    """A dataset purchase at its list price (no village discount / price modifier): PlaceTower the base cost,
    UpgradeTower the path's price of that tier; 0 when unknown."""
    try:
        td = gd.towers[a["tower_type"]]
        if a["type"] == "PlaceTower":
            return float(td.base_cost)
        if a["type"] == "UpgradeTower":
            return float(td.upgrade_prices[int(a["path"])][int(a["tier"]) - 1])
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return 0.0


def _q(xs: Sequence[float]) -> dict[str, Any]:
    s = sorted(float(x) for x in xs if x is not None)
    if not s:
        return {"n": 0}

    def at(p: float) -> float:
        pos = (len(s) - 1) * p
        lo = int(pos)
        hi = min(lo + 1, len(s) - 1)
        return round(s[lo] + (s[hi] - s[lo]) * (pos - lo), 3)

    return {"n": len(s), "p10": at(0.1), "p25": at(0.25), "p50": at(0.5), "p75": at(0.75), "p90": at(0.9)}


def _defensive(gd: Any, name: str) -> bool:
    pd = gd.powers.get(name) if gd is not None else None
    if pd is None:
        return name.split("_", 1)[0] in ("TowerPower", "TrackPower")
    return pd.category in DEFENSIVE_CATEGORIES and pd.targeting_side in ("Self", "")


def _category(gd: Any, name: str) -> str:
    pd = gd.powers.get(name) if gd is not None else None
    return str(pd.category) if pd is not None else ("Track" if name.startswith("TrackPower") else "Tower")


def build(recs: Sequence[dict[str, Any]], gd: Any = None) -> dict[str, Any]:
    """The table from dataset records (pass the pro rooms only)."""
    from bloonsim.trace import dataset_tables as DT

    def pool() -> dict[str, Any]:
        return {"holders": 0, "uses": [], "by_ordinal": {}, "left": {r: [] for r in RESERVE_ROUNDS}}

    per: dict[str, dict[str, Any]] = {}
    pooled = pool()
    cats: dict[str, dict[str, Any]] = {}
    eco: dict[str, Any] = {"holders": 0, "uses": [], "by_ordinal": {}, "gaps": []}
    rush_n = rush_pw = 0
    fam_n: dict[str, int] = {}
    fam_pw: dict[str, int] = {}
    cap_n = cap_pw = 0
    #: the defender's purchases (list price) inside each rush window against him: with / without a power answer
    spend: dict[str, dict[str, list[float]]] = {"power": {}, "no_power": {}}
    spend_inc: dict[str, list[float]] = {"power": [], "no_power": []}
    for rec in recs:
        players = rec.get("players") or []
        if len(players) < 2:
            continue
        events = DT.rush_events(rec) if DT.sends_attributed(rec) else []
        acts = rec["actions"]
        rounds = [(int(x["start"][0]), int(x["round"])) for x in rec.get("rounds") or [] if x.get("start")]

        def round_at(tick: int) -> int:
            r = 0
            for t, n in rounds:
                if t <= tick:
                    r = n
            return r

        for p in (0, 1):
            held = list(players[p].get("powers") or [])
            mine = [a for a in acts if a["p"] == p and a["type"] == "ActivatePower"]
            windows = [(e["first_spawn"], e["window_end"], e["family"]) for e in events if e["defender"] == p]
            lives = rec["lives"].get(str(p)) or []

            def in_rush(t: int) -> str | None:
                for a, b, fam in windows:
                    if a <= t <= b:
                        return fam
                return None

            for name in held:
                uses = [a for a in mine if a.get("power") == name]
                if _defensive(gd, name):
                    d = per.setdefault(name, pool())
                    cat = cats.setdefault(_category(gd, name), pool())
                    count = int(getattr(gd.powers.get(name), "count", 3)) if gd is not None and name in gd.powers \
                        else 3
                    for tgt in (d, cat, pooled):
                        tgt["holders"] += 1
                        for r in RESERVE_ROUNDS:
                            used = sum(1 for a in uses if round_at(int(a["tick"])) < r)
                            tgt["left"][r].append(1.0 if used < count else 0.0)
                    for i, a in enumerate(uses):
                        t = int(a["tick"])
                        row = {"round": round_at(t), "cash": a.get("cash_before"), "income": a.get("income_before"),
                               "lives": DT._lives_at(lives, t), "rush": in_rush(t), "ordinal": i + 1}
                        for tgt in (d, cat, pooled):
                            tgt["uses"].append(row)
                            tgt["by_ordinal"].setdefault(str(min(i + 1, 3)), []).append(row["round"])
                if name in ECO_BOOSTS:
                    eco["holders"] += 1
                    prev = None
                    for i, a in enumerate(uses):
                        t = int(a["tick"])
                        row = {"power": name, "round": round_at(t), "cash": a.get("cash_before"),
                               "income": a.get("income_before"), "rush": in_rush(t), "ordinal": i + 1,
                               "lives": DT._lives_at(lives, t)}
                        eco["uses"].append(row)
                        eco["by_ordinal"].setdefault(str(min(i + 1, 3)), []).append(row)
                        if prev is not None:
                            eco["gaps"].append((t - prev) / 60.0)
                        prev = t
        for e in events:
            fam = str(e["family"])
            d = int(e["defender"])
            answered = e.get("power_delay") is not None
            rush_n += 1
            rush_pw += int(answered)
            fam_n[fam] = fam_n.get(fam, 0) + 1
            fam_pw[fam] = fam_pw.get(fam, 0) + int(answered)
            if any(_defensive(gd, n) for n in (players[d].get("powers") or [])):
                cap_n += 1
                cap_pw += int(answered)
            if gd is not None:
                a0, a1 = int(e["first_spawn"]), int(e["window_end"])
                mine = [a for a in acts if a["p"] == d]
                cost = sum(_list_price(gd, a) for a in mine if a0 <= a["tick"] <= a1
                           and a["type"] in ("PlaceTower", "UpgradeTower"))
                prior = [a for a in mine if a["tick"] <= a0 and a.get("income_before")]
                inc = float(prior[-1]["income_before"]) if prior else None
                k = "power" if answered else "no_power"
                spend[k].setdefault(_bucket(int(e["round"])), []).append(cost)
                spend[k].setdefault("all", []).append(cost)
                if inc:
                    spend_inc[k].append(cost / inc)

    def summary(d: dict[str, Any]) -> dict[str, Any]:
        uses = d["uses"]
        rush_uses = [u for u in uses if u["rush"] is not None]
        return {
            "holders": d["holders"], "uses": len(uses),
            "uses_per_holder": round(len(uses) / d["holders"], 3) if d["holders"] else None,
            "round": _q([u["round"] for u in uses]),
            "round_by_ordinal": {k: _q(v) for k, v in sorted(d["by_ordinal"].items())},
            "in_rush_share": round(len(rush_uses) / len(uses), 4) if uses else None,
            "rush_families": {f: sum(1 for u in rush_uses if u["rush"] == f)
                              for f in sorted({u["rush"] for u in rush_uses})},
            "cash_at_use": _q([u["cash"] for u in uses]),
            "cash_at_rush_use": _q([u["cash"] for u in rush_uses]),
            "cash_at_rush_use_by_round": {b: _q([u["cash"] for u in rush_uses if _bucket(int(u["round"])) == b])
                                          for b in sorted({_bucket(int(u["round"])) for u in rush_uses})},
            "lives_at_use": _q([u["lives"] for u in uses]),
            "use_left_share": {str(r): round(sum(v) / len(v), 4) if v else None for r, v in d["left"].items()},
        }

    eco_uses = eco["uses"]
    return {
        "schema": "bloonsim-power-use", "version": 1,
        "meta": {"matches": len(recs), "rooms": "pro", "tool": "python -m bloonsim.rush.powers build",
                 "units": "rounds; cash / income in $; lives; gaps in seconds"},
        "defensive": {"pooled": summary(pooled), "by_category": {c: summary(d) for c, d in sorted(cats.items())},
                      "powers": {n: summary(d) for n, d in sorted(per.items(), key=lambda x: -len(x[1]["uses"]))}},
        "rushes": {"events": rush_n, "answered_with_power": round(rush_pw / rush_n, 4) if rush_n else None,
                   "answered_by_holders": round(cap_pw / cap_n, 4) if cap_n else None, "holder_events": cap_n,
                   "by_family": {f: {"n": fam_n[f], "answered": round(fam_pw[f] / fam_n[f], 4)}
                                 for f in sorted(fam_n)},
                   "defence_spend": {k: {b: _q(v) for b, v in sorted(d.items())} for k, d in spend.items()},
                   "defence_spend_over_income": {k: _q(v) for k, v in spend_inc.items()}},
        "eco_boost": {
            "holders": eco["holders"], "uses": len(eco_uses),
            "uses_per_holder": round(len(eco_uses) / eco["holders"], 3) if eco["holders"] else None,
            "by_power": {n: sum(1 for u in eco_uses if u["power"] == n) for n in ECO_BOOSTS},
            "round_by_ordinal": {k: _q([u["round"] for u in v]) for k, v in sorted(eco["by_ordinal"].items())},
            "cash_by_ordinal": {k: _q([u["cash"] for u in v]) for k, v in sorted(eco["by_ordinal"].items())},
            "income_by_ordinal": {k: _q([u["income"] for u in v]) for k, v in sorted(eco["by_ordinal"].items())},
            "gap_s": _q(eco["gaps"]),
            "in_rush_share": round(sum(1 for u in eco_uses if u["rush"] is not None) / len(eco_uses), 4)
            if eco_uses else None,
            "lives_at_use": _q([u["lives"] for u in eco_uses]),
        },
    }


_TABLE: list[dict[str, Any]] = []


def table() -> dict[str, Any]:
    """The table (``power_use.json``), loaded once; {} when absent (every rule then keeps its fallback)."""
    if not _TABLE:
        try:
            _TABLE.append(json.loads(DATA_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            _TABLE.append({})
    return _TABLE[0]


#: the fewest pro uses a power's own row needs; fewer: its category's pool (Monkey Glue: no pro holds it -> Track)
MIN_USES = 20


def _rows(name: str, category: str, ordinal: int | None = None) -> dict[str, Any]:
    """The defensive summary that speaks for ``name``: its own (>= MIN_USES uses, of that ordinal when given), else
    its category's pool, else every defensive power pooled."""
    d = table().get("defensive") or {}
    k = str(min(max(int(ordinal), 1), 3)) if ordinal is not None else None

    def n_of(s: dict[str, Any]) -> int:
        if k is None:
            return int(s.get("uses") or 0)
        return int(((s.get("round_by_ordinal") or {}).get(k) or {}).get("n") or 0)

    for s in ((d.get("powers") or {}).get(name), (d.get("by_category") or {}).get(category), d.get("pooled")):
        if s and n_of(s) >= MIN_USES:
            return s
    return {}


def schedule_round(name: str, category: str, ordinal: int, q: str = "p10") -> int | None:
    """The earliest round the pros make their ``ordinal``-th use of ``name`` (quantile ``q``, default p10: one pro
    use in ten of that ordinal comes earlier); None without data."""
    s = _rows(name, category, ordinal)
    v = ((s.get("round_by_ordinal") or {}).get(str(min(max(int(ordinal), 1), 3))) or {}).get(q)
    return None if v is None else int(v)


def reserve_round(name: str, category: str) -> int | None:
    """The pros' median round of a use of ``name`` (every ordinal): the last use is kept until then."""
    v = (_rows(name, category).get("round") or {}).get("p50")
    return None if v is None else int(v)


def purchase_threshold(round_: int, q: str = "p75") -> float | None:
    """The pros' cash on hand when they answered a rush with a defensive power (quantile ``q``, default p75: three
    pro power answers in four came with no more cash than this), in ``round_``'s bucket, every defensive power pooled:
    a purchase that holds and costs no more than this is one the pros could mostly have paid, so it is bought
    instead of the power; a dearer one is where the pros reach for the power."""
    by = ((table().get("defensive") or {}).get("pooled") or {}).get("cash_at_rush_use_by_round") or {}
    v = (by.get(_bucket(int(round_))) or {}).get(q)
    return None if v is None else float(v)


def eco_boost_round(ordinal: int, q: str = "p50") -> int | None:
    """The pros' typical round (quantile ``q``) of their ``ordinal``-th Eco Boost family use; None without data."""
    v = (((table().get("eco_boost") or {}).get("round_by_ordinal") or {}).get(str(min(max(int(ordinal), 1), 3)))
         or {}).get(q)
    return None if v is None else int(v)


#: income added per round number by the Eco Boost family (engine/tasks/powers_economy.eco_income_change)
ECO_BOOST_PER_ROUND = {"EconomyPower_EcoBoost": 4.0, "EconomyPower_ImprovedEcoBoost": 5.0,
                       "EconomyPower_SuperEcoBoost": 6.0, "EconomyPower_DualEcoBoost": 3.0}


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="when the pros use their powers (power_use.json)")
    ap.add_argument("cmd", choices=("build", "show"))
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--out", default=str(DATA_FILE))
    a = ap.parse_args(argv)
    if a.cmd == "show":
        print(json.dumps(table(), indent=1))
        return 0
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.propos import select_records

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    recs, _ = select_records(list(DS.load_matches(ds)), "pro")
    data = build(recs, load_game_data())
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {len(recs)} pro matches")
    print(json.dumps({k: v for k, v in data.items() if k != "meta"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
