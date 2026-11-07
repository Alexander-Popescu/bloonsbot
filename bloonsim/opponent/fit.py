"""Fit the defender types and the send model from the pro rush rows (SPEC §2.2 ``fit.py``, PLAN §5 W3).

    python3 -I tools/venv_run.py . -m bloonsim.opponent.fit [--dataset DIR] [--holdout 0.2] [--k 6] [--seed 1]

Inputs: the pro-room records of ``game_data/datasets/real_matches`` (``propos.select_records(rooms="pro")``), every
rush event of either side (``dataset_tables.rush_events``) joined to the defender's state at the rush's first spawn
(cash / income / lives from the record's GT series, his board and its eco sell value from his recorded purchases;
the W1 ``positions_v6`` rows replace this join when ``positions_root`` is given and present) and his response in the
rush window (first spending act, its family and delay, the money spent on non-eco towers, sells, Tower Boost,
abilities, spikes).

Fit: a deterministic 20 % of rushes held out (fnv1a64 of the rush key); k-means (``k``, seeded ``rng.Stream``,
initialised at the archetype prototypes of :data:`NAMES`) over the standardised features (log delay, spend fraction
of cash + sellable, one-hot first-response family, sold, Tower Boost, ability); each cluster named by its centroid
(greedy best match of the archetype scores); per type a log-normal latency per (round band, threat class) with
pooled back-off at ``n < 20`` (the population cell shifted by the type's offset), a log-normal spend fraction, the
family preference order and the sells / boosts / abilities / spikes flags; priors per arena room class and ruleset.
The send model: P(rush, family, size / income, boosted | round band, income band, cash band, our-lives band) over
the sender's player-rounds, and the pro rush templates per round. Acceptance on the held-out rushes (PLAN §3B, the
offline part): the top-posterior type after the first observable act (or the silence of the whole window) vs the
nearest-centroid label and vs the first-act rule label; the latency quartile coverage."""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.opponent.types import (FAMILY_PREFS, ROUND_BANDS, SCHEMA, DefenderType, Latency, band_key, band_of)
from bloonsim.trace import dataset_tables as DT

SEND_SCHEMA = "send_model/1"
BUILD = "python3 -I tools/venv_run.py . -m bloonsim.opponent.fit"
ECO = ("BananaFarm", "MonkeyBank", "MonkeyFarmer")
SELL_RATE = 0.8
NEVER_SELL_TIER = 3
MIN_CELL = 20
TICKS_PER_S = 60.0
#: [overkill MODEL] purchases more than this apart are separate bursts (3 s)
BURST_GAP_TICKS = 180
#: the powers the W3 script already uses (Tower Boost, Red Hot Spikes); any other defensive one sets ``power``
POWER_SCRIPTED = ("TowerPower_Boost", "TrackPower_RedHotSpikes")
NAMES = ("upgrades_in_place", "new_tower_panic", "sell_farms", "ability_first", "boost_first", "no_reaction")
#: first-response family -> archetype (the rule label; also the k-means initial prototypes)
RULE_OF = {"upgrade": "upgrades_in_place", "new_tower": "new_tower_panic", "sell_farm": "sell_farms",
           "ability": "ability_first", "spikes": "ability_first", "boost": "boost_first", "none": "no_reaction"}
#: first-response family -> ObservedEvent kind
KIND_OF = {"upgrade": "purchase", "new_tower": "purchase", "sell_farm": "sell", "ability": "ability",
           "spikes": "power", "boost": "boost"}
FEATURE_NAMES = ("delay_s", "spend") + tuple(f"first_{f}" for f in FAMILY_PREFS) + ("sold", "tboost", "ability")
TEMPLATE_N = 6
#: a family enters a type's preference tuple when it is at least this share of the type's first acts, or (upgrade /
#: new tower) when the type uses it later in the window at least this often
FIRST_MIN = 0.05
LATER_MIN = 0.25
#: the rulesets of the fit (SPEC: the 1,981 Default + 1,188 BoostsOnly rush rows; Random Trio left out)
FIT_GROUPS = ("Arena/Default", "Arena/FreePowerups_BoostsOnly")
ROOM_WORDS = ("zomg", "bfb", "tournament")
LIVES_EDGES = ((0, 50), (51, 100), (101, 150))


# ------------------------------------------------------------------------------------------------------------------
# inputs
# ------------------------------------------------------------------------------------------------------------------

