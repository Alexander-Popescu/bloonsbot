"""The weighted opponent mixture, the pool history and the duplicate test by played games (G4 stage 4;
``docs/training/G4_STAGES45_PLAN_2026-10-23.md`` §3.2, §4.2, §4.3; ``docs/training/MIXTURE.md``; CLI
``tools/mixture.py``).

* :class:`Mixture` / :func:`load_mixture` / :func:`save_mixture`: the file ``bloonsim/eval/mixtures/<name>.json``
  (schema 1): pool member names with weights (overall and optionally per map). The opponent spec
  ``mixture:<name>`` (or ``mixture:<path>``) makes the members the candidate list in sorted name order and
  ``harness.build_jobs`` draws member ``k`` of game ``i`` with one extra ``rng.random()`` after today's draws
  (:meth:`Mixture.draw`).
* :func:`build_mixture`: the meta-solver (``meta="lb"``: weights by the Wilson lower bound measured against a
  champion, a uniform share ``eps``, the yardstick's share floored; ``"uniform"``: ``1 / n``). ``"nash"`` is not
  built (a 20-games-per-cell payoff matrix is noise for a Nash solver).
* :func:`game_signature` / :func:`find_duplicates` / :func:`near_duplicates`: two members that played the same
  games against the same champion with the same seed and maps are the same opponent, whatever their genomes say
  (``xs_g1_8`` and ``br_10x``: different genome keys, identical games).
* :func:`history_row` / :func:`migrate_history` / :func:`latest_row`: the pool's schema-3 ``history``.

Nothing here reads the wall clock or a global RNG; dates and commits come from the caller.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

MIXTURE_DIR = Path(__file__).with_name("mixtures")
MIXTURE_SCHEMA = 1
POOL_SCHEMA = 3
SPEC_HEAD = "mixture:"
#: the yardstick of every lb mixture and its minimum share (plan §3.2)
YARDSTICK = ("br_killfinder", 0.15)
#: the fields of a harness record that make a game's signature (§4.3)
SIGNATURE_FIELDS = ("index", "winner", "reason", "end_tick", "end_round", "lives")
HISTORY_SOURCES = ("exploitability", "search-confirm", "league-measure", "migrated")
DECIMALS = 6


def _sha16(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
                          ).hexdigest()[:16]


# ----------------------------------------------------------------------------------------------------------------
# the mixture file
# ----------------------------------------------------------------------------------------------------------------

def _check_table(name: str, w: Mapping[str, float]) -> dict[str, float]:
    out = {str(k): float(v) for k, v in sorted(w.items())}
    if not out:
        raise ValueError(f"mixture {name}: an empty weight table")
    if any(v < 0 for v in out.values()):
        raise ValueError(f"mixture {name}: negative weight in {out}")
    s = sum(out.values())
    if abs(s - 1.0) > 1e-5:
        raise ValueError(f"mixture {name}: weights sum to {s}, not 1")
    return out


@dataclass(frozen=True)
class Mixture:
    """A weighted opponent mixture (§4.2). ``weights``: member -> weight (sum 1); ``by_map``: map -> its own table
    (the same members; a member missing from a map's table weighs 0 there); ``built``: provenance (date, commit,
    pool sha16, parameters, the active set, the excluded duplicates); ``path``: the file it was read from."""

    name: str
    champion_id: int | None
    weights: Mapping[str, float]
    by_map: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    built: Mapping[str, Any] = field(default_factory=dict)
    meta: str = "lb"
    path: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "weights", _check_table(self.name, self.weights))
        bm = {}
        for m, t in sorted(dict(self.by_map).items()):
            bad = sorted(set(t) - set(self.weights))
            if bad:
                raise ValueError(f"mixture {self.name}: by_map[{m}] names {bad}, not in weights")
            bm[str(m)] = _check_table(f"{self.name}/{m}", t)
        object.__setattr__(self, "by_map", bm)

    @property
    def members(self) -> list[str]:
        """The candidate list: the members in sorted name order (``parse_spec``'s order)."""
        return sorted(self.weights)

    def table(self, map_name: str | None) -> dict[str, float]:
        """The weight table of a map (``by_map[map]`` when present, else ``weights``) over :attr:`members`."""
        t = self.by_map.get(map_name) if map_name is not None else None
        src = t if t is not None else self.weights
        return {m: float(src.get(m, 0.0)) for m in self.members}

    def draw(self, map_name: str | None, u: float) -> int:
        """The index (into :attr:`members`) of the member a uniform ``u`` in [0, 1) picks on ``map_name``: the
        first member whose cumulative weight exceeds ``u`` (a rounding remainder goes to the last member with a
        positive weight)."""
        t = self.table(map_name)
        acc = 0.0
        last = None
        for k, m in enumerate(self.members):
            w = t[m]
            if w <= 0.0:
                continue
            last = k
            acc += w
            if u < acc:
                return k
        if last is None:
            raise ValueError(f"mixture {self.name}: no positive weight on map {map_name}")
        return last

    def to_dict(self) -> dict[str, Any]:
        return {"schema": MIXTURE_SCHEMA, "name": self.name, "champion_id": self.champion_id, "meta": self.meta,
                "built": dict(self.built), "weights": dict(self.weights),
                "by_map": {m: dict(t) for m, t in self.by_map.items()}}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any], *, path: str | None = None) -> "Mixture":
        if int(d.get("schema", 0)) != MIXTURE_SCHEMA:
            raise ValueError(f"mixture schema {d.get('schema')!r} (this code reads {MIXTURE_SCHEMA})")
        ch = d.get("champion_id")
        return cls(name=str(d["name"]), champion_id=None if ch is None else int(ch), weights=dict(d["weights"]),
                   by_map=dict(d.get("by_map") or {}), built=dict(d.get("built") or {}), meta=str(d.get("meta", "lb")),
                   path=path)


