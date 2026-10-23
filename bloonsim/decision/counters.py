"""The searched counter table (G4 stage 2; ``docs/training/G4_PLAN_2026-10-21.md`` §3.6, §4.7;
``docs/training/COUNTERS.md``): per (our board family, round bucket, the breaking rush's plan family) the cheapest
defence purchase that held it in every labelled position of the cell, found offline by fix forks
(:class:`bloonsim.match.forks.FixSpec`) and read in play by three behaviour hooks (seeded fix order, a reserve before
a calendar round, the kill finder's defender model). Everything here is a pure function of a state, an observation
or the table file: no belief, no player, no fork.

**Keys** (the same string from a ``MatchState`` offline and from an ``Observation`` in play):

* :func:`board_family` over ``(type, p1, p2)`` of a side's towers: the defence towers sorted, each
  ``<type>:<p1><p2>`` (``x2`` when two stand at those tiers, ``x3+`` for three or more), then the farms ``F0`` /
  ``F1-2`` / ``F3-5`` / ``F6+`` and ``B`` when a bank (a farm at path-2 tier 3 or more) stands, comma-joined; e.g.
  ``Bloonchipper:20,MonkeyApprentice:12,F1-2``. :func:`towers_of_state` / :func:`towers_of_obs` feed it;
* :func:`plan_family`: the composition's bloonsets without counts and variant numbers, their ``+c`` / ``+r`` flags,
  then ``|allout`` / ``|spaced`` / ``|delay`` (the spacing kind) and ``|boost`` (the ``eval.players.key_family`` rules
  re-implemented: ``decision/`` never imports ``eval``); e.g. ``ZebraGroup+c+RainbowSpaced|spaced|boost``;
* :func:`round_bucket`: the checkpoint calendar :data:`CALENDAR`; the bucket is the largest calendar round <= the
  round (0 before round 4).

**Fixes** (:func:`fix_candidates`, pure on the state): one- and two-tier upgrades on each path of every defence
tower (legal combos), a new tower of every defence type of the side's loadout at the coverage spot
(``reactions.placement_candidates``: the first free book spot, else the ``SpotPlanner`` coverage spot), and "sell
every farm + the dearest upgrade the cash and the sales buy"; priced by ``analysis.eco.step_cost`` (the sale's net),
cut to ``max_n`` by (cost, label). A fix's **label is portable**: it names the purchase by tower type and tiers, not
by tower id, so one label means the same purchase on every board of a family and :func:`resolve_fix` turns it into
actions on any board: ``up:<type>:<p1><p2>.<path>`` (one tier on ``path`` of the first tower of that type at those
tiers), ``up2:...`` (two tiers), ``new:<type>``, ``sell_up``.

**Table** (:class:`CounterTable`; file ``decision/counters/<name>.json.gz``, schema §4.7 plus a ``flagged`` row field
and a ``built.plan_families`` list): built by :func:`build_table` from fix-fork labels, read by exact keys only
(:meth:`CounterTable.lookup`: an unseen family returns None and the live fix search runs as before, never the nearest
row). ``hash`` = sha16 of the file bytes.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState

SCHEMA = 1
#: the checkpoint calendar (round buckets of the table; the reserve hook's calendar rounds)
CALENDAR: tuple[int, ...] = (4, 8, 10, 12, 13, 15, 18, 20, 22, 25, 30)
#: the economy towers (= ``reactions.ECO_TOWERS``; the farm count and the bank flag)
ECO_TYPES: tuple[str, ...] = ("BananaFarm", "MonkeyBank")
TABLE_DIR = Path(__file__).with_name("counters")
ROOT = Path(__file__).resolve().parents[2]
FIX_OPS = ("up", "up2", "new", "sell_up")
#: [train-league] the policies of :meth:`CounterTable.merge` and the alternatives a merged row keeps
MERGE_POLICIES = ("newer", "keep", "replace")
MERGE_MAX_ALTERNATIVES = 3
_DIGITS = re.compile(r"\d+")

__all__ = ["CALENDAR", "CounterRow", "CounterTable", "FIX_OPS", "SCHEMA", "TABLE_DIR", "action_row", "board_family",
           "build_table", "check_human", "cover_fix", "coverage", "fix_actions", "fix_applicable", "fix_candidates",
           "fix_kind", "fix_price", "plan_family_has",
           "fix_result", "game_split", "next_calendar_round", "parse_fix", "plan_family", "resolve_fix",
           "round_bucket", "seed_fixes", "table_path", "table_stamp", "towers_of_obs", "towers_of_state",
           "write_table"]


# ------------------------------------------------------------------------------------------------------------------
# keys
# ------------------------------------------------------------------------------------------------------------------

def round_bucket(r: int) -> int:
    """The largest calendar round <= ``r`` (0 before the first)."""
    out = 0
    for c in CALENDAR:
        if c <= int(r):
            out = c
    return out


def next_calendar_round(r: int) -> int | None:
    """The first calendar round after ``r`` (None after the last)."""
    return next((c for c in CALENDAR if c > int(r)), None)


def towers_of_state(ms: "MatchState", side: int) -> list[tuple[str, int, int]]:
    """``(type, p1, p2)`` of ``side``'s towers in a state (towers proper: no aircraft / sub-towers), by id."""
    sd = ms.sides[int(side)]
    return [(str(t.type_name), int(t.p1), int(t.p2)) for t in sorted(sd.towers.values(), key=lambda x: x.id)
            if t.kind == "tower"]


