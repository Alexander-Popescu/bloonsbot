"""The opponent-type prior's trainer (branch ``train-optype-data``; ``docs/training/G4_STAGES45_PLAN_2026-10-23.md``
§3.4, ``docs/training/OPTYPE.md``): labelled rows from recorded streams, the per-type tables, the classifier fit
(torch inside functions), its evaluation and the export as the ``optype`` hook.

    ds = rows(read_streams("stage1.streams.pkl"), workers=4)     # replay each stream, bind the bot's belief at tick 0
    save_rows("rows.npz", ds); ds = load_rows("rows.npz")
    train, hold = split_by_match(ds)                             # a match never straddles the split
    res = fit(train, seed=1, threads=1)                          # deterministic bytes with threads=1
    rep = evaluate(hold, load_optype_fn(npz))                    # accuracy / macro-F1 by round bucket, log loss, ...
    tables = fit_tables(ds)                                      # per type x round bucket: P(rush within k), costs

**Labels** (:data:`MEMBER_TYPES`, :func:`type_of_member`): the pool member of each game is the stream tag's head
(``<member>|<job tag>``, ``tools/exploitability.py`` ``StreamSink``); ``br_bank*`` -> banker, ``br_trig_*`` ->
trigger_rusher, a genome (``league-*`` or any member whose pool row names a genome) by its genes (bank -> banker,
trigger -> trigger_rusher, kill budget rung >= 2, i.e. >= 120 forks -> heavy_rusher, else eco_rusher). Unknown
members and human recordings get label -1 (``unknown``).

**Rows** (:func:`rows`): each stream is replayed on the C++ engine (``positions._rollout``, every recorded action
submitted at its tick), the bot side's ``OpponentBelief`` is bound at tick 0 with the game's Observation (the
``late_start`` path is never taken), updated with the bot's Observation every :data:`OBS_TICKS` ticks (the harness
decision cadence) together with a ``decision.optype.TypeTracker``; a row is emitted every ``every_s`` seconds from
round 2: ``x`` (t1), ``y``, ``round``, ``tick``, ``match``, ``side`` and ``rush_next`` (payouts from the row to the
next rush the belief sees, -1 for none: the tables' source). The bot side is the job tag's ``bot<k>`` (the opponent
of the labelled member). One process per stream on a spawn pool (``workers``; 0 = inline): the result is independent
of the worker count.

**Tables** (:func:`fit_tables`): per type and ``counters.CALENDAR`` bucket (and ``all``): ``rows``, ``p_rush`` within
1 / 3 / 6 payouts (from ``rush_next``), the rushes' cost over the sender's income (p50, p75), the payouts banked
before a rush (p50), the rush families' frequencies (:func:`family_key`: the non-eco sets without variant numbers,
``|boost``; the spacing and the camo / regrow flags are not observable from the seen waves) and the ``by_type``
suggestion of §4.6 (``rush_income_mult`` = p75 cost / income, ``bank_k`` = p50 banked payouts, ``bank_frac`` = the
median banked share ``cost / (income x banked)`` clipped to [0, 1]).

**Model**: ``Linear(36, 32) ReLU Linear(32, 6)`` (logits) on standardised inputs (folded into the first layer at
export), cross-entropy with balanced class weights, full-batch Adam; base rates = the training rows' smoothed type
frequencies (``(n_t + 1) / (N + K)``, overall and per map).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

import numpy as np

from bloonsim.decision.optype import (CALENDAR, FEATURE_INDEX, HOOK, K, NET, OPTYPE_FEATURES_VERSION, RUSH_HORIZONS,
                                      SPEC_KIND, T, TYPES, round_bucket)

ROWS_SCHEMA = 1
TABLES_SCHEMA = 1
#: the bot's observation cadence in the replay (the harness's decision period)
OBS_TICKS = 6
UNKNOWN = -1
TYPE_INDEX: dict[str, int] = {t: i for i, t in enumerate(TYPES)}
#: pool member -> type (§3.4)
MEMBER_TYPES: dict[str, str] = {
    "greedy_farm": "farmer", "bank_farmer": "farmer",
    "checkpoint_banker": "banker", "xs_g3_8": "banker", "br_10x_bank18": "banker",
    "early_rush": "early_rusher", "br_greedy_early": "early_rusher",
    "br_killfinder": "eco_rusher", "br_killfinder_deep": "eco_rusher", "br_4x": "eco_rusher",
    "br_greedy": "eco_rusher", "br_greedy_camo": "eco_rusher", "eco_rush": "eco_rusher", "meta_v0": "eco_rusher",
    "meta": "eco_rusher", "self": "eco_rusher",
    "br_10x": "heavy_rusher", "xs_g1_8": "heavy_rusher",
}
#: name patterns (checked after the table)
MEMBER_PATTERNS: tuple[tuple[str, str], ...] = (("br_bank", "banker"), ("br_trig_", "trigger_rusher"))
#: the kill-budget rung from which a genome is heavy (``eval/exploit.py`` KILL_BUDGETS (24, 48, 120, 240) forks)
HEAVY_FORKS = 120
_BOT_SIDE = re.compile(r":bot([01])(?::|$)")


# ------------------------------------------------------------------------------------------------------------------
# labels
# ------------------------------------------------------------------------------------------------------------------

def type_of_genome(g: Mapping[str, Any]) -> str:
    """A genome dict (``ExploiterGenome.to_dict``) by its genes: bank -> banker, trigger -> trigger_rusher, kill
    budget >= :data:`HEAVY_FORKS` forks -> heavy_rusher, else eco_rusher."""
    if g.get("bank"):
        return "banker"
    if g.get("trigger"):
        return "trigger_rusher"
    forks = (g.get("kill") or {}).get("kill_finder_forks", 24)
    return "heavy_rusher" if int(forks) >= HEAVY_FORKS else "eco_rusher"


def _spec_genes(spec: str) -> dict[str, Any] | None:
    """The genes of a ``br:`` spec string (``bank_until`` / ``trigger`` / ``kill_finder_forks``), None otherwise."""
    if not spec.startswith("br"):
        return None
    opts = dict(p.split("=", 1) for p in spec.split(",")[1:] if "=" in p)
    g: dict[str, Any] = {"bank": opts.get("bank_until"), "trigger": opts.get("trigger"), "kill": {}}
    if "kill_finder_forks" in opts:
        g["kill"]["kill_finder_forks"] = int(opts["kill_finder_forks"])
    return g


def type_of_member(name: str, entry: Mapping[str, Any] | None = None) -> str | None:
    """The type of a pool member (module docstring); ``entry``: its pool row (``spec``, optional ``genome`` dict)
    for members outside the table. None when unknown."""
    n = str(name)
    if n in MEMBER_TYPES:
        return MEMBER_TYPES[n]
    for prefix, t in MEMBER_PATTERNS:
        if n.startswith(prefix):
            return t
    if entry is not None:
        if isinstance(entry.get("genome"), Mapping):
            return type_of_genome(entry["genome"])
        g = _spec_genes(str(entry.get("spec", "")))
        if g is not None:
            return type_of_genome(g)
    return None


def member_of_tag(tag: str) -> str:
    return str(tag).split("|", 1)[0]


def bot_side_of_tag(tag: str) -> int | None:
    m = _BOT_SIDE.search(str(tag))
    return int(m.group(1)) if m else None


def match_id(tag: str, seed: int) -> str:
    return f"{tag}#{int(seed)}"


# ------------------------------------------------------------------------------------------------------------------
# rows
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Dataset:
    """Rows (module docstring) plus one ``matches`` entry per stream (``tag``, ``member``, ``type``, ``label``,
    ``seed``, ``map``, ``side``, ``end_round``, ``rushes``: the seen rushes for the tables)."""

    x: np.ndarray  # float32[N, T]
    y: np.ndarray  # int8[N] (-1 unknown)
    round: np.ndarray  # int16[N]
    tick: np.ndarray  # int32[N]
    match: np.ndarray  # int32[N] (index into matches)
    side: np.ndarray  # int8[N] (the observing bot's side)
    rush_next: np.ndarray  # int16[N]
    matches: list[dict[str, Any]] = field(default_factory=list)

    @property
    def n(self) -> int:
        return int(self.x.shape[0])

    def digest(self) -> str:
        h = hashlib.sha256()
        for a in (self.x, self.y, self.round, self.tick, self.match, self.side, self.rush_next):
            h.update(np.ascontiguousarray(a).tobytes())
        h.update(json.dumps(self.matches, sort_keys=True).encode("utf-8"))
        return h.hexdigest()[:16]

    def subset(self, match_ids: Iterable[int]) -> "Dataset":
        """The rows of the given matches (renumbered in their order)."""
        keep = [int(m) for m in match_ids]
        remap = {m: i for i, m in enumerate(keep)}
        mask = np.isin(self.match, np.asarray(keep, dtype=np.int32))
        new_match = np.asarray([remap[int(m)] for m in self.match[mask]], dtype=np.int32)
        return Dataset(x=self.x[mask], y=self.y[mask], round=self.round[mask], tick=self.tick[mask],
                       match=new_match, side=self.side[mask], rush_next=self.rush_next[mask],
                       matches=[self.matches[m] for m in keep])

    def counts(self) -> dict[str, int]:
        """Rows per type (and ``unknown``)."""
        out = {t: int(np.sum(self.y == i)) for i, t in enumerate(TYPES)}
        out["unknown"] = int(np.sum(self.y < 0))
        return out

    def match_counts(self) -> dict[str, int]:
        out = {t: 0 for t in TYPES}
        out["unknown"] = 0
        for m in self.matches:
            out[m.get("type") or "unknown"] = out.get(m.get("type") or "unknown", 0) + 1
        return out


def _family(sets: Sequence[str], boosted: bool) -> str:
    names: list[str] = []
    for s in sets:
        nm = re.sub(r"\d+", "", str(s))
        if nm and nm not in names:
            names.append(nm)
    return "+".join(names) + ("|boost" if boosted else "")


def family_key(plan_family: str) -> str:
    """A ``counters.plan_family`` string as the tables' family key: the spacing field and the ``+c`` / ``+r`` flags
    dropped (``ZebraGroup+c+CeramicGroup|allout|boost`` -> ``ZebraGroup+CeramicGroup|boost``)."""
    parts = str(plan_family).split("|")
    names = [n for n in parts[0].split("+") if n and n not in ("c", "r")]
    out: list[str] = []
    for n in names:
        if n not in out:
            out.append(n)
    return "+".join(out) + ("|boost" if "boost" in parts[1:] else "")


def stream_rows(config: Any, actions: Sequence[tuple[int, int, Any]], side: int, every_s: float,
                max_round: int | None, gd: Any) -> dict[str, Any]:
    """One stream's rows from the point of view of ``side`` (module docstring "Rows"); a plain dict (picklable)."""
    import bisect

    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.optype import TypeTracker, seen_rushes, type_features
    from bloonsim.decision.positions import _rollout

    r = _rollout(config, gd)
    for t, p, a in actions:
        r.submit(int(p), a, at_tick=int(t))
    me = int(side)
    every = max(1, int(round(float(every_s) * 60.0)))
    belief = None
    tracker = TypeTracker(me)
    last = 0
    next_row = 0
    xs: list[np.ndarray] = []
    meta: list[tuple[int, int]] = []
    while not r.over:
        obs = r.observe(me, None, last)
        last = int(r.tick)
        if belief is None:
            belief = OpponentBelief(gd, me, map_name=str(config.map_name), map_side=obs.my_board.map_side)
        belief.update(obs)
        tracker.observe(belief, obs)
        rnd = int(obs.round)
        if max_round is not None and rnd > int(max_round):
            break
        if rnd >= 2 and int(obs.tick) >= next_row:
            xs.append(type_features(belief, obs, me, gd=gd, tracker=tracker))
            meta.append((int(obs.tick), rnd))
            next_row = int(obs.tick) + every
        r.step(OBS_TICKS)
    rushes = [x for x in seen_rushes(belief, gd, tracker) if x.is_rush] if belief is not None else []
    firsts = [x.first_tick for x in rushes]
    payouts = belief.payouts if belief is not None else []
    rush_next = []
    for tick, _ in meta:
        j = bisect.bisect_right(firsts, tick)
        if j >= len(firsts):
            rush_next.append(-1)
        else:
            rush_next.append(bisect.bisect_left(payouts, firsts[j]) - bisect.bisect_left(payouts, tick))
    ev = [{"round": int(x.round), "first_tick": int(x.first_tick), "cost": round(float(x.cost), 3),
           "income": round(float(x.income), 3), "banked": x.banked, "family": _family(x.sets, x.boosted)}
          for x in rushes]
    return {"x": np.stack(xs).astype(np.float32) if xs else np.zeros((0, T), dtype=np.float32),
            "tick": np.asarray([m[0] for m in meta], dtype=np.int32),
            "round": np.asarray([m[1] for m in meta], dtype=np.int16),
            "rush_next": np.asarray(rush_next, dtype=np.int16), "rushes": ev}