def mixture_path(name_or_path: str | Path, mixture_dir: str | Path | None = None) -> Path:
    """``<name>`` -> ``bloonsim/eval/mixtures/<name>.json``; a ``.json`` name, an existing file or a path with a
    directory -> itself."""
    p = Path(name_or_path)
    if p.suffix == ".json" or p.is_file() or len(p.parts) > 1:
        return p
    return (Path(mixture_dir) if mixture_dir is not None else MIXTURE_DIR) / f"{name_or_path}.json"


def load_mixture(name_or_path: str | Path, mixture_dir: str | Path | None = None) -> Mixture:
    p = mixture_path(name_or_path, mixture_dir)
    if not p.is_file():
        raise FileNotFoundError(f"no mixture {str(name_or_path)!r} ({p})")
    return Mixture.from_dict(json.loads(p.read_text(encoding="utf-8")), path=str(p))


def save_mixture(m: Mixture, path: str | Path | None = None) -> Path:
    p = Path(path) if path is not None else MIXTURE_DIR / f"{m.name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m.to_dict(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return p


def mixture_spec(m: Mixture | str) -> str:
    """The opponent spec of a mixture: ``mixture:<name>`` (a mixture read from elsewhere: ``mixture:<path>``)."""
    if isinstance(m, str):
        return SPEC_HEAD + m
    if m.path is not None and Path(m.path).resolve() != (MIXTURE_DIR / f"{m.name}.json").resolve():
        return SPEC_HEAD + str(Path(m.path).resolve())
    return SPEC_HEAD + m.name


def file_sha16(m: Mixture) -> str:
    """sha256[:16] of the mixture's file bytes (of its canonical JSON when it has no file)."""
    if m.path is not None and Path(m.path).is_file():
        return hashlib.sha256(Path(m.path).read_bytes()).hexdigest()[:16]
    return _sha16(m.to_dict())


# ----------------------------------------------------------------------------------------------------------------
# pool history (schema 3)
# ----------------------------------------------------------------------------------------------------------------

