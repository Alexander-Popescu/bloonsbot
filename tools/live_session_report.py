"""The timing report of live sessions (docs/live/ACCOUNT_SAFETY_2026-11-01.md §2.4 "Timing the bot would show", §4.6
"What to log so a flag can be explained afterwards"; docs/io/LIVE_CALIBRATION.md §7b "Session log and timing report").

    python tools/live_session_report.py <summary.json | log dir> [--md out.md] [--human-reactions F]
        [--human-timing F] [--no-classes]

Input: a summary written by ``python -m bloonsim.live.run`` (its ``session`` block names the session id and the log
paths; a path that does not exist is looked up by its file name next to the summary), or a directory: every
``*.json`` summary in it with a ``session`` block, else its ``*.jsonl[.gz]`` logs grouped by the ``session`` field of
their rows (the decision log's: its ``header`` record).

Per session (markdown to stdout, ``--md`` also writes it): the session block, the actions by kind, and the
distributions (n, p10 / p50 / p90, nearest rank as ``humanreact.HumanReactionModel.delay``) of

* **reaction delay**: per rush the bot saw (the decision log's rush-event records, one per cluster = ``first_tick``),
  the ticks from the rush's first spawn to the bot's first *spending* action (``humanreact.SPEND_TYPES``; an
  ``ActivatePower`` only of a Tower / Track power) inside the window up to ``RUSH_WINDOW_TICKS`` after the cluster's
  last wave; the action's time is its decision tick plus the frame-to-first-input lag of its actuation row. The pro
  numbers are ``human_reactions.json`` (same definition, measured from the first spawn): pooled, and per threat class
  when the game data is there to classify the bot's rush (``humanreact.threat_class``);
* **action gap**: seconds between the first inputs of consecutive actions (rows that sent input: no plan error, no
  game refusal, not refused by a disarmed actuator);
* **hold**: the actuation rows' ``hold_ms`` / ``hold_s`` when the backend reports them, else "not logged";

next to each the pro numbers of ``human_timing.json`` when that file exists (read defensively: any block whose key
path names ``gap`` / ``hold`` / ``react`` and carries ``p10`` / ``p50`` / ``p90`` or samples; the unit from its
``unit`` / ``units`` key or the key's suffix, else not compared). Every bot quantile below the pro p10 is flagged.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TICKS_PER_S = 60.0
QS = (0.1, 0.5, 0.9)
HUMAN_TIMING = ROOT / "bloonsim" / "decision" / "human_timing.json"
DEFENSIVE_POWER_PREFIXES = ("TowerPower_", "TrackPower_")


# ------------------------------------------------------------------------------------------------------------------
# numbers
# ------------------------------------------------------------------------------------------------------------------
def quantile(xs: Sequence[float], q: float) -> float | None:
    """Nearest rank (``HumanReactionModel.delay``'s rule); None without samples."""
    s = sorted(float(x) for x in xs)
    if not s:
        return None
    return s[min(len(s) - 1, max(0, int(math.ceil(float(q) * len(s))) - 1))]


def dist(xs: Iterable[float]) -> dict[str, Any]:
    v = [float(x) for x in xs if x is not None]
    return {"n": len(v), **{f"p{int(q * 100)}": quantile(v, q) for q in QS}}


# ------------------------------------------------------------------------------------------------------------------
# reading
# ------------------------------------------------------------------------------------------------------------------
def read_jsonl(path: str | Path | None) -> list[dict[str, Any]]:
    if not path or not Path(path).is_file():
        return []
    p = Path(path)
    opener: Any = gzip.open if p.suffix == ".gz" else open
    out = []
    with opener(p, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue  # a line cut by a killed run
    return out


def _resolve(p: Any, base: Path) -> Path | None:
    if not p:
        return None
    q = Path(str(p))
    if q.is_file():
        return q
    for cand in (base / q, base / q.name):
        if cand.is_file():
            return cand
    return None


def _log_kind(rows: list[dict[str, Any]]) -> str | None:
    if not rows:
        return None
    r = rows[0]
    if "type" in r:
        return "decision"
    if "t_first_input" in r:
        return "actuation"
    if "seq" in r and "kind" in r:
        return "latency"
    return None


def _row_session(kind: str, rows: list[dict[str, Any]]) -> str | None:
    if kind == "decision":
        h = next((r for r in rows if r.get("type") == "header"), {})
        return h.get("session")
    return rows[0].get("session")


def load_sessions(target: str | Path) -> list[dict[str, Any]]:
    """``[{"id", "block", "latency", "decision", "actuation", "paths"}]`` of a summary file or a directory."""
    p = Path(target)
    summaries: list[tuple[dict[str, Any], Path]] = []
    if p.is_file():
        summaries.append((json.loads(p.read_text(encoding="utf-8")), p.parent))
    elif p.is_dir():
        for f in sorted(p.glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(d, dict) and ("session" in d or "matches" in d):
                summaries.append((d, f.parent))
    else:
        raise FileNotFoundError(str(p))
    out = []
    for s, base in summaries:
        for m in (s.get("matches") or []) if "matches" in s else [s]:
            block = m.get("session") if isinstance(m.get("session"), dict) else {"id": m.get("session")}
            logs = block.get("logs") or {}
            paths = {k: _resolve(logs.get(k), base) for k in ("latency", "decision", "actuation")}
            out.append({"id": block.get("id"), "block": block, "summary": m,
                        **{k: read_jsonl(v) for k, v in paths.items()},
                        "paths": {k: None if v is None else str(v) for k, v in paths.items()}})
    if out or not p.is_dir():
        return out
    # a directory of logs without a summary: group them by the session id their rows carry
    groups: dict[Any, dict[str, Any]] = {}
    for f in sorted(list(p.glob("*.jsonl")) + list(p.glob("*.jsonl.gz"))):
        rows = read_jsonl(f)
        kind = _log_kind(rows)
        if kind is None:
            continue
        sid = _row_session(kind, rows)
        g = groups.setdefault(sid, {"id": sid, "block": {"id": sid}, "summary": None, "latency": [], "decision": [],
                                    "actuation": [], "paths": {}})
        g[kind] = rows
        g["paths"][kind] = str(f)
    return list(groups.values())


# ------------------------------------------------------------------------------------------------------------------
# the bot's numbers
# ------------------------------------------------------------------------------------------------------------------
def rushes(decision: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rush clusters the bot saw: the summary record's ``rush_events`` (else the decision records' ``events``),
    one per ``first_tick``: first seen tick, last wave tick, the largest record's waves."""
    summ = next((r for r in decision if r.get("type") == "summary"), None)
    evs = list(summ.get("rush_events") or ()) if summ is not None else []
    if not evs:
        evs = [e for r in decision if r.get("type") == "decision" for e in (r.get("events") or ())]
    by: dict[int, dict[str, Any]] = {}
    for e in evs:
        if e.get("first_tick") is None:
            continue
        ft = int(e["first_tick"])
        c = by.setdefault(ft, {"first_tick": ft, "seen_tick": int(e.get("tick", ft)), "last_wave_tick": ft,
                               "waves": [], "cost": 0.0})
        c["seen_tick"] = min(c["seen_tick"], int(e.get("tick", ft)))
        c["last_wave_tick"] = max(c["last_wave_tick"], int(e.get("wave_tick", ft) or ft))
        if float(e.get("cost") or 0.0) >= c["cost"]:
            c["cost"] = float(e.get("cost") or 0.0)
            c["waves"] = list(e.get("waves") or ())
    return [by[k] for k in sorted(by)]


def sent(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Actuation rows of actions that went to the backend (no plan error, no game refusal, not refused)."""
    return [r for r in rows if r.get("seq") is not None and not r.get("plan_error") and not r.get("rejected")]


def _spend(r: dict[str, Any]) -> bool:
    from bloonsim.decision.humanreact import SPEND_TYPES

    if r.get("kind") not in SPEND_TYPES:
        return False
    return r["kind"] != "ActivatePower" or any(p in str(r.get("action", "")) for p in DEFENSIVE_POWER_PREFIXES)


def action_tick(r: dict[str, Any]) -> float:
    """The decision tick plus the frame-to-first-input lag (ticks)."""
    lag = 0.0
    if r.get("t_first_input") is not None and r.get("t_frame_source") is not None:
        lag = max(0.0, (float(r["t_first_input"]) - float(r["t_frame_source"])) * TICKS_PER_S)
    return float(r["tick"]) + lag


def reaction_delays(decision: Sequence[dict[str, Any]], actuation: Sequence[dict[str, Any]], gd: Any = None
                    ) -> list[dict[str, Any]]:
    """Per rush: ``first_tick``, ``class`` (None without ``gd``), ``delay`` (ticks; None: no spend in the window)."""
    from bloonsim.trace.dataset_tables import RUSH_WINDOW_TICKS

    spends = sorted(action_tick(r) for r in sent(actuation) if _spend(r) and r.get("tick") is not None)
    out = []
    for c in rushes(decision):
        t0, t1 = c["first_tick"], c["last_wave_tick"] + RUSH_WINDOW_TICKS
        first = next((t for t in spends if t0 <= t <= t1), None)
        cls = None
        if gd is not None and c["waves"]:
            try:
                from bloonsim.decision.humanreact import threat_class

                cls = threat_class(c["waves"], gd)
            except Exception:  # noqa: BLE001 - an unknown bloonset: pooled only
                cls = None
        out.append({**c, "class": cls, "delay": None if first is None else round(first - t0, 3)})
    return out


def action_gaps(actuation: Sequence[dict[str, Any]]) -> list[float]:
    ts = sorted(float(r["t_first_input"] if r.get("t_first_input") is not None else r["t_submit"])
                for r in sent(actuation) if r.get("t_first_input") is not None or r.get("t_submit") is not None)
    return [round(b - a, 6) for a, b in zip(ts, ts[1:])]


def holds(actuation: Sequence[dict[str, Any]]) -> list[float] | None:
    """Hold times (s) when the rows carry them (``hold_ms`` / ``hold_s``, a number or a list), else None."""
    out: list[float] = []
    seen = False
    for r in actuation:
        for key, scale in (("hold_ms", 0.001), ("hold_s", 1.0)):
            v = r.get(key)
            if v is None:
                continue
            seen = True
            out += [float(x) * scale for x in (v if isinstance(v, list) else [v])]
    return out if seen else None


# ------------------------------------------------------------------------------------------------------------------
# the pro numbers
# ------------------------------------------------------------------------------------------------------------------
_UNITS = {"s": 1.0, "sec": 1.0, "seconds": 1.0, "ms": 0.001, "milliseconds": 0.001, "ticks": 1 / TICKS_PER_S,
          "tick": 1 / TICKS_PER_S}


def _unit_scale(path: str, d: dict[str, Any], meta: dict[str, Any]) -> float | None:
    u = d.get("unit") or d.get("units")
    if isinstance(u, str) and u.lower() in _UNITS:
        return _UNITS[u.lower()]
    last = path.rsplit(".", 1)[-1].lower()
    for suf, sc in (("_ms", 0.001), ("_ticks", 1 / TICKS_PER_S), ("_s", 1.0)):
        if last.endswith(suf):
            return sc
    mu = meta.get("unit") or meta.get("units")
    if isinstance(mu, str) and mu.lower() in _UNITS:
        return _UNITS[mu.lower()]
    return None


def timing_refs(data: Any) -> dict[str, dict[str, Any]]:
    """From ``human_timing.json``: per metric (``gap``, ``hold``, ``reaction``) the pooled-looking block with
    quantiles: ``{"path", "n", "p10", "p50", "p90"}`` in seconds (``scale`` None: unit unknown, values raw)."""
    meta = data.get("meta") if isinstance(data, dict) and isinstance(data.get("meta"), dict) else {}
    found: dict[str, list[dict[str, Any]]] = {}

    def walk(o: Any, path: str) -> None:
        if not isinstance(o, dict) or path == "meta":
            return
        samples = next((o[k] for k in ("samples", "delay_samples") if isinstance(o.get(k), list)), None)
        if all(f"p{int(q * 100)}" in o for q in QS) or samples:
            low = path.lower()
            metric = "gap" if "gap" in low else "hold" if "hold" in low else "reaction" if "react" in low else None
            if metric is not None:
                sc = _unit_scale(path, o, meta)
                vals = {f"p{int(q * 100)}": (o.get(f"p{int(q * 100)}") if samples is None else quantile(samples, q))
                        for q in QS}
                found.setdefault(metric, []).append({
                    "path": path, "scale": sc, "n": o.get("n", len(samples) if samples else None),
                    **{k: (None if v is None else float(v) * (sc if sc is not None else 1.0)) for k, v in vals.items()}})
            return
        for k, v in o.items():
            walk(v, f"{path}.{k}" if path else str(k))

    walk(data, "")
    out = {}
    for metric, cands in found.items():
        pooled = [c for c in cands if any(w in c["path"].lower() for w in ("all", "pooled", "*"))]
        out[metric] = min(pooled or cands, key=lambda c: (len(c["path"].split(".")), c["path"]))
    return out


def load_human_timing(path: str | Path | None) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    p = Path(path) if path is not None else HUMAN_TIMING
    if not p.is_file():
        return {}, None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, None
    meta = data.get("meta") if isinstance(data, dict) else None
    return timing_refs(data), meta if isinstance(meta, dict) else None


def pro_reaction(model: Any, cls: str | None) -> dict[str, Any]:
    """The pro first-spend delay (ticks) of ``cls`` (None: pooled; a class under ``min_n`` backs off to pooled)."""
    row = model.row(cls)
    return {"n": int(row.get("n", 0)), "class": "pooled" if row is model.data["all"] else cls,
            **{f"p{int(q * 100)}": float(model.delay(cls, q)) for q in QS}}


# ------------------------------------------------------------------------------------------------------------------
# the report
# ------------------------------------------------------------------------------------------------------------------
def _line(metric: str, unit: str, bot: dict[str, Any], pro: dict[str, Any] | None, pro_src: str) -> dict[str, Any]:
    flags = []
    p10 = None if pro is None else pro.get("p10")
    comparable = pro is not None and pro.get("scale", 1.0) is not None and p10 is not None
    if comparable:
        flags = [k for k in ("p10", "p50", "p90") if bot.get(k) is not None and bot[k] < p10]
    return {"metric": metric, "unit": unit, "bot": bot, "pro": pro, "pro_src": pro_src, "comparable": comparable,
            "below_pro_p10": flags}


def session_report(sess: dict[str, Any], model: Any, timing: dict[str, dict[str, Any]], gd: Any = None
                   ) -> dict[str, Any]:
    act = sess["actuation"]
    by_kind: dict[str, dict[str, int]] = {}
    sent_ids = {id(r) for r in sent(act)}
    for r in act:
        k = by_kind.setdefault(str(r.get("kind")), {"rows": 0, "sent": 0})
        k["rows"] += 1
        k["sent"] += int(id(r) in sent_ids)
    lines = []
    rx = reaction_delays(sess["decision"], act, gd)
    d_all = [r["delay"] for r in rx if r["delay"] is not None]
    lines.append(_line("reaction delay (all rushes)", "ticks", dist(d_all), pro_reaction(model, None),
                       "human_reactions.json pooled"))
    for cls in sorted({r["class"] for r in rx if r["class"] is not None}):
        pr = pro_reaction(model, cls)
        lines.append(_line(f"reaction delay ({cls})", "ticks",
                           dist(r["delay"] for r in rx if r["class"] == cls and r["delay"] is not None), pr,
                           f"human_reactions.json {pr['class']}"))
    t = timing.get("reaction")
    if t is not None:
        lines.append(_line("reaction delay (all rushes)", "s", dist(x / TICKS_PER_S for x in d_all), t,
                           f"human_timing.json {t['path']}"))
    gaps = action_gaps(act)
    t = timing.get("gap")
    lines.append(_line("action gap", "s", dist(gaps), t, f"human_timing.json {t['path']}" if t else "no pro data"))
    h = holds(act)
    t = timing.get("hold")
    if h is None:
        lines.append({"metric": "hold", "unit": "s", "bot": None, "pro": t, "comparable": False, "below_pro_p10": [],
                      "pro_src": f"human_timing.json {t['path']}" if t else "no pro data", "not_logged": True})
    else:
        lines.append(_line("hold", "s", dist(h), t, f"human_timing.json {t['path']}" if t else "no pro data"))
    ts = [float(r["t_first_input"]) for r in sent(act) if r.get("t_first_input") is not None]
    span = (max(ts) - min(ts)) if len(ts) > 1 else 0.0
    return {"id": sess.get("id"), "block": sess.get("block") or {}, "paths": sess.get("paths") or {},
            "by_kind": by_kind, "actions": len(act), "sent": len(sent_ids), "rushes": rx,
            "no_spend_rushes": sum(1 for r in rx if r["delay"] is None),
            "actions_per_min": round(60.0 * (len(ts) - 1) / span, 2) if span > 0 else None, "lines": lines,
            "flags": [f"{ln['metric']} {q}" for ln in lines for q in ln["below_pro_p10"]]}


def _f(v: Any, unit: str = "") -> str:
    if v is None:
        return "-"
    if unit == "ticks":
        return f"{v:.0f} ({v / TICKS_PER_S:.2f} s)"
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def markdown(reports: Sequence[dict[str, Any]], *, timing_meta: dict[str, Any] | None = None) -> str:
    out = ["# Live session timing report", ""]
    if timing_meta is not None:
        out += [f"human_timing.json meta: `{json.dumps(timing_meta, default=str)[:400]}`", ""]
    else:
        out += ["human_timing.json: not present (gaps and holds have no pro numbers)", ""]
    for rep in reports:
        b = rep["block"]
        out += [f"## Session `{rep['id']}`", ""]
        keys = ("cmd", "map", "mode", "live_online", "slot", "replay_id", "start_utc", "end_utc", "stop", "mode_file")
        out += [" | ".join(f"{k}: {b.get(k)}" for k in keys if k in b) or "(no summary)", ""]
        rl = b.get("recorder_log")
        if rl:
            out += [f"recorder log: `{rl.get('path')}` bytes {rl.get('size_at_start')}..{rl.get('size_at_end')}", ""]
        out += ["logs: " + ", ".join(f"{k} `{v}`" for k, v in rep["paths"].items()), ""]
        out += ["| kind | rows | sent |", "|---|---|---|"]
        out += [f"| {k} | {v['rows']} | {v['sent']} |" for k, v in sorted(rep["by_kind"].items())]
        out += [f"| all | {rep['actions']} | {rep['sent']} |", ""]
        out += [f"rushes seen: {len(rep['rushes'])} ({rep['no_spend_rushes']} without a spend in the window); "
                f"actions per minute: {rep['actions_per_min'] if rep['actions_per_min'] is not None else '-'}", ""]
        out += ["| metric | unit | n | p10 | p50 | p90 | pro n | pro p10 | pro p50 | pro p90 | pro source | flag |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for ln in rep["lines"]:
            u, bot, pro = ln["unit"], ln["bot"], ln["pro"] or {}
            if ln.get("not_logged"):
                cells = ["not logged", "-", "-", "-"]
            else:
                cells = [str(bot["n"])] + [_f(bot[k], u) for k in ("p10", "p50", "p90")]
            pcells = [str(pro.get("n") if pro.get("n") is not None else "-")] + [_f(pro.get(k), u)
                                                                                 for k in ("p10", "p50", "p90")]
            note = ln["pro_src"] + ("" if ln["comparable"] or not ln["pro"] else " (unit unknown: not compared)")
            flag = ("**below pro p10: " + ", ".join(ln["below_pro_p10"]) + "**") if ln["below_pro_p10"] else ""
            out.append(f"| {ln['metric']} | {u} | " + " | ".join(cells + pcells) + f" | {note} | {flag} |")
        out += ["", "flags: " + ("; ".join(rep["flags"]) if rep["flags"] else "none"), ""]
    return "\n".join(out) + "\n"


def _game_data() -> Any:
    try:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.data.locate import try_find_game_data_root

        root = try_find_game_data_root()
        return load_game_data(root) if root is not None else None
    except Exception:  # noqa: BLE001 - classes are optional
        return None


def main(argv: Sequence[str] | None = None, *, gd: Any = ..., out: Any = print) -> int:
    ap = argparse.ArgumentParser(description="per-session action counts and timing vs the pro numbers")
    ap.add_argument("target", help="a run.py summary JSON or a directory of summaries / logs")
    ap.add_argument("--md", default=None, help="also write the markdown here")
    ap.add_argument("--human-reactions", default=None, help="default bloonsim/decision/human_reactions.json")
    ap.add_argument("--human-timing", default=None, help="default bloonsim/decision/human_timing.json (optional)")
    ap.add_argument("--no-classes", action="store_true", help="pooled reaction only (no game data load)")
    a = ap.parse_args(argv)
    from bloonsim.decision.humanreact import load_model

    model = load_model(a.human_reactions)
    timing, meta = load_human_timing(a.human_timing)
    if gd is ...:
        gd = None if a.no_classes else _game_data()
    sessions = load_sessions(a.target)
    if not sessions:
        out(f"no session found in {a.target}")
        return 2
    text = markdown([session_report(s, model, timing, gd) for s in sessions], timing_meta=meta)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(text, encoding="utf-8")
    out(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