def _rows_job(config: Any, actions: Any, side: int, every_s: float, max_round: Any, gd: Any) -> dict[str, Any]:
    return stream_rows(config, actions, side, every_s, max_round, gd)


def _call(name: str, args: tuple) -> Any:
    from bloonsim.match import pool as mpool

    err = mpool._W.get("init_error")
    if err is not None:
        raise RuntimeError(f"rows worker start failed: {err[0]}: {err[1]}\n{err[2]}")
    return globals()[name](*args, mpool._W["gd"])


def _pool_map(name: str, items: Sequence[tuple], *, workers: int, gd: Any) -> Iterator[Any]:
    """``fn(*item, gd)`` per item in order, on ``workers`` spawn processes (the match pool's worker initialiser, as
    ``positions._pool_map``) or inline with 0."""
    if int(workers) <= 0 or not items:
        for it in items:
            yield globals()[name](*it, gd)
        return
    import multiprocessing as mp
    import pickle
    from collections import deque
    from concurrent.futures import ProcessPoolExecutor

    from bloonsim.match import pool as mpool

    n = max(1, min(int(workers), len(items)))
    ctx = mp.get_context("spawn")
    gd_bytes = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL)
    ex = ProcessPoolExecutor(max_workers=n, mp_context=ctx, initializer=mpool._init_worker,
                             initargs=(None, None, None, gd.fingerprint, gd_bytes, None))
    try:
        pending: deque = deque()
        for item in items:
            pending.append(ex.submit(_call, name, item))
            if len(pending) >= 2 * n:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()
    finally:
        ex.shutdown(wait=True, cancel_futures=True)


