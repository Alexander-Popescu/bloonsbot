"""[archived 2026-11-07, last ran in bbeff39a] ``prolines evaluate``: the planner-backed evaluation of the stored pro
lines, cut out of ``bloonsim/decision/prolines.py`` with the planner (``decision/planner.py``) it calls.

Revive: put this file back as the evaluation section of ``bloonsim/decision/prolines.py`` (it sat between ``report``
and the full-recorded-lines section; ``_eval_config`` / ``_main_evaluate`` next to ``_main_income_curve``; the
``evaluate`` sub-parser below in ``prolines._main``, with ``_main(argv, *, evaluate=None)`` passing ``evaluate`` to
``_main_evaluate``), restore ``bloonsim/decision/planner.py`` from ``archive/eval_harness/bloonsim/decision/``, and the
tests from ``archive/eval_harness/tests/decision/test_prolines.py``.

Evaluation (2026-10-31, the planner owner's step of section 3.4; **retired 2026-11-01 with ROADMAP B10**, the code
kept): ``python -m bloonsim.decision.prolines evaluate
[--plans-dir DIR] [--maps a,b] [--pool-only | --no-pool] [--pool-map park] [--min-members N] [--workers 8]
[--batch 8] [--limit N] [--dry] [--report PATH] [EvalConfig flags]`` runs ``planner.evaluate_lines`` on every pro
line (``<map>/<key>.json`` on its map, ``_pool/<key>.json`` on ``--pool-map``) and writes back the same file with
``meta.eval = {start, best}`` (both the line's own evaluation: there is no search; ``meta.eval_note``),
``meta.eval_config`` and, for a pool line, ``meta.eval_map``: what ``test_planner.test_stored_lines_record_the_
default_budget[plans/pro]`` and the slow regression gate read. A line whose evaluation raises ``PlanError`` is left
unchanged and reported as failed.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from bloonsim.decision.lines import Line, save_line
from bloonsim.decision.prolines import POOL, PRO_DIR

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


def add_evaluate_parser(sub: Any) -> None:
    """The ``evaluate`` sub-parser as it stood in ``prolines._main`` (``sub`` = its ``add_subparsers``)."""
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


def _main(argv: Sequence[str] | None = None, *, evaluate: Callable[..., Any] | None = None) -> int:
    """``evaluate``: the ``evaluate_lines`` stand-in of the ``evaluate`` command (tests); None = the real one."""
    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.prolines")
    sub = ap.add_subparsers(dest="cmd", required=True)
    add_evaluate_parser(sub)
    return _main_evaluate(ap.parse_args(argv), evaluate)
