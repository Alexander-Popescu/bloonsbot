"""Pro openings from recorded pro players' purchase sequences (branch ``pro-lines``, brief B3 of
``docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`` section 3; openings since 2026-11-01, branch ``pro-openings``).

Input: the ``sequences`` table of ``trace.dataset_tables`` (one row per player; columns
``dataset_tables.SEQUENCE_COLUMNS`` / ``STEP_COLUMNS`` / ``ECO_SEND_COLUMNS``), read only through :func:`seq_row`
so a column rename lands in one place. Output: one :class:`~bloonsim.decision.lines.Line` per ``(map, loadout)``
cluster, written to ``decision/plans/pro/<map>/<loadout key>.json`` (the pooled fallback per loadout to
``plans/pro/_pool/<key>.json``), the layout ``planner.Planner.line_for(map, towers)`` resolves (branch
``pro-loadout``). Lines carry ``meta.pro`` provenance and **no** ``meta.eval`` (ROADMAP B10 retired: no stored-lines
gate, no ``prolines evaluate`` sweep).

**Openings (2026-11-01, review ``docs/REVIEW_FRESH_2026-11-01.md`` §7.4; section 3 "Review 2026-11-01").** 303 of
the 339 lines built before rested on one game, 24 on games shorter than 10 rounds, and their ``min_cash`` gates and
eco windows froze the bot's income (``results/pro_paired_2026-11-01.md``, ``pro_reacting_2026-11-01.md``
Readings). A built line is now an **opening**:

* the **gate** before clustering (per map and pool alike, :func:`gate_rows`): a row of another rule group than
  ``--group`` (default :data:`GROUP` = :data:`NORMAL_RULES`, the standard Arena ruleset; a tables file is read by
  group already, a row that names its ``mode`` / ``ruleset`` is checked too), a row whose game ended before round
  :data:`MIN_ROUNDS` = 10 (``last_round < N``, ``--min-rounds N``) and a row from a boss arena (room name words
  ``dataset_tables.BOSS_ROOM_WORDS``; the row's ``room`` or the dataset's ``matches.jsonl`` room of its match,
  :func:`load_rooms`; ``--keep-boss-rooms`` turns it off) never enter a cluster. The rule group, ``min_rounds``, the
  boss words and the dropped counts are recorded in ``meta.pro.filter`` (``min_rounds`` and ``opening_k`` also in
  ``meta.pro.params``); ``--report`` prints the counts;
* the build order is the first :data:`OPENING_K` = 6 purchases (place / upgrade steps, ``--opening-k``) of the
  medoid's steps, with the target steps between them (:func:`opening_steps`), their book slots, recorded spots /
  ``position_side`` (per-map lines) and targeting modes; ``min_cash`` = the medoid's recorded ``cash_before`` capped
  at :data:`MIN_CASH_CAP` x the step's price, as below (branch ``pro-opening-cash``, 2026-11-01: with 0 on every
  step, as the openings were built first, nothing was ever saved for, the player's default eco spent every dollar
  between purchases and no rush fix could be paid, ``results/pro_paired_threat_2026-11-01.md`` Reading, cause A;
  ``--no-opening-min-cash`` builds the 0 rule; ``meta.pro.params.min_cash_cap``); ``min_round`` = the members' p25
  and ``by_round`` = :data:`NEVER_ROUND` as below;
* **no eco windows**: ``eco`` = one window from round 0 holding the base line's default eco policy (a placeholder:
  a line needs one; the base line is ``lines.bot_line``, never a hand-built strategy, B1 2026-11-05) and
  ``meta.pro.eco`` = ``lines.OPENING_ECO``; the ``Planner`` plays an opening with ``lines.bot_line``'s eco
  (``lines.with_default_eco``), the player's own default eco policy, never the members' quota. :func:`eco_windows` stays for the full recorded lines.

Everything after the opening (eco, farms, tower value, defence) is the player's own (section 3b's per-round profiles
when they land). The bullet list below is the clustering as implemented; its gate and eco paragraphs are history
where they contradict the paragraph above.

Section 3.2, as implemented:

* key per player: the loadout key (sorted towers joined by ``+``, lottery tower excluded by the table) and the
  purchase key = the first :data:`K` = 12 place / upgrade keys (``T:<tower>`` / ``U:<ordinal>.<path>``);
* clustering per ``(map, loadout)`` (and per loadout over all maps, the pool): rows in weight order (then match id,
  slot); a row joins the first cluster whose seed (its first row) agrees on the first :data:`K0` = 6 keys and is
  within edit distance :data:`MAX_EDIT` = 2 over the first ``K``; else it starts a cluster. Cluster weight = the sum
  of its rows' result weights. The heaviest cluster (ties: more members, then the earliest seed) gives the line;
  ``--report`` lists every cluster;
* the **medoid** (smallest summed edit distance over the full purchase keys; ties: heavier, then match id / slot) is
  the build order. Its place / upgrade / sell / target steps become ``LineStep``s; a place of a tower outside the
  loadout (``MonkeyFarmer``, a lottery tower) is dropped with every later step on its ordinal;
* gates per medoid step from the members' aligned steps (the ``o``-th occurrence of the same step key in each
  member): ``min_round`` = floor of the linear p25 of ``r``; never urgent (2026-10-31, branch ``dec-eco-floor``:
  ``by_round`` = :data:`NEVER_ROUND`, as the full builder; before, the ceil of the p75, from which the step reserved
  its price and held eco); ``min_cash`` = the medoid step's recorded ``cash_before`` capped at :data:`MIN_CASH_CAP` x
  the step's price (0 for sells / targets or without a price / cash: :func:`_capped`, as the full builder), so a
  step is bought when the free cash reaches what the pro had;
  ``book_slot`` = the step's ordinal among the line's place steps of its type; a per-map line's place step also
  carries the medoid's recorded spot (``position``) and side (``position_side``: the player uses the spot on that
  side only and until the engine refuses it, ``book_slot`` being the fallback; a pooled line carries none, its
  medoid's map not being the map it is played on); ``target`` steps take the members'
  majority mode (ties: the medoid's);
* eco windows from the members' sends: per round the eco-send rate (eco sends per member still playing that round),
  smoothed over a centred :data:`SMOOTH` = 3-round window (rounds ``r-1 .. r+1`` clipped to [first eco round,
  ``last``], ``last`` = the members' last recorded round). Rounds before the first eco send are off; after it a
  round is off only inside a run of at least :data:`OFF_RUN` = 3 consecutive rounds without an eco send (a
  deliberate stop; a shorter gap stays inside the surrounding eco window). A new window starts only where the state
  turns on / off or where the smoothed rate of a round with eco sends changes by more than a factor
  :data:`RATE_FACTOR` = 2 against the window's first round (a gap's rounds never open a window). A final off window
  that starts within :data:`TAIL_ROUNDS` = 3 rounds of ``last`` is dropped (the data ended, the eco did not: the
  previous eco window runs to the end of the game). ``reserve`` = 0 in every window (the cash a pro kept back says
  how rich the pro was, not a reserve policy: the planner's checkpoint reserve R(t) and the arbiter's holds carry
  the reserve), ``enabled`` = the window is on,
  ``start_round`` = the first round with an eco send (all windows), and the rate is stored and enforced:
  ``sends_per_round`` = the smoothed rate of the window's first round (2 decimals; None in a window without eco),
  which both players enforce as a quota over the window (at most ``floor(sends_per_round x (r - from_round + 1))``
  eco sends by the end of round ``r``: ``ScriptedPlayer._eco_quota_left``, the scripted eco sends and
  ``actions.EcoOneAction``);
* ``base`` = the ``meta`` line's base (reactions, boosts, no scheduled rushes) with ``towers`` = the loadout key's
  towers, validated through ``line_from_dict`` -> ``to_config``.

Builder: ``python -m bloonsim.decision.prolines build [--dataset DIR | --table FILE] [--group G] [--out DIR]
[--maps ...] [--report] [--k N --k0 N --max-edit N] [--min-rounds 10] [--opening-k 6]
[--opening-min-cash | --no-opening-min-cash] [--boss-rooms WORDS | --keep-boss-rooms]`` (with ``--table``, the rooms come from the rows, or from ``--dataset`` when it is given too).

Evaluation (2026-10-31, the planner owner's step of section 3.4; **retired 2026-11-01 with ROADMAP B10**, the code
kept): ``python -m bloonsim.decision.prolines evaluate
[--plans-dir DIR] [--maps a,b] [--pool-only | --no-pool] [--pool-map park] [--min-members N] [--workers 8]
[--batch 8] [--limit N] [--dry] [--report PATH] [EvalConfig flags]`` runs ``planner.evaluate_lines`` on every pro
line (``<map>/<key>.json`` on its map, ``_pool/<key>.json`` on ``--pool-map``) and writes back the same file with
``meta.eval = {start, best}`` (both the line's own evaluation: there is no search; ``meta.eval_note``),
``meta.eval_config`` and, for a pool line, ``meta.eval_map``: what ``test_planner.test_stored_lines_record_the_
default_budget[plans/pro]`` and the slow regression gate read. A line whose evaluation raises ``PlanError`` is left
unchanged and reported as failed.

Full recorded lines (2026-10-31, the reacting pro opponent: ``docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md``
sections 3-4, :func:`full_line`): one recorded slot's whole game as a line, the spend prior of the decision player
that plays the harness's ``proline`` opponent (``search:defence_only,line=pro_full:<match>/<slot>``). Built from the
slot's ``sequences`` row and the match's rush events, both computed from the match record (``matches.jsonl``) by
``dataset_tables.sequences`` / ``rush_events``, so the rows are those of the pro tables: every place / upgrade /
sell / target step at its recorded round, never urgent, ``min_cash`` = the recorded ``cash_before`` capped at
:data:`MIN_CASH_CAP` x its price, the recorded spot and side, the recorded targeting mode; the steps inside the
opponent's rush windows dropped as reactions (``meta.pro.reactive_steps``); the one-row eco windows; one scheduled
rush per rush event of the slot. Rush events made of eco sends only are not rushes (:data:`ECO_RUSHES`). Builder:
``python -m bloonsim.decision.prolines full --match <id> --slot <k> [--out DIR] [--dataset DIR] [--dry]`` or
``full --all`` -> ``decision/plans/pro_full/<match>_<slot>.json``; ``prolines evaluate`` is not run on them (they are
opponents, not candidates).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.decision.lines import OPENING_ECO, PLANS_DIR, EcoWindow, Line, LineStep, line_from_dict, line_to_dict, \
    bot_line, save_line
from bloonsim.trace.dataset_tables import BOSS_ROOM_WORDS

#: purchases in the purchase key, the prefix that must agree, the edit distance allowed inside a cluster
K = 12
K0 = 6
MAX_EDIT = 2
#: eco-rate change that opens a new eco window
RATE_FACTOR = 2.0
#: [pro-eco-rate] the centred smoothing window of the eco rate (rounds), the shortest run of rounds without an eco
#: send that turns eco off, and the rounds before the data's end within which a final off window is dropped
SMOOTH = 3
OFF_RUN = 3
TAIL_ROUNDS = 3
#: the plans directory of the pro lines and the pooled sub-directory
PRO_DIR = PLANS_DIR / "pro"
POOL = "_pool"
#: [pro-openings] the normal-rules group (the standard Arena ruleset, ROADMAP scope 2026-11-01): the only rows built
NORMAL_RULES = "Arena/Default"
GROUP = NORMAL_RULES
STEP_KINDS = ("place", "upgrade", "sell", "target")
#: [pro-openings] a row whose game ended before this round never enters a cluster (``build --min-rounds``)
MIN_ROUNDS = 10
#: [pro-openings] the purchases (place / upgrade steps) of the medoid an opening keeps (``build --opening-k``)
OPENING_K = 6
#: [pro-openings] the boss-arena room words whose rows never enter a cluster (None = keep them)
BOSS_ROOMS: str | None = BOSS_ROOM_WORDS
PURCHASE_KINDS = ("place", "upgrade")

#: ``price(kind, tower_type, path, tier) -> dollars | None`` (``tier`` = the tier bought, 1-based)
PriceFn = Callable[[str, str, int, int], "float | None"]


def loadout_key(towers: Iterable[str]) -> str:
    """The sorted tower names joined by ``+`` (``decision.loadouts.loadout_key``)."""
    return "+".join(sorted(towers))


# =====================================================================================================
# the input adapter: the one place that names the sequences table's columns
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class Step:
    kind: str
    key: str
    r: int
    cash_before: float | None
    tower: int | None
    tower_type: str | None
    path: int | None
    tier: int | None
    mode: str | None
    #: [pro-line-spots] a place step's recorded position (on the row's ``side``); None for the other kinds / a table
    #: without it
    x: float | None = None
    y: float | None = None


@dataclass(frozen=True, slots=True)
class EcoSend:
    r: int
    cost: float
    cash_before: float | None
    income_before: float | None


@dataclass(frozen=True, slots=True)
class Seq:
    match_id: str
    map: str
    side: str
    slot: int
    name: str | None
    rank: int | None
    loadout: tuple[str, ...]
    key: str
    weight: float
    result: str | None
    last_round: int
    purchase_key: tuple[str, ...]
    steps: tuple[Step, ...]
    eco_sends: tuple[EcoSend, ...]
    eco_by_round: Mapping[int, int] = field(default_factory=dict)
    #: [pro-openings] the row's own room text (name + icon) and ``mode/ruleset`` when it names them (the dataset's
    #: ``sequences`` rows do not: the room then comes from :func:`load_rooms`, the group from the tables file)
    room: str | None = None
    rules: str | None = None


def _room_text(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, Mapping):
        return f"{v.get('name') or ''} {v.get('icon') or ''}".strip() or None
    return str(v).strip() or None


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def _i(v: Any) -> int | None:
    return None if v is None else int(v)


def seq_row(row: Mapping[str, Any]) -> Seq:
    """One ``dataset_tables.sequences`` row (``SEQUENCE_COLUMNS``) as a :class:`Seq`."""
    steps = tuple(Step(kind=str(s["kind"]), key=str(s["key"]), r=int(s["r"]), cash_before=_f(s.get("cash_before")),
                       tower=_i(s.get("tower")), tower_type=s.get("tower_type"), path=_i(s.get("path")),
                       tier=_i(s.get("tier")), mode=s.get("mode"), x=_f(s.get("x")), y=_f(s.get("y")))
                  for s in row["steps"] if s["kind"] in STEP_KINDS)
    eco = tuple(EcoSend(r=int(s["r"]), cost=float(s.get("cost") or 0.0), cash_before=_f(s.get("cash_before")),
                        income_before=_f(s.get("income_before"))) for s in row.get("eco_sends") or ())
    by_round = {int(r): int(c.get("eco_sends", 0)) for r, c in (row.get("sends_by_round") or {}).items()}
    loadout = tuple(row["loadout"])
    return Seq(match_id=str(row["match_id"]), map=str(row["map"]), side=str(row.get("side") or ""),
               slot=int(row["slot"]), name=row.get("name"), rank=_i(row.get("rank")), loadout=loadout,
               key=str(row.get("loadout_key") or loadout_key(loadout)), weight=float(row["weight"]),
               result=row.get("result"), last_round=int(row.get("last_round") or 0),
               purchase_key=tuple(row["purchase_key"]), steps=steps, eco_sends=eco, eco_by_round=by_round,
               room=_room_text(row.get("room")),
               rules=f"{row.get('mode')}/{row.get('ruleset')}" if row.get("mode") or row.get("ruleset") else None)


# =====================================================================================================
# the gate: normal rules, whole games, no boss arenas (2026-11-01)
# =====================================================================================================

GATE_KEYS = ("rows", "other_rules", "boss_room", "short", "kept", "room_unknown")


def gate_rows(seqs: Iterable[Seq], *, group: str | None = GROUP, min_rounds: int = MIN_ROUNDS,
              boss_rooms: str | None = BOSS_ROOMS,
              rooms: Mapping[str, str | None] | None = None) -> tuple[list[Seq], dict[str, int]]:
    """``(kept, counts)``: the rows that enter the clustering. Dropped, each under its first reason: a row that names
    another ``mode/ruleset`` than ``group`` (``other_rules``; None = no check), a row from a boss-arena room
    (``boss_room``: its room text, else ``rooms[match_id]``, holds one of the comma-separated ``boss_rooms`` words,
    case-insensitive, ``dataset_tables.room_is_pro``'s rule; None = no check) and a row whose game ended before
    round ``min_rounds`` (``short``: ``last_round < min_rounds``). ``room_unknown`` counts the kept rows whose room is
    not known (kept: the pro tables admit only rows of known pro rooms)."""
    from bloonsim.trace.dataset_tables import room_is_pro

    n = dict.fromkeys(GATE_KEYS, 0)
    kept: list[Seq] = []
    for s in seqs:
        n["rows"] += 1
        if group is not None and s.rules is not None and s.rules != group:
            n["other_rules"] += 1
            continue
        room = s.room if s.room is not None else _room_text((rooms or {}).get(s.match_id))
        if boss_rooms and room and room_is_pro({"room": {"name": room}}, boss_rooms):
            n["boss_room"] += 1
            continue
        if s.last_round < int(min_rounds):
            n["short"] += 1
            continue
        n["room_unknown"] += room is None
        kept.append(s)
    n["kept"] = len(kept)
    return kept, n


def gate_summary(n: Mapping[str, int], *, group: str | None, min_rounds: int, boss_rooms: str | None) -> str:
    return (f"gate: {n['rows']} rows, {n['kept']} kept; dropped {n['rows'] - n['kept']} (other rules "
            f"{n['other_rules']} [group {group}], boss room {n['boss_room']} [{boss_rooms or 'off'}], shorter than "
            f"{min_rounds} rounds {n['short']}); room unknown {n['room_unknown']} (kept)")


# =====================================================================================================
# clustering
# =====================================================================================================

def edit_distance(a: Sequence[str], b: Sequence[str]) -> int:
    """Levenshtein distance over step keys."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def set_cluster_params(*, k: int | None = None, k0: int | None = None, max_edit: int | None = None) -> None:
    """Set the module's clustering window (``build --k/--k0/--max-edit``); None keeps a value. ``k0 <= k``,
    ``max_edit >= 0``. The values are recorded in every line's ``meta.pro.params``."""
    global K, K0, MAX_EDIT
    nk = K if k is None else max(1, int(k))
    nk0 = K0 if k0 is None else max(0, int(k0))
    ne = MAX_EDIT if max_edit is None else max(0, int(max_edit))
    if nk0 > nk:
        raise ValueError(f"k0 ({nk0}) must not exceed k ({nk})")
    K, K0, MAX_EDIT = nk, nk0, ne


def same_cluster(a: Seq, b: Seq) -> bool:
    ka, kb = a.purchase_key[:K], b.purchase_key[:K]
    return ka[:K0] == kb[:K0] and edit_distance(ka, kb) <= MAX_EDIT


@dataclass(frozen=True, slots=True)
class Cluster:
    id: str
    map: str  # "" for the pooled cluster
    key: str
    members: tuple[Seq, ...]

    @property
    def weight(self) -> float:
        return sum(m.weight for m in self.members)

    @property
    def towers(self) -> tuple[str, ...]:
        return tuple(self.key.split("+"))


def _order(s: Seq) -> tuple:
    return (-s.weight, s.match_id, s.slot)


def cluster(rows: Sequence[Seq], *, map_name: str, key: str) -> list[Cluster]:
    """The clusters of one ``(map, loadout)`` (``map_name`` "" = pooled), heaviest first."""
    groups: list[list[Seq]] = []
    for s in sorted(rows, key=_order):
        for g in groups:
            if same_cluster(g[0], s):
                g.append(s)
                break
        else:
            groups.append([s])
    groups.sort(key=lambda g: (-sum(m.weight for m in g), -len(g), _order(g[0])))
    where = map_name or POOL
    return [Cluster(f"{where}/{key}/c{i}", map_name, key, tuple(g)) for i, g in enumerate(groups)]


def clusters_by_loadout(rows: Iterable[Seq], *, maps: Sequence[str] | None = None,
                        pool: bool = True) -> list[Cluster]:
    """Every cluster per ``(map, loadout)``, then (``pool``) per loadout over all maps."""
    rows = list(rows)
    by: dict[tuple[str, str], list[Seq]] = {}
    for s in rows:
        if maps is None or s.map in maps:
            by.setdefault((s.map, s.key), []).append(s)
    out: list[Cluster] = []
    for (m, k), rs in sorted(by.items()):
        out += cluster(rs, map_name=m, key=k)
    if pool:
        pooled: dict[str, list[Seq]] = {}
        for s in rows:
            pooled.setdefault(s.key, []).append(s)
        for k, rs in sorted(pooled.items()):
            out += cluster(rs, map_name="", key=k)
    return out


def medoid(c: Cluster) -> Seq:
    """The member with the smallest summed edit distance over the purchase keys (ties: heavier, then id / slot)."""
    def cost(s: Seq) -> tuple:
        return (sum(edit_distance(s.purchase_key, o.purchase_key) for o in c.members), *_order(s))
    return min(c.members, key=cost)


# =====================================================================================================
# gates and eco windows
# =====================================================================================================

def quantile(xs: Sequence[float], q: float) -> float:
    """Linear interpolation between order statistics (numpy's default)."""
    v = sorted(xs)
    if not v:
        raise ValueError("quantile of nothing")
    pos = (len(v) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _align_key(s: Step) -> str:
    """The step key members are aligned on: a ``target`` step by its tower ordinal only (the mode is voted)."""
    return f"M:{s.tower}" if s.kind == "target" else s.key


def _occurrences(steps: Sequence[Step]) -> dict[tuple[str, int], Step]:
    seen: Counter = Counter()
    out: dict[tuple[str, int], Step] = {}
    for s in steps:
        k = _align_key(s)
        out[(k, seen[k])] = s
        seen[k] += 1
    return out


def price_from_gd(gd: Any) -> PriceFn:
    """Prices from the game data (``GameKnowledge``'s formula: base cost / upgrade price x the rules' modifier)."""
    mod = float(gd.rules.price_modifier)

    def price(kind: str, tower: str, path: int, tier: int) -> float | None:
        td = gd.towers.get(tower)
        if td is None:
            return None
        if kind == "place":
            return float(td.base_cost) * mod
        if kind == "upgrade":
            prices = td.upgrade_prices
            if 0 <= path < len(prices) and 1 <= tier <= len(prices[path]):
                return float(prices[path][tier - 1]) * mod
        return None
    return price


def _ref(ordinal: int) -> str:
    return f"t{ordinal}"


def build_steps(med: Seq, members: Sequence[Seq], towers: Sequence[str],
                price: PriceFn | None = None, *, spots: bool = True) -> tuple[LineStep, ...]:
    """The medoid's steps with the members' gates (module docstring). ``spots``: a place step carries the medoid's
    recorded spot (``position``) and side (``position_side``) when the record has one (``book_slot`` stays, the
    fallback on the other side or once the spot is refused); False for a pooled line (its medoid's map is not the
    map the line is played on)."""
    keep = set(towers)
    member_occ = [_occurrences(m.steps) for m in members]
    placed: set[int] = set()
    dropped: set[int] = set()
    tiers: dict[int, list[int]] = {}
    slots: Counter = Counter()
    types: dict[int, str] = {}
    seen: Counter = Counter()
    out: list[LineStep] = []
    for s in med.steps:
        k = _align_key(s)
        occ = (k, seen[k])
        seen[k] += 1
        if s.tower is None or s.tower in dropped:
            continue
        if s.kind == "place":
            if s.tower_type not in keep or s.tower in placed:
                dropped.add(s.tower)
                continue
            placed.add(s.tower)
            types[s.tower] = str(s.tower_type)
            tiers[s.tower] = [0, 0]
        elif s.tower not in placed:
            continue
        aligned = [o[occ] for o in member_occ if occ in o]
        rs = [float(a.r) for a in aligned] or [float(s.r)]
        lo = math.floor(quantile(rs, 0.25))
        # [dec-eco-floor] never urgent (an urgent step reserves its price and holds eco from its deadline on): the
        # step is bought once the free cash reaches what the medoid pro had when it bought it, capped
        hi = NEVER_ROUND
        tt = types[s.tower]
        if s.kind == "place":
            p = price("place", tt, 0, 0) if price else None
        elif s.kind == "upgrade" and s.path in (0, 1):
            p = price("upgrade", tt, int(s.path), tiers[s.tower][int(s.path)] + 1) if price else None
        else:
            p = None
        min_cash = _capped(s.cash_before, p)
        ref = _ref(s.tower)
        if s.kind == "place":
            spot = spots and s.x is not None and s.y is not None and bool(med.side)
            out.append(LineStep(kind="place", tower=types[s.tower], ref=ref, min_round=lo, by_round=hi,
                                min_cash=min_cash, book_slot=slots[types[s.tower]],
                                position=(float(s.x), float(s.y)) if spot else None,  # type: ignore[arg-type]
                                position_side=med.side if spot else None))
            slots[types[s.tower]] += 1
        elif s.kind == "upgrade":
            if s.path not in (0, 1):
                continue
            tiers[s.tower][int(s.path)] += 1
            out.append(LineStep(kind="upgrade", ref=ref, path=int(s.path), min_round=lo, by_round=hi,
                                min_cash=min_cash))
        elif s.kind == "sell":
            out.append(LineStep(kind="sell", ref=ref, min_round=lo, by_round=hi))
            dropped.add(s.tower)
        else:  # target
            modes = Counter(a.mode for a in aligned if a.mode)
            best = max(modes.values()) if modes else 0
            mode = s.mode if s.mode and modes.get(s.mode) == best else \
                (sorted(m for m, c in modes.items() if c == best)[0] if modes else s.mode)
            if mode:
                out.append(LineStep(kind="target", ref=ref, mode=str(mode), min_round=lo, by_round=hi))
    return tuple(out)


def eco_windows(members: Sequence[Seq], policy: Any) -> tuple[EcoWindow, ...]:
    """The eco windows of the members' sends (module docstring); ``policy`` = the base ``EcoPolicy``."""
    last = max([m.last_round for m in members] + [s.r for m in members for s in m.eco_sends] + [0])
    rate: list[float] = []
    for r in range(last + 1):
        alive = [m for m in members if m.last_round >= r] or list(members)
        rate.append(sum(1 for m in members for s in m.eco_sends if s.r == r) / len(alive))
    first = next((r for r, x in enumerate(rate) if x > 0), None)
    base = replace(policy, start_round=first if first is not None else 0)
    # [pro-eco-rate] on / off per round: off before the first eco send and inside runs of >= OFF_RUN rounds without
    # one; the rate smoothed over the centred SMOOTH-round window clipped to [first, last]
    on = [False] * (last + 1)
    smooth = [0.0] * (last + 1)
    if first is not None:
        half = SMOOTH // 2
        for r in range(first, last + 1):
            lo, hi = max(first, r - half), min(last, r + half)
            smooth[r] = sum(rate[lo:hi + 1]) / (hi - lo + 1)
        r = first
        while r <= last:
            if rate[r] > 0:
                on[r] = True
                r += 1
                continue
            end = r
            while end + 1 <= last and rate[end + 1] == 0:
                end += 1
            if end - r + 1 < OFF_RUN:
                for k in range(r, end + 1):
                    on[k] = True
            r = end + 1
    bounds: list[tuple[int, bool, float]] = []  # (from_round, on, smoothed rate)
    for r in range(last + 1):
        x = smooth[r] if on[r] else 0.0
        if not bounds:
            bounds.append((0, on[0], x))
            continue
        _, con, cr = bounds[-1]
        # a short gap's rounds (on, no send) never open a window: the rate is compared only on rounds with sends
        if con != on[r] or (cr > 0 and x > 0 and rate[r] > 0 and max(cr, x) / min(cr, x) > RATE_FACTOR):
            bounds.append((r, on[r], x))
    # a final off window that starts within TAIL_ROUNDS of the data's end: the data ended, not the eco
    if len(bounds) > 1 and not bounds[-1][1] and bounds[-2][1] and last - bounds[-1][0] <= TAIL_ROUNDS:
        bounds.pop()
    # the window's rate is the quota both players enforce (EcoPolicy.sends_per_round); a window without eco stores
    # none, so the planner's eco_toggle turning it on gives today's eco there rather than a quota of zero sends. The
    # reserve is 0: the pros' kept-back cash says how rich they were, not a reserve policy (R(t) and the arbiter's
    # holds carry the reserve)
    return tuple(EcoWindow(fr, replace(base, enabled=o, sends_per_round=round(x, 2) if o and x > 0 else None), 0.0)
                 for fr, o, x in bounds)


# =====================================================================================================
# lines
# =====================================================================================================

def opening_steps(steps: Sequence[LineStep], k: int = OPENING_K, *,
                  min_cash: bool = True) -> tuple[LineStep, ...]:
    """[pro-openings] The opening of a built order: its prefix that ends with the ``k``-th purchase (place / upgrade
    step), the target / sell steps between the purchases included, nothing after it (``k <= 0``: every step).
    [pro-opening-cash] Each step keeps its ``min_cash`` as :func:`build_steps` computed it (the medoid's recorded
    ``cash_before`` capped at :data:`MIN_CASH_CAP` x the price, :func:`_capped`); ``min_cash=False`` sets it to 0 on
    every step (the rule of 2026-11-01 before this branch)."""
    out: list[LineStep] = []
    bought = 0
    for s in steps:
        if 0 < k <= bought:
            break
        bought += s.kind in PURCHASE_KINDS
        out.append(s if min_cash else replace(s, min_cash=0.0))
    return tuple(out)


def build_line(c: Cluster, *, price: PriceFn | None = None, base: Line | None = None,
               dataset: Mapping[str, Any] | None = None, group: str | None = GROUP, opening_k: int = OPENING_K,
               min_rounds: int = MIN_ROUNDS, boss_rooms: str | None = BOSS_ROOMS,
               gate: Mapping[str, int] | None = None, opening_min_cash: bool = True) -> Line:
    """The validated opening of cluster ``c`` (module docstring; ``meta.pro`` provenance, no ``meta.eval``):
    :func:`opening_steps` of the medoid's built order, one eco window from round 0 (``base``'s first window, a
    placeholder: ``meta.pro.eco`` = ``lines.OPENING_ECO``). ``group`` / ``min_rounds`` / ``boss_rooms`` / ``gate``
    (the :func:`gate_rows` counts) are recorded in ``meta.pro.filter``. ``opening_min_cash`` (default True): the
    steps keep the medoid's capped recorded cash as ``min_cash`` (``meta.pro.params.min_cash_cap``); False: 0 on
    every step (``meta.pro.params.min_cash`` = 0)."""
    # [B1 2026-11-05] the template (eco placeholder, base config) is the bot's own base, never a hand-built strategy
    ref = base if base is not None else bot_line()
    med = medoid(c)
    towers = c.towers
    full = build_steps(med, c.members, towers, price, spots=bool(c.map))
    build = opening_steps(full, opening_k, min_cash=opening_min_cash)
    cash = {"min_cash_cap": MIN_CASH_CAP} if opening_min_cash else {"min_cash": 0}
    eco = (replace(ref.eco[0], from_round=0),)
    meta = {"pro": {"cluster": c.id, "map": c.map or POOL, "loadout_key": c.key, "group": group,
                    "weight": round(c.weight, 4), "gates": "arena", "eco": OPENING_ECO,
                    "opening": {"purchases": sum(1 for s in build if s.kind in PURCHASE_KINDS), "steps": len(build),
                                "medoid_steps": len(full)},
                    "medoid": {"match_id": med.match_id, "slot": med.slot},
                    "members": [{"match_id": m.match_id, "slot": m.slot, "side": m.side, "name": m.name,
                                 "rank": m.rank, "weight": m.weight, "result": m.result,
                                 "last_round": m.last_round} for m in c.members],
                    "params": {"K": K, "K0": K0, "max_edit": MAX_EDIT, "opening_k": int(opening_k),
                               "min_rounds": int(min_rounds), "never_round": NEVER_ROUND, **cash},
                    "filter": {"group": group, "min_rounds": int(min_rounds), "boss_rooms": boss_rooms,
                               "dropped": dict(gate) if gate is not None else None},
                    "dataset": dict(dataset or {})}}
    name = f"pro_{c.map or POOL}_{c.key}"
    line = Line(name=name, eco=eco, build=build, base=replace(ref.base, towers=towers, name=name),
                map_name=c.map, meta=meta)
    return line_from_dict(json.loads(json.dumps(line_to_dict(line))))  # validated as a stored line is


def line_path(c: Cluster, out_dir: str | Path | None = None) -> Path:
    root = Path(out_dir) if out_dir is not None else PRO_DIR
    return root / (c.map or POOL) / f"{c.key}.json"


def build_all(rows: Iterable[Mapping[str, Any]], *, maps: Sequence[str] | None = None, pool: bool = True,
              price: PriceFn | None = None, dataset: Mapping[str, Any] | None = None,
              group: str | None = GROUP, min_rounds: int = MIN_ROUNDS, opening_k: int = OPENING_K,
              boss_rooms: str | None = BOSS_ROOMS, rooms: Mapping[str, Any] | None = None,
              opening_min_cash: bool = True) -> list[tuple[Cluster, Line, list[Cluster]]]:
    """Per ``(map, loadout)`` (and pooled loadout): ``(top cluster, its opening, every cluster of that key)``, from
    the rows that pass :func:`gate_rows` (``rooms``: ``match_id -> room`` for the rows that carry none;
    ``opening_min_cash``: :func:`build_line`)."""
    seqs, n = gate_rows((seq_row(r) for r in rows), group=group, min_rounds=min_rounds, boss_rooms=boss_rooms,
                        rooms=rooms)
    cs = clusters_by_loadout(seqs, maps=maps, pool=pool)
    by: dict[tuple[str, str], list[Cluster]] = {}
    for c in cs:
        by.setdefault((c.map, c.key), []).append(c)
    return [(v[0], build_line(v[0], price=price, dataset=dataset, group=group, opening_k=opening_k,
                              min_rounds=min_rounds, boss_rooms=boss_rooms, gate=n,
                              opening_min_cash=opening_min_cash), v) for v in by.values()]


def write_lines(built: Sequence[tuple[Cluster, Line, Any]], out_dir: str | Path | None = None) -> list[Path]:
    return [save_line(line, line_path(c, out_dir)) for c, line, _ in built]


def report(built: Sequence[tuple[Cluster, Line, list[Cluster]]]) -> str:
    out = []
    for _, line, cs in built:
        where = cs[0].map or POOL
        out.append(f"{where} {cs[0].key}: {sum(len(c.members) for c in cs)} players, {len(cs)} clusters")
        for c in cs:
            med = medoid(c)
            out.append(f"  {c.id}: weight {c.weight:.2f}, {len(c.members)} members, medoid {med.match_id}/{med.slot}"
                       f" {' '.join(med.purchase_key[:K0])}")
        out.append(f"  line: {line.describe()}")
    return "\n".join(out)


# =====================================================================================================
# evaluation (the planner owner's step, section 3.4: ``prolines evaluate``)
# =====================================================================================================

#: the pool lines' evaluation map (recorded as ``meta.eval_map``; ``test_planner.stored_lines`` reads it)
POOL_EVAL_MAP = "park"
EVAL_NOTE = ("pro line, no search: 'start' and 'best' are both the line's own evaluation "
             "(prolines evaluate, 2026-10-31)")


@dataclass(frozen=True, slots=True)
class ProEntry:
    """One stored pro line to evaluate: ``map`` = the map it is judged on (its directory; ``--pool-map`` for a pool
    line)."""

    path: Path
    rel: str  # "<map>/<key>.json" / "_pool/<key>.json"
    map: str
    pool: bool
    line: Line
    members: int
    weight: float


@dataclass(frozen=True, slots=True)
class EvalOutcome:
    entry: ProEntry
    summary: Mapping[str, Any] | None  # the LineEval summary; None = failed
    error: str | None = None  # "<PlanError kind>: <message>" of a failed line (its file left unchanged)
    written: bool = False


def pro_entries(plans_dir: str | Path | None = None, *, maps: Sequence[str] | None = None, per_map: bool = True,
                pool: bool = True, pool_map: str = POOL_EVAL_MAP,
                min_members: int = 1) -> tuple[list[ProEntry], list[ProEntry]]:
    """``(selected, skipped)``: the pro lines of ``plans_dir`` (default ``plans/pro``) in path order, per-map lines
    first. ``maps`` restricts the per-map lines (the pool lines are judged on ``pool_map`` and kept unless
    ``pool=False``); a line with fewer than ``min_members`` cluster members (``meta.pro.members``) is skipped."""
    from bloonsim.decision.lines import load_line

    root = Path(plans_dir) if plans_dir is not None else PRO_DIR
    sel: list[ProEntry] = []
    skipped: list[ProEntry] = []
    paths = [p for p in sorted(root.glob("*/*.json")) if p.parent.name != POOL] + sorted((root / POOL).glob("*.json"))
    for p in paths:
        is_pool = p.parent.name == POOL
        if (is_pool and not pool) or \
                (not is_pool and (not per_map or (maps is not None and p.parent.name not in maps))):
            continue
        line = load_line(p)
        pro = line.meta.get("pro") or {}
        e = ProEntry(path=p, rel=f"{p.parent.name}/{p.name}", map=pool_map if is_pool else p.parent.name,
                     pool=is_pool, line=line, members=len(pro.get("members") or ()),
                     weight=float(pro.get("weight") or 0.0))
        (sel if e.members >= min_members else skipped).append(e)
    return sel, skipped


def with_eval(e: ProEntry, summary: Mapping[str, Any], ecfg: Any) -> Line:
    """The entry's line with ``meta.eval = {start, best}`` (both the summary), ``meta.eval_config``,
    ``meta.eval_note`` and (pool lines) ``meta.eval_map``; an earlier evaluation moves to ``meta.previous``
    (``planner._with_previous``)."""
    from bloonsim.decision.planner import _with_previous, eval_config_to_dict

    s = json.loads(json.dumps(summary))  # plain JSON (the worst-plan tuples become lists, as in a stored line)
    meta = {k: v for k, v in e.line.meta.items() if k not in ("eval", "eval_config", "eval_note", "eval_map",
                                                                "previous")}
    meta.update({"eval": {"start": s, "best": s}, "eval_config": eval_config_to_dict(ecfg), "eval_note": EVAL_NOTE})
    if e.pool:
        meta["eval_map"] = e.map
    new = replace(e.line, meta=meta)
    if "eval" in e.line.meta:
        new = _with_previous(new, e.line)
    elif e.line.meta.get("previous"):
        new = replace(new, meta={**new.meta, "previous": e.line.meta["previous"]})
    return new


def _error_label(err: Exception) -> str:
    """``"<kind>: <first line of the message>"`` of a ``PlanError`` (at most 200 characters)."""
    msg = str(getattr(err, "message", err)).strip()
    return f"{getattr(err, 'kind', type(err).__name__)}: {msg.splitlines()[0] if msg else ''}"[:200]


def evaluate_pro_lines(entries: Sequence[ProEntry], ecfg: Any = None, *, evaluate: Callable[..., Any] | None = None,
                       workers: int | None = 8, batch: int = 8, gd: Any = None, write: bool = True,
                       log: Callable[[str], Any] | None = None) -> list[EvalOutcome]:
    """Evaluate ``entries`` with ``evaluate`` (default ``planner.evaluate_lines``) in batches of ``batch`` lines and
    (``write``) save each batch's lines as soon as the batch completes (``with_eval`` -> ``save_line``, same path).
    A batch that raises ``PlanError`` is re-run line by line; a line that still raises is left unchanged and its
    outcome carries the error label. One progress line per batch (``evaluated k/n, wall s``)."""
    from bloonsim.decision.planner import EvalConfig, PlanError

    ecfg = ecfg if ecfg is not None else EvalConfig()
    if evaluate is None:
        from bloonsim.decision.planner import evaluate_lines as evaluate
    log = log or (lambda s: print(s, flush=True))
    out: list[EvalOutcome] = []
    n = len(entries)
    size = max(1, int(batch))
    t0 = time.perf_counter()
    for i in range(0, n, size):
        chunk = list(entries[i:i + size])
        try:
            got: list[tuple[Any, str | None]] = [
                (ev, None) for ev in evaluate([(e.line, e.map) for e in chunk], ecfg, workers=workers, gd=gd)]
        except PlanError:
            got = []
            for e in chunk:  # isolate the failing line(s)
                try:
                    (ev,) = evaluate([(e.line, e.map)], ecfg, workers=workers, gd=gd)
                    got.append((ev, None))
                except PlanError as err:
                    got.append((None, _error_label(err)))
        for e, (ev, err) in zip(chunk, got):
            if ev is None:
                out.append(EvalOutcome(e, None, err, False))
                continue
            s = ev.summary()
            if write:
                save_line(with_eval(e, s, ecfg), e.path)
            out.append(EvalOutcome(e, s, None, write))
        log(f"evaluated {min(i + size, n)}/{n}, wall {time.perf_counter() - t0:.0f} s"
            + (f" ({sum(1 for o in out if o.error)} failed)" if any(o.error for o in out) else ""))
    return out


def eval_report(outcomes: Sequence[EvalOutcome], *, skipped: Sequence[ProEntry] = (), ecfg: Any = None,
                wall_s: float | None = None) -> str:
    """Markdown: one row per evaluated (or failed) line: line, map, members, weight, broken, violation,
    first_break, eco_adv, wall seconds (the line's trajectories), status."""
    ok = [o for o in outcomes if o.summary is not None]
    lines = ["# Pro lines evaluation", "",
             f"{len(outcomes)} lines: {len(ok)} evaluated, {len(outcomes) - len(ok)} failed, {len(skipped)} skipped "
             f"(min members)" + (f"; wall {wall_s:.0f} s" if wall_s is not None else "") + ".", ""]
    if ecfg is not None:
        lines += [f"Evaluation config: max_round {ecfg.max_round}, vuln_forks {ecfg.vuln_forks}, cash "
                  f"{ecfg.cash_source}/{ecfg.cash_preset}, bank_rounds {ecfg.bank_rounds}, respect_reserve "
                  f"{ecfg.respect_reserve}, kinds {','.join(ecfg.kinds)}.", ""]
    lines += ["| line | map | members | weight | broken | violation | first_break | eco_adv | wall s | status |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for o in outcomes:
        e, s = o.entry, o.summary
        if s is None:
            cells = ["", "", "", "", "", f"failed: {(o.error or '').replace('|', '/')}"]
        else:
            fb = s.get("first_break")
            cells = [str(s.get("broken")), str(s.get("violation")), "" if fb is None else str(fb),
                     str(s.get("eco_adv")), str(s.get("wall_s")), "written" if o.written else "not written"]
        lines.append("| " + " | ".join([e.rel, e.map, str(e.members), f"{e.weight:g}"] + cells) + " |")
    return "\n".join(lines) + "\n"


# =====================================================================================================
# full recorded lines (the reacting pro opponent, docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md sections 3-4)
# =====================================================================================================

#: the plans directory of the full recorded lines (``<match>_<slot>.json``); read at call time (tests patch it)
PRO_FULL_DIR = PLANS_DIR / "pro_full"
#: the player-spec reference prefix of a full line (``line=pro_full:<match>/<slot>``)
FULL_REF = "pro_full:"
#: section 8: a step's ``min_cash`` (the recorded ``cash_before``) is capped at this multiple of its price
MIN_CASH_CAP = 1.5
#: "never urgent" (section 3, step ``by_round``): ``LineStep.deadline()`` of a step with ``by_round=None`` is its
#: ``min_round`` (urgent from then on: its cost reserved, eco held, ``min_cash`` ignored), so the design's "None,
#: never urgent" is written as a deadline no game reaches
NEVER_ROUND = 999
#: a scheduled rush of the line waits at most this long for cash once its delay in the round has passed
RUSH_MAX_WAIT_S = 5.0
#: a rush's firing window = the recorded span plus this slack (the queue limit and the decision cadence spread a
#: burst the pro sent in one second; a span of 0 would end the window at its first decision)
RUSH_WINDOW_SLACK_S = 2.0
#: False: a rush event made of eco sends only (``dataset_tables._is_eco_send``; a cluster of eco sends passes the
#: rush rule's cost test, cost >= income) is not a rush, neither as the opponent's reactive window nor as a scheduled
#: rush of the line (on the real dataset 61 % of the pro slots' rush events are eco-only, and with them the reactive
#: windows drop a median 50 % of a slot's steps: section 8's "above ~40 % the window is eating the plan"); True: the
#: design's literal rule (every ``rush_events`` event)
ECO_RUSHES = False
#: [proline-eco] the ``Rush.name`` prefix of a line's scheduled eco send (:func:`full_eco_schedule`)
LINE_ECO_PREFIX = "pro_eco@"
#: [proline-eco] a scheduled eco send of a full line (:func:`full_eco_schedule`) waits at most this long for cash and
#: a queue slot once its recorded tick has come, then it is skipped (never queued for later)
ECO_SEND_MAX_WAIT_S = 3.0
_TICK_S = 1.0 / 60.0


def full_line_path(match_id: str, slot: int, out_dir: str | Path | None = None) -> Path:
    """``<out_dir or PRO_FULL_DIR>/<match>_<slot>.json``."""
    root = Path(out_dir) if out_dir is not None else PRO_FULL_DIR
    return root / f"{match_id}_{int(slot)}.json"


def parse_full_ref(ref: str) -> tuple[str, int]:
    """``pro_full:<match>/<slot>`` (or ``<match>/<slot>``) -> ``(match_id, slot)``; ValueError otherwise."""
    body = ref[len(FULL_REF):] if ref.startswith(FULL_REF) else ref
    mid, sep, s = body.strip().rpartition("/")
    if not sep or not mid or s.strip() not in ("0", "1"):
        raise ValueError(f"full line ref {ref!r}: expected {FULL_REF}<match_id>/<slot> with slot 0 or 1")
    return mid.strip(), int(s)


def _rush_windows(events: Sequence[Mapping[str, Any]], slot: int) -> list[tuple[int, int]]:
    """The opponent's rush windows against ``slot``: per rush event of the other slot, from its first wave's spawn
    (``first_spawn``, where the dataset's reaction samples start) to ``window_end`` (``RUSH_WINDOW_TICKS`` after
    its last wave finished spawning)."""
    return [(int(e["first_spawn"]), int(e["window_end"])) for e in events if int(e["sender"]) != int(slot)]


def _event_waves(rec: Mapping[str, Any], e: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The sender's sends of rush event ``e`` (its first to its last tick: a cluster is contiguous in tick)."""
    t0, t1 = int(e["tick"]), int(e["tick"]) + int(e["span"])
    return [s for s in rec.get("sends") or () if int(s["p"]) == int(e["sender"]) and t0 <= int(s["tick"]) <= t1]


def attack_events(rec: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The rush events with at least one wave that is not an eco send (``dataset_tables._is_eco_send``): a
    cluster of eco sends alone passes the rush rule's cost test (cost >= income) but threatens nothing and is
    already in the eco windows."""
    from bloonsim.trace import dataset_tables as DT

    return [e for e in events if any(not DT._is_eco_send(dict(s)) for s in _event_waves(rec, e))]


def full_steps(rows: Sequence[Mapping[str, Any]], side: str, towers: Sequence[str], price: PriceFn | None,
               windows: Sequence[tuple[int, int]] = ()) -> tuple[tuple[LineStep, ...], dict[str, int]]:
    """Every place / upgrade / sell / target step of one recorded slot (``rows`` = its ``sequences`` row's
    ``steps``) in order, as line steps: ``min_round`` = the recorded round, never urgent (``by_round`` =
    :data:`NEVER_ROUND`), ``min_cash`` = the recorded ``cash_before`` capped at :data:`MIN_CASH_CAP` x the step's
    price (0 for sells / targets, or without a price or cash), a place step's recorded spot and side
    (``position`` / ``position_side``) with ``book_slot`` the fallback, a target step's recorded mode. A step whose
    ``tick`` lies in one of ``windows`` (the opponent's rush windows) is a reaction: left out (``reactive``). A
    place of a tower outside ``towers`` (the lottery tower) is dropped (``outside_loadout``); every later step on a
    dropped placement (reactive or outside the loadout) is dropped with it (``dependent``); third-path upgrades,
    target steps without a mode and steps without a tower ordinal are dropped too (``other``). Counts: ``recorded``
    = every step of the four kinds, ``kept`` = the line's steps. Returns ``(steps, counts)``."""
    keep = set(towers)
    placed: set[int] = set()
    dropped: set[int] = set()
    tiers: dict[int, list[int]] = {}
    types: dict[int, str] = {}
    slots: Counter = Counter()
    n = Counter({"recorded": 0, "reactive": 0, "outside_loadout": 0, "dependent": 0, "other": 0})
    out: list[LineStep] = []
    for raw in rows:
        kind = str(raw["kind"])
        if kind not in STEP_KINDS:
            continue
        n["recorded"] += 1
        tick = raw.get("tick")
        if tick is not None and any(a <= int(tick) <= b for a, b in windows):
            n["reactive"] += 1
            if kind == "place" and raw.get("tower") is not None:
                dropped.add(int(raw["tower"]))
            continue
        k = _i(raw.get("tower"))
        if k is None:
            n["other"] += 1
            continue
        if k in dropped:
            n["dependent"] += 1
            continue
        r = int(raw["r"])
        cash = _f(raw.get("cash_before"))
        ref = _ref(k)
        if kind == "place":
            tt = raw.get("tower_type")
            if tt not in keep or k in placed:
                dropped.add(k)
                n["outside_loadout" if tt not in keep else "other"] += 1
                continue
            placed.add(k)
            types[k] = str(tt)
            tiers[k] = [0, 0]
            p = price("place", str(tt), 0, 0) if price else None
            x, y = _f(raw.get("x")), _f(raw.get("y"))
            spot = x is not None and y is not None and bool(side)
            out.append(LineStep(kind="place", tower=str(tt), ref=ref, min_round=r, by_round=NEVER_ROUND,
                                min_cash=_capped(cash, p), book_slot=slots[str(tt)],
                                position=(float(x), float(y)) if spot else None,  # type: ignore[arg-type]
                                position_side=side if spot else None))
            slots[str(tt)] += 1
            continue
        if k not in placed:
            n["other"] += 1
            continue
        if kind == "upgrade":
            path = _i(raw.get("path"))
            if path not in (0, 1):
                n["other"] += 1
                continue
            p = price("upgrade", types[k], int(path), tiers[k][int(path)] + 1) if price else None
            tiers[k][int(path)] += 1
            out.append(LineStep(kind="upgrade", ref=ref, path=int(path), min_round=r, by_round=NEVER_ROUND,
                                min_cash=_capped(cash, p)))
        elif kind == "sell":
            out.append(LineStep(kind="sell", ref=ref, min_round=r, by_round=NEVER_ROUND))
            dropped.add(k)
        else:  # target
            mode = raw.get("mode")
            if not mode:
                n["other"] += 1
                continue
            out.append(LineStep(kind="target", ref=ref, mode=str(mode), min_round=r, by_round=NEVER_ROUND))
    n["kept"] = len(out)
    return tuple(out), dict(n)


def _capped(cash: float | None, price: float | None) -> float:
    if cash is None or price is None or price <= 0:
        return 0.0
    return round(max(0.0, min(float(cash), MIN_CASH_CAP * float(price))), 2)


def full_rushes(rec: Mapping[str, Any], events: Sequence[Mapping[str, Any]], slot: int, *,
                eco_waves: bool = False) -> tuple[Any, ...]:
    """One ``players.scripted.Rush`` per rush event the slot sent (``dataset_tables.rush_events``): ``round`` = the
    event's round, ``delay_s`` = its offset in the round, ``sends`` = its waves in order (the slot's sends from the
    event's first to its last tick; consecutive equal waves merged into one ``RushSend`` with a count; its eco sends
    left out unless ``eco_waves``: they are in the eco windows already), ``window_s`` = its span plus
    :data:`RUSH_WINDOW_SLACK_S`, ``min_cash`` 0, ``max_wait_s`` :data:`RUSH_MAX_WAIT_S`. An event without a wave
    left makes no rush."""
    from bloonsim.players.scripted import Rush, RushSend
    from bloonsim.trace import dataset_tables as DT

    out = []
    for e in events:
        if int(e["sender"]) != int(slot):
            continue
        t0 = int(e["tick"])
        waves: list[list[Any]] = []
        for s in _event_waves(rec, e):
            if not s.get("bloonset") or (not eco_waves and DT._is_eco_send(dict(s))):
                continue
            key = (str(s["bloonset"]), bool(s.get("camo")), bool(s.get("regen")))
            if waves and waves[-1][0] == key:
                waves[-1][1] += 1
            else:
                waves.append([key, 1])
        if not waves:
            continue
        out.append(Rush(round=int(e["round"]), name=f"pro@{t0}",
                        sends=tuple(RushSend(bloonset=b, camo=c, regrow=g, count=k) for (b, c, g), k in waves),
                        delay_s=round(max(0, int(e.get("dt") or 0)) * _TICK_S, 2), min_cash=0.0,
                        max_wait_s=RUSH_MAX_WAIT_S, window_s=round(int(e["span"]) * _TICK_S + RUSH_WINDOW_SLACK_S, 2)))
    return tuple(sorted(out, key=lambda r: r.round))


def _round_starts(rec: Mapping[str, Any], slot: int) -> dict[int, int]:
    """``{round: start tick}`` of ``slot`` from the record's ``rounds`` (rounds without a start left out)."""
    out: dict[int, int] = {}
    for e in rec.get("rounds") or ():
        st = e.get("start") or ()
        if int(slot) < len(st) and st[int(slot)] is not None:
            out[int(e["round"])] = int(st[int(slot)])
    return out


def full_eco_schedule(rec: Mapping[str, Any], slot: int, *, run_ticks: int = 6) -> tuple[Any, ...]:
    """[proline-eco] The slot's own eco sends (the record's ``sends`` rows with ``p == slot`` that
    ``dataset_tables._is_eco_send`` calls eco sends) as scheduled sends at the pro's tick: one ``players.scripted.Rush``
    per run of identical sends (bloonset, camo, regrow) each at most ``run_ticks`` (the player's decision period,
    ``ScriptConfig.think_every_ticks``) after the run's previous one, ``count`` = the run's length. A run is the sends
    one decision of ours would issue together; nothing is merged across a longer gap, so every send keeps its own
    tick. ``round`` = the recorded round (at least 1: the scripted rush machinery waits out round 0), ``delay_s`` =
    the run's first tick less the round's start tick in ``rec["rounds"]`` for the slot (the row's ``dt`` without
    one), ``name`` = :data:`LINE_ECO_PREFIX` + the first tick, ``min_cash`` 0, ``max_wait_s`` =
    :data:`ECO_SEND_MAX_WAIT_S` and ``window_s`` = the run's span + :data:`ECO_SEND_MAX_WAIT_S`: a send the pro could
    afford and we cannot (or with the send queue full) is skipped after that wait, never queued for later. Ordered by
    tick."""
    from bloonsim.players.scripted import Rush, RushSend
    from bloonsim.trace import dataset_tables as DT

    starts = _round_starts(rec, slot)
    rows = sorted((s for s in rec.get("sends") or () if int(s["p"]) == int(slot) and s.get("bloonset")
                   and DT._is_eco_send(dict(s))), key=lambda s: int(s["tick"]))
    runs: list[list[Any]] = []  # [key, first row, last tick, count]
    for s in rows:
        key = (str(s["bloonset"]), bool(s.get("camo")), bool(s.get("regen")))
        t = int(s["tick"])
        if runs and runs[-1][0] == key and t - runs[-1][2] <= int(run_ticks) and int(s["r"]) == int(runs[-1][1]["r"]):
            runs[-1][2] = t
            runs[-1][3] += 1
        else:
            runs.append([key, s, t, 1])
    out = []
    for (b, c, g), s, t1, k in runs:
        t0, r = int(s["tick"]), int(s["r"])
        if r < 1:
            r, delay = 1, 0
        elif r in starts:
            delay = max(0, t0 - starts[r])
        else:
            delay = max(0, int(s.get("dt") or 0))
        out.append(Rush(round=r, name=f"{LINE_ECO_PREFIX}{t0}", sends=(RushSend(bloonset=b, camo=c, regrow=g, count=k),),
                        delay_s=round(delay * _TICK_S, 2), min_cash=0.0, max_wait_s=ECO_SEND_MAX_WAIT_S,
                        window_s=round((t1 - t0) * _TICK_S + ECO_SEND_MAX_WAIT_S, 2)))
    return tuple(out)


def full_line(rec: Mapping[str, Any], slot: int, *, price: PriceFn | None = None, base: Line | None = None,
              dataset: Mapping[str, Any] | None = None, eco_rushes: bool | None = None,
              eco_schedule: bool = True) -> Line:
    """The full recorded line of ``rec``'s ``slot`` (design section 3): the slot's whole purchase sequence as steps
    (:func:`full_steps`, the opponent's rush windows' steps dropped), its rush events as scheduled rushes
    (:func:`full_rushes`), its eco (below), ``base.towers`` = the record's loadout without the lottery tower
    (``players.pro.record_slot``). ``eco_rushes`` (default :data:`ECO_RUSHES`): False = only the rush events with a
    wave that is not an eco send count (:func:`attack_events`), both for the opponent's reactive windows and for the
    slot's own scheduled rushes; True = every ``dataset_tables.rush_events`` event (the design's literal rule).

    ``eco_schedule`` (default True; branch ``proline-eco``, ROADMAP forward order item 4): the record's eco sends are
    replayed as a schedule (:func:`full_eco_schedule`: each send at the pro's tick, cash permitting, skipped after
    :data:`ECO_SEND_MAX_WAIT_S`; runs of identical sends within one decision period merged), placed among the
    scheduled rushes in tick order, and the eco windows are off (one window from round 0, policy ``enabled`` False):
    nothing runs as a quota, and the attack rushes never carry eco waves (``eco_rushes`` then only decides the
    windows). The decision player fires them above its holds except while sends are on our field or a kill order is
    out (``decision.player.SearchPlayer._fire_rush``); the reactions stay the bot's. False: the eco windows of the one
    row (:func:`eco_windows`, a per-round quota the decision player's holds veto), the line as before the branch.

    ``meta.pro``: ``match_id``, ``slot``, ``name``, ``rank``, ``side``, ``map``, ``mode`` / ``ruleset``,
    ``reactive_steps`` (steps left out as reactions), ``steps`` (the recorded / kept / dropped counts and the reactive
    share), ``rush_events`` (the slot's events, the eco-only ones among them, the attack rushes made and their rounds,
    the opponent's windows; with ``eco_schedule`` also ``eco_sends`` / ``eco_entries``: the scheduled eco sends and
    the entries they make), ``opp_rush_windows``, ``params`` (``eco_schedule`` and ``eco_send_max_wait_s`` among
    them), ``dataset``. Validated as a stored line is."""
    from bloonsim.players.pro import record_slot
    from bloonsim.trace import dataset_tables as DT

    eco_rushes = ECO_RUSHES if eco_rushes is None else bool(eco_rushes)
    eco_schedule = bool(eco_schedule)
    rec = dict(rec)
    slot = int(slot)
    mid = str(rec["match_id"])
    row = DT.sequences([rec], {mid: (slot,)})[0]
    seq = seq_row(row)
    every = DT.rush_events(rec)
    events = every if eco_rushes else attack_events(rec, every)
    cand = record_slot(rec, slot)
    towers = tuple(cand["towers"])
    windows = _rush_windows(events, slot)
    build, counts = full_steps(row["steps"], seq.side, towers, price, windows)
    # [B1 2026-11-05] the template (eco policy, base config, decision cadence) is the bot's own base, never meta
    ref = base if base is not None else bot_line()
    rushes = full_rushes(rec, events, slot, eco_waves=eco_rushes and not eco_schedule)
    if eco_schedule:
        sched = full_eco_schedule(rec, slot, run_ticks=max(1, int(ref.base.think_every_ticks)))
        eco: tuple[EcoWindow, ...] = (EcoWindow(from_round=0, policy=replace(ref.eco[0].policy, enabled=False)),)
        # attack rushes and eco sends in one tick order (the scripted machinery plays one at a time, by round)
        played = tuple(sorted(rushes + sched, key=lambda r: (r.round, r.delay_s)))
    else:
        sched = ()
        eco = eco_windows([seq], ref.eco[0].policy)
        played = rushes
    name = f"pro_full_{mid}_{slot}"
    own_all = [e for e in every if int(e["sender"]) == slot]
    own = [e for e in events if int(e["sender"]) == slot]
    rec_n = counts["recorded"]
    re_meta: dict[str, Any] = {"own": len(own_all), "eco_only": len(own_all) - len(own), "rushes": len(rushes),
                               "rounds": [int(r.round) for r in rushes], "opponent": len(windows),
                               "opponent_eco_only": sum(1 for e in every if int(e["sender"]) != slot) - len(windows)}
    params: dict[str, Any] = {"min_cash_cap": MIN_CASH_CAP, "never_round": NEVER_ROUND, "eco_rushes": eco_rushes,
                              "rush_window_ticks": DT.RUSH_WINDOW_TICKS, "rush_max_wait_s": RUSH_MAX_WAIT_S,
                              "rush_window_slack_s": RUSH_WINDOW_SLACK_S, "eco_schedule": eco_schedule}
    if eco_schedule:
        re_meta["eco_sends"] = sum(s.count for r in sched for s in r.sends)
        re_meta["eco_entries"] = len(sched)
        params["eco_send_max_wait_s"] = ECO_SEND_MAX_WAIT_S
    meta = {"pro": {"match_id": mid, "slot": slot, "name": cand["name"], "rank": cand["rank"], "side": seq.side,
                    "map": str(rec.get("map")), "mode": cand["mode"], "ruleset": cand["ruleset"],
                    "towers": list(towers), "reactive_steps": counts["reactive"],
                    "steps": {**counts, "reactive_share": round(counts["reactive"] / rec_n, 4) if rec_n else 0.0},
                    "rush_events": re_meta,
                    "opp_rush_windows": [list(w) for w in windows],
                    "params": params,
                    "dataset": dict(dataset or {})}}
    line = Line(name=name, eco=eco, build=build,
                base=replace(ref.base, towers=towers, name=name, rushes=played, rush_schedule=()),
                map_name=str(rec.get("map") or ""), meta=meta)
    return line_from_dict(json.loads(json.dumps(line_to_dict(line))))  # validated as a stored line is


_PRICES: dict[tuple[str, str], PriceFn] = {}


def record_price(rec: Mapping[str, Any]) -> PriceFn:
    """:func:`price_from_gd` under the record's rules (cached per mode / ruleset)."""
    key = (str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default"))
    if key not in _PRICES:
        from bloonsim.data.gamedata import load_game_data

        _PRICES[key] = price_from_gd(load_game_data(None, *key))
    return _PRICES[key]


def _dataset_prov(ds: Path) -> dict[str, Any]:
    from bloonsim.trace import dataset as DS

    return {"dir": ds.name, "manifest_sha256": _sha256(ds / DS.MANIFEST)}


def build_full(match_id: str, slot: int, *, dataset: str | Path | None = None, out_dir: str | Path | None = None,
               write: bool = True) -> tuple[Line, Path]:
    """The full line of one recorded slot from the dataset (default ``trace.dataset.default_dataset_dir()``),
    written (atomically) to :func:`full_line_path` unless ``write`` is False. KeyError: no such record."""
    from bloonsim.players.pro import load_records

    ds = _dataset_dir(dataset)
    rec = load_records(ds).get(str(match_id))
    if rec is None:
        raise KeyError(f"no record {match_id!r} in the dataset {ds}")
    line = full_line(rec, int(slot), price=record_price(rec), dataset=_dataset_prov(ds))
    p = full_line_path(str(match_id), int(slot), out_dir)
    if write:
        _save_atomic(line, p)
    return line, p


def _dataset_dir(dataset: str | Path | None) -> Path:
    if dataset is not None:
        return Path(dataset).expanduser()
    from bloonsim.trace.dataset import default_dataset_dir

    return default_dataset_dir()


def _save_atomic(line: Line, p: Path) -> Path:
    import os

    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    save_line(line, tmp)
    os.replace(tmp, p)
    return p


def ensure_full(match_id: str, slot: int, *, dataset: str | Path | None = None,
                out_dir: str | Path | None = None) -> Path:
    """The path of the full line of ``(match_id, slot)``, built first when the file is missing or was built before
    the eco schedule (``meta.pro.params.eco_schedule`` not true: [proline-eco], the stored line still has the
    record's eco as quota windows)."""
    p = full_line_path(str(match_id), int(slot), out_dir)
    if not p.is_file() or not _has_eco_schedule(p):
        build_full(match_id, slot, dataset=dataset, out_dir=out_dir)
    return p


def _has_eco_schedule(p: Path) -> bool:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    params = ((d.get("meta") or {}).get("pro") or {}).get("params") or {}
    return params.get("eco_schedule") is True


def resolve_line(ref: str, *, dataset: str | Path | None = None) -> tuple[Line, str]:
    """The line a ``line=`` player param names: ``pro_full:<match>/<slot>`` (the stored full line, built on demand
    from the dataset when missing) or a line JSON path. Returns ``(line, source label)``."""
    from bloonsim.decision.lines import load_line

    ref = str(ref).strip()
    if ref.startswith(FULL_REF):
        mid, slot = parse_full_ref(ref)
        return load_line(ensure_full(mid, slot, dataset=dataset)), ref
    p = Path(ref).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"line={ref!r}: no line file {p} (or give {FULL_REF}<match_id>/<slot>)")
    return load_line(p), str(p)


def full_slots(dataset: str | Path | None = None) -> list[tuple[str, int]]:
    """Every pro slot of the dataset (``players.pro.pro_candidates`` over all maps), by (match_id, slot)."""
    from bloonsim.players.pro import pro_candidates

    return [(c["match_id"], int(c["slot"])) for c in pro_candidates(_dataset_dir(dataset), None)]


def full_summary(line: Line) -> str:
    pro = line.meta.get("pro") or {}
    st = pro.get("steps") or {}
    re_ = pro.get("rush_events") or {}
    eco = ", ".join(f"r{w.from_round}+:{'on' if w.policy.enabled else 'off'}"
                    + (f"@{w.policy.sends_per_round:g}" if w.policy.sends_per_round else "") for w in line.eco)
    if "eco_sends" in re_:  # [proline-eco] the record's eco sends as a schedule
        eco += f", schedule {re_['eco_sends']} sends in {re_.get('eco_entries')} entries"
    return (f"{pro.get('match_id')}/{pro.get('slot')} {pro.get('map')} {pro.get('side')} {pro.get('name')!r} "
            f"{'+'.join(line.towers)}: steps {st.get('kept')} kept of {st.get('recorded')} (reactive "
            f"{st.get('reactive')} = {100 * float(st.get('reactive_share') or 0):.0f}%, outside the loadout "
            f"{st.get('outside_loadout')}, dependent {st.get('dependent')}, other {st.get('other')}); rush events "
            f"{re_.get('own')} ({re_.get('eco_only')} eco-only) -> {re_.get('rushes')} rushes (rounds "
            f"{re_.get('rounds')}), opponent windows {re_.get('opponent')}; eco {eco}")


def _main_full(a: argparse.Namespace) -> int:
    if a.all:
        todo = full_slots(a.dataset)
    elif a.match is not None and a.slot is not None:
        todo = [(str(a.match), int(a.slot))]
    else:
        print("full: give --match <id> --slot <k>, or --all", flush=True)
        return 2
    failed = 0
    for mid, slot in todo:
        try:
            line, p = build_full(mid, slot, dataset=a.dataset, out_dir=a.out, write=not a.dry)
        except (KeyError, ValueError) as e:
            failed += 1
            print(f"failed {mid}/{slot}: {type(e).__name__}: {e}", flush=True)
            continue
        print(full_summary(line), flush=True)
        if not a.dry:
            print("saved", p, flush=True)
    print(f"done: {len(todo) - failed} lines, {failed} failed", flush=True)
    return 1 if failed else 0


# =====================================================================================================
# CLI
# =====================================================================================================

def _sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def load_rows(*, dataset: str | Path | None = None, table: str | Path | None = None,
              group: str = GROUP) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The ``sequences`` rows of ``group``: from a JSON table (a list of rows, or a tables file with
    ``groups[group].sequences``), else from ``<dataset>/pro_tables.json``."""
    if table is not None:
        p = Path(table)
        prov: dict[str, Any] = {"table": str(p), "sha256": _sha256(p)}
    else:
        from bloonsim.trace import dataset as DS

        ds = Path(dataset) if dataset is not None else DS.default_dataset_dir()
        p = Path(ds) / "pro_tables.json"
        prov = {"dir": Path(ds).name, "manifest_sha256": _sha256(Path(ds) / "manifest.json")}
    d = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(d, dict) and "version" in d:
        from bloonsim.trace.dataset_tables import TABLES_VERSION

        # [pro-line-spots] a tables file of another version (before 6: place steps without the recorded x / y)
        if d.get("version") != TABLES_VERSION:
            raise ValueError(f"{p}: tables version {d.get('version')!r}, this code reads {TABLES_VERSION}: rebuild "
                             "the dataset tables (tools/build_dataset.py) first")
    rows = d if isinstance(d, list) else d.get("groups", {}).get(group, {}).get("sequences", [])
    return list(rows), prov


def load_rooms(dataset: str | Path | None = None) -> dict[str, str | None] | None:
    """[pro-openings] ``match_id -> room text`` of the dataset's matches (``matches.jsonl``), a roomless trace judged
    by its replay twin's room (``dataset_tables.known_rooms``, with the ``duplicates`` of ``pro_tables.json`` when it
    has them); None when the dataset has no matches file."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT

    ds = Path(dataset) if dataset is not None else DS.default_dataset_dir()
    if not (ds / DS.MATCHES).is_file():
        return None
    recs = DS.load_matches(ds)
    dups = None
    t = ds / "pro_tables.json"
    if t.is_file():
        d = json.loads(t.read_text(encoding="utf-8"))
        dups = d.get("duplicates") if isinstance(d, dict) else None
    return {mid: _room_text(r) for mid, r in DT.known_rooms(recs, dups).items()}


def _eval_config(a: argparse.Namespace) -> Any:
    """The planner ``eval`` command's EvalConfig flags; every default is ``EvalConfig()``'s (the stored-lines test
    gate requires the default ``vuln_forks``)."""
    from bloonsim.decision.planner import EvalConfig

    c = EvalConfig()
    if a.max_round is not None:
        c = c.with_(max_round=a.max_round)
    for name in ("bank_rounds", "cash_source", "cash_preset", "leak_tolerance", "vuln_forks"):
        if getattr(a, name) is not None:
            c = c.with_(**{name: getattr(a, name)})
    return c.with_(respect_reserve=False) if a.no_reserve else c


def _main_evaluate(a: argparse.Namespace, evaluate: Callable[..., Any] | None = None) -> int:
    from bloonsim.decision.planner import EvalConfig

    ecfg = _eval_config(a)
    maps = [m for m in a.maps.split(",") if m] if a.maps else None
    sel, skipped = pro_entries(a.plans_dir, maps=maps, per_map=not a.pool_only, pool=not a.no_pool,
                               pool_map=a.pool_map, min_members=a.min_members)
    total = len(sel)
    if a.limit is not None:
        sel = sel[:max(0, a.limit)]
    print(f"{len(sel)} pro lines to evaluate" + (f" (first {len(sel)} of {total})" if len(sel) < total else "")
          + f" ({len(skipped)} skipped: fewer than {a.min_members} members)", flush=True)
    if ecfg.vuln_forks != EvalConfig().vuln_forks:
        print(f"warning: vuln_forks {ecfg.vuln_forks} is not the default {EvalConfig().vuln_forks}: "
              "test_stored_lines_record_the_default_budget will refuse these lines", flush=True)
    if a.dry:
        for e in sel:
            print(f"  {e.rel} on {e.map}: {e.members} members, weight {e.weight:g}"
                  + (" (evaluated before)" if "eval" in e.line.meta else ""))
        return 0
    gd = None
    if evaluate is None:
        from bloonsim import fast
        from bloonsim.data.gamedata import load_game_data

        why = fast.extension_problem()
        if why is not None:
            print(f"C++ extension unavailable: {why.label}", flush=True)
            return 2
        gd = load_game_data()
    t0 = time.perf_counter()
    outs = evaluate_pro_lines(sel, ecfg, evaluate=evaluate, workers=a.workers, batch=a.batch, gd=gd)
    wall = time.perf_counter() - t0
    failed = [o for o in outs if o.error]
    for o in failed:
        print(f"failed {o.entry.rel}: {o.error}", flush=True)
    if a.report:
        p = Path(a.report)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(eval_report(outs, skipped=skipped, ecfg=ecfg, wall_s=wall), encoding="utf-8")
        print("report", p, flush=True)
    print(f"done: {len(outs) - len(failed)} written, {len(failed)} failed, wall {wall:.0f} s", flush=True)
    return 1 if failed else 0


def _main_income_curve(a: argparse.Namespace) -> int:
    """[dec-eco-target] ``income_curve``: the pro income curve of the dataset's match records
    (``decision.income_curve.build_income_curve``), written to ``--out`` (default the checked-in file)."""
    from bloonsim.decision import income_curve as IC
    from bloonsim.trace import dataset as DS

    ds = _dataset_dir(a.dataset)
    curve = IC.build_income_curve(DS.load_matches(ds), dataset=_dataset_prov(ds),
                                  min_slots=a.min_slots if a.min_slots is not None else IC.MIN_SLOTS)
    m = curve["meta"]
    print(f"{m['matches']} matches, {m['slots']} slots, flat from round {m['flat_from_round']} "
          f"(min slots {m['min_slots']})", flush=True)
    for row in curve["rounds"]:
        qs = " ".join(f"{k} {row[k]:g}" if row[k] is not None else f"{k} -" for k in IC.QUANTILES)
        print(f"r{row['round']:>2} n {row['n']:>3} {qs} eco {row['eco_send']} ({row['eco_send_share']})", flush=True)
    print("saved", IC.write_income_curve(curve, a.out), flush=True)
    return 0


def _main(argv: Sequence[str] | None = None, *, evaluate: Callable[..., Any] | None = None) -> int:
    """``evaluate``: the ``evaluate_lines`` stand-in of the ``evaluate`` command (tests); None = the real one."""
    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.prolines")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="cluster the sequences and write plans/pro/<map>/<key>.json")
    b.add_argument("--dataset", default=None, help="dataset directory (reads pro_tables.json)")
    b.add_argument("--table", default=None, help="a sequences JSON table instead of the dataset")
    b.add_argument("--group", default=GROUP)
    b.add_argument("--out", default=None, help=f"plans directory (default {PRO_DIR})")
    b.add_argument("--maps", nargs="*", default=None)
    b.add_argument("--no-pool", action="store_true")
    b.add_argument("--report", action="store_true", help="print the clusters; write nothing")
    # [pro-openings] 2026-10-31: on the real pro sequences (330 in Arena/Default) the defaults K=12 / K0=6 / E=2 put
    # 621 of 636 clusters at one member (pros agree on the first 4-6 purchases, then diverge); K=6 / K0=3 / E=2 gives
    # clusters of 11 in the pooled loadouts (docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md section 8)
    b.add_argument("--k", type=int, default=None, help=f"purchases in the purchase key (default {K})")
    b.add_argument("--k0", type=int, default=None, help=f"prefix that must agree (default {K0})")
    b.add_argument("--max-edit", type=int, default=None, help=f"edit distance allowed inside a cluster (default {MAX_EDIT})")
    # [pro-openings] 2026-11-01: the gate before clustering and the opening's length
    b.add_argument("--min-rounds", type=int, default=MIN_ROUNDS,
                   help="drop rows whose game ended before this round (default %(default)s)")
    b.add_argument("--opening-k", type=int, default=OPENING_K,
                   help="purchases of the medoid an opening keeps (default %(default)s; 0 = all)")
    # [pro-opening-cash] 2026-11-01: the opening's steps keep the pro's capped recorded cash as min_cash (default)
    b.add_argument("--opening-min-cash", action=argparse.BooleanOptionalAction, default=True,
                   help=f"steps keep the medoid's recorded cash_before, capped at {MIN_CASH_CAP} x the price, as "
                        "min_cash (default on; --no-opening-min-cash: 0 on every step)")
    bg = b.add_mutually_exclusive_group()
    bg.add_argument("--boss-rooms", default=BOSS_ROOMS, help="boss-arena room words whose rows are dropped "
                                                             "(default %(default)s)")
    bg.add_argument("--keep-boss-rooms", action="store_true", help="no boss-room exclusion")
    e = sub.add_parser("evaluate", help="evaluate the stored pro lines (planner.evaluate_lines) and record meta.eval / "
                                        "meta.eval_config in each file (the planner owner's step, section 3.4)")
    e.add_argument("--plans-dir", default=None, help=f"pro plans directory (default {PRO_DIR})")
    e.add_argument("--maps", default=None, help="comma-separated: only these maps' per-map lines (pool lines kept "
                                                "unless --no-pool)")
    e.add_argument("--pool-map", default=POOL_EVAL_MAP, help="the map the _pool lines are judged on (meta.eval_map)")
    pg = e.add_mutually_exclusive_group()
    pg.add_argument("--pool-only", action="store_true", help="only the _pool lines")
    pg.add_argument("--no-pool", action="store_true", help="only the per-map lines")
    e.add_argument("--min-members", type=int, default=1, help="skip lines of clusters with fewer members")
    e.add_argument("--workers", type=int, default=8)
    e.add_argument("--batch", type=int, default=8, help="lines per evaluate_lines call (files written per batch)")
    e.add_argument("--limit", type=int, default=None, help="only the first N lines (a timing probe)")
    e.add_argument("--dry", action="store_true", help="list what would be evaluated; run and write nothing")
    e.add_argument("--report", default=None, help="write a markdown table of the results here")
    e.add_argument("--max-round", type=int, default=None, help="default EvalConfig.max_round")
    e.add_argument("--vuln-forks", type=int, default=None, help="default EvalConfig.vuln_forks (the test gate "
                                                                 "requires the default)")
    e.add_argument("--bank-rounds", type=int, default=None)
    e.add_argument("--cash-source", choices=("model", "belief", "true"), default=None)
    e.add_argument("--cash-preset", default=None, help="cash model preset (decision/bounds.json; default lenient)")
    e.add_argument("--leak-tolerance", choices=("table", "frac"), default=None)
    e.add_argument("--no-reserve", action="store_true", help="the plain line (no checkpoint reserve R(t))")
    f = sub.add_parser("full", help="the full recorded line of one pro slot (or --all) -> plans/pro_full/"
                                    "<match>_<slot>.json (the reacting pro opponent's line; never evaluated)")
    f.add_argument("--match", default=None)
    f.add_argument("--slot", type=int, choices=(0, 1), default=None)
    f.add_argument("--all", action="store_true", help="every pro slot of the dataset (players.pro.pro_candidates)")
    f.add_argument("--dataset", default=None, help="dataset directory (matches.jsonl; default the real-match "
                                                   "dataset)")
    f.add_argument("--out", default=None, help=f"output directory (default {PRO_FULL_DIR})")
    f.add_argument("--dry", action="store_true", help="print the summaries; write nothing")
    ic = sub.add_parser("income_curve", help="the pro income curve by round (decision/income_curve.json: the eco "
                                             "floor's target, behaviour key eco.target)")
    ic.add_argument("--dataset", default=None, help="dataset directory (matches.jsonl; default the real-match "
                                                    "dataset)")
    ic.add_argument("--out", default=None, help="output path (default bloonsim/decision/income_curve.json)")
    ic.add_argument("--min-slots", type=int, default=None, help="the curve is flat from the first round with fewer "
                                                                "alive slots (default 200)")
    a = ap.parse_args(argv)
    if a.cmd == "evaluate":
        return _main_evaluate(a, evaluate)
    if a.cmd == "full":
        return _main_full(a)
    if a.cmd == "income_curve":
        return _main_income_curve(a)
    set_cluster_params(k=a.k, k0=a.k0, max_edit=a.max_edit)
    rows, prov = load_rows(dataset=a.dataset, table=a.table, group=a.group)
    # [pro-openings] the rooms of rows that carry none: the dataset's matches (with --table only when --dataset is
    # given too)
    rooms = load_rooms(a.dataset) if a.table is None or a.dataset is not None else None
    boss = None if a.keep_boss_rooms else (a.boss_rooms or None)
    gate = dict(group=a.group, min_rounds=a.min_rounds, boss_rooms=boss)
    _, counts = gate_rows((seq_row(r) for r in rows), rooms=rooms, **gate)
    print(gate_summary(counts, **gate) + ("" if rooms is not None else "; rooms: the rows' own only"))
    from bloonsim.data.gamedata import load_game_data

    price = price_from_gd(load_game_data())
    built = build_all(rows, maps=a.maps, pool=not a.no_pool, price=price, dataset=prov, opening_k=a.opening_k,
                      rooms=rooms, opening_min_cash=a.opening_min_cash, **gate)
    print(report(built))
    if not a.report:
        for p in write_lines(built, a.out):
            print("saved", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
