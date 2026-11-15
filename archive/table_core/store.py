"""The table store of the labs (``archive/docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.5): one immutable, schema-versioned
snapshot (:class:`TableSet`, schema ``tables/1``) of the four status tables, swapped by reference.

* ECO: one :class:`~bloonsim.economy.eco_table.EcoRow` per side, ``(ours, his)``, either None.
* RUSH / THREAT / ANSWER: tuples of rows. A row is a plain mapping the lab defines (T5 / T6); the store checks only
  the common fields: ``key`` (hashable, unique in its table), ``base_tick`` (the tick of the state the row was
  computed from, int >= 0), ``kind`` (non-empty str) and ``confidence`` (a number or a mapping, e.g. branches done,
  calibration bin count, staleness ticks). Rows are frozen on entry (:class:`Row`: mappings become Rows, lists
  tuples), so a snapshot can be shared by threads and never changes after publication.

:class:`TableStore` owns the current snapshot. ``publish(mutator)`` builds the next one copy-on-write under a lock:
the mutator edits a :class:`TableDraft` (``put`` / ``drop`` / ``retain`` / ``eco`` / ``meta`` / ``published_tick``),
tables it does not touch are carried over as the same tuple objects, and the new snapshot replaces the old one in one
assignment; ``latest()`` is a lock-free read. Each snapshot carries a global ``version`` and per table the version
that last changed it (``table_versions``), which the decision record embeds with :meth:`TableSet.top` (per table
the ``n`` best rows by its rank field, default ``"rank"``, higher first; rows without it last; ties by key).
``to_dict`` / ``from_dict`` (and ``TableStore.dump`` / ``load``) round-trip a snapshot through JSON.

Nothing in the live bot reads the store yet (T7 wires the core to it).
"""

from __future__ import annotations

import json
import math
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

SCHEMA = "tables/1"
#: the row tables of a snapshot (the ECO table is the ``eco`` pair)
TABLES = ("rush", "threat", "answer")
#: the fields every row must carry (checked by :func:`validate_row`)
COMMON_FIELDS = ("key", "base_tick", "kind", "confidence")
#: per table: (rank field, descending) used by :meth:`TableSet.top`
RANK_FIELDS: dict[str, tuple[str, bool]] = {t: ("rank", True) for t in TABLES}


class TableError(ValueError):
    """A row or a snapshot that breaks the ``tables/1`` contract."""


# ------------------------------------------------------------------------------------------------------------------
# frozen rows
# ------------------------------------------------------------------------------------------------------------------

class Row(Mapping):
    """An immutable mapping (a frozen plain-dict row). Nested mappings are Rows, lists / tuples are tuples, sets are
    tuples in ``repr`` order; ``to_dict()`` gives the plain dict back."""

    __slots__ = ("_d",)

    def __init__(self, data: Mapping[str, Any] | Iterable[tuple[str, Any]] = ()) -> None:
        src = data._d if isinstance(data, Row) else dict(data)
        object.__setattr__(self, "_d", {str(k): freeze(v) for k, v in src.items()})

    def __getitem__(self, k: str) -> Any:
        return self._d[k]

    def __iter__(self) -> Iterator[str]:
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Row is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("Row is immutable")

    def __reduce__(self) -> tuple[Any, ...]:
        return (Row, (dict(self._d),))

    def __repr__(self) -> str:
        return f"Row({self._d!r})"

    def to_dict(self) -> dict[str, Any]:
        return {k: thaw(v) for k, v in self._d.items()}

    def replace(self, **changes: Any) -> "Row":
        """A new Row with ``changes`` applied."""
        d = dict(self._d)
        d.update(changes)
        return Row(d)


def freeze(v: Any) -> Any:
    """``v`` with every mapping a :class:`Row` and every list / tuple / set a tuple (scalars unchanged)."""
    if isinstance(v, Row):
        return v
    if isinstance(v, Mapping):
        return Row(v)
    if isinstance(v, (list, tuple)):
        return tuple(freeze(x) for x in v)
    if isinstance(v, (set, frozenset)):
        return tuple(sorted((freeze(x) for x in v), key=repr))
    return v