def dataset_dir(arg: str | Path | None = None) -> Path:
    """``arg``, else ``trace.dataset.default_dataset_dir()``, else the first ``game_data/datasets/real_matches``
    with a ``matches.jsonl`` above this file (a worktree finds the main checkout's)."""
    if arg:
        return Path(arg)
    from bloonsim.trace.dataset import default_dataset_dir

    d = default_dataset_dir()
    if (d / "matches.jsonl").is_file():
        return d
    for p in Path(__file__).resolve().parents:
        c = p / "game_data" / "datasets" / "real_matches"
        if (c / "matches.jsonl").is_file():
            return c
    return d


def load_records(ds: Path) -> list[dict]:
    from bloonsim.trace.dataset import load_matches
    from bloonsim.trace.propos import select_records

    recs, _ = select_records(load_matches(ds), "pro")
    return recs


def manifest_sha(ds: Path) -> str | None:
    f = Path(ds) / "manifest.json"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None


def room_class(rec: dict) -> str:
    low = DT.room_text(rec).lower()
    for w in ROOM_WORDS:
        if w in low:
            return w
    if any(w.strip() and w.strip() in low for w in DT.BOSS_ROOM_WORDS.split(",")):
        return "boss"
    return "other"


def lives_bucket(x: float | None) -> str:
    if x is None:
        return "?"
    for lo, hi in LIVES_EDGES:
        if x <= hi:
            return f"{lo}-{hi}"
    return f"{LIVES_EDGES[-1][0]}-{LIVES_EDGES[-1][1]}"


class _Prices:
    def __init__(self, gd: Any) -> None:
        self.gd = gd
        self.pm = float(gd.rules.price_modifier)

    def place(self, typ: Any) -> float:
        td = self.gd.towers.get(str(typ))
        return float(td.base_cost) * self.pm if td is not None else 0.0

    def upgrade(self, typ: Any, path: Any, tier: Any) -> float:
        td = self.gd.towers.get(str(typ))
        if td is None or path is None or tier is None:
            return 0.0
        prices = td.upgrade_prices[int(path)] if int(path) < len(td.upgrade_prices) else ()
        t = int(tier)
        return float(prices[t - 1]) * self.pm if 1 <= t <= len(prices) else 0.0


def _series_at(rows: list, ticks: list[int], t: int) -> tuple[float | None, float | None]:
    i = bisect.bisect_right(ticks, int(t)) - 1
    if i < 0:
        return None, None
    return rows[i][1], rows[i][2]


def response_family(a: dict) -> str | None:
    """The response family of one defender action (FAMILY_PREFS), None when it is not a reaction (an eco-tower
    purchase is economy; targeting / commands spend nothing; an attack power is not a defence)."""
    typ = a["type"]
    if typ == "PlaceTower":
        return None if a.get("tower_type") in ECO else "new_tower"
    if typ == "UpgradeTower":
        return None if a.get("tower_type") in ECO else "upgrade"
    if typ == "SellTower":
        return "sell_farm"
    if typ == "UseAbility":
        return "ability"
    if typ == "ActivatePower":
        cat = a.get("category")
        if cat not in DT.DEFENSIVE_POWER_CATEGORIES or a.get("tracker_only"):
            return None
        p = str(a.get("power") or "")
        if p == "TowerPower_Boost":
            return "boost"
        if p.startswith("TrackPower_") or cat == "Track":
            return "spikes"
        return "ability"
    return None