def stream_label(tag: str, pool: Mapping[str, Mapping[str, Any]] | None = None) -> tuple[str, str | None]:
    """``(member, type)`` of a stream tag."""
    member = member_of_tag(tag)
    entry = (pool or {}).get(member)
    return member, type_of_member(member, entry if isinstance(entry, Mapping) else None)


def rows(streams: Sequence[Any], labels: Sequence[str | None] | None = None, *, every_s: float = 4.0,
         workers: int = 0, gd: Any = None, sides: Sequence[int] | None = None, max_round: int | None = None,
         pool: Mapping[str, Mapping[str, Any]] | None = None) -> Dataset:
    """The rows of ``streams`` (module docstring). ``labels``: a type name (or None = unknown) per stream (default:
    from the tag's member, ``pool`` rows for members outside the table); ``sides``: the observing side per stream
    (default: the tag's ``bot<k>``)."""
    from bloonsim.analysis._core import get_gd

    gd = get_gd(gd)
    items, metas = [], []
    for i, s in enumerate(streams):
        member, typ = stream_label(s.tag, pool)
        if labels is not None:
            typ = labels[i]
        side = int(sides[i]) if sides is not None else bot_side_of_tag(s.tag)
        if side is None:
            raise ValueError(f"stream {i} ({s.tag!r}): no bot<k> in the tag; pass sides=")
        items.append((s.config, s.actions, side, float(every_s), max_round))
        metas.append({"tag": str(s.tag), "member": member, "type": typ,
                      "label": TYPE_INDEX[typ] if typ in TYPE_INDEX else UNKNOWN, "seed": int(s.config.seed),
                      "map": str(s.config.map_name), "side": side, "end_round": int(s.end_round)})
    parts: dict[str, list[np.ndarray]] = {k: [] for k in ("x", "y", "round", "tick", "match", "side", "rush_next")}
    for i, out in enumerate(_pool_map("_rows_job", items, workers=workers, gd=gd)):
        n = int(out["x"].shape[0])
        metas[i]["rushes"] = out["rushes"]
        metas[i]["rows"] = n
        parts["x"].append(out["x"])
        parts["tick"].append(out["tick"])
        parts["round"].append(out["round"])
        parts["rush_next"].append(out["rush_next"])
        parts["y"].append(np.full(n, metas[i]["label"], dtype=np.int8))
        parts["match"].append(np.full(n, i, dtype=np.int32))
        parts["side"].append(np.full(n, metas[i]["side"], dtype=np.int8))
    dt = {"x": np.float32, "y": np.int8, "round": np.int16, "tick": np.int32, "match": np.int32, "side": np.int8,
          "rush_next": np.int16}
    cat = {k: (np.concatenate(v).astype(dt[k]) if v else np.zeros((0, T) if k == "x" else (0,), dtype=dt[k]))
           for k, v in parts.items()}
    return Dataset(matches=metas, **cat)