def thaw(v: Any, *, json_safe: bool = False) -> Any:
    """The plain form of a frozen value (Rows -> dicts, tuples -> lists; ``json_safe``: non-finite floats -> None,
    objects with ``to_dict`` -> their dict)."""
    if isinstance(v, Row):
        return {k: thaw(x, json_safe=json_safe) for k, x in v._d.items()}
    if isinstance(v, Mapping):
        return {str(k): thaw(x, json_safe=json_safe) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [thaw(x, json_safe=json_safe) for x in v]
    if json_safe:
        if isinstance(v, float) and not math.isfinite(v):
            return None
        td = getattr(v, "to_dict", None)
        if callable(td):
            return thaw(td(), json_safe=True)
    return v


def validate_row(table: str, row: Mapping[str, Any]) -> None:
    """Raise :class:`TableError` unless ``row`` carries the common fields of ``table`` (module docstring)."""
    if table not in TABLES:
        raise TableError(f"unknown table {table!r} (tables/1: {TABLES})")
    missing = [f for f in COMMON_FIELDS if f not in row]
    if missing:
        raise TableError(f"{table} row {row.get('key')!r} lacks {missing}")
    k = row["key"]
    if k is None:
        raise TableError(f"{table} row key is None")
    try:
        {freeze(k): None}  # a list key is frozen to a tuple (as JSON gives tuple keys back as lists)
    except TypeError as e:
        raise TableError(f"{table} row key {k!r} is not hashable") from e
    bt = row["base_tick"]
    if isinstance(bt, bool) or not isinstance(bt, int) or bt < 0:
        raise TableError(f"{table} row {k!r}: base_tick must be an int >= 0, got {bt!r}")
    kind = row["kind"]
    if not isinstance(kind, str) or not kind:
        raise TableError(f"{table} row {k!r}: kind must be a non-empty str, got {kind!r}")
    c = row["confidence"]
    if isinstance(c, bool) or not (isinstance(c, Mapping) or isinstance(c, (int, float))):
        raise TableError(f"{table} row {k!r}: confidence must be a number or a mapping, got {c!r}")
    if isinstance(c, float) and not math.isfinite(c):
        raise TableError(f"{table} row {k!r}: confidence {c!r} is not finite")


# ------------------------------------------------------------------------------------------------------------------
# the snapshot
# ------------------------------------------------------------------------------------------------------------------

def _rank_key(row: Row, fld: str, desc: bool) -> tuple:
    """Rank value first (missing / non-numeric last), then the key's repr: the order never depends on the order
    in which the labs' forks finished."""
    v = row.get(fld)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not math.isfinite(v)):
        return (1, 0.0, repr(row["key"]))
    return (0, -float(v) if desc else float(v), repr(row["key"]))