def _rec_rows(rec: dict, prices: _Prices) -> list[dict]:
    evs = DT.rush_events(rec)
    if not evs:
        return []
    acts = rec.get("actions") or []
    mid = rec["match_id"]
    ser = {s: (rec.get("series") or {}).get(str(s)) or [] for s in (0, 1)}
    sticks = {s: [int(r[0]) for r in ser[s]] for s in (0, 1)}
    bloon_boosts = {p: [int(a["tick"]) for a in acts if a["p"] == p and a["type"] == "ActivatePower"
                        and a.get("category") == "Bloon"] for p in (0, 1)}
    out = []
    for i, e in enumerate(evs):
        d, p = int(e["defender"]), int(e["sender"])
        t0, t1 = int(e["first_spawn"]), int(e["window_end"])
        cash, inc = _series_at(ser[d], sticks[d], t0)
        board: dict[Any, list] = {}  # placement ordinal -> [type, invested, max tier]
        first = delay = None
        spend, sold, tboost, ability, spikes = 0.0, False, False, False, False
        used: set[str] = set()
        buys: list[int] = []                    # [overkill MODEL] the window's purchase ticks (bursts)
        new_up: dict[Any, int] = {}             # a tower placed in the window -> its tiers bought there
        power = False                           # a defensive power beside Tower Boost / Red Hot Spikes
        for a in acts:
            if a["p"] != d:
                continue
            t = int(a["tick"])
            if t < t0:
                k, typ = a.get("tower"), a["type"]
                if typ == "PlaceTower":
                    board[k] = [a.get("tower_type"), prices.place(a.get("tower_type")), 0]
                elif typ == "UpgradeTower" and k in board:
                    board[k][1] += prices.upgrade(board[k][0], a.get("path"), a.get("tier"))
                    board[k][2] = max(board[k][2], int(a.get("tier") or 0))
                elif typ == "SellTower":
                    board.pop(k, None)
                continue
            if t > t1:
                continue
            f = response_family(a)
            if f is None:
                continue
            used.add(f)
            if first is None:
                first, delay = f, t - t0
            if f in ("new_tower", "upgrade"):
                buys.append(t)
            if f in ("spikes", "ability") and a["type"] == "ActivatePower" \
                    and str(a.get("power") or "") not in POWER_SCRIPTED:
                power = True
            if f == "new_tower":
                spend += prices.place(a.get("tower_type"))
                new_up.setdefault(a.get("tower"), 0)
            elif f == "upgrade":
                spend += prices.upgrade(a.get("tower_type"), a.get("path"), a.get("tier"))
                if a.get("tower") in new_up:
                    new_up[a.get("tower")] += 1
            elif f == "sell_farm":
                sold = True
            elif f == "boost":
                tboost = True
            elif f == "ability":
                ability = True
            elif f == "spikes":
                spikes = True
        starts = [x for i_, x in enumerate(sorted(buys)) if i_ == 0 or x - sorted(buys)[i_ - 1] > BURST_GAP_TICKS]
        sellable = SELL_RATE * sum(inv for typ, inv, mt in board.values() if typ in ECO and mt < NEVER_SELL_TIER)
        denom = max(1.0, float(cash or 0.0) + sellable)
        lo, hi = int(e["tick"]) - DT.BOOST_WINDOW_TICKS, int(e["tick"]) + int(e["span"]) + DT.BOOST_WINDOW_TICKS
        bt = [b for b in bloon_boosts[p] if lo <= b <= hi]
        b = min(bt, key=lambda x: (abs(x - int(e["tick"])), x)) if bt else None
        out.append({
            "key": f"{mid}:{i}", "match_id": mid, "idx": i, "group": DT.group_of(rec), "ruleset": rec.get("ruleset"),
            "room": room_class(rec), "map": rec.get("map"), "round": int(e["round"] or 0), "cls": e["family"],
            "cost": float(e["cost"]), "composition": dict(e["composition"]), "sends": int(e["sends"]),
            "sender_cash": e.get("cash_before"), "sender_income": e.get("income_before"),
            "lives_before": e.get("lives_before"), "lives_lost": e.get("lives_lost"), "died": bool(e.get("died")),
            "def_cash": cash, "def_income": inc, "sellable": round(sellable, 2),
            "towers": sum(1 for typ, _i, _m in board.values() if typ not in ECO),
            "first": first or "none", "delay": delay, "window": max(1, t1 - t0), "spend": round(spend, 2),
            "spend_frac": round(min(1.0, spend / denom), 6), "sold": sold, "tboost": tboost, "ability": ability,
            "spikes": spikes, "used": sorted(used), "boosted": bool(e.get("boosted")),
            "bursts": len(starts), "burst_gaps": [b - a for a, b in zip(starts, starts[1:])],
            "new_tiers": sorted(new_up.values()), "power": power,
            "boost_mode": "none" if b is None else ("before" if b <= int(e["tick"]) else "after"),
            "boost_lead": None if b is None else t0 - b,
        })
    return out


def rush_rows(recs: Sequence[dict], positions_root: Path | None = None, *, gd: Any = None) -> list[dict]:
    """Every rush of either side of ``recs`` with the defender's state at its first spawn and his response
    (module docstring). ``positions_root``: the W1 positions_v6 rows are not joined yet (W1 pending); the record's
    own series / actions are the source."""
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    prices = _Prices(gd)
    out: list[dict] = []
    for rec in recs:
        out += _rec_rows(rec, prices)
    return out


def features(row: dict) -> tuple[float, float, str, bool]:
    """(delay ticks, spend fraction, first-response family, sold anything); no response: the delay is the window
    length (censored)."""
    d = row["delay"] if row["delay"] is not None else row["window"]
    return float(d), float(row["spend_frac"]), str(row["first"]), bool(row["sold"])


def _vec(row: dict) -> list[float]:
    d, s, f, sold = features(row)
    return ([math.log1p(d / TICKS_PER_S), s] + [1.0 if f == x else 0.0 for x in FAMILY_PREFS]
            + [float(sold), float(row["tboost"]), float(row["ability"])])


