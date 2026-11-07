"""The human reaction model of the kill finder's defender (ROADMAP B8, "the human reaction in the robust kill test";
the pro yardstick (doc removed 2026-11-06) §9: the frozen-board "robust kill" was held by the human 22 of 23 times).

**What it is.** A fit, from the pro rooms of the real-match dataset, of what defenders actually did against each rush
(``dataset_tables.rush_events``: the D5 rush clusters, the window from the first spawn to 30 s after the last wave):

* the **delay** from the rush's first spawn to the defender's first *spending* reaction (:data:`SPEND_TYPES`: a
  placement, an upgrade, a sell, a tower ability, a defensive power; a ``TowerCommand`` / ``SetTargeting`` is a
  control input, not a reaction that changes the board), per threat class, as the sorted samples;
* the **catalogue**: per threat class the share of rushes in which the defender used each reaction kind
  (:data:`KINDS`), each defensive power by name, and the tower types it placed.

The **threat class** is the rush family of :mod:`bloonsim.trace.dataset_tables` (the coarse class of the bloon that
carries the largest share of the rush's cost: RBG, YP, BWZ, Lead, Rainbow, Ceramic, Blimp); a class with fewer than
:data:`MIN_N` rushes backs off to the pooled ``"*"`` row.

**How the kill finder uses it** (:func:`finder_kwargs`, the robust rule "survives the pro reaction model"): the
defender reacts ``delay(class, q)`` ticks after the first rush spawn (``q`` = :data:`DEFAULT_Q`, the median pro; the
legacy model reacts at the p10 of the first *defensive* action, a heli move included) with every reaction kind the
pros of that class used in at least ``min_freq`` of the rushes (:data:`DEFAULT_MIN_FREQ`), mapped onto the finder's
reactions (:data:`KIND_REACTIONS`): building (placements and upgrades: ``income`` with placements and the lookahead),
the eco sell (``sell_buy``), Tower Boost / Red Hot Spikes, the other defensive powers (``powers``), the towers'
abilities (``abilities``). The verdict stays an exact fork; the model only picks the reaction set and its delay.

    python -m bloonsim.decision.humanreact fit [--dataset DIR] [--out FILE] [--holdout MATCH_ID ...]
    python -m bloonsim.decision.humanreact show [FILE]

The committed fit is :data:`MODEL_FILE` (``human_reactions.json`` next to this module).
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "bloonsim-human-reactions"
VERSION = 1
MODEL_FILE = Path(__file__).with_name("human_reactions.json")
#: the reactions that change the defender's board or field (the delay is measured to the first of these)
SPEND_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "UseAbility", "ActivatePower")
#: catalogue kinds (per rush: did the defender do it inside the rush window)
KINDS = ("place", "upgrade", "sell_eco", "sell_other", "ability", "power", "command", "target")
#: towers whose sale is an eco sell (``reactions.ECO_TOWERS`` plus the Banana Farmer)
ECO_SELL_TYPES = ("BananaFarm", "MonkeyBank", "MonkeyFarmer")
#: a threat class with fewer rushes than this uses the pooled row
MIN_N = 20
#: the delay quantile of the robust test (the median pro; the legacy model: the p10 of the first defensive input)
DEFAULT_Q = 0.5
#: a reaction kind enters the model when at least this share of the class's defenders used it
DEFAULT_MIN_FREQ = 0.25
#: a class whose defenders used a tower ability in at least this share of the rushes gets the ``abilities``
#: reaction (a share of all rushes, boards without an ability included)
ABILITY_MIN_FREQ = 0.05
#: the defensive power families (``dataset_tables.DEFENSIVE_POWER_CATEGORIES`` Tower / Track) by type-name prefix
DEFENSIVE_POWER_PREFIXES = ("TowerPower_", "TrackPower_")
TOWER_BOOST = "TowerPower_Boost"
RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
#: catalogue kind -> the kill finder's reaction (``killfinder.KNOWN_REACTIONS``); powers are mapped by name
KIND_REACTIONS: dict[str, str] = {"place": "income", "upgrade": "income", "sell_eco": "sell_buy",
                                  "ability": "abilities"}


# ------------------------------------------------------------------------------------------------------------------
# the fit
# ------------------------------------------------------------------------------------------------------------------

def _defensive_power(a: Mapping[str, Any]) -> bool:
    from bloonsim.trace.dataset_tables import DEFENSIVE_POWER_CATEGORIES

    return a.get("category") in DEFENSIVE_POWER_CATEGORIES and not a.get("tracker_only")


def rush_reactions(rec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per rush event of ``rec`` (``dataset_tables.rush_events``): its family, round, the defender's first
    spending reaction delay (None: none in the window), the kinds used, the powers used by name, the tower types
    placed, the number of spending actions, and the recorded outcome (lives lost, died)."""
    from bloonsim.trace.dataset_tables import rush_events

    acts = rec.get("actions") or ()
    out = []
    for e in rush_events(dict(rec)):
        d = int(e["defender"])
        pl = (rec.get("players") or [{}, {}])[d] if len(rec.get("players") or ()) > d else {}
        held = sorted(str(p) for p in (pl.get("powers") or ()) if str(p).startswith(DEFENSIVE_POWER_PREFIXES))
        t0, t1 = int(e["first_spawn"]), int(e["window_end"])
        kinds: set[str] = set()
        powers: set[str] = set()
        placed: set[str] = set()
        first = None
        n_spend = 0
        for a in acts:
            if int(a["p"]) != d or not t0 <= int(a["tick"]) <= t1:
                continue
            typ = a["type"]
            if typ == "ActivatePower":
                if not _defensive_power(a):
                    continue
                kinds.add("power")
                powers.add(str(a.get("power")))
            elif typ == "PlaceTower":
                kinds.add("place")
                placed.add(str(a.get("tower_type")))
            elif typ == "UpgradeTower":
                kinds.add("upgrade")
            elif typ == "SellTower":
                kinds.add("sell_eco" if a.get("tower_type") in ECO_SELL_TYPES else "sell_other")
            elif typ == "UseAbility":
                kinds.add("ability")
            elif typ == "TowerCommand":
                kinds.add("command")
                continue
            elif typ == "SetTargeting":
                kinds.add("target")
                continue
            else:
                continue
            n_spend += 1
            if first is None:
                first = int(a["tick"]) - t0
        out.append({"match_id": e["match_id"], "family": e["family"], "round": e["round"], "cost": e["cost"],
                    "delay": first, "kinds": sorted(kinds), "powers": sorted(powers), "placed": sorted(placed),
                    "spend_actions": n_spend, "lives_lost": e["lives_lost"], "died": bool(e["died"]),
                    "powers_held": held})
    return out