@dataclass(frozen=True)
class TableSet:
    """One immutable snapshot of the tables (module docstring). ``eco`` = (ours, his) EcoRows or None; ``rush`` /
    ``threat`` / ``answer`` = tuples of :class:`Row`; ``table_versions`` = per table ("eco", "meta" and
    :data:`TABLES`) the snapshot version that last changed it; ``published_tick`` = the root tick at publication."""

    version: int = 0
    published_tick: int | None = None
    eco: tuple[Any, Any] = (None, None)
    rush: tuple[Row, ...] = ()
    threat: tuple[Row, ...] = ()
    answer: tuple[Row, ...] = ()
    meta: Row = field(default_factory=Row)
    table_versions: Row = field(default_factory=lambda: Row({t: 0 for t in ("eco", "meta") + TABLES}))
    schema: str = SCHEMA
    _index: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def rows(self, table: str) -> tuple[Row, ...]:
        if table not in TABLES:
            raise TableError(f"unknown table {table!r}")
        return getattr(self, table)

    def row(self, table: str, key: Any) -> Row | None:
        """The row of ``table`` with ``key`` (None: not computed)."""
        idx = self._index.get(table)
        if idx is None:
            idx = {r["key"]: r for r in self.rows(table)}
            self._index[table] = idx  # a cache of an immutable tuple: safe to build from any thread
        return idx.get(freeze(key))

    @property
    def ours(self) -> Any:
        return self.eco[0]

    @property
    def his(self) -> Any:
        return self.eco[1]

    def ranked(self, table: str, rank_fields: Mapping[str, tuple[str, bool]] | None = None) -> list[Row]:
        """The rows of ``table`` by its rank field (module docstring)."""
        fld, desc = (rank_fields or RANK_FIELDS).get(table, ("rank", True))
        return sorted(self.rows(table), key=lambda r: _rank_key(r, fld, desc))

    def top(self, n: int = 20, rank_fields: Mapping[str, tuple[str, bool]] | None = None) -> dict[str, Any]:
        """The decision record's summary: versions, both ECO rows, per table its row count and its ``n`` best rows
        (plain dicts, JSON-safe)."""
        out: dict[str, Any] = {
            "schema": self.schema, "version": int(self.version), "published_tick": self.published_tick,
            "table_versions": thaw(self.table_versions),
            "eco": {"ours": thaw(self.eco[0], json_safe=True), "his": thaw(self.eco[1], json_safe=True)},
            "counts": {t: len(self.rows(t)) for t in TABLES},
            "meta": thaw(self.meta, json_safe=True),
        }
        for t in TABLES:
            out[t] = [thaw(r, json_safe=True) for r in self.ranked(t, rank_fields)[:max(0, int(n))]]
        return out

    def to_dict(self) -> dict[str, Any]:
        """The whole snapshot, JSON-safe (:meth:`from_dict` reads it back)."""
        d: dict[str, Any] = {
            "schema": self.schema, "version": int(self.version), "published_tick": self.published_tick,
            "table_versions": thaw(self.table_versions),
            "eco": {"ours": thaw(self.eco[0], json_safe=True), "his": thaw(self.eco[1], json_safe=True)},
            "meta": thaw(self.meta, json_safe=True),
        }
        for t in TABLES:
            d[t] = [thaw(r, json_safe=True) for r in self.rows(t)]
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "TableSet":
        if d.get("schema") != SCHEMA:
            raise TableError(f"schema {d.get('schema')!r} is not {SCHEMA!r}")
        eco = d.get("eco") or {}
        pair = tuple(_eco_from(eco.get(s)) for s in ("ours", "his"))
        tabs: dict[str, tuple[Row, ...]] = {}
        for t in TABLES:
            rows = []
            for r in d.get(t) or ():
                validate_row(t, r)
                rows.append(Row(r))
            tabs[t] = tuple(rows)
        pt = d.get("published_tick")
        return cls(version=int(d.get("version", 0)), published_tick=None if pt is None else int(pt),
                   eco=pair, meta=Row(d.get("meta") or {}),  # type: ignore[arg-type]
                   table_versions=Row(d.get("table_versions") or {}), **tabs)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, allow_nan=False)

    @classmethod
    def from_json(cls, s: str) -> "TableSet":
        return cls.from_dict(json.loads(s))


def _eco_from(v: Any) -> Any:
    if v is None or not isinstance(v, Mapping):
        return v
    from bloonsim.economy.eco_table import EcoRow

    return EcoRow.from_dict(v)


# ------------------------------------------------------------------------------------------------------------------
# copy-on-write publication
# ------------------------------------------------------------------------------------------------------------------