def rule_label(row: dict) -> str:
    return RULE_OF.get(str(row["first"]), "no_reaction")


def is_holdout(key: str, share: float) -> bool:
    from bloonsim.rng import fnv1a64

    return (fnv1a64(f"opponent.holdout:{key}") % 10_000) < int(round(float(share) * 10_000))


# ------------------------------------------------------------------------------------------------------------------
# the type fit
# ------------------------------------------------------------------------------------------------------------------

def _kmeans(X: Any, k: int, seed: int, init: Sequence[Sequence[int]]) -> tuple[Any, Any]:
    import numpy as np

    from bloonsim.opponent.policy import stream

    rng = stream(seed, "opponent.kmeans")
    C = [X[list(ix)].mean(0) for ix in init[:k] if len(ix)]
    while len(C) < k:  # k-means++ from the seeded stream
        if not C:
            C.append(X[rng.randbelow(len(X))])
            continue
        D = ((X[:, None, :] - np.array(C)[None]) ** 2).sum(-1).min(1)
        tot = float(D.sum())
        if tot <= 0:
            C.append(X[rng.randbelow(len(X))])
            continue
        u = rng.random() * tot
        C.append(X[min(len(X) - 1, int(np.searchsorted(np.cumsum(D), u)))])
    C = np.array(C, dtype=float)
    lab = None
    for _ in range(300):
        dist = ((X[:, None, :] - C[None]) ** 2).sum(-1)
        lab = dist.argmin(1)
        new = C.copy()
        for j in range(k):
            m = lab == j
            new[j] = X[m].mean(0) if m.any() else X[int(dist.min(1).argmax())]
        if np.allclose(new, C, atol=1e-10):
            break
        C = new
    return C, lab


def _name_clusters(raw: Sequence[dict[str, float]]) -> list[str]:
    """Greedy: the (archetype, cluster) pair of the highest score first, until every cluster has a name (extra
    clusters: ``<best archetype>_<n>``)."""
    def score(name: str, c: dict[str, float]) -> float:
        return {"upgrades_in_place": c["first_upgrade"], "new_tower_panic": c["first_new_tower"],
                "sell_farms": max(c["first_sell_farm"], c["sold"]),
                "ability_first": c["first_ability"] + c["first_spikes"], "boost_first": c["first_boost"],
                "no_reaction": c["first_none"]}[name]

    names: list[str | None] = [None] * len(raw)
    free = list(NAMES)
    pairs = sorted(((score(n, c), -j, n, j) for j, c in enumerate(raw) for n in NAMES), reverse=True)
    for _s, _mj, n, j in pairs:
        if names[j] is None and n in free:
            names[j] = n
            free.remove(n)
    used = Counter(x for x in names if x)
    for j, c in enumerate(raw):
        if names[j] is None:
            best = max(NAMES, key=lambda n: score(n, c))
            used[best] += 1
            names[j] = f"{best}_{used[best]}"
    return [str(x) for x in names]


def _cells(rows: Sequence[dict]) -> dict[str, list[float]]:
    by: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["delay"] is None:
            continue
        bk, c, d = band_key(band_of(r["round"])), r["cls"], float(r["delay"])
        for k in (f"{bk}|{c}", f"{bk}|*", f"*|{c}", "*"):
            by[k].append(d)
    return by


def _type_latency(members: Sequence[dict], pop: dict[str, Latency]) -> dict[str, Latency]:
    obs = [r for r in members if r["delay"] is not None]
    if len(obs) >= MIN_CELL and len(obs) >= 0.5 * len(members):
        src, cells = obs, _cells(obs)
        own = Latency.fit([float(r["delay"]) for r in obs])
    else:  # a type that mostly does not answer: its latency is the censored window
        src = members
        cells = {}
        own = Latency.fit([features(r)[0] for r in members]) or pop["*"]
    off = own.mu - pop["*"].mu
    out: dict[str, Latency] = {"*": own}
    for k, pl in pop.items():
        if k == "*":
            continue
        xs = cells.get(k, [])
        if len(xs) >= MIN_CELL:
            out[k] = Latency.fit(xs)
        else:
            out[k] = Latency(mu=round(pl.mu + off, 6), sigma=pl.sigma, n=pl.n)
    _ = src
    return out


