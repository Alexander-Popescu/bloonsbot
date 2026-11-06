"""The per-decision log row of the search (docs/SPEC.md §2.5): schema ``search/1``, one JSON row per decision into the
player's decision log sink (``dec.jsonl.gz``), plus the ``search:`` human lines for the loop's echo."""

from __future__ import annotations

from typing import Any

SCHEMA = "search/1"


def _r(x: Any, n: int = 4) -> Any:
    try:
        return round(float(x), n)
    except (TypeError, ValueError):
        return None


def _branch_row(o: Any) -> dict:
    b = o.branch
    return {"key": b.key, "weight": _r(b.weight), "latency": int(b.latency_ticks),
            "lives_ours": None if o.ours is None else int(o.ours.lives),
            "lives_his": None if o.his is None else int(o.his.lives),
            "leak_tick": o.leak_tick, "error": o.error or ""}


def _cand_row(e: Any) -> dict:
    c, v = e.candidate, e.verdict
    return {"id": c.id, "kind": c.kind, "choice": c.choice, "cost": _r(c.cost, 1), "sales": _r(c.sales, 1),
            "p1_ok": bool(e.p1_ok), "p1_margin": _r(e.p1_margin, 2), "p3_ok": bool(e.p3_ok),
            "p_kill_min": _r(v.p_kill_min), "p_kill_ev": _r(v.p_kill_ev), "p_over_tol": _r(v.p_over_tol),
            "p_death": _r(getattr(v, "p_death", None)),
            "p_death_future": _r(getattr(v, "p_death_future", None)),
            "p1_rushes": [[k, _r(p), _r(pd)] for k, p, pd in getattr(v, "p1_rows", ())][:3],
            **({"p_kill": _r(v.p_kill_ev), "all_kill": bool(getattr(v, "all_kill", False)),
                "ev": _r(getattr(v, "ev", 0.0)), "forced_spend": _r(getattr(v, "forced_spend", 0.0), 1),
                "forced_sales": _r(getattr(v, "forced_sales", 0.0), 1),
                "eco_penalty": _r(getattr(v, "eco_penalty", 0.0), 1),
                "gross_spend": _r(getattr(v, "gross_spend", 0.0), 1)} if c.kind == "attack" else {}),
            "leak_p50": _r(v.leak_p50, 2), "leak_p90": _r(v.leak_p90, 2), "V": _r(e.V), "score": _r(e.score),
            "components": e.components.as_dict(), "branches": [_branch_row(o) for o in e.outcomes],
            "flags": list(e.flags), "cached": bool(e.cached), "prior": _r(c.prior), "origin": c.origin,
            "note": c.note}


def record(d: Any, ctx: Any, belief: Any, *, mix: dict | None = None, seq: int = 0) -> dict:
    """One ``search/1`` row of decision ``d``."""
    me = int(ctx.me)
    try:
        lives = [int(ctx.state.players[me].lives), int(ctx.state.players[1 - me].lives)]
    except (AttributeError, IndexError):
        lives = [None, None]
    tx = getattr(d.transaction, "id", None) if d.transaction is not None else None
    return {"type": "search", "schema": SCHEMA, "tick": int(d.tick), "round": int(d.round), "seq": int(seq),
            "cash": _r(ctx.cash, 1), "free": _r(ctx.free, 1), "income": _r(ctx.income, 1), "lives": lives,
            "belief": d.belief_row, "candidates": [_cand_row(e) for e in d.evaluations],
            "chosen": None if d.chosen is None else d.chosen.candidate.id, "how": d.how, "lethal": bool(d.lethal),
            "refusals": [{"rule": r.rule, "id": r.candidate_id, "line": r.line} for r in d.refusals],
            "mix": dict(mix or {}), "horizon": int(d.horizon), "forks": int(d.forks), "wall_s": _r(d.wall_s, 3),
            "token": d.token, "transaction": tx, "notes": list(getattr(ctx, "notes", ()) or ())[-20:],
            "p1": dict(getattr(ctx, "cache", {}).get("p1_info") or {})}


def _money(v: float) -> str:
    return f"${float(v):,.0f}"


def lines(d: Any) -> tuple[str, ...]:
    """The human lines: the count, one per candidate, the refusals, the choice."""
    out = [f"search: {len(d.evaluations)} candidates, {int(d.forks)} forks {float(d.wall_s) * 1000:.0f} ms"]
    for e in d.evaluations:
        c, v = e.candidate, e.verdict
        pd = float(getattr(v, "p_death", 0.0))
        p1 = f"ok(pd {pd:.3f})" if e.p1_ok else f"FAIL(pd {pd:.3f})"
        p3 = (f" p3 pk {v.p_kill_ev:.2f} all {'y' if getattr(v, 'all_kill', False) else 'n'} ev "
              f"{float(getattr(v, 'ev', 0.0)):.3f} forced {_money(getattr(v, 'forced_spend', 0.0))}"
              if c.kind == "attack" else "")
        fl = f" [{','.join(e.flags)}]" if e.flags else ""
        out.append(f"search: cand {c.id} {_money(c.cost)} p1 {p1}{p3} V {e.V:.3f} score {e.score:.3f}{fl}")
    out += [r.line for r in d.refusals]
    ch = "none" if d.chosen is None else d.chosen.candidate.id
    out.append(f"search: chose {ch} ({d.how})")
    return tuple(out)


__all__ = ["SCHEMA", "lines", "record"]