def towers_of_obs(obs: "Observation", opponent: bool = False) -> list[tuple[str, int, int]] | None:
    """``(type, p1, p2)`` of our towers (``opponent``: theirs) in an observation, by id; None when hidden."""
    board = obs.opponent_board if opponent else obs.my_board
    if board.towers is None:
        return None
    return [(str(t.type_name), int(t.p1), int(t.p2)) for t in sorted(board.towers, key=lambda x: x.id)
            if t.kind == "tower"]


def _farm_bucket(n: int) -> str:
    return "F0" if n <= 0 else "F1-2" if n <= 2 else "F3-5" if n <= 5 else "F6+"


def board_family(towers: Iterable[Sequence[Any]], gd: "GameData | None" = None) -> str:
    """The board family of ``(type, p1, p2)`` towers (module docstring). ``gd``: types outside the game data are
    dropped (None: every type counts)."""
    groups: dict[tuple[str, int, int], int] = {}
    farms = 0
    bank = False
    for t, p1, p2 in towers:
        t = str(t)
        if gd is not None and t not in gd.towers:
            continue
        if t in ECO_TYPES:
            farms += 1
            bank = bank or t == "MonkeyBank" or int(p2) >= 3
            continue
        k = (t, int(p1), int(p2))
        groups[k] = groups.get(k, 0) + 1
    parts = [f"{t}:{a}{b}" + ("" if n == 1 else "x2" if n == 2 else "x3+") for (t, a, b), n in sorted(groups.items())]
    parts.append(_farm_bucket(farms))
    if bank:
        parts.append("B")
    return ",".join(parts)


def _variant_name(key: str) -> str:
    """``ZebraGroup1+c`` -> ``ZebraGroup+c`` (the bloonset without its variant number, the flags kept)."""
    bs, _, flags = str(key).partition("+")
    name = _DIGITS.sub("", bs)
    return name + ("+" + flags if flags else "")


def plan_family(plan: Any) -> str:
    """The plan family of a ``RushPlan`` (module docstring): bloonsets in composition order without counts and
    variant numbers, ``+c`` / ``+r`` kept, the spacing kind, ``|boost``."""
    names: list[str] = []
    for key, _n in getattr(plan, "composition", ()) or ():
        nm = _variant_name(key)
        if nm and nm not in names:
            names.append(nm)
    if not names:  # a plan without a composition (the event think's field plan): its sends
        for so in getattr(plan, "sends", ()) or ():
            nm = _variant_name(so.bloonset + ("+c" if so.camo else "") + ("+r" if so.regrow else ""))
            if nm not in names:
                names.append(nm)
    spacing = str(getattr(plan, "spacing", "allout") or "allout").split(":")[0]
    out = "+".join(names) + "|" + spacing
    if str(getattr(plan, "boost", "none") or "none") != "none":
        out += "|boost"
    return out


# ------------------------------------------------------------------------------------------------------------------
# fixes: labels, candidates, resolution
# ------------------------------------------------------------------------------------------------------------------

def parse_fix(label: str) -> dict[str, Any]:
    """A fix label -> ``{op, type, tiers, path, n}`` (``op`` one of :data:`FIX_OPS`); ``ValueError`` otherwise."""
    s = str(label)
    if s == "sell_up":
        return {"op": "sell_up", "type": None, "tiers": None, "path": None, "n": 1}
    op, _, rest = s.partition(":")
    if op == "new" and rest:
        return {"op": "new", "type": rest, "tiers": (0, 0), "path": None, "n": 0}
    if op in ("up", "up2"):
        typ, _, tp = rest.rpartition(":")
        tiers, _, path = tp.partition(".")
        if typ and len(tiers) == 2 and tiers.isdigit() and path in ("0", "1"):
            return {"op": op, "type": typ, "tiers": (int(tiers[0]), int(tiers[1])), "path": int(path),
                    "n": 1 if op == "up" else 2}
    raise ValueError(f"not a fix label: {label!r} (up:<type>:<p1><p2>.<path> | up2:... | new:<type> | sell_up)")


def fix_kind(label: str) -> str:
    return str(parse_fix(label)["op"])


def fix_result(label: str) -> tuple[str, int, int] | None:
    """The tower (type, p1, p2) the fix leaves standing (None for ``sell_up``: it depends on the board)."""
    f = parse_fix(label)
    if f["op"] == "sell_up":
        return None
    if f["op"] == "new":
        return (str(f["type"]), 0, 0)
    a, b = f["tiers"]
    if f["path"] == 0:
        a += f["n"]
    else:
        b += f["n"]
    return (str(f["type"]), a, b)