def _p50(xs: Sequence[float]) -> float:
    xs = sorted(xs)
    return float(xs[len(xs) // 2]) if xs else 0.0


def burst_params(mem: Sequence[dict]) -> tuple[int, int, int, bool]:
    """[overkill MODEL] (rebursts, reburst ticks, new-tower tiers, powers) of a type from its member rushes: the p50
    purchase bursts - 1 over the members that bought (bursts = purchase clusters, :data:`BURST_GAP_TICKS` apart),
    the p50 gap between their bursts, the p50 tiers a tower placed in the window got (over the towers placed), and
    whether >= 10 % of the members used a defensive power beside Tower Boost / Red Hot Spikes."""
    bought = [r for r in mem if int(r.get("bursts") or 0) > 0]
    rb = max(0, int(_p50([int(r["bursts"]) for r in bought])) - 1) if bought else 0
    gaps = [g for r in bought for g in (r.get("burst_gaps") or ())]
    gap = int(_p50(gaps)) if gaps else 0
    tiers = [x for r in mem for x in (r.get("new_tiers") or ())]
    nt = int(_p50(tiers)) if tiers else 0
    pw = sum(1 for r in mem if r.get("power")) >= 0.10 * max(1, len(mem))
    return rb, gap, nt, bool(pw)


#: a type fires its Tower Boost at a rush of RBE >= the BOOST_RBE_Q quantile of its members' boosted rushes (at least
#: BOOST_MIN_MEMBERS boosted rushes, else never)
BOOST_RBE_Q = 0.25
BOOST_MIN_MEMBERS = 3


def rush_rbe(row: Mapping[str, Any], gd: Any = None) -> float:
    """The RBE of a rush row's composition ({bloonset: sends}): sends x the set's quantity x the bloon's RBE; the
    rush's cost without game data."""
    try:
        if gd is None:
            from bloonsim.data.gamedata import load_game_data

            gd = load_game_data()
        tot = 0.0
        for bs, n in (row.get("composition") or {}).items():
            s = gd.send(str(bs))
            tot += float(n) * float(s.quantity) * float(gd.bloons[s.bloon].rbe)
        return tot if tot > 0 else float(row.get("cost") or 0.0)
    except Exception:  # noqa: BLE001 - an unknown set: the cost stands in
        return float(row.get("cost") or 0.0)


def boost_threshold(mem: Sequence[Mapping[str, Any]], gd: Any = None) -> float | None:
    """The :data:`BOOST_RBE_Q` RBE quantile of the members' rushes that drew a Tower Boost; None under
    :data:`BOOST_MIN_MEMBERS`."""
    xs = sorted(rush_rbe(r, gd) for r in mem if "boost" in (r.get("used") or ()) or r.get("tboost"))
    if len(xs) < BOOST_MIN_MEMBERS:
        return None
    return round(float(xs[min(len(xs) - 1, int(BOOST_RBE_Q * (len(xs) - 1) + 0.5))]), 1)


def fit_types(rows: Sequence[dict], *, k: int = 6, seed: int = 1) -> tuple[tuple[DefenderType, ...], dict]:
    """(types, model): k-means over the standardised features of ``rows`` (module docstring) and the types built
    from the clusters; ``model`` = {"mean", "std", "centroids" (standardised), "names", "labels" by row key}."""
    import numpy as np

    X0 = np.array([_vec(r) for r in rows], dtype=float)
    mu = X0.mean(0)
    sd = X0.std(0)
    sd[sd <= 1e-12] = 1.0
    X = (X0 - mu) / sd
    init = [[i for i, r in enumerate(rows) if rule_label(r) == n] for n in NAMES]
    C, lab = _kmeans(X, int(k), int(seed), init)
    raw = []
    for j in range(int(k)):
        m = lab == j
        v = X0[m].mean(0) if m.any() else np.zeros(X0.shape[1])
        raw.append({f: float(v[i]) for i, f in enumerate(FEATURE_NAMES)})
    names = _name_clusters(raw)
    by_lab: dict[int, list[dict]] = defaultdict(list)
    for r, j in zip(rows, lab):
        by_lab[int(j)].append(r)
    pop = {kk: Latency.fit(v) for kk, v in _cells(rows).items() if len(v) >= MIN_CELL}
    types = []
    n = max(1, len(rows))
    for j in range(int(k)):
        mem = by_lab.get(j, [])
        nm = names[j]
        used = {f: sum(1 for r in mem if f in r["used"]) / max(1, len(mem)) for f in FAMILY_PREFS[:-1]}
        firsts = {f: sum(1 for r in mem if r["first"] == f) / max(1, len(mem)) for f in FAMILY_PREFS[:-1]}
        if nm.startswith("no_reaction"):
            fam: tuple[str, ...] = ("none",)
        else:  # the families of its first acts, then the purchase families it uses later in the window
            fam = tuple(f for f in sorted(FAMILY_PREFS[:-1], key=lambda f: (-firsts[f], -used[f], f))
                        if firsts[f] >= FIRST_MIN or (f in ("upgrade", "new_tower") and used[f] >= LATER_MIN))
            fam = fam or ("upgrade",)
        pos = [r["spend_frac"] for r in mem if r["spend_frac"] > 0]
        spend = Latency.fit(pos, floor=0.01) if pos else Latency(mu=math.log(0.01), sigma=0.1, n=0)
        react = not nm.startswith("no_reaction")
        cen = dict(raw[j])
        cen["n"] = float(len(mem))
        rb, gap, nt, pw = burst_params(mem) if react else (0, 0, 0, False)
        types.append(DefenderType(
            name=nm, prior=round(len(mem) / n, 6), latency=_type_latency(mem, pop) if mem else dict(pop),
            spend_fraction=spend, family=fam, sells=react and used["sell_farm"] >= 0.25,
            boosts=react and used["boost"] >= 0.25, abilities=react and used["ability"] >= 0.25,
            spikes=react and used["spikes"] >= 0.10, centroid={kk: round(v, 4) for kk, v in cen.items()},
            rebursts=rb, reburst_ticks=gap, new_tiers=nt, powers=pw,
            boost_rbe=boost_threshold(mem) if react else None))
    model = {"mean": [round(float(x), 6) for x in mu], "std": [round(float(x), 6) for x in sd],
             "centroids": [[round(float(x), 6) for x in c] for c in C], "names": names,
             "labels": {r["key"]: names[int(j)] for r, j in zip(rows, lab)}}
    return tuple(types), model


def nearest(model: dict, row: dict) -> str:
    v = _vec(row)
    z = [(x - m) / s for x, m, s in zip(v, model["mean"], model["std"])]
    best = min(range(len(model["centroids"])),
               key=lambda j: sum((a - b) ** 2 for a, b in zip(z, model["centroids"][j])))
    return model["names"][best]


def room_priors(rows: Sequence[dict], labels: dict[str, str], types: Sequence[DefenderType]) -> dict[str, dict]:
    """Per room class and per ruleset: the label shares, smoothed with 5 pseudo-counts of the overall prior."""
    base = {t.name: t.prior for t in types}
    groups: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        lb = labels.get(r["key"])
        if lb is None:
            continue
        groups[str(r["room"])][lb] += 1
        groups[f"ruleset:{r['ruleset']}"][lb] += 1
    out = {}
    for g, c in sorted(groups.items()):
        n = sum(c.values())
        out[g] = {nm: round((c.get(nm, 0) + 5.0 * p) / (n + 5.0), 6) for nm, p in sorted(base.items())}
        out[g]["_n"] = n
    return out


def acceptance(held: Sequence[dict], types: tuple[DefenderType, ...], model: dict, priors: dict) -> dict:
    """The offline part of PLAN §3B on the held-out rushes: the top-posterior type after the first observable act
    (or the window's silence) vs the nearest-centroid label and the first-act rule label (and the prior's argmax as
    the baseline); the population and per-type latency quartile coverage of the observed delays."""
    from bloonsim.opponent.belief import Belief, ObservedEvent

    def prior_of(r: dict) -> dict[str, float]:
        p = priors.get(str(r["room"])) or {}
        return {t.name: float(p.get(t.name, t.prior)) for t in types}

    n = agree = agree_rule = base = 0
    by_label: Counter = Counter()
    hit_label: Counter = Counter()
    cover_type = cover_n = 0
    tmap = {t.name: t for t in types}
    for r in held:
        label = nearest(model, r)
        b = Belief(types, prior=prior_of(r))
        t0 = 0
        if r["first"] != "none":
            ev = ObservedEvent(tick=t0 + int(r["delay"]), kind=KIND_OF[r["first"]], family=r["first"],
                               delay_ticks=int(r["delay"]), round=int(r["round"]), cls=r["cls"])
        else:
            ev = ObservedEvent(tick=t0 + int(r["window"]), kind="silence", delay_ticks=int(r["window"]),
                               round=int(r["round"]), cls=r["cls"])
        top0 = b.top()
        b.update(ev)
        top = b.top()
        n += 1
        agree += top == label
        agree_rule += top == rule_label(r)
        base += top0 == label
        by_label[label] += 1
        hit_label[label] += top == label
        if r["delay"] is not None and label in tmap:
            lat = tmap[label].latency_of(band_of(r["round"]), r["cls"])
            c = lat.cdf(float(r["delay"]))
            cover_n += 1
            cover_type += 0.25 <= c <= 0.75
    return {"n": n, "top_vs_cluster_label": round(agree / max(1, n), 4),
            "top_vs_rule_label": round(agree_rule / max(1, n), 4),
            "prior_argmax_vs_cluster_label": round(base / max(1, n), 4),
            "per_label": {k: {"n": v, "agree": round(hit_label[k] / v, 4)} for k, v in sorted(by_label.items())},
            "latency_iqr_coverage_by_type": round(cover_type / max(1, cover_n), 4), "latency_n": cover_n,
            "leak_coverage": "not run offline (needs the W1 positions + engine replay of each rush; W4 / W9)"}


# ------------------------------------------------------------------------------------------------------------------
# the send model
# ------------------------------------------------------------------------------------------------------------------

def _cell(r: int, inc: float | None, cash: float | None, lives: float | None) -> str:
    return f"{band_key(band_of(r))}|{DT.income_bucket(inc)}|{DT.cash_bucket(cash)}|{lives_bucket(lives)}"


def _parse_variant(key: str) -> tuple[str, bool, bool]:
    parts = str(key).split("+")
    return parts[0], "C" in parts[1:], "R" in parts[1:]


def _q(xs: Sequence[float]) -> dict[str, float] | None:
    q = DT.quantiles(xs, (0.25, 0.5, 0.75, 0.9))
    return None if q is None else {k: round(float(q[k]), 4) for k in ("p25", "p50", "p75", "p90")}


def fit_send_model(rows: Sequence[dict], recs: Sequence[dict]) -> dict:
    """``send_model.json`` (SPEC §2.2): per (round band, his income band, his cash band, our-lives band) cell the
    rushes over his player-rounds (``p_rush``, a rate per round, capped at 1), the family shares, the size / income
    quantiles and the boosted share; the ``"<band>|*|*|*"`` cells pool a band; the pro templates per round."""
    den: Counter = Counter()
    for rec in recs:
        if not DT.sends_attributed(rec):
            continue
        ser = {s: (rec.get("series") or {}).get(str(s)) or [] for s in (0, 1)}
        st = {s: [int(x[0]) for x in ser[s]] for s in (0, 1)}
        for rd in rec.get("rounds") or ():
            r = int(rd.get("round") or 0)
            start = rd.get("start") or [None, None]
            for p in (0, 1):
                t = start[p] if isinstance(start, (list, tuple)) and len(start) > p else start
                if t is None:
                    continue
                cash, inc = _series_at(ser[p], st[p], int(t))
                lives = DT._lives_at((rec.get("lives") or {}).get(str(1 - p)) or [], int(t))
                den[_cell(r, inc, cash, lives)] += 1
                den[f"{band_key(band_of(r))}|*|*|*"] += 1
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[_cell(r["round"], r["sender_income"], r["sender_cash"], r["lives_before"])].append(r)
        by[f"{band_key(band_of(r['round']))}|*|*|*"].append(r)
    cells = {}
    for key in sorted(set(den) | set(by)):
        rs = by.get(key, [])
        pr = den.get(key, 0)
        fam = Counter(r["cls"] for r in rs)
        cells[key] = {"n": len(rs), "player_rounds": pr,
                      "p_rush": round(min(1.0, len(rs) / pr), 4) if pr else None,
                      "families": {f: round(c / len(rs), 4) for f, c in sorted(fam.items())} if rs else {},
                      "size_over_income": _q([r["cost"] / max(1.0, float(r["sender_income"] or 0.0)) for r in rs]),
                      "boosted": round(sum(1 for r in rs if r["boosted"]) / len(rs), 4) if rs else None}
    tmpl: dict[str, list] = {}
    by_round: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_round[int(r["round"])].append(r)
    for rnd, rs in sorted(by_round.items()):
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for r in rs:
            groups[tuple(sorted(r["composition"].items()))].append(r)
        top = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:TEMPLATE_N]
        out = []
        for comp, g in top:
            sends = [[*_parse_variant(k)[:1], int(n), *_parse_variant(k)[1:]] for k, n in comp]
            leads = [float(r["boost_lead"]) for r in g if r["boost_lead"] is not None]
            out.append({"family": Counter(r["cls"] for r in g).most_common(1)[0][0], "sends": sends,
                        "boost": Counter(r["boost_mode"] for r in g).most_common(1)[0][0],
                        "cost_p50": int(round(sorted(r["cost"] for r in g)[len(g) // 2])),
                        "share": round(len(g) / len(rs), 4), "n": len(g),
                        "boost_lead_p50": int(round(sorted(leads)[len(leads) // 2])) if leads else None})
        tmpl[str(rnd)] = out
    return {"schema": SEND_SCHEMA, "rushes": len(rows), "income_edges": list(DT.INCOME_EDGES),
            "cash_edges": list(DT.CASH_EDGES), "lives_buckets": [f"{lo}-{hi}" for lo, hi in LIVES_EDGES],
            "round_bands": [band_key(i) for i in range(len(ROUND_BANDS))], "cells": cells, "templates": tmpl}


# ------------------------------------------------------------------------------------------------------------------
# output
# ------------------------------------------------------------------------------------------------------------------

def write(types: Sequence[DefenderType], send_model: dict, *, out_dir: Path, extra: dict | None = None) -> None:
    out_dir = Path(out_dir)
    ex = dict(extra or {})
    doc = {"schema": SCHEMA, "manifest_sha": ex.pop("manifest_sha", None), "build": BUILD,
           "rushes_fit": ex.pop("rushes_fit", 0), "holdout": ex.pop("holdout", []),
           "types": [t.to_dict() for t in types], **ex}
    (out_dir / "defender_types.json").write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    sm = {"schema": SEND_SCHEMA, "manifest_sha": doc["manifest_sha"], "build": BUILD,
          **{k: v for k, v in send_model.items() if k != "schema"}}
    (out_dir / "send_model.json").write_text(json.dumps(sm, indent=1) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.opponent.fit", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--holdout", type=float, default=0.2)
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(Path(__file__).parent))
    ap.add_argument("--dry", action="store_true", help="fit and report, write nothing")
    a = ap.parse_args(argv)
    ds = dataset_dir(a.dataset)
    recs = load_records(ds)
    rows = [r for r in rush_rows(recs, None) if r["group"] in FIT_GROUPS]
    groups = Counter(r["group"] for r in rows)
    train = [r for r in rows if not is_holdout(r["key"], a.holdout)]
    held = [r for r in rows if is_holdout(r["key"], a.holdout)]
    types, model = fit_types(train, k=a.k, seed=a.seed)
    labels = {r["key"]: nearest(model, r) for r in rows}
    priors = room_priors(train, labels, types)
    acc = acceptance(held, types, model, priors)
    sm = fit_send_model(rows, [r for r in recs if DT.group_of(r) in FIT_GROUPS])
    pop = {kk: Latency.fit(v) for kk, v in _cells(train).items() if len(v) >= MIN_CELL}
    lat_p50 = {c: round(pop[f"*|{c}"].q(0.5) / TICKS_PER_S, 2) for c in DT.FAMILIES if f"*|{c}" in pop}
    allq = [round(pop["*"].q(q) / TICKS_PER_S, 2) for q in (0.25, 0.5, 0.75)]
    print(f"fit: {len(recs)} pro records, {len(rows)} rushes ({dict(sorted(groups.items()))}); "
          f"train {len(train)}, held out {len(held)}")
    for t in types:
        c = t.centroid
        print(f"  {t.name:18s} prior {t.prior:.3f} n {int(c.get('n', 0)):4d} family {'>'.join(t.family)} "
              f"delay {c['delay_s']:.2f} (log1p s) spend {c['spend']:.3f} sold {c['sold']:.2f} tboost "
              f"{c['tboost']:.2f} ability {c['ability']:.2f} | lat p50 {t.latency_q(0, None, 0.5) / 60:.1f}s "
              f"spend p50 {t.spend_draw(0.5):.3f} flags s{int(t.sells)} b{int(t.boosts)} a{int(t.abilities)} "
              f"k{int(t.spikes)} | rebursts {t.rebursts} gap {t.reburst_ticks / 60:.1f}s new tiers {t.new_tiers} "
              f"powers {int(t.powers)}")
    print(f"latency (all, s) p25/50/75 {allq}; p50 by class (s) {lat_p50}")
    print(f"acceptance: {json.dumps(acc)}")
    if a.dry:
        return 0
    write(types, sm, out_dir=Path(a.out), extra={
        "manifest_sha": manifest_sha(ds), "rushes_fit": len(train), "holdout": sorted(r["key"] for r in held),
        "groups": dict(sorted(groups.items())), "k": a.k, "seed": a.seed, "features": list(FEATURE_NAMES),
        "standardise": {"mean": model["mean"], "std": model["std"]}, "centroids": model["centroids"],
        "cluster_names": model["names"], "latency_population": {k: v.to_dict() for k, v in sorted(pop.items())},
        "latency_p50_s_by_class": lat_p50, "latency_all_s_p25_50_75": allq, "priors": priors,
        "acceptance": acc, "labels": labels})
    print(f"wrote {Path(a.out) / 'defender_types.json'} and {Path(a.out) / 'send_model.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