def _stats(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    delays = sorted(int(r["delay"]) for r in rows if r["delay"] is not None)
    kinds = Counter(k for r in rows for k in r["kinds"])
    powers = Counter(p for r in rows for p in r["powers"])
    placed = Counter(t for r in rows for t in r["placed"])
    sp = sorted(int(r["spend_actions"]) for r in rows)
    holders = [r for r in rows if r.get("powers_held")]
    held_n = Counter(p for r in rows for p in r.get("powers_held") or ())
    held_used = Counter(p for r in rows for p in r["powers"] if p in (r.get("powers_held") or ()))
    return {"n": n, "responded": round(len(delays) / n, 4) if n else 0.0,
            # a defender holding defensive powers used one of them (the share the model gates its powers on)
            "power_given_held": round(sum(1 for r in holders if r["powers"]) / len(holders), 4) if holders else 0.0,
            "power_given": {p: round(held_used[p] / c, 4) for p, c in sorted(held_n.items()) if c},
            "delay_samples": delays,
            "kinds": {k: round(kinds[k] / n, 4) for k in KINDS} if n else {},
            "powers": {p: round(c / n, 4) for p, c in sorted(powers.items())} if n else {},
            "placed": {t: round(c / n, 4) for t, c in placed.most_common()} if n else {},
            "spend_actions_median": sp[len(sp) // 2] if sp else 0,
            "died": round(sum(1 for r in rows if r["died"]) / n, 4) if n else 0.0}


def fit(recs: Iterable[Mapping[str, Any]], *, holdout: Iterable[str] = (), rooms: str = "pro") -> dict[str, Any]:
    """The model (a JSON-able dict) from the dataset records ``recs``: the pro rooms (``propos.select_records``)
    minus the ``holdout`` match ids, every rush event of either side."""
    from bloonsim.trace.propos import select_records

    hold = {str(m) for m in holdout}
    sel, _ = select_records(list(recs), rooms)
    sel = [r for r in sel if r["match_id"] not in hold]
    rows: list[dict[str, Any]] = []
    for r in sel:
        rows += rush_reactions(r)
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[str(r["family"])].append(r)
    return {"schema": SCHEMA, "version": VERSION, "rooms": rooms, "matches": len(sel), "rushes": len(rows),
            "holdout": sorted(hold), "min_n": MIN_N,
            "classes": {k: _stats(v) for k, v in sorted(by.items())}, "all": _stats(rows)}


# ------------------------------------------------------------------------------------------------------------------
# the model
# ------------------------------------------------------------------------------------------------------------------

class HumanReactionModel:
    """The fitted model (:func:`fit`'s dict): per threat class the delay quantiles and the catalogue."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        if data.get("schema") != SCHEMA:
            raise ValueError(f"not a {SCHEMA} file")
        self.data = data
        self.min_n = int(data.get("min_n", MIN_N))

    def row(self, cls: str | None) -> Mapping[str, Any]:
        """The class's row, or the pooled one when the class has fewer than ``min_n`` rushes."""
        r = (self.data.get("classes") or {}).get(str(cls)) if cls is not None else None
        if r is None or int(r.get("n", 0)) < self.min_n:
            return self.data["all"]
        return r

    def delay(self, cls: str | None, q: float = DEFAULT_Q) -> int:
        """Quantile ``q`` (nearest rank) of the class's first-spend delays in ticks (0 without samples)."""
        s = self.row(cls).get("delay_samples") or []
        if not s:
            return 0
        i = min(len(s) - 1, max(0, int(math.ceil(float(q) * len(s))) - 1))
        return int(s[i])

    def delay_rank(self, cls: str | None, ticks: int) -> float:
        """The share of the class's responding defenders whose first spend came at or before ``ticks``."""
        s = self.row(cls).get("delay_samples") or []
        return bisect.bisect_right(s, int(ticks)) / len(s) if s else 0.0

    def freq(self, cls: str | None, kind: str) -> float:
        return float((self.row(cls).get("kinds") or {}).get(kind, 0.0))

    def power_freq(self, cls: str | None, power: str) -> float:
        return float((self.row(cls).get("powers") or {}).get(power, 0.0))

    def reactions(self, cls: str | None, min_freq: float = DEFAULT_MIN_FREQ) -> tuple[str, ...]:
        """The finder reactions of the model for threat class ``cls``: each catalogue kind with a share >= min_freq
        (:data:`KIND_REACTIONS`), Tower Boost / Red Hot Spikes by their own shares and ``powers`` when the other
        defensive powers together reach it. Order: :data:`killfinder.KNOWN_REACTIONS`."""
        from bloonsim.decision.killfinder import KNOWN_REACTIONS

        got: set[str] = set()
        row = self.row(cls)
        for kind, name in KIND_REACTIONS.items():
            if kind == "ability":
                continue
            if self.freq(cls, kind) >= float(min_freq):
                got.add(name)
        # an ability can only be used by a board that has one (most boards have none): any use in the class's
        # rushes counts, and the fork fires only the abilities the defender's towers actually carry
        if self.freq(cls, "ability") >= ABILITY_MIN_FREQ:
            got.add("abilities")
        # a power can only be used by its holder: the share of holders of a defensive power who used one
        if float(row.get("power_given_held", 0.0)) >= float(min_freq):
            got.update(("tower_boost", "red_hot_spikes", "powers"))
        return tuple(r for r in KNOWN_REACTIONS if r in got)

    def summary(self) -> dict[str, Any]:
        out = {}
        for k, r in [*sorted((self.data.get("classes") or {}).items()), ("*", self.data["all"])]:
            out[k] = {"n": r["n"], "responded": r["responded"], "power_given_held": r.get("power_given_held"),
                      "delay_p10/25/50/75/90": [self.delay(k if k != "*" else None, q)
                                                for q in (0.1, 0.25, 0.5, 0.75, 0.9)],
                      "kinds": r["kinds"], "powers": r["powers"], "placed": dict(list(r["placed"].items())[:5]),
                      "reactions@0.25": self.reactions(k if k != "*" else None, 0.25),
                      "reactions@0.5": self.reactions(k if k != "*" else None, 0.5)}
        return out


_LOADED: dict[str, HumanReactionModel] = {}


def load_model(path: str | Path | None = None) -> HumanReactionModel:
    """The model of ``path`` (default :data:`MODEL_FILE`), loaded once per path."""
    p = str(Path(path) if path is not None else MODEL_FILE)
    m = _LOADED.get(p)
    if m is None:
        m = _LOADED[p] = HumanReactionModel(json.loads(Path(p).read_text(encoding="utf-8")))
    return m


def threat_class(sends: Iterable[Any], gd: Any) -> str | None:
    """The rush family of a plan's sends (``SendOrder`` / ``RushPlan.sends``): the class of the bloon that carries
    the largest share of the cost (``dataset_tables.family_of``; ties: the first in send order). None without sends."""
    from bloonsim.trace.dataset_tables import family_of

    by: dict[str, float] = {}
    order: list[str] = []
    for s in sends:
        sd = gd.send(str(getattr(s, "bloonset", s)))
        if sd.bloon not in by:
            order.append(sd.bloon)
        by[sd.bloon] = by.get(sd.bloon, 0.0) + float(sd.cost)
    if not by:
        return None
    top = max(order, key=lambda b: (by[b], -order.index(b)))
    return family_of(top)


def placement_order(model: HumanReactionModel, cls: str | None, loadout: Sequence[str], gd: Any = None
                    ) -> tuple[str, ...]:
    """The defender's loadout towers the model places against class ``cls``: the attack towers (not eco, with a
    targeting range when ``gd`` is given) by the share of the class's rushes in which pros placed that type, highest
    first (ties: loadout order); the first is what the kill finder's ``income`` reaction places."""
    from bloonsim.decision.reactions import ECO_TOWERS

    placed = model.row(cls).get("placed") or {}
    cand = [t for t in dict.fromkeys(str(x) for x in loadout) if t not in ECO_TOWERS and t not in ECO_SELL_TYPES]
    if gd is not None:
        from bloonsim.players.scripted import _tower_range

        cand = [t for t in cand if t in gd.towers and _tower_range(gd, t) > 0.0]
    return tuple(sorted(cand, key=lambda t: (-float(placed.get(t, 0.0)), cand.index(t))))


def finder_kwargs(model: HumanReactionModel, *, cls: str | None = None, classes: Iterable[str | None] = (),
                  q: float = DEFAULT_Q, min_freq: float = DEFAULT_MIN_FREQ, loadout: Sequence[str] | None = None,
                  gd: Any = None, defender_forks: int | None = None) -> dict[str, Any]:
    """``find_kill`` / ``KillFinder`` keyword arguments of the pro reaction model: the reactions of class ``cls``
    (:meth:`HumanReactionModel.reactions`; the union over ``classes`` when several plans are judged by one finder),
    the delay of class ``cls`` (``reaction_delay``) and every class's own delay (``delay_by_class``: a plan of
    another class reacts at its class's delay), placements, the lookahead and the pro build (``focus``: pump the
    tower it placed) on; with ``loadout`` the defender places the type pros place most against ``cls``
    (:func:`placement_order`, ``defender_towers``)."""
    from bloonsim.decision.killfinder import DEFENDER_FORKS, KNOWN_REACTIONS

    cl = [cls] + [c for c in classes if c != cls]
    got: set[str] = set()
    for c in cl:
        got.update(model.reactions(c, min_freq))
    fams = sorted({str(c) for c in cl if c is not None} | set((model.data.get("classes") or {})))
    out: dict[str, Any] = {
        "reactions": tuple(r for r in KNOWN_REACTIONS if r in got), "reaction_delay": model.delay(cls, q),
        "delay_by_class": tuple((f, model.delay(f, q)) for f in fams), "places": True, "focus": True,
        "defender_forks": DEFENDER_FORKS if defender_forks is None else int(defender_forks)}
    if loadout:
        order = placement_order(model, cls, loadout, gd)
        if order:
            out["defender_towers"] = order[:1]
    return out


# ------------------------------------------------------------------------------------------------------------------
# [T2, overhaul plan (doc removed 2026-11-06)] the pro response set: what each pro actually bought against a rush
# ------------------------------------------------------------------------------------------------------------------
#
# The catalogue above says *which kinds* of reactions pros use; the kill fork's defender then buys the cheapest
# thing of each kind and died to a 45 s drip that the human held without a life lost (E10 match 6 t9804: he bought
# Chipper 2-3, Engineer 0-2, Engineer 2-3 + sentries). The response table keeps, per rush of the pro rooms, the
# defender's own purchase sequence inside the rush window (place / upgrade / eco sell / defensive power / ability,
# with the tower type, the upgrade path and the tick after the first spawn), his cash at the first spawn and his
# loadout. The kill finder picks the :data:`RESPONSE_N` recorded responses of the rush's threat class whose defender
# was nearest in cash and loadout (:func:`select_responses`) and replays each on the defender's board in its own fork
# (``killfinder`` reaction ``pro:<i>``, followed by the ``income`` lookahead model): a kill is robust only when it
# survives every one. The table also holds the pros' burst window (:data:`BURST_Q` of the recorded rush clusters'
# first-to-last send span): a plan whose sends span longer is a drip, not a rush (``killfinder`` "drip").

RESPONSE_SCHEMA = "bloonsim-human-responses"
RESPONSE_FILE = Path(__file__).with_name("human_responses.json")
#: recorded responses per robustness check (the plan: N >= 4)
RESPONSE_N = 4
#: spending actions kept per recorded response (the first ones of the window)
RESPONSE_MAX_ACTIONS = 12
#: the burst window quantile of the recorded rush clusters' send spans
BURST_Q = 0.95
#: response op codes
RESPONSE_OPS = ("place", "upgrade", "sell_eco", "power", "ability")


def _defender_cash(acts: Sequence[Mapping[str, Any]], d: int, t0: int) -> float | None:
    """The defender's cash at tick ``t0``: ``cash_before`` of his first action at or after ``t0`` (any type), else of
    his last one before it."""
    last = None
    for a in acts:
        if int(a["p"]) != d or a.get("cash_before") is None:
            continue
        if int(a["tick"]) >= t0:
            return float(a["cash_before"])
        last = float(a["cash_before"])
    return last


def response_entry(a: Mapping[str, Any], t0: int) -> list[Any] | None:
    """``[dt, op, tower_type, path, power]`` of one recorded spending action (None: not a response op)."""
    typ = a["type"]
    dt = int(a["tick"]) - int(t0)
    if typ == "PlaceTower":
        return [dt, "place", str(a.get("tower_type")), -1, ""]
    if typ == "UpgradeTower":
        return [dt, "upgrade", str(a.get("tower_type")), int(a.get("path", 0)), ""]
    if typ == "SellTower" and a.get("tower_type") in ECO_SELL_TYPES:
        return [dt, "sell_eco", str(a.get("tower_type")), -1, ""]
    if typ == "ActivatePower" and _defensive_power(a):
        return [dt, "power", "", -1, str(a.get("power"))]
    if typ == "UseAbility":
        return [dt, "ability", str(a.get("tower_type")), -1, ""]
    return None


def rush_responses(rec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per rush event of ``rec``: family, round, span (first to last send, ticks), the defender's cash at the
    first spawn, his loadout towers, the recorded response sequence and the outcome."""
    from bloonsim.trace.dataset_tables import rush_events

    acts = rec.get("actions") or ()
    out = []
    for e in rush_events(dict(rec)):
        d = int(e["defender"])
        pls = rec.get("players") or []
        pl = pls[d] if len(pls) > d else {}
        t0, t1 = int(e["first_spawn"]), int(e["window_end"])
        seq = []
        for a in acts:
            if int(a["p"]) != d or not t0 <= int(a["tick"]) <= t1:
                continue
            x = response_entry(a, t0)
            if x is not None:
                seq.append(x)
                if len(seq) >= RESPONSE_MAX_ACTIONS:
                    break
        out.append({"match_id": e["match_id"], "family": e["family"], "round": e["round"], "span": e["span"],
                    "cash": _defender_cash(acts, d, t0), "loadout": [str(t) for t in (pl.get("towers") or ())],
                    "seq": seq, "lives_lost": e["lives_lost"], "died": bool(e["died"])})
    return out


def fit_responses(recs: Iterable[Mapping[str, Any]], *, holdout: Iterable[str] = (), rooms: str = "pro"
                  ) -> dict[str, Any]:
    """The response table (JSON-able) of the pro rooms' rushes minus the ``holdout`` match ids."""
    from bloonsim.trace.propos import select_records

    hold = {str(m) for m in holdout}
    sel, _ = select_records(list(recs), rooms)
    sel = [r for r in sel if r["match_id"] not in hold]
    rows: list[dict[str, Any]] = []
    for r in sel:
        rows += rush_responses(r)
    spans = sorted(int(r["span"]) for r in rows)
    burst = spans[min(len(spans) - 1, max(0, int(math.ceil(BURST_Q * len(spans))) - 1))] if spans else 0
    by: dict[str, list[list[Any]]] = defaultdict(list)
    for r in rows:
        if r["cash"] is None:
            continue
        by[str(r["family"])].append([round(float(r["cash"]), 1), r["loadout"], r["seq"], r["match_id"],
                                     r["lives_lost"], r["died"]])
    return {"schema": RESPONSE_SCHEMA, "version": 1, "rooms": rooms, "matches": len(sel), "rushes": len(rows),
            "holdout": sorted(hold), "burst_q": BURST_Q, "burst_window_ticks": int(burst),
            "span_p50": spans[len(spans) // 2] if spans else 0,
            "classes": {k: v for k, v in sorted(by.items())}}


_RESP: dict[str, dict[str, Any] | None] = {}


def load_responses(path: str | Path | None = None) -> dict[str, Any] | None:
    """The response table of ``path`` (default :data:`RESPONSE_FILE`), loaded once; None when the file is absent."""
    p = str(Path(path) if path is not None else RESPONSE_FILE)
    if p not in _RESP:
        f = Path(p)
        _RESP[p] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    return _RESP[p]


def select_responses(table: Mapping[str, Any], cls: str | None, cash: float, loadout: Sequence[str] = (),
                     n: int = RESPONSE_N) -> list[list[list[Any]]]:
    """The ``n`` recorded response sequences of threat class ``cls`` (pooled over every class when it has fewer than
    ``n`` non-empty ones) whose defender was nearest: ``|ln((cash + 100) / (his + 100))|`` plus the share of the
    response's tower types outside ``loadout`` (when given). Empty responses are not candidates (they hold
    nothing that the no-reaction fork does not already test). Ties: table order."""
    classes = table.get("classes") or {}
    rows = [r for r in classes.get(str(cls), ()) if r[2]] if cls is not None else []
    if len(rows) < n:
        rows = [r for v in classes.values() for r in v if r[2]]
    lo = set(str(t) for t in loadout)

    def key(r: Sequence[Any]) -> float:
        k = abs(math.log((float(cash) + 100.0) / (float(r[0]) + 100.0)))
        if lo:
            types = [e[2] for e in r[2] if e[1] in ("place", "upgrade") and e[2]]
            if types:
                k += sum(1 for t in types if t not in lo) / len(types)
        return k

    order = sorted(range(len(rows)), key=lambda i: (key(rows[i]), i))
    return [[list(e) for e in rows[i][2]] for i in order[:max(0, int(n))]]


def response_sets(table: Mapping[str, Any] | None, cash: float, loadout: Sequence[str] = (),
                  n: int = RESPONSE_N) -> dict[str, tuple[tuple[tuple[Any, ...], ...], ...]]:
    """Per threat class of ``table`` (and ``""`` = pooled): :func:`select_responses` as tuples (the kill finder's
    ``pro_responses``)."""
    if not table:
        return {}
    out = {}
    for c in [*sorted(table.get("classes") or {}), None]:
        sel = select_responses(table, c, cash, loadout, n)
        out["" if c is None else str(c)] = tuple(tuple(tuple(e) for e in s) for s in sel)
    return out


# ------------------------------------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("--dataset", default=None)
    f.add_argument("--out", default=str(MODEL_FILE))
    f.add_argument("--holdout", nargs="*", default=(), help="match ids left out of the fit")
    s = sub.add_parser("show")
    s.add_argument("file", nargs="?", default=str(MODEL_FILE))
    fr = sub.add_parser("fit-responses")
    fr.add_argument("--dataset", default=None)
    fr.add_argument("--out", default=str(RESPONSE_FILE))
    fr.add_argument("--holdout", nargs="*", default=())
    a = ap.parse_args(argv)
    if a.cmd == "fit-responses":
        from bloonsim.trace import dataset as DS

        ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
        data = fit_responses(DS.load_matches(ds), holdout=a.holdout)
        Path(a.out).write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
        n = {k: len(v) for k, v in data["classes"].items()}
        print(f"wrote {a.out}: {data['matches']} matches, {data['rushes']} rushes, per class {n}, burst window "
              f"p{int(BURST_Q * 100)} {data['burst_window_ticks']} ticks (span p50 {data['span_p50']})")
        return 0
    if a.cmd == "fit":
        from bloonsim.trace import dataset as DS

        ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
        data = fit(DS.load_matches(ds), holdout=a.holdout)
        Path(a.out).write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {a.out}: {data['matches']} matches, {data['rushes']} rushes")
        a.file = a.out
    m = HumanReactionModel(json.loads(Path(a.file).read_text(encoding="utf-8")))
    print(json.dumps(m.summary(), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