def history_row(stats: Mapping[str, Any], *, champion_id: int | None, seed: int | None, maps: Sequence[str],
                source: str, commit: str | None = None, date: str | None = None,
                signature: str | None = None, signature_head: Sequence[Any] | None = None) -> dict[str, Any]:
    """One ``history`` row (§4.3) from a member's statistics (``exploit_search.member_stats`` or a pool
    ``stats`` group): ``champion_id, commit, date, seed, maps, games, member_wdl, rate, wilson, by_map,
    killing_families, signature, signature_head, source``."""
    if source not in HISTORY_SOURCES:
        raise ValueError(f"history source {source!r} (one of {HISTORY_SOURCES})")
    return {"champion_id": champion_id, "commit": commit, "date": date, "seed": seed, "maps": list(maps),
            "games": int(stats["games"]), "member_wdl": list(stats["member_wdl"]), "rate": stats["rate"],
            "wilson": list(stats["wilson"]),
            "by_map": {m: {k: v[k] for k in ("games", "member_wdl", "rate", "wilson")}
                       for m, v in (stats.get("by_map") or {}).items()},
            "killing_families": dict(stats.get("killing_families") or {}), "signature": signature,
            "signature_head": list(signature_head) if signature_head is not None else None, "source": source}


def same_stats(row: Mapping[str, Any], stats: Mapping[str, Any]) -> bool:
    """A history row carries exactly these pool statistics (the migration's idempotence test)."""
    keys = ("games", "member_wdl", "rate", "wilson", "killing_families")
    by = {m: {k: v[k] for k in ("games", "member_wdl", "rate", "wilson")} for m, v in (stats.get("by_map") or {}).items()}
    return all(_plain(row.get(k)) == _plain(stats.get(k)) for k in keys) and _plain(row.get("by_map")) == _plain(by)


def _plain(v: Any) -> Any:
    return json.loads(json.dumps(v, default=str)) if v is not None else None


def migrate_history(members: dict[str, dict[str, Any]], *, seed: int | None, maps: Sequence[str],
                    commit: str | None, date: str | None) -> list[str]:
    """Schema 2 -> 3 in place: every member with ``stats`` whose ``history`` does not already hold those stats
    gets a row (``source "migrated"``; the measurement's ``seed``, ``maps``, ``commit``, ``date`` from the
    caller); every row gets ``duplicate_of`` (null when absent). Idempotent. Returns the members given a row."""
    done = []
    for name in sorted(members):
        row = members[name]
        row.setdefault("duplicate_of", None)
        st = row.get("stats")
        if not st:
            continue
        hist = row.setdefault("history", [])
        if any(same_stats(h, st) and h.get("champion_id") == row.get("champion_id") for h in hist):
            continue
        hist.append(history_row(st, champion_id=row.get("champion_id"), seed=seed, maps=maps, source="migrated",
                                commit=commit, date=date))
        done.append(name)
    return done


def append_history(row: dict[str, Any], hrow: Mapping[str, Any]) -> None:
    """Append a measurement to a pool row: ``history`` grows, ``stats`` / ``champion_id`` mirror the latest row
    (schema-2 readers unchanged)."""
    row.setdefault("history", []).append(dict(hrow))
    row.setdefault("duplicate_of", None)
    row["champion_id"] = hrow.get("champion_id")
    row["stats"] = {"games": hrow["games"], "member_wdl": list(hrow["member_wdl"]), "rate": hrow["rate"],
                    "wilson": list(hrow["wilson"]), "by_map": dict(hrow.get("by_map") or {}),
                    "killing_families": dict(hrow.get("killing_families") or {})}


def champion_rows(row: Mapping[str, Any], champion_id: int | None) -> list[dict[str, Any]]:
    """The member's measurements against ``champion_id``: its ``history`` rows of that champion, else (a schema-2
    row) its ``stats`` when ``champion_id`` matches."""
    hist = [dict(h) for h in (row.get("history") or ()) if h.get("champion_id") == champion_id]
    if hist:
        return hist
    if row.get("stats") and row.get("champion_id") == champion_id:
        return [{**dict(row["stats"]), "champion_id": champion_id, "source": "stats"}]
    return []


def latest_row(row: Mapping[str, Any], champion_id: int | None) -> dict[str, Any] | None:
    rows = champion_rows(row, champion_id)
    return rows[-1] if rows else None


def best_row(row: Mapping[str, Any], champion_id: int | None) -> dict[str, Any] | None:
    """The measurement against ``champion_id`` with the highest Wilson lower bound (the latest on a tie)."""
    rows = champion_rows(row, champion_id)
    if not rows:
        return None
    return max(enumerate(rows), key=lambda kv: (float(kv[1]["wilson"][0]), kv[0]))[1]