def human_streams(directory: str | Path) -> list[Any]:
    """Every ``ReplayLog`` JSON file of ``directory`` (sorted) as a ``positions.Stream`` (``bloonsim/ui/replay.py``'s
    loader; actions at their apply ticks in submit order), tagged ``human:<file>``."""
    from bloonsim.decision.positions import Stream
    from bloonsim.ui.replay import load_replay

    out = []
    for p in sorted(Path(directory).glob("*.json")):
        src = load_replay(p)
        acts = tuple((int(apply), int(pl), a) for _sub, pl, apply, a in src.entries)
        end = int(src.end_tick) if src.end_tick is not None else max((a[0] for a in acts), default=0)
        out.append(Stream(config=src.config, tag=f"human:{p.name}", actions=acts, end_tick=end, end_round=0))
    return out


def human_rows(directory: str | Path, *, every_s: float = 4.0, workers: int = 0, gd: Any = None,
               max_round: int | None = None) -> Dataset:
    """Rows of the human recordings (label unknown), observed from both sides (each player's view of the other)."""
    streams = human_streams(directory)
    both = [s for s in streams for _ in (0, 1)]
    sides = [k for _ in streams for k in (0, 1)]
    return rows(both, labels=[None] * len(both), sides=sides, every_s=every_s, workers=workers, gd=gd,
                max_round=max_round)


def concat(datasets: Sequence[Dataset]) -> Dataset:
    xs = [d for d in datasets if d is not None]
    if not xs:
        raise ValueError("concat of no datasets")
    off = 0
    parts: dict[str, list[np.ndarray]] = {k: [] for k in ("x", "y", "round", "tick", "match", "side", "rush_next")}
    matches: list[dict[str, Any]] = []
    for d in xs:
        for k in parts:
            a = getattr(d, k)
            parts[k].append(a + off if k == "match" else a)
        matches.extend(d.matches)
        off += len(d.matches)
    return Dataset(matches=matches, **{k: np.concatenate(v) for k, v in parts.items()})


# ------------------------------------------------------------------------------------------------------------------
# files (deterministic npz bytes, dtypes kept)
# ------------------------------------------------------------------------------------------------------------------

