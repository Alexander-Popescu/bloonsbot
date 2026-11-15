"""The decision record of the table core (``archive/docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.5): schema ``tables/1``,
one JSON row per decision, written through the decision log's sinks (``live.declog``: ``JsonlWriter`` / ``MemorySink``,
gzip when the path ends in ``.gz``, read back with ``iter_log``) beside the ``search/1`` rows of ``search.record``
(that schema unchanged; its rounding helper reused).

A row: ``type`` "tables", ``schema`` "tables/1", ``tick``, ``round``, ``seq``, ``cash``, ``income``, ``lives`` (ours,
his), ``belief`` (the belief's row at the tick), ``tables`` (``TableSet.top(n)``: the snapshot and per-table versions
read, both ECO rows, per table its row count and its ``n`` best rows, default 20), ``hold`` (the ANSWER table's hold
row, P1 of doing nothing, whatever its rank), ``decision``
(``Decision.to_dict()``, or None when the core had nothing to decide on), ``economy_moves`` (the moves offered, key,
cost, eco_gain, eco_value), ``timings`` (``refresh_wall_s``: state in -> the labs idle, ``decide_wall_s``, and the
runner's split) and ``lab`` (the runner's stats).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from bloonsim.search.record import _r

SCHEMA = "tables/1"
TYPE = "tables"
TOP_N = 20


def record(decision: Any, tables: Any, *, state: Any = None, me: int = 0, tick: int | None = None,
           belief: Any = None, economy_moves: Sequence[Any] = (), eco_row: Any = None,
           timings: Mapping[str, Any] | None = None, lab_stats: Mapping[str, Any] | None = None, seq: int = 0,
           top_n: int = TOP_N, rank_fields: Mapping[str, tuple[str, bool]] | None = None) -> dict[str, Any]:
    """One ``tables/1`` row (module docstring)."""
    from bloonsim.lab.store import thaw

    me = int(me)
    t = int(tick if tick is not None else (decision.tick if decision is not None else (tables.published_tick or 0)))
    lives: list[Any] = [None, None]
    cash = income = None
    rnd = None
    if state is not None:
        try:
            lives = [int(state.players[me].lives), int(state.players[1 - me].lives)]
            cash, income = float(state.players[me].cash), float(state.players[me].income)
            rnd = int(state.round.current)
        except (AttributeError, IndexError):
            pass
    if rnd is None and decision is not None:
        rnd = int(decision.round)
    brow = None
    if belief is not None:
        try:
            brow = belief.row(t)
        except Exception:  # noqa: BLE001 - a stand-in belief
            brow = None
    moves = []
    if economy_moves:
        from bloonsim.economy.moves import eco_value

        for m in economy_moves:
            try:
                v = _r(eco_value(m, eco_row), 2) if eco_row is not None else None
            except Exception:  # noqa: BLE001
                v = None
            moves.append({"key": m.key, "move": m.move, "cost": _r(m.cost, 1),
                          "eco_gain": {k: _r(x, 1) for k, x in m.eco_gain.items()}, "eco_value": v})
    hold = tables.row("answer", "hold")
    return {"type": TYPE, "schema": SCHEMA, "tick": t, "round": rnd, "seq": int(seq), "cash": _r(cash, 1),
            "income": _r(income, 1), "lives": lives, "belief": thaw(brow, json_safe=True),
            "tables": tables.top(int(top_n), rank_fields),
            "hold": None if hold is None else thaw(hold, json_safe=True),
            "decision": None if decision is None else decision.to_dict(), "economy_moves": moves,
            "timings": thaw(dict(timings or {}), json_safe=True), "lab": thaw(dict(lab_stats or {}), json_safe=True)}


def write(rows: Iterable[Mapping[str, Any]], path: str | Path, *, append: bool = False) -> int:
    """Write ``rows`` to ``path`` (``live.declog.JsonlWriter``: gzip for ``.gz``); returns the rows written."""
    from bloonsim.live.declog import JsonlWriter

    n = 0
    with JsonlWriter(path, append=append) as w:
        for r in rows:
            w.write(dict(r))
            n += 1
    return n


def read(path: str | Path) -> list[dict[str, Any]]:
    """The ``tables/1`` rows of a log file (``live.declog.iter_log``)."""
    from bloonsim.live.declog import iter_log

    return [r for r in iter_log(path) if r.get("type") == TYPE and r.get("schema") == SCHEMA]


def line(rec: Mapping[str, Any]) -> str:
    """One human line of a row: the decision, the hold's P1, the best rush and the top answers."""
    d = rec.get("decision") or {}
    tabs = rec.get("tables") or {}
    hold = rec.get("hold") or next((r for r in tabs.get("answer") or () if r.get("key") == "hold"), None)
    rush = (tabs.get("rush") or [None])[0]
    out = [f"tables t{rec.get('tick')} r{rec.get('round')}: {d.get('id', 'none')} ({d.get('how', '-')})"]
    if hold is not None:
        out.append(f"hold P(death) {hold.get('p_death_expected')}")
    if rush is not None:
        out.append(f"top rush {rush.get('key')} p_kill {rush.get('p_kill')} worst {rush.get('p_kill_worst')}")
    return "; ".join(out)


__all__ = ["SCHEMA", "TOP_N", "TYPE", "line", "read", "record", "write"]