def spec_budget(spec: str) -> dict[str, Any] | None:
    """``{forks, period_s}`` of a kill-finder ``br`` spec (its genome's kill settings with the spec's overrides;
    the ``br`` defaults 24 / 3.0 when absent); None for any other spec. For the report only."""
    from bloonsim.eval.harness import parse_spec

    try:
        (_, params), = parse_spec(spec)
    except ValueError:
        return None
    if params.get("kind") != "br" or params.get("finder", "killfinder") != "killfinder":
        return None
    p = dict(params)
    kill: dict[str, Any] = {}
    g = p.get("genome")
    if g is not None:
        from bloonsim.eval.exploit import load_genome

        try:
            kill.update(dict(load_genome(str(g)).kill))
        except FileNotFoundError:
            return None
    kill.update(p)
    return {"forks": int(kill.get("kill_finder_forks", 24)), "period_s": float(kill.get("kill_period_s", 3.0))}


# ----------------------------------------------------------------------------------------------------------------
# signatures and duplicates
# ----------------------------------------------------------------------------------------------------------------

def game_tuple(r: Mapping[str, Any]) -> list[Any]:
    """``[index, winner, reason, end_tick, end_round, lives]`` of a harness record (``lives`` = ``[bot_lives,
    opp_lives]`` when the record has no ``lives``); a stream record adds its ``actions_sha16``."""
    lives = r.get("lives")
    if lives is None and "bot_lives" in r:
        lives = [r["bot_lives"], r["opp_lives"]]
    t = [int(r["index"]), r.get("winner"), r.get("reason"), int(r["end_tick"]), int(r["end_round"]),
         list(lives) if lives is not None else None]
    if "actions_sha16" in r:
        t.append(r["actions_sha16"])
    return t


def game_signature(records: Iterable[Mapping[str, Any]], *, indices: Iterable[int] | None = None) -> str:
    """sha16 of the JSON of the sorted list of :func:`game_tuple` (``indices``: only those games)."""
    keep = None if indices is None else {int(i) for i in indices}
    rows = sorted(game_tuple(r) for r in records if keep is None or int(r["index"]) in keep)
    return _sha16(rows)


def head_signature(records: Sequence[Mapping[str, Any]], n: int) -> list[Any]:
    """``[n, sha16]`` over games ``0 .. n-1`` (the common head of every member of one exploitability run)."""
    return [int(n), game_signature(records, indices=range(int(n)))]


def common_signature(a_records: Sequence[Mapping[str, Any]], b_records: Sequence[Mapping[str, Any]]
                     ) -> tuple[int, str, str]:
    """``(common games, signature of a, signature of b)`` over the game indices both have."""
    common = {int(r["index"]) for r in a_records} & {int(r["index"]) for r in b_records}
    return len(common), game_signature(a_records, indices=common), game_signature(b_records, indices=common)


def stream_records(streams: Iterable[Any]) -> dict[str, list[dict[str, Any]]]:
    """Signature records from ``positions.Stream`` s with the tag ``<member>|g<i>:<map>:bot<side>:<label>``
    (``tools/exploitability.py`` ``StreamSink``): per member ``{index, end_tick, end_round, actions_sha16}`` (no
    winner or lives in a stream; the action stream decides the game, so equal streams are equal games)."""
    out: dict[str, list[dict[str, Any]]] = {}
    for s in streams:
        member, _, job = str(s.tag).partition("|")
        if not job.startswith("g"):
            raise ValueError(f"stream tag {s.tag!r} is not <member>|g<i>:...")
        idx = int(job[1:].split(":", 1)[0])
        acts = hashlib.sha256(repr(tuple(s.actions)).encode("utf-8")).hexdigest()[:16]
        out.setdefault(member, []).append({"index": idx, "winner": None, "reason": None, "end_tick": int(s.end_tick),
                                           "end_round": int(s.end_round), "lives": None, "actions_sha16": acts})
    return out