class TableDraft:
    """The mutable view a :meth:`TableStore.publish` mutator edits; a table is copied on its first edit."""

    def __init__(self, base: TableSet) -> None:
        self.base = base
        self.eco: tuple[Any, Any] = base.eco
        self.published_tick: int | None = base.published_tick
        self.meta: dict[str, Any] = thaw(base.meta)
        self._tabs: dict[str, dict[Any, Row]] = {}

    def _tab(self, table: str) -> dict[Any, Row]:
        t = self._tabs.get(table)
        if t is None:
            t = self._tabs[table] = {r["key"]: r for r in self.base.rows(table)}
        return t

    def get(self, table: str, key: Any) -> Row | None:
        t = self._tabs.get(table)
        return t.get(freeze(key)) if t is not None else self.base.row(table, key)

    def keys(self, table: str) -> list[Any]:
        return list(self._tab(table)) if table in self._tabs else [r["key"] for r in self.base.rows(table)]

    def put(self, table: str, row: Mapping[str, Any]) -> Row:
        """Insert or replace (by ``key``, keeping its position) one row; checked and frozen."""
        validate_row(table, row)
        r = row if isinstance(row, Row) else Row(row)
        self._tab(table)[r["key"]] = r
        return r

    def put_many(self, table: str, rows: Iterable[Mapping[str, Any]]) -> None:
        for r in rows:
            self.put(table, r)

    def drop(self, table: str, key: Any) -> bool:
        return self._tab(table).pop(freeze(key), None) is not None

    def retain(self, table: str, keep: Callable[[Row], bool]) -> int:
        """Keep the rows of ``table`` for which ``keep(row)``; returns how many were dropped."""
        t = self._tab(table)
        gone = [k for k, r in t.items() if not keep(r)]
        for k in gone:
            del t[k]
        return len(gone)

    def clear(self, table: str) -> None:
        self._tab(table).clear()

    def build(self, version: int) -> TableSet:
        b = self.base
        tv = dict(thaw(b.table_versions))
        tabs: dict[str, tuple[Row, ...]] = {}
        for t in TABLES:
            cur = self._tabs.get(t)
            old = b.rows(t)
            if cur is None:
                tabs[t] = old
                continue
            new = tuple(cur.values())
            if len(new) == len(old) and all(x is y for x, y in zip(new, old)):
                tabs[t] = old
            else:
                tabs[t] = new
                tv[t] = int(version)
        eco = tuple(self.eco)
        if len(eco) != 2:
            raise TableError(f"eco must be (ours, his), got {len(eco)} entries")
        if eco[0] is not b.eco[0] or eco[1] is not b.eco[1]:
            tv["eco"] = int(version)
        else:
            eco = b.eco
        meta = Row(self.meta)
        if meta == b.meta:
            meta = b.meta
        else:
            tv["meta"] = int(version)
        pt = self.published_tick
        return TableSet(version=int(version), published_tick=None if pt is None else int(pt), eco=eco,  # type: ignore
                        meta=meta, table_versions=Row(tv), **tabs)


class TableStore:
    """The current :class:`TableSet` and its copy-on-write publication (module docstring). ``rank_fields``: per
    table (field, descending) for :meth:`top` (default :data:`RANK_FIELDS`)."""

    def __init__(self, initial: TableSet | None = None, *,
                 rank_fields: Mapping[str, tuple[str, bool]] | None = None) -> None:
        self._cur = initial if initial is not None else TableSet()
        self._lock = threading.Lock()
        self.rank_fields = dict(RANK_FIELDS)
        self.rank_fields.update(rank_fields or {})
        self.publishes = 0

    def latest(self) -> TableSet:
        """The current snapshot (a reference; never changes)."""
        return self._cur

    def publish(self, mutator: Callable[[TableDraft], Any] | None = None, *, tick: int | None = None) -> TableSet:
        """Build the next snapshot: ``mutator(draft)`` edits a copy-on-write draft of the current one (``tick``: its
        ``published_tick``); the result replaces the current snapshot in one assignment. A mutator that raises
        publishes nothing. Not re-entrant (a mutator must not publish)."""
        with self._lock:
            d = TableDraft(self._cur)
            if tick is not None:
                d.published_tick = int(tick)
            if mutator is not None:
                mutator(d)
            new = d.build(self._cur.version + 1)
            self._cur = new
            self.publishes += 1
            return new

    def top(self, n: int = 20) -> dict[str, Any]:
        """:meth:`TableSet.top` of the latest snapshot with this store's rank fields."""
        return self._cur.top(n, self.rank_fields)

    def dump(self, path: str | Path) -> None:
        Path(path).write_text(self._cur.to_json())

    @classmethod
    def load(cls, path: str | Path, **kw: Any) -> "TableStore":
        return cls(TableSet.from_json(Path(path).read_text()), **kw)


__all__ = ["COMMON_FIELDS", "RANK_FIELDS", "Row", "SCHEMA", "TABLES", "TableDraft", "TableError", "TableSet",
           "TableStore", "freeze", "thaw", "validate_row"]