def fix_actions(label: str) -> list[list[Any]]:
    """The fix as portable ``[class, args...]`` rows (the table's ``fix.actions``: no tower ids)."""
    f = parse_fix(label)
    if f["op"] == "sell_up":
        return [["SellTower", "eco"], ["UpgradeTower", "dearest"]]
    if f["op"] == "new":
        return [["PlaceTower", f["type"]]]
    tiers = f"{f['tiers'][0]}{f['tiers'][1]}"
    return [["UpgradeTower", f["type"], tiers, int(f["path"])] for _ in range(int(f["n"]))]


def action_row(a: Any) -> list[Any]:
    """A match action as ``[class, field values...]`` (the fix records' ``question.fix.actions``)."""
    from dataclasses import fields

    return [type(a).__name__] + [getattr(a, f.name) for f in fields(a) if getattr(a, f.name) is not None]


def _legal_steps(gd: "GameData", typ: str, p1: int, p2: int, path: int, n: int) -> bool:
    from bloonsim.data.upgrades import is_legal_combo

    td = gd.towers.get(typ)
    if td is None:
        return False
    prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
    t = [int(p1), int(p2)]
    for _ in range(int(n)):
        if t[path] >= len(prices) or float(prices[t[path]]) <= 0.0:
            return False
        t[path] += 1
        if not is_legal_combo(gd, typ, t[0], t[1]):
            return False
    return True


def fix_price(ms: "MatchState", side: int, actions: Sequence[Any], gd: "GameData") -> float:
    """The cash a fix costs on ``ms``: ``step_cost`` of its purchases less the sale value of its sells (>= 0)."""
    from bloonsim.analysis.eco import step_cost
    from bloonsim.match.actions import SellTower

    sells = {int(a.tower_id) for a in actions if isinstance(a, SellTower)}
    buys = [a for a in actions if not isinstance(a, SellTower)]
    cost = float(step_cost(ms, int(side), buys, gd)) if buys else 0.0
    if sells:
        from bloonsim.decision.reactions import sell_values

        cost -= sum(v for tid, v in sell_values(ms, gd, int(side)) if tid in sells)
    return max(0.0, cost)


def _sell_up(ms: "MatchState", side: int, gd: "GameData", cash: float | None) -> tuple[Any, ...] | None:
    from bloonsim.decision.killfinder import _upgrades_dearest_first
    from bloonsim.decision.reactions import sell_values, upgrades_native
    from bloonsim.match.actions import SellTower

    sells = sell_values(ms, gd, int(side))
    if not sells:
        return None
    total = (float(ms.players[int(side)].cash) if cash is None else float(cash)) + sum(v for _, v in sells)
    ups = _upgrades_dearest_first(ms, gd, int(side), total)[:1]
    if not ups or not upgrades_native(ms, gd, int(side), ups):
        return None  # [dec-native-guard] none, or the dearest is a tier the C++ engine refuses
    return tuple(SellTower(tid) for tid, _ in sells) + tuple(ups)


def resolve_fix(label: str, ms: "MatchState", side: int, gd: "GameData", *,
                cash: float | None = None) -> tuple[Any, ...] | None:
    """The actions of fix ``label`` on ``side``'s board in ``ms`` (None: it does not apply there: no tower of that
    type at those tiers, the upgrade is illegal, no free spot, the type is not in the loadout, no farm to sell).
    ``cash``: the cash ``sell_up`` spends with the sales (default the state's)."""
    from bloonsim.match.actions import UpgradeTower

    f = parse_fix(label)
    if f["op"] == "sell_up":
        return _sell_up(ms, side, gd, cash)
    if f["op"] == "new":
        from bloonsim.decision.reactions import placement_candidates

        typ = str(f["type"])
        if typ not in ms.players[int(side)].loadout.towers or typ in ECO_TYPES:
            return None
        pc = placement_candidates(ms, gd, int(side), [typ])
        return (pc[0][1],) if pc else None
    typ, (a, b), path, n = str(f["type"]), f["tiers"], int(f["path"]), int(f["n"])
    if not _legal_steps(gd, typ, a, b, path, n):
        return None
    sd = ms.sides[int(side)]
    from bloonsim.decision.reactions import upgrades_native

    for t in sorted(sd.towers.values(), key=lambda x: x.id):
        if t.kind == "tower" and t.type_name == typ and int(t.p1) == a and int(t.p2) == b:
            acts = tuple(UpgradeTower(int(t.id), path) for _ in range(n))
            # [dec-native-guard] not into a tier the C++ engine refuses (no fork could run it)
            return acts if upgrades_native(ms, gd, int(side), acts) else None
    return None


def fix_applicable(label: str, towers: Iterable[Sequence[Any]] | None) -> bool:
    """Whether the fix can still be bought on a board of ``(type, p1, p2)`` towers (an upgrade needs its source
    tower; ``new`` / ``sell_up`` are always applicable here): the reserve hook's "not bought yet"."""
    f = parse_fix(label)
    if f["op"] not in ("up", "up2"):
        return True
    if towers is None:
        return False
    a, b = f["tiers"]
    return any(str(t) == f["type"] and int(x) == a and int(y) == b for t, x, y in towers)