def _order_key(name: str, added: Mapping[str, Any]) -> tuple[str, str]:
    return (str(added.get(name) or ""), name)


def _pairs(members: Mapping[str, Mapping[str, Any]], min_games: int):
    """Comparable pairs (same ``key`` = (champion_id, seed, maps)) with their common games: ``(a, b, n, matches)``
    where ``matches`` counts identical game tuples."""
    names = sorted(members)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ma, mb = members[a], members[b]
            if _plain(ma.get("key")) != _plain(mb.get("key")):
                continue
            ta = {int(r["index"]): game_tuple(r) for r in ma["records"]}
            tb = {int(r["index"]): game_tuple(r) for r in mb["records"]}
            common = sorted(set(ta) & set(tb))
            if len(common) < int(min_games):
                continue
            yield a, b, len(common), sum(1 for k in common if ta[k] == tb[k])


def find_duplicates(members: Mapping[str, Mapping[str, Any]], *, min_games: int = 12, exact: bool = True,
                    frac: float = 0.9, added: Mapping[str, Any] | None = None) -> dict[str, str]:
    """``{member: duplicate_of}``. ``members``: name -> ``{"key": (champion_id, seed, maps), "records": [...]}``
    (harness records or :func:`stream_records`). Two members with the same key whose game tuples agree on all of
    their >= ``min_games`` common games (``exact``; else on >= ``frac`` of them) are one opponent: the later one
    (by ``added`` date, older first, then name) is ``duplicate_of`` the earlier, chains resolved to the root."""
    added = dict(added or {})
    parent: dict[str, str] = {}

    def root(x: str) -> str:
        while x in parent:
            x = parent[x]
        return x

    for a, b, n, same in _pairs(members, min_games):
        if (same == n) if exact else (same >= frac * n):
            ra, rb = root(a), root(b)
            if ra == rb:
                continue
            first, second = sorted((ra, rb), key=lambda x: _order_key(x, added))
            parent[second] = first
    return {k: root(k) for k in sorted(parent)}


def near_duplicates(members: Mapping[str, Mapping[str, Any]], *, min_games: int = 12, frac: float = 0.9
                    ) -> list[dict[str, Any]]:
    """Pairs with >= ``frac`` identical game tuples on >= ``min_games`` common games (exact duplicates included):
    flagged in the report, still active."""
    return [{"a": a, "b": b, "games": n, "same": same, "frac": same / n}
            for a, b, n, same in _pairs(members, min_games) if same >= frac * n]


# ----------------------------------------------------------------------------------------------------------------
# the meta-solver
# ----------------------------------------------------------------------------------------------------------------

def _normalise(w: Mapping[str, float]) -> dict[str, float]:
    """Weights rounded to :data:`DECIMALS` with the rounding remainder on the largest (then first-named) weight,
    so a table sums to 1 at 6 decimals."""
    s = sum(w.values())
    out = {k: round(v / s, DECIMALS) for k, v in sorted(w.items())}
    rest = round(1.0 - sum(out.values()), DECIMALS)
    if rest:
        k = max(sorted(out), key=lambda x: out[x])
        out[k] = round(out[k] + rest, DECIMALS)
    return out


def lb_weights(lbs: Mapping[str, float], *, eps: float, yardstick: tuple[str, float] | None) -> dict[str, float]:
    """``eps / n + (1 - eps) x lb_i / sum lb`` (all-zero bounds: uniform), then the yardstick's share raised to at
    least its floor and the rest renormalised."""
    n = len(lbs)
    tot = sum(max(0.0, float(v)) for v in lbs.values())
    w = {k: eps / n + (1.0 - eps) * (max(0.0, float(v)) / tot if tot > 0 else 1.0 / n) for k, v in lbs.items()}
    if yardstick is not None and yardstick[0] in w:
        y, share = yardstick[0], float(yardstick[1])
        if w[y] < share:
            rest = 1.0 - w[y]
            w = {k: (share if k == y else v * (1.0 - share) / rest) for k, v in w.items()}
    return _normalise(w)