_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def npz_bytes_raw(arrays: Mapping[str, np.ndarray]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in sorted(arrays):
            member = io.BytesIO()
            np.lib.format.write_array(member, np.ascontiguousarray(arrays[name]), allow_pickle=False)
            info = zipfile.ZipInfo(name + ".npy", date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            zf.writestr(info, member.getvalue())
    return buf.getvalue()


def save_rows(path: str | Path, ds: Dataset) -> Path:
    meta = {"schema": ROWS_SCHEMA, "features": OPTYPE_FEATURES_VERSION, "types": list(TYPES), "matches": ds.matches}
    arrays = {"x": ds.x, "y": ds.y, "round": ds.round, "tick": ds.tick, "match": ds.match, "side": ds.side,
              "rush_next": ds.rush_next,
              "__meta__": np.frombuffer(json.dumps(meta, sort_keys=True).encode("utf-8"), dtype=np.uint8)}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(npz_bytes_raw(arrays))
    return p


def load_rows(path: str | Path) -> Dataset:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(bytes(z["__meta__"]).decode("utf-8"))
        if int(meta.get("schema", 0)) != ROWS_SCHEMA:
            raise ValueError(f"{path}: rows schema {meta.get('schema')!r} (this code reads {ROWS_SCHEMA})")
        if meta.get("features") != OPTYPE_FEATURES_VERSION or tuple(meta.get("types") or ()) != TYPES:
            raise ValueError(f"{path}: rows of features {meta.get('features')!r} / types {meta.get('types')}")
        return Dataset(x=z["x"], y=z["y"], round=z["round"], tick=z["tick"], match=z["match"], side=z["side"],
                       rush_next=z["rush_next"], matches=list(meta["matches"]))


def load_rows_many(paths: Iterable[str | Path]) -> Dataset:
    return concat([load_rows(p) for p in paths])


# ------------------------------------------------------------------------------------------------------------------
# split
# ------------------------------------------------------------------------------------------------------------------

def split_by_match(ds: Dataset, holdout_frac: float = 0.5) -> tuple[Dataset, Dataset]:
    """(train, holdout) by match id (``train.prior.split_of``: sha256 of ``<tag>#<seed>``)."""
    from bloonsim.train.prior import split_of

    tr = [i for i, m in enumerate(ds.matches) if split_of(match_id(m["tag"], m["seed"]), holdout_frac) == "train"]
    ho = [i for i, m in enumerate(ds.matches) if split_of(match_id(m["tag"], m["seed"]), holdout_frac) == "holdout"]
    return ds.subset(tr), ds.subset(ho)


def select_split(ds: Dataset, split: str, holdout_frac: float = 0.5) -> Dataset:
    if split in ("", "all"):
        return ds
    tr, ho = split_by_match(ds, holdout_frac)
    if split == "train":
        return tr
    if split == "holdout":
        return ho
    raise ValueError(f"split {split!r}: train | holdout | all")


# ------------------------------------------------------------------------------------------------------------------
# tables
# ------------------------------------------------------------------------------------------------------------------

def _quant(xs: Sequence[float], q: float) -> float | None:
    if not xs:
        return None
    return round(float(np.quantile(np.asarray(xs, dtype=np.float64), q, method="lower")), 6)


def _cell(rows_rn: np.ndarray, events: list[dict[str, Any]]) -> dict[str, Any]:
    n = int(rows_rn.shape[0])
    p_rush = {str(k): (round(float(np.mean((rows_rn >= 0) & (rows_rn < k))), 6) if n else None)
              for k in RUSH_HORIZONS}
    coi = [e["cost"] / max(1.0, e["income"]) for e in events]
    banked = [float(e["banked"]) for e in events if e.get("banked") is not None]
    share = [min(1.0, max(0.0, e["cost"] / max(1.0, e["income"] * float(e["banked"]))))
             for e in events if e.get("banked")]
    fam: dict[str, int] = {}
    for e in events:
        fam[e["family"]] = fam.get(e["family"], 0) + 1
    tot = sum(fam.values())
    return {"rows": n, "rushes": len(events), "p_rush": p_rush,
            "cost_over_income": {"p50": _quant(coi, 0.5), "p75": _quant(coi, 0.75)},
            "banked_payouts": {"p50": _quant(banked, 0.5)}, "banked_share": {"p50": _quant(share, 0.5)},
            "families": {k: round(v / tot, 6) for k, v in sorted(fam.items(), key=lambda kv: (-kv[1], kv[0]))}}


def fit_tables(ds: Dataset) -> dict[str, Any]:
    """The per-type tables (module docstring "Tables") over the labelled matches of ``ds``."""
    out: dict[str, Any] = {"schema": TABLES_SCHEMA, "calendar": list(CALENDAR), "horizons": list(RUSH_HORIZONS),
                           "types": {}, "by_type": {}}
    buckets = [0] + list(CALENDAR)
    rb = np.asarray([round_bucket(int(r)) for r in ds.round], dtype=np.int16)
    for ti, t in enumerate(TYPES):
        mids = [i for i, m in enumerate(ds.matches) if m.get("label") == ti]
        if not mids:
            continue
        mask = ds.y == ti
        evs = [dict(e) for i in mids for e in ds.matches[i].get("rushes") or ()]
        per: dict[str, Any] = {"all": _cell(ds.rush_next[mask], evs), "matches": len(mids)}
        for b in buckets:
            m = mask & (rb == b)
            eb = [e for e in evs if round_bucket(int(e["round"])) == b]
            if int(np.sum(m)) or eb:
                per[str(b)] = _cell(ds.rush_next[m], eb)
        out["types"][t] = per
        a = per["all"]
        sug: dict[str, Any] = {}
        if a["cost_over_income"]["p75"] is not None:
            sug["rush_income_mult"] = a["cost_over_income"]["p75"]
        if a["banked_payouts"]["p50"] is not None:
            sug["bank_k"] = a["banked_payouts"]["p50"]
        if a["banked_share"]["p50"] is not None:
            sug["bank_frac"] = a["banked_share"]["p50"]
        out["by_type"][t] = sug
    return out


# ------------------------------------------------------------------------------------------------------------------
# the fit (torch inside functions)
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class FitResult:
    arrays: dict[str, np.ndarray]
    spec: dict[str, Any]
    losses: list[float]
    rows: int
    digest: str
    model: Any = None


def base_rates(ds: Dataset) -> list[float]:
    """Smoothed type frequencies of the labelled rows: ``(n_t + 1) / (N + K)``."""
    lab = ds.y[ds.y >= 0]
    n = np.asarray([float(np.sum(lab == i)) for i in range(K)], dtype=np.float64)
    return [round(float(v), 6) for v in (n + 1.0) / (n.sum() + K)]


def base_rates_by_map(ds: Dataset) -> dict[str, list[float]]:
    maps = sorted({m["map"] for m in ds.matches})
    out = {}
    for mp in maps:
        ids = [i for i, m in enumerate(ds.matches) if m["map"] == mp]
        out[mp] = base_rates(ds.subset(ids))
    return out


def build_net(hidden: int = 32, n_in: int = T, n_out: int = K) -> Any:
    import torch

    return torch.nn.Sequential(torch.nn.Linear(n_in, hidden), torch.nn.ReLU(), torch.nn.Linear(hidden, n_out))


def fit(train: Dataset, *, seed: int = 1, threads: int = 1, epochs: int = 300, lr: float = 3e-3, hidden: int = 32,
        class_weights: str = "balanced", tables: Mapping[str, Any] | None = None) -> FitResult:
    """Fit the classifier on the labelled rows of ``train`` and export the ``optype`` hook arrays (module
    docstring "Model"); ``tables`` default: :func:`fit_tables` of ``train``."""
    import torch

    from bloonsim.decision.nets import encode_spec
    from bloonsim.train.torchio import export_mlp, net_spec, set_determinism

    mask = train.y >= 0
    X = np.ascontiguousarray(train.x[mask], dtype=np.float32)
    y = np.ascontiguousarray(train.y[mask].astype(np.int64))
    if X.shape[0] == 0:
        raise ValueError("no labelled rows to fit")
    set_determinism(int(seed), int(threads))
    mu = X.astype(np.float64).mean(axis=0)
    sd = X.astype(np.float64).std(axis=0)
    sd = np.where(sd > 1e-6, sd, 1.0)
    Xn = ((X.astype(np.float64) - mu) / sd).astype(np.float32)
    counts = np.bincount(y, minlength=K).astype(np.float64)
    if class_weights == "balanced":
        present = counts > 0
        w = np.where(present, counts.sum() / (max(1, int(present.sum())) * np.maximum(counts, 1.0)), 0.0)
    elif class_weights in ("none", ""):
        w = np.ones(K)
    else:
        raise ValueError(f"class_weights {class_weights!r}: balanced | none")
    seq = build_net(int(hidden))
    opt = torch.optim.Adam(seq.parameters(), lr=float(lr))
    xt = torch.from_numpy(Xn)
    yt = torch.from_numpy(y)
    loss_fn = torch.nn.CrossEntropyLoss(weight=torch.from_numpy(w.astype(np.float32)))
    losses: list[float] = []
    for _ in range(int(epochs)):
        opt.zero_grad()
        loss = loss_fn(seq(xt), yt)
        loss.backward()
        opt.step()
        losses.append(float(loss.detach()))
    with torch.no_grad():  # fold the standardisation: W' = W / sd, b' = b - W' mu
        first = seq[0]
        w64 = first.weight.detach().to(torch.float64)
        w2 = w64 / torch.from_numpy(sd.astype(np.float64))
        b2 = first.bias.detach().to(torch.float64) - w2 @ torch.from_numpy(mu.astype(np.float64))
        first.weight.copy_(w2.to(torch.float32))
        first.bias.copy_(b2.to(torch.float32))
    dig = train.digest()
    trained = {"seed": int(seed), "threads": int(threads), "epochs": int(epochs), "lr": float(lr),
               "hidden": int(hidden), "class_weights": str(class_weights), "rows": int(X.shape[0]),
               "matches": len(train.matches), "counts": {t: int(counts[i]) for i, t in enumerate(TYPES)},
               "data": dig, "loss_last": round(losses[-1], 6) if losses else None}
    spec = {"kind": SPEC_KIND, "nets": {NET: net_spec(seq)}, "features": OPTYPE_FEATURES_VERSION,
            "types": list(TYPES), "base_rates": base_rates(train), "base_rates_by_map": base_rates_by_map(train),
            "tables": dict(tables) if tables is not None else fit_tables(train), "trained": trained}
    arrays = export_mlp(seq, HOOK, NET)
    arrays[f"{HOOK}/__spec__"] = encode_spec(spec)
    return FitResult(arrays=arrays, spec=spec, losses=losses, rows=int(X.shape[0]), digest=dig, model=seq)


def save_fit(path: str | Path, res: FitResult) -> Path:
    from bloonsim.train.torchio import save_npz

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return save_npz(p, res.arrays)


# ------------------------------------------------------------------------------------------------------------------
# evaluation
# ------------------------------------------------------------------------------------------------------------------

def _macro_f1(y: np.ndarray, pred: np.ndarray) -> float | None:
    classes = sorted(set(int(v) for v in y))
    if not classes:
        return None
    f1s = []
    for c in classes:
        tp = float(np.sum((pred == c) & (y == c)))
        fp = float(np.sum((pred == c) & (y != c)))
        fn = float(np.sum((pred != c) & (y == c)))
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp + fp + fn > 0 else 0.0)
    return float(np.mean(f1s))


def _ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float | None:
    if p.shape[0] == 0:
        return None
    conf = p.max(axis=1)
    pred = p.argmax(axis=1)
    acc = (pred == y).astype(np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    e = 0.0
    for i in range(bins):
        m = (conf > edges[i]) & (conf <= edges[i + 1]) if i else (conf >= edges[0]) & (conf <= edges[1])
        if np.any(m):
            e += float(np.mean(m)) * abs(float(np.mean(acc[m])) - float(np.mean(conf[m])))
    return e


def _logloss(p: np.ndarray, y: np.ndarray) -> float | None:
    if p.shape[0] == 0:
        return None
    return float(-np.mean(np.log(np.clip(p[np.arange(p.shape[0]), y].astype(np.float64), 1e-7, 1.0))))


def _metrics(p: np.ndarray, y: np.ndarray, base: np.ndarray) -> dict[str, Any]:
    pred = p.argmax(axis=1)
    pb = np.broadcast_to(base[None, :], p.shape)
    farmer = TYPE_INDEX["farmer"]
    return {"rows": int(y.shape[0]), "accuracy": float(np.mean(pred == y)) if y.size else None,
            "macro_f1": _macro_f1(y, pred), "log_loss": _logloss(p, y), "log_loss_base": _logloss(pb, y),
            "ece": _ece(p, y), "farmer_vs_rusher": float(np.mean((pred == farmer) == (y == farmer))) if y.size
            else None}


def _entropy(p: np.ndarray) -> np.ndarray:
    q = np.clip(p.astype(np.float64), 1e-9, 1.0)
    return -np.sum(q * np.log(q), axis=1)


def evaluate(hold: Dataset, fn: Any, *, alpha: float = 0.3, human_labels: Mapping[str, str] | None = None
             ) -> dict[str, Any]:
    """The classifier report on ``hold`` (module docstring; §3.4): per round bucket (and ``all``) accuracy, macro-F1,
    log loss vs the base-rate predictor, ECE (10 bins), the farmer-vs-rusher binary accuracy, for the raw per-row
    softmax (``raw``) and the smoothed posterior replayed along each match (``smoothed``, ``alpha``); the confusion
    matrix at round bucket 13 (smoothed); the posterior's top type at round 13 per labelled match; for unknown
    rows the posterior's entropy by bucket and the agreement with ``human_labels`` (tag -> type)."""
    from bloonsim.decision.optype import TypePosterior, softmax

    base = np.asarray(fn.base_rates, dtype=np.float32)
    raw = softmax(fn.score(hold.x)) if hold.n else np.zeros((0, K), dtype=np.float32)
    smooth = np.zeros_like(raw)
    top13: list[dict[str, Any]] = []
    for mi, m in enumerate(hold.matches):
        idx = np.nonzero(hold.match == mi)[0]
        post = TypePosterior(fn, alpha=alpha)
        last13 = None
        for i in idx:
            smooth[i] = post.update(hold.x[i])
            if int(hold.round[i]) <= 13:
                last13 = post.type()
        top13.append({"tag": m["tag"], "type": m.get("type"), "top_r13": last13})
    rb = np.asarray([round_bucket(int(r)) for r in hold.round], dtype=np.int16)
    lab = hold.y >= 0
    out: dict[str, Any] = {"rows": hold.n, "matches": len(hold.matches), "alpha": float(alpha),
                           "base_rates": [round(float(v), 6) for v in base], "counts": hold.counts(),
                           "raw": {}, "smoothed": {}}
    for name, P in (("raw", raw), ("smoothed", smooth)):
        yl = hold.y[lab].astype(np.int64)
        out[name]["all"] = _metrics(P[lab], yl, base)
        for b in [0] + list(CALENDAR):
            m = lab & (rb == b)
            if np.any(m):
                out[name][str(b)] = _metrics(P[m], hold.y[m].astype(np.int64), base)
    m13 = lab & (rb == 13)
    conf = np.zeros((K, K), dtype=np.int64)
    for yt, yp in zip(hold.y[m13].astype(np.int64), smooth[m13].argmax(axis=1)):
        conf[int(yt), int(yp)] += 1
    out["confusion_r13"] = conf.tolist()
    lm = [t for t in top13 if t["type"] is not None]
    out["top_r13"] = {"matches": len(lm), "agree": sum(1 for t in lm if t["top_r13"] == t["type"]),
                      "rate": (sum(1 for t in lm if t["top_r13"] == t["type"]) / len(lm)) if lm else None}
    unk = ~lab
    if np.any(unk):
        ent = _entropy(smooth)
        out["unknown"] = {"rows": int(np.sum(unk)),
                          "entropy": {str(b): round(float(np.mean(ent[unk & (rb == b)])), 6)
                                      for b in [0] + list(CALENDAR) if np.any(unk & (rb == b))}}
        if human_labels:
            got = [(t["tag"], t["top_r13"]) for t in top13 if t["type"] is None and t["tag"] in human_labels]
            out["unknown"]["human_agreement"] = {
                "labelled": len(got), "agree": sum(1 for tag, v in got if v == human_labels[tag])}
    return out


def _f(v: Any, pct: bool = False) -> str:
    if v is None:
        return "-"
    return f"{100 * v:.1f} %" if pct else f"{v:.3f}"


def format_report(rep: Mapping[str, Any]) -> str:
    lines = [f"optype classifier: {rep['rows']} rows, {rep['matches']} matches, alpha {rep['alpha']}",
             f"rows per type: {rep['counts']}", f"base rates: {rep['base_rates']}", ""]
    for name in ("raw", "smoothed"):
        lines += [f"{name}:", "| bucket | rows | accuracy | macro-F1 | log loss | base log loss | ECE | farmer-vs-rusher |",
                  "|---|---|---|---|---|---|---|---|"]
        for b, m in rep[name].items():
            lines.append(f"| {b} | {m['rows']} | {_f(m['accuracy'], True)} | {_f(m['macro_f1'])} | "
                         f"{_f(m['log_loss'])} | {_f(m['log_loss_base'])} | {_f(m['ece'])} | "
                         f"{_f(m['farmer_vs_rusher'], True)} |")
        lines.append("")
    lines.append("confusion at round bucket 13 (rows: label, columns: smoothed top type; order " + ", ".join(TYPES) + ")")
    for t, row in zip(TYPES, rep["confusion_r13"]):
        lines.append(f"  {t:15s} {row}")
    t13 = rep["top_r13"]
    lines.append(f"top type at r13 = label: {t13['agree']} / {t13['matches']} matches ({_f(t13['rate'], True)})")
    if "unknown" in rep:
        lines.append(f"unknown rows: {rep['unknown']}")
    return "\n".join(lines)


def report_json(rep: Mapping[str, Any]) -> str:
    return json.dumps(rep, indent=1, sort_keys=True)


# ------------------------------------------------------------------------------------------------------------------
# export
# ------------------------------------------------------------------------------------------------------------------

def optype_arrays(npz: str | Path) -> dict[str, np.ndarray]:
    with np.load(npz, allow_pickle=False) as z:
        arrays = {str(k): np.asarray(z[k]) for k in z.files if str(k).startswith(HOOK + "/")}
    if not arrays:
        raise ValueError(f"{npz}: no {HOOK} arrays")
    return arrays


def export(npz: str | Path, name: str, *, base: str = "default", out_dir: str | Path | None = None,
           overwrite: bool = False) -> Path:
    """``write_behaviour(name, overrides={"optype.enabled": True}, arrays=<the optype arrays>)``. Needs the hook in
    ``behaviour.HOOKS`` (``train-optype-hooks``); before that it raises (the behaviour file would not load)."""
    from bloonsim.decision import behaviour as bh
    from bloonsim.train.behaviours import write_behaviour

    if HOOK not in bh.HOOKS:
        raise RuntimeError(f"behaviour.HOOKS has no {HOOK!r} yet (train-optype-hooks adds it): a behaviour with "
                           f"these weights would not load; keep the npz and export after that branch")
    return write_behaviour(name, base=base, overrides={"optype.enabled": True}, arrays=optype_arrays(npz),
                           out_dir=out_dir, overwrite=overwrite,
                           doc=f"opponent-type prior {OPTYPE_FEATURES_VERSION} from {Path(npz).name} "
                               f"(tools/train_optype.py export; docs/training/OPTYPE.md)")


__all__ = ["Dataset", "FitResult", "HEAVY_FORKS", "MEMBER_PATTERNS", "MEMBER_TYPES", "OBS_TICKS", "ROWS_SCHEMA",
           "TABLES_SCHEMA", "TYPE_INDEX", "UNKNOWN", "base_rates", "base_rates_by_map", "bot_side_of_tag", "build_net",
           "concat", "evaluate", "export", "family_key", "fit", "fit_tables", "format_report", "human_rows",
           "human_streams", "load_rows", "load_rows_many", "match_id", "member_of_tag", "npz_bytes_raw",
           "optype_arrays", "report_json", "rows", "save_fit", "save_rows", "select_split", "split_by_match",
           "stream_label", "stream_rows", "type_of_genome", "type_of_member"]