def fix_candidates(ms: "MatchState", side: int, gd: "GameData", *, max_n: int = 10) -> list[Any]:
    """The fix candidates of a position (module docstring "Fixes"): ``DefenceCandidate``s with portable labels,
    cut to ``max_n`` by (cost, label). Pure on the state (no belief, no player)."""
    from bloonsim.decision.reactions import upgrades_native
    from bloonsim.decision.search import DefenceCandidate

    side = int(side)
    out: list[DefenceCandidate] = []
    seen: set[str] = set()

    def add(label: str, acts: tuple[Any, ...] | None) -> None:
        if not acts or label in seen:
            return
        try:
            cost = fix_price(ms, side, acts, gd)
        except (KeyError, IndexError, TypeError):
            return
        seen.add(label)
        out.append(DefenceCandidate(actions=tuple(acts), cost=round(float(cost), 2), label=label, kind="extra"))

    sd = ms.sides[side]
    for t in sorted(sd.towers.values(), key=lambda x: x.id):
        if t.kind != "tower" or t.type_name not in gd.towers or t.type_name in ECO_TYPES:
            continue
        for path in (0, 1):
            for n, op in ((1, "up"), (2, "up2")):
                label = f"{op}:{t.type_name}:{int(t.p1)}{int(t.p2)}.{path}"
                if label not in seen and _legal_steps(gd, t.type_name, int(t.p1), int(t.p2), path, n):
                    from bloonsim.match.actions import UpgradeTower

                    acts = tuple(UpgradeTower(int(t.id), path) for _ in range(n))
                    if upgrades_native(ms, gd, side, acts):  # [dec-native-guard] no tier the C++ engine refuses
                        add(label, acts)
    for typ in dict.fromkeys(ms.players[side].loadout.towers):
        if typ in ECO_TYPES or typ not in gd.towers:
            continue
        add(f"new:{typ}", resolve_fix(f"new:{typ}", ms, side, gd))
    add("sell_up", _sell_up(ms, side, gd, None))
    out.sort(key=lambda c: (c.cost, c.label))
    return out[: max(0, int(max_n))]


# ------------------------------------------------------------------------------------------------------------------
# the table
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CounterRow:
    """One cell's fix (§4.7). ``fix``: ``{label, kind, cost, actions}``; ``flagged``: no fix held in every position
    of the cell (``fix`` is the one holding the largest share)."""

    family: str
    round: int
    plan_family: str
    n: int
    fix: dict[str, Any]
    held_frac: float
    lives_lost_max: int | None
    leak_margin_ticks: int | None
    alternatives: tuple[dict[str, Any], ...] = ()
    flagged: bool = False

    @property
    def label(self) -> str:
        return str(self.fix["label"])

    @property
    def cost(self) -> float:
        return float(self.fix["cost"])

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "round": int(self.round), "plan_family": self.plan_family, "n": int(self.n),
                "fix": dict(self.fix), "held_frac": self.held_frac, "lives_lost_max": self.lives_lost_max,
                "leak_margin_ticks": self.leak_margin_ticks, "alternatives": [dict(a) for a in self.alternatives],
                "flagged": bool(self.flagged)}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "CounterRow":
        return cls(family=str(d["family"]), round=int(d["round"]), plan_family=str(d["plan_family"]), n=int(d["n"]),
                   fix=dict(d["fix"]), held_frac=float(d["held_frac"]), lives_lost_max=d.get("lives_lost_max"),
                   leak_margin_ticks=d.get("leak_margin_ticks"),
                   alternatives=tuple(dict(a) for a in d.get("alternatives") or ()), flagged=bool(d.get("flagged")))


def table_path(name: str) -> Path:
    """``v1`` -> ``decision/counters/v1.json.gz``; a path (a separator or a ``.json`` / ``.json.gz`` suffix) as
    given, relative paths against the repository root."""
    s = str(name)
    if "/" in s or "\\" in s or s.endswith(".json") or s.endswith(".json.gz"):
        p = Path(s)
        return p if p.is_absolute() else ROOT / p
    return TABLE_DIR / f"{s}.json.gz"