def build_mixture(pool_rows: Mapping[str, Mapping[str, Any]], champion_id: int | None, *, name: str = "mix",
                  meta: str = "lb", floor_lb: float = 0.20, eps: float = 0.20,
                  yardstick: tuple[str, float] | None = YARDSTICK, include: Sequence[str] = (),
                  exclude_duplicates: bool = True, per_map: bool = True, min_cell_games: int = 12,
                  built: Mapping[str, Any] | None = None) -> Mixture:
    """The meta-solver (§3.2). Active set = the members (``duplicate_of`` null unless ``exclude_duplicates`` is
    off) whose latest measurement against ``champion_id`` has a Wilson lower bound >= ``floor_lb``, plus
    ``include`` (whatever their bound) and the yardstick. ``meta="lb"``: :func:`lb_weights` overall and, with
    ``per_map``, per map from the ``by_map`` lower bounds where every active member has >= ``min_cell_games``
    games on that map; ``"uniform"``: ``1 / n`` overall, no map tables. ``built``: the caller's provenance (date,
    commit, pool sha16) merged into the file's ``built``."""
    if meta == "nash":
        raise NotImplementedError("meta='nash' is not built (a 20-games-per-cell payoff matrix is noise for a Nash "
                                  "solver; revisit when a cell has >= 60 games)")
    if meta not in ("lb", "uniform"):
        raise ValueError(f"meta must be 'lb' or 'uniform', not {meta!r}")
    for n in list(include) + ([yardstick[0]] if yardstick else []):
        if n not in pool_rows:
            raise ValueError(f"mixture member {n!r} is not in the pool")
    dups = sorted(n for n, r in pool_rows.items() if r.get("duplicate_of"))
    rows: dict[str, dict[str, Any] | None] = {n: latest_row(r, champion_id) for n, r in pool_rows.items()}
    active = []
    for n in sorted(pool_rows):
        if exclude_duplicates and n in dups and n not in include:
            continue
        r = rows[n]
        if (r is not None and float(r["wilson"][0]) >= float(floor_lb)) or n in include \
                or (yardstick is not None and n == yardstick[0]):
            active.append(n)
    if not active:
        raise ValueError(f"no active member against champion {champion_id} (floor_lb {floor_lb})")

    def lb(n: str, m: str | None = None) -> float:
        r = rows[n]
        if r is None:
            return 0.0
        if m is None:
            return float(r["wilson"][0])
        c = (r.get("by_map") or {}).get(m)
        return float(c["wilson"][0]) if c else 0.0

    by_map: dict[str, dict[str, float]] = {}
    if meta == "uniform":
        weights = _normalise({n: 1.0 for n in active})
    else:
        weights = lb_weights({n: lb(n) for n in active}, eps=float(eps), yardstick=yardstick)
        if per_map:
            maps = sorted({m for n in active if rows[n] for m in (rows[n].get("by_map") or {})})
            for m in maps:
                cells = [((rows[n] or {}).get("by_map") or {}).get(m) for n in active]
                if all(c is not None and int(c["games"]) >= int(min_cell_games) for c in cells):
                    by_map[m] = lb_weights({n: lb(n, m) for n in active}, eps=float(eps), yardstick=yardstick)
    b = {"floor_lb": float(floor_lb), "eps": float(eps), "yardstick": list(yardstick) if yardstick else None,
         "active": list(active), "excluded_duplicates": [n for n in dups if n not in active],
         "include": list(include), "min_cell_games": int(min_cell_games), "per_map": bool(per_map),
         **dict(built or {})}
    return Mixture(name=name, champion_id=champion_id, weights=weights, by_map=by_map, built=b, meta=meta)


__all__ = ["DECIMALS", "HISTORY_SOURCES", "MIXTURE_DIR", "MIXTURE_SCHEMA", "Mixture", "POOL_SCHEMA",
           "SIGNATURE_FIELDS", "SPEC_HEAD", "YARDSTICK", "append_history", "best_row", "build_mixture",
           "champion_rows", "common_signature", "file_sha16", "find_duplicates", "game_signature", "game_tuple",
           "head_signature", "history_row", "latest_row", "lb_weights", "load_mixture", "migrate_history",
           "mixture_path", "mixture_spec", "near_duplicates", "same_stats", "save_mixture", "spec_budget",
           "stream_records"]