def _sha16(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def table_stamp(name: str) -> dict[str, Any]:
    """``{name, sha16}`` of table ``name`` (the champion registry's ``counter_table``; sha16 None when the file
    does not exist yet)."""
    p = table_path(name)
    return {"name": str(name), "sha16": _sha16(p.read_bytes()) if p.exists() else None}


_LOADED: dict[str, tuple[tuple[int, int], "CounterTable"]] = {}


@dataclass
class CounterTable:
    """A loaded table: rows by exact key (module docstring)."""

    name: str
    rows: list[CounterRow]
    built: dict[str, Any] = field(default_factory=dict)
    hash: str = ""
    path: str = ""
    _by_key: dict[tuple[str, int, str], CounterRow] = field(default_factory=dict, repr=False)
    _by_cell: dict[tuple[str, int], list[CounterRow]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for r in self.rows:
            self._by_key[(r.family, int(r.round), r.plan_family)] = r
            self._by_cell.setdefault((r.family, int(r.round)), []).append(r)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any], *, hash: str = "", path: str = "") -> "CounterTable":  # noqa: A002
        if int(d.get("schema", 0)) != SCHEMA:
            raise ValueError(f"counter table schema {d.get('schema')!r} (want {SCHEMA})")
        return cls(name=str(d.get("name", "")), rows=[CounterRow.from_dict(r) for r in d.get("rows") or ()],
                   built=dict(d.get("built") or {}), hash=hash, path=path)

    @classmethod
    def load(cls, name: str) -> "CounterTable":
        """Table ``name`` (:func:`table_path`), cached per file (size, modification time)."""
        p = table_path(name)
        if not p.exists():
            raise FileNotFoundError(f"no counter table {name!r} ({p}); build it with tools/counter_table.py build")
        st = p.stat()
        key = str(p.resolve())
        hit = _LOADED.get(key)
        if hit is not None and hit[0] == (st.st_size, st.st_mtime_ns):
            return hit[1]
        raw = p.read_bytes()
        text = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        t = cls.from_dict(json.loads(text.decode("utf-8")), hash=_sha16(raw), path=str(p))
        _LOADED[key] = ((st.st_size, st.st_mtime_ns), t)
        return t

    def lookup(self, family: str, rnd: int, plan_family: str) -> CounterRow | None:
        """The row of exactly (family, round bucket ``rnd``, plan family); None when the table has none."""
        return self._by_key.get((str(family), int(rnd), str(plan_family)))

    def rows_for(self, family: str, rnd: int) -> list[CounterRow]:
        """Every row of (family, round bucket ``rnd``), by plan family."""
        return list(self._by_cell.get((str(family), int(rnd)), ()))

    def top_fixes(self, family: str, rnd: int, k: int = 3) -> tuple[tuple[str, tuple[tuple[Any, ...], ...]], ...]:
        """The defender model's fixes of (family, round bucket): the distinct row fixes, unflagged first, then by
        the number of plan families they answer (descending), cost and label; ``k`` of them as ``(label, actions)``
        (actions: the portable rows as tuples)."""
        stats: dict[str, list[Any]] = {}
        for r in self.rows_for(family, rnd):
            s = stats.setdefault(r.label, [0, 0, r.cost])
            s[0] += 0 if r.flagged else 1
            s[1] += 1
            s[2] = max(s[2], r.cost)
        order = sorted(stats, key=lambda lb: (-stats[lb][0], -stats[lb][1], stats[lb][2], lb))
        return tuple((lb, tuple(tuple(a) for a in fix_actions(lb))) for lb in order[: max(0, int(k))])

    def to_dict(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "name": self.name, "built": dict(self.built),
                "rows": [r.to_dict() for r in self.rows]}

    @staticmethod
    def merge(base: "CounterTable | None", new: "CounterTable", *, name: str, policy: str = "newer",
              max_alternatives: int = MERGE_MAX_ALTERNATIVES) -> dict[str, Any]:
        """[train-league] The table dict (§4.7, like :func:`build_table`) of ``new`` merged over ``base`` (the
        previous champion's table; None = ``new`` alone). Keys only in one table keep their row. On a shared key
        (family, round bucket, plan family) ``policy`` picks the row: ``"newer"`` = the new row when its ``n`` >=
        the base row's, else the base row (G4 stages-4/5 plan §3.3 "newer-wins when n_new >= n_base else keep");
        ``"keep"`` = the base row; ``"replace"`` = the new row. The kept row's ``alternatives`` are its own, then
        the other row's fix and alternatives (labels not already named, the kept fix's label excluded), cut to
        ``max_alternatives``: the losing sample's fix stays visible to :func:`cover_fix`. Rows sorted by key;
        ``built.merge`` names both tables (name, hash), the policy and the counts; ``built.plan_families`` is the
        union. Only the league calls this (no decision path does)."""
        if policy not in MERGE_POLICIES:
            raise ValueError(f"merge policy {policy!r} (one of {MERGE_POLICIES})")
        b_rows = {(r.family, int(r.round), r.plan_family): r for r in (base.rows if base is not None else ())}
        n_rows = {(r.family, int(r.round), r.plan_family): r for r in new.rows}
        counts = {"kept": 0, "replaced": 0, "added": 0, "base_only": 0}
        out: list[dict[str, Any]] = []
        for key in sorted(set(b_rows) | set(n_rows)):
            b, n = b_rows.get(key), n_rows.get(key)
            if b is None or n is None:
                counts["added" if b is None else "base_only"] += 1
                out.append((n or b).to_dict())  # type: ignore[union-attr]
                continue
            take_new = policy == "replace" or (policy == "newer" and int(n.n) >= int(b.n))
            win, lose = (n, b) if take_new else (b, n)
            counts["replaced" if take_new else "kept"] += 1
            d = win.to_dict()
            alts = [dict(a) for a in win.alternatives]
            seen = {win.label} | {str(a["label"]) for a in alts}
            for a in [{"label": lose.label, "cost": round(lose.cost, 2), "held_frac": lose.held_frac}] + \
                    [dict(x) for x in lose.alternatives]:
                if str(a["label"]) not in seen:
                    seen.add(str(a["label"]))
                    alts.append({"label": str(a["label"]), "cost": a["cost"], "held_frac": a["held_frac"]})
            d["alternatives"] = alts[: max(0, int(max_alternatives))]
            out.append(d)
        bb, nb = dict(base.built) if base is not None else {}, dict(new.built)
        built = {"merge": {"policy": policy,
                           "base": None if base is None else {"name": base.name, "hash": base.hash},
                           "new": {"name": new.name, "hash": new.hash}, **counts},
                 "plan_families": sorted(set(bb.get("plan_families") or ()) | set(nb.get("plan_families") or ())),
                 "positions": int(bb.get("positions") or 0) + int(nb.get("positions") or 0)}
        return {"schema": SCHEMA, "name": str(name), "built": built, "rows": out}


def cover_fix(rows: Sequence[CounterRow]) -> tuple[str, float] | None:
    """The cheapest fix covering the most of ``rows`` (a label covers a row when it is the row's fix or an
    alternative with ``held_frac`` 1): ``(label, cost)`` (cost: the largest the rows record for it); None without
    rows. No label covers any row (every row flagged): the first row's fix."""
    if not rows:
        return None
    cov: dict[str, list[Any]] = {}
    for r in rows:
        opts = [(r.label, r.cost, r.held_frac)] + [(str(a["label"]), float(a["cost"]), float(a["held_frac"]))
                                                   for a in r.alternatives]
        for lb, cost, frac in opts:
            if frac >= 1.0:
                c = cov.setdefault(lb, [0, 0.0])
                c[0] += 1
                c[1] = max(c[1], cost)
    if not cov:
        r = sorted(rows, key=lambda x: x.plan_family)[0]
        return r.label, r.cost
    lb = min(cov, key=lambda x: (-cov[x][0], cov[x][1], x))
    return lb, float(cov[lb][1])


def seed_fixes(table: CounterTable, family: str, rnd: int, plans: Sequence[Any], state: "MatchState", me: int,
               gd: "GameData", *, cap: float, base: Sequence[Any], max_n: int) -> list[Any]:
    """The ``counter.seed_fixes`` hook's candidate list: the table's fix of every plan family of ``plans`` (in plan
    order, deduplicated, resolved on ``state`` for side ``me``, priced by :func:`fix_price`, at most ``cap``) ahead
    of ``base`` (the player's defence candidates), deduplicated by actions, cut to ``max_n``. Seeded labels are
    ``counter:<label>``. No row for any plan family: ``base`` unchanged."""
    from bloonsim.decision.search import DefenceCandidate

    seeds: list[Any] = []
    seen_lb: set[str] = set()
    seen_acts: set[tuple[str, ...]] = set()
    bucket = round_bucket(rnd)
    for p in plans:
        row = table.lookup(family, bucket, plan_family(p))
        if row is None or row.label in seen_lb:
            continue
        seen_lb.add(row.label)
        acts = resolve_fix(row.label, state, me, gd)
        if not acts:
            continue
        key = tuple(repr(a) for a in acts)
        cost = fix_price(state, me, acts, gd)
        if cost > float(cap) or key in seen_acts:
            continue
        seen_acts.add(key)
        seeds.append(DefenceCandidate(actions=tuple(acts), cost=float(cost), label=f"counter:{row.label}"))
    if not seeds:
        return list(base)
    rest = [c for c in base if tuple(repr(a) for a in c.actions) not in seen_acts]
    return (seeds + rest)[: max(1, int(max_n))]


# ------------------------------------------------------------------------------------------------------------------
# building from fix-fork labels
# ------------------------------------------------------------------------------------------------------------------

def game_split(rec: Mapping[str, Any]) -> str:
    """``train`` / ``holdout`` of a fork record's game (sha256 of the match tag and the position id's
    ``<kind>:<match>`` prefix: every position of one game falls in one half)."""
    ids = rec.get("ids") or {}
    pid = str(ids.get("position_id") or "")
    key = f"{ids.get('match_id')}|{':'.join(pid.split(':')[:2])}"
    return "train" if hashlib.sha256(key.encode("utf-8")).digest()[0] % 2 == 0 else "holdout"


@dataclass
class _Position:
    pid: str
    level: str
    family: str
    bucket: int
    tick: int
    failing: dict[str, str] = field(default_factory=dict)  # plan key -> plan family (joint fork not held)
    families: set[str] = field(default_factory=set)  # every plan family forked
    fixes: dict[str, dict[str, Any]] = field(default_factory=dict)  # plan key -> label -> outcome


def _positions(records: Iterable[Mapping[str, Any]], split: str | None) -> list[_Position]:
    """Fix-unit records grouped by (position, level), in first-seen order."""
    out: dict[tuple[str, str], _Position] = {}
    for r in records:
        if r.get("type") not in (None, "fork"):
            continue
        ids, q, a = r.get("ids") or {}, r.get("question") or {}, r.get("answer") or {}
        if not str(ids.get("query_id") or "").startswith("batch:fix:"):
            continue
        if split is not None and game_split(r) != split:
            continue
        key = (str(ids.get("position_id")), str(q.get("level")))
        pos = out.get(key)
        if pos is None:
            pos = out[key] = _Position(pid=key[0], level=key[1], family=str(q.get("board_family")),
                                       bucket=int(q.get("round_bucket") or 0),
                                       tick=int((r.get("context") or {}).get("tick") or 0))
        plan = q.get("plan") or {}
        pk = plan.get("key")
        if pk is None:
            continue
        pf = str(q.get("plan_family"))
        verdict = str(a.get("verdict"))
        if q.get("set_name") == "joint":
            pos.families.add(pf)
            if verdict in ("dead", "broken", "unresolved"):
                pos.failing[str(pk)] = pf
        elif q.get("set_name") == "fix" and q.get("fix"):
            fx = q["fix"]
            leak = a.get("leak_tick")
            pos.fixes.setdefault(str(pk), {})[str(fx["label"])] = {
                "cost": float(fx["cost"]), "held": verdict == "held", "lost": int(a.get("lives_lost") or 0),
                "dead": verdict == "dead", "leak": None if leak is None else int(leak) - pos.tick}
    return list(out.values())


def build_table(records: Iterable[Mapping[str, Any]], *, name: str, split: str | None = None,
                built: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The table (§4.7 dict) from fix-fork records (``FixSpec`` units; ``split``: only that half of the games).
    Per cell (board family, round bucket, plan family) and fix label: a position holds when the fix held every
    failing plan of that family in it; ``held_frac`` = positions held / positions of the cell. The row's fix: the
    cheapest label holding in every position, else the one with the largest share (``flagged``); ``cost`` /
    ``lives_lost_max`` / ``leak_margin_ticks`` (earliest leak after the position's tick, None = none) over the
    cell; ``alternatives``: the next three by (share desc, cost, label). Deterministic: sorted keys only."""
    positions = _positions(records, split)
    cells: dict[tuple[str, int, str], list[dict[str, dict[str, Any]]]] = {}
    families: set[str] = set()
    for pos in positions:
        families |= pos.families
        by_pf: dict[str, list[str]] = {}
        for pk, pf in sorted(pos.failing.items()):
            by_pf.setdefault(pf, []).append(pk)
        for pf, pks in sorted(by_pf.items()):
            labels = sorted({lb for pk in pks for lb in pos.fixes.get(pk, {})})
            inst: dict[str, dict[str, Any]] = {}
            for lb in labels:
                outs = [pos.fixes.get(pk, {}).get(lb) for pk in pks]
                if any(o is None for o in outs):
                    continue
                leaks = [o["leak"] for o in outs if o["leak"] is not None]
                inst[lb] = {"held": all(o["held"] for o in outs), "cost": max(o["cost"] for o in outs),
                            "lost": max(o["lost"] for o in outs), "leak": min(leaks) if leaks else None}
            cells.setdefault((pos.family, pos.bucket, pf), []).append(inst)
    rows: list[dict[str, Any]] = []
    for (fam, bucket, pf), insts in sorted(cells.items()):
        n = len(insts)
        stat: dict[str, dict[str, Any]] = {}
        for inst in insts:
            for lb, o in inst.items():
                s = stat.setdefault(lb, {"held": 0, "cost": 0.0, "lost": 0, "leak": None})
                s["held"] += 1 if o["held"] else 0
                s["cost"] = max(s["cost"], o["cost"])
                s["lost"] = max(s["lost"], o["lost"])
                if o["leak"] is not None:
                    s["leak"] = o["leak"] if s["leak"] is None else min(s["leak"], o["leak"])
        if not stat:
            continue
        frac = {lb: s["held"] / n for lb, s in stat.items()}
        full = [lb for lb in stat if stat[lb]["held"] == n]
        if full:
            best = min(full, key=lambda lb: (stat[lb]["cost"], lb))
        else:
            best = min(stat, key=lambda lb: (-frac[lb], stat[lb]["cost"], lb))
        alts = sorted((lb for lb in stat if lb != best), key=lambda lb: (-frac[lb], stat[lb]["cost"], lb))[:3]
        s = stat[best]
        rows.append({"family": fam, "round": int(bucket), "plan_family": pf, "n": n,
                     "fix": {"label": best, "kind": fix_kind(best), "cost": round(s["cost"], 2),
                             "actions": fix_actions(best)},
                     "held_frac": round(frac[best], 6), "lives_lost_max": int(s["lost"]),
                     "leak_margin_ticks": s["leak"],
                     "alternatives": [{"label": lb, "cost": round(stat[lb]["cost"], 2),
                                       "held_frac": round(frac[lb], 6)} for lb in alts],
                     "flagged": not full})
    b = dict(built or {})
    b["positions"] = len(positions)
    b["split"] = split
    b["plan_families"] = sorted(families)
    return {"schema": SCHEMA, "name": str(name), "built": b, "rows": rows}


def write_table(data: Mapping[str, Any], path: str | Path) -> str:
    """Write the table deterministically (canonical JSON, gzip without a timestamp); returns its sha16."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.name.endswith(".gz"):
        buf = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as gz:
            gz.write(text)
        raw = buf.getvalue()
    else:
        raw = text + b"\n"
    p.write_bytes(raw)
    _LOADED.pop(str(p.resolve()), None)
    return _sha16(raw)


def plan_family_has(pf: str, prop: str) -> bool:
    """Whether plan family ``pf`` sends bloons of property ``prop`` (``camo`` / ``regrow``: a ``+c`` / ``+r``
    variant; else the bloonset name: ``lead``, ``ceramic``, ``black``, ``white``, ``zebra``, ``rainbow``, ``MOAB``,
    ``BFB``, ``ZOMG``)."""
    names = [n for n in str(pf).split("|")[0].split("+")]
    flags = set(n for n in names if n in ("c", "r"))
    bases = [n for n in names if n not in ("c", "r")]
    if prop == "camo":
        return "c" in flags
    if prop == "regrow":
        return "r" in flags
    want = prop.lower()
    return any(b.lower().startswith(want) for b in bases)


def check_human(table: CounterTable, human: Mapping[str, Any], gd: "GameData | None" = None) -> list[dict[str, Any]]:
    """Each hand-transcribed counter (``docs/training/counters_human.json``) against the table: ``present`` (a row
    of a matching plan family whose fix or alternative leaves that tower at those tiers or more; with the
    cheapest such price), ``engine_gap`` (the tower is not in the native engine set, or its tier sequence does not
    compile), ``lattice_gap`` (no labelled position forked a plan family of that property: ``built.plan_families``)
    or ``table_gap`` (such plans were forked, no row answers with this tower)."""
    from bloonsim.fast import bridge

    seen = list((table.built or {}).get("plan_families") or [])
    out: list[dict[str, Any]] = []
    for c in human.get("counters") or ():
        typ, (a, b) = str(c["tower"]), (int(c["tiers"][0]), int(c["tiers"][1]))
        props = [str(p) for p in c.get("property") or ()]
        res: dict[str, Any] = {"id": c.get("id"), "tower": typ, "tiers": [a, b], "property": props}
        why = None
        if not bridge.tower_type_native(typ):
            why = f"{typ} not in the native tower set"
        elif gd is not None:
            try:
                r = bridge.spec_reason(gd, typ, (0,) * a + (1,) * b)
            except Exception as e:  # noqa: BLE001 - a check failure is a reason too
                r = f"{type(e).__name__}: {e}"
            if r is not None:
                why = f"{typ} {a}-{b}: {getattr(r, 'detail', r)}"
        if why is not None:
            res.update(status="engine_gap", why=why)
            out.append(res)
            continue
        best: tuple[float, CounterRow, str] | None = None
        for row in table.rows:
            if not any(plan_family_has(row.plan_family, p) for p in props):
                continue
            opts = [(row.label, row.cost)] + [(str(x["label"]), float(x["cost"])) for x in row.alternatives]
            for lb, cost in opts:
                try:
                    t = fix_result(lb)
                except ValueError:
                    continue
                if t is not None and t[0] == typ and t[1] >= a and t[2] >= b:
                    if best is None or (cost, row.family, lb) < (best[0], best[1].family, best[2]):
                        best = (cost, row, lb)
        if best is not None:
            res.update(status="present", price=round(best[0], 2), label=best[2], family=best[1].family,
                       round=best[1].round, plan_family=best[1].plan_family, row_fix=best[1].label == best[2])
        elif not any(plan_family_has(pf, p) for pf in seen for p in props):
            res.update(status="lattice_gap", why="no labelled position forked a plan family with " + "/".join(props))
        else:
            res.update(status="table_gap", why="plans of that property were forked; no row answers with this tower")
        out.append(res)
    return out


def coverage(table: CounterTable, records: Iterable[Mapping[str, Any]], *, split: str | None = None
             ) -> dict[str, Any]:
    """Held-out coverage: the positions whose every breaking plan family has a row of their (family, round
    bucket) (``covered``; a position nothing breaks counts as covered), the positions whose (family, bucket) has
    any row (``key_covered``), and the breaking cells with a row (``cells``)."""
    positions = _positions(records, split)
    n = cov = key = 0
    cells = cells_hit = 0
    for pos in positions:
        n += 1
        pfs = sorted(set(pos.failing.values()))
        hit = [table.lookup(pos.family, pos.bucket, pf) is not None for pf in pfs]
        cov += 1 if all(hit) else 0
        key += 1 if table.rows_for(pos.family, pos.bucket) else 0
        cells += len(pfs)
        cells_hit += sum(hit)
    return {"positions": n, "covered": cov, "covered_frac": round(cov / n, 6) if n else None,
            "key_covered": key, "key_covered_frac": round(key / n, 6) if n else None,
            "breaking_cells": cells, "cells_with_row": cells_hit,
            "cells_frac": round(cells_hit / cells, 6) if cells else None}
