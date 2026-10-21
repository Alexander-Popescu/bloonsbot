"""The board analysis table of docs/backlog/FEATURE_QUEUE.md §3, rendered from a decision log (branch ``act-eval``;
``bloonsim/decision/declog.py``: a harness log of ``--log-dir`` or a live log of ``run_trace --decision-log``).

    python tools/analysis_table.py LOG [--format md|text|json] [--from-tick T] [--to-tick T] [--last N]
                                       [--every K] [--width W] [--out FILE]

One row per ``DecisionRecord`` (the decisions that thought, held or bought), built only from what the bot computed
(no simulation): the kill head (the latest kill think's answer with its age, the kill order / pending kill), the
threat head (the threat status, the armed set, the latest threat / event / survive think with its age), the cash
estimate (the opponent's cash interval, income and regime from the belief, or the visible cash; our cash and
income), the line step (what was bought: line steps, fixes, eco sends, reactions), the powers (uses left and the
cooldown), the spend decision and why (eco held and for what, the holds with amounts and deadlines, and the gate of
every emitted action: ``why <key> <- <gate kind>@<query id>=<verdict>``), the kill curve K(C) (per payout level the
plans judged and the first robust kill; the save-for-kill hold) and the fix need (the fix, its cost, the deadline,
held or buying, the failing plans). Every head carries the tick of the think it comes from, so stale analysis is
visible (``age`` in seconds). The row dict also carries ``candidates`` (the decision's candidate list in rank order,
``*`` = open, with each gate; in the ``json`` output, not a table column).

:func:`rows` builds the row dicts, :func:`render` formats them (``md`` = a markdown table, ``text`` = aligned
columns cut at ``width``, ``json`` = the rows). ``tests/decision/test_evaluate.py`` renders every fixture log.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TICKS_PER_S = 60
COLUMNS: tuple[tuple[str, str], ...] = (
    ("t", "t"), ("round", "r"), ("kill", "kill head"), ("threat", "threat head"), ("cash", "cash estimate"),
    ("line", "line step"), ("powers", "powers"), ("decision", "decision and why"), ("curve", "kill curve"),
    ("fix", "fix need"),
)
POWER_SHORT = {"TowerPower_Boost": "TB", "BloonPower_Boost": "BB", "TrackPower_RedHotSpikes": "RHS"}
HEAD_ROLES = {"kill": ("kill",), "threat": ("threat", "event", "survive"), "curve": ("curve",)}


def _s(tick: Any) -> str:
    return f"{int(tick) / TICKS_PER_S:.1f}s" if tick is not None else "-"


def _money(x: Any) -> str:
    return f"${float(x):.0f}" if x is not None else "$?"


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(0, n - 1)] + "~"


def _age(now: int, tick: int | None) -> str:
    return "" if tick is None or tick == now else f" (t{tick}, {(now - tick) / TICKS_PER_S:.1f}s ago)"


# ------------------------------------------------------------------------------------------------------------------
# the rows
# ------------------------------------------------------------------------------------------------------------------

def _kill(d: dict[str, Any], now: int, last: dict[str, Any]) -> str:
    st = d.get("status") or {}
    parts = []
    k = st.get("kill_order")
    if k:
        parts.append(f"order {k.get('label')} {_money(k.get('cost'))} issued {k.get('issued')} left {k.get('remaining')}"
                     + (" +boost" if k.get("boosted") else "") + f" until t{k.get('expires')}")
    kp = st.get("kill_pending")
    if kp:
        parts.append(f"pending {kp.get('key')} {_money(kp.get('cost'))} at payout t{kp.get('payout_tick')}")
    c = st.get("counter")
    if c:
        parts.append(f"counter {c.get('key')} {c.get('mode')}" + (" verified" if c.get("verified") else ""))
    th = last.get("kill")
    if th:
        parts.append(f"think: {th['answer']}{_age(now, th['tick'])}")
    if st.get("kill_hot"):
        parts.append("hot")
    return "; ".join(parts) or "-"


def _threat(d: dict[str, Any], now: int, last: dict[str, Any]) -> str:
    st = d.get("status") or {}
    parts = [f"{st.get('threat_status') or '?'}" + (" safe" if st.get("threat_safe") else "")]
    if st.get("armed") and st.get("armed") != "none":
        parts.append(f"armed {st['armed']}")
    if st.get("responding"):
        parts.append("responding")
    if int(st.get("danger_until", -1) or -1) > now:
        parts.append(f"danger until t{st['danger_until']}")
    th = last.get("threat")
    if th:
        parts.append(f"think: {th['answer']}{_age(now, th['tick'])}")
    return "; ".join(parts)


def _cash(d: dict[str, Any]) -> str:
    s = d.get("state") or {}
    them, me = s.get("them") or {}, s.get("me") or {}
    parts = []
    est = them.get("cash_est")
    if est:
        parts.append(f"them {_money(est.get('cash'))} [{_money(est.get('lo'))}, {_money(est.get('hi'))}] "
                     f"income {_money(est.get('income'))} {est.get('regime') or ''} ({est.get('source')})")
    elif them.get("cash") is not None:
        parts.append(f"them {_money(them.get('cash'))} income {_money(them.get('income'))} (visible)")
    else:
        parts.append("them ?")
    parts.append(f"us {_money(me.get('cash'))} income {_money(me.get('income'))} lives {me.get('lives')}"
                 + (f" pending {_money(me.get('pending_cost'))}" if me.get("pending_cost") else ""))
    return "; ".join(parts)


def _line(d: dict[str, Any]) -> str:
    sp = d.get("spend") or {}
    ch = d.get("choices") or {}
    parts = list(sp.get("bought") or [])
    if not parts:
        parts = [":".join(str(a) for a in e.get("actions") or []) + (f" {e.get('key')}" if e.get("kind") else "")
                 for e in ch.get("emitted") or []]
    s = d.get("state") or {}
    nri = s.get("next_round_in")
    tail = f" (next round in {nri:.0f}s)" if isinstance(nri, (int, float)) else ""
    return (", ".join(p for p in parts if p) or "-") + tail


def _powers(d: dict[str, Any]) -> str:
    pw = ((d.get("state") or {}).get("me") or {}).get("powers")
    if not pw:
        return "-"
    out = []
    for name, uses, ready in pw:
        tag = POWER_SHORT.get(str(name), str(name))
        out.append(f"{tag}{int(uses)}" + (f"({float(ready):.0f}s)" if ready and float(ready) > 0 else ""))
    return " ".join(out)


def _decision(d: dict[str, Any]) -> str:
    sp = d.get("spend") or {}
    ch = d.get("choices") or {}
    parts = []
    bought = sp.get("bought") or []
    if bought:
        parts.append("bought " + ", ".join(bought))
    eco = sp.get("eco_held") or ch.get("eco_held")
    if eco:
        parts.append(f"eco held: {eco}")
    for h in ch.get("holds") or []:
        parts.append(f"hold {h.get('reason')} {h.get('key') or h.get('source') or ''} "
                     f"{_money(h.get('amount')) if h.get('amount') is not None else ''}"
                     .rstrip() + (f" until t{h['until']}" if h.get("until") is not None else ""))
    held = [t for t in (sp.get("held") or ch.get("held") or []) if t]
    if held and not ch.get("holds"):
        parts.append("held " + "; ".join(held))
    if sp.get("threat"):
        parts.append(f"threat {sp['threat']}")
    em = ch.get("emitted") or []
    if not parts:
        parts.append("spent on " + ", ".join(e.get("key") or "?" for e in em) if em else "nothing to do")
    why = [f"{e.get('key')} <- {_gate(e.get('gate'))}" for e in em if e.get("gate")]
    if why:  # the "why" of every emitted action: the gate (the verdict that licensed it)
        parts.append("why " + ", ".join(why))
    return "; ".join(parts)


def _gate(g: dict[str, Any] | None) -> str:
    """A gate reference as ``kind@query_id=verdict`` (``GateRef.as_dict``)."""
    if not g:
        return "-"
    q = g.get("query_id") or ""
    return f"{g.get('kind')}" + (f"@{q}" if q else "") + (f"={g.get('verdict')}" if g.get("verdict") else "")


def _candidates(d: dict[str, Any]) -> str:
    """The candidate list of the decision (``DecisionRecord.candidates``): rank order, ``*`` = open on this
    decision, with the gate; ``-`` when the log has none (a player without the candidate list)."""
    rows = d.get("candidates") or []
    return ", ".join(f"{c.get('key') or c.get('kind')}{'*' if c.get('open') else ''} ({_gate(c.get('gate'))})"
                     for c in rows) or "-"


def _curve(d: dict[str, Any], now: int, last: dict[str, Any]) -> str:
    st = d.get("status") or {}
    parts = []
    h = st.get("kill_hold")
    if h:
        parts.append(f"save {h.get('key')} {_money(h.get('cost'))} in {h.get('level')} payouts ready t{h.get('ready')}"
                     + (" released" if h.get("released") else ""))
    th = last.get("curve")
    if th:
        levels = []
        for c in th.get("curve") or []:
            for lv in c.get("levels") or []:
                vs = lv.get("verdicts") or {}
                kills = [k for k, v in vs.items() if v == "kill"]
                levels.append(f"L{lv.get('payouts')}" + (f" {_money(lv.get('cash'))}" if lv.get("cash") is not None else "")
                              + f": {len(vs)} judged" + (f", kill {kills[0]}" if kills else ""))
            if c.get("kill"):
                k = c["kill"]
                levels.append(f"first kill {k.get('plan')} {_money(k.get('cost'))} in {k.get('payouts')} payouts "
                              f"ready t{k.get('ready')}")
        parts.append(("; ".join(levels) if levels else th["answer"]) + _age(now, th["tick"]))
    return "; ".join(parts) or "-"


def _fix(d: dict[str, Any]) -> str:
    need = (d.get("status") or {}).get("need")
    if not need:
        return "-"
    plans = need.get("plans") or []
    return (f"{need.get('label')} {_money(need.get('cost'))} by t{need.get('needed_by')} ({need.get('state')}, "
            f"{need.get('source')}" + (f", spent {_money(need.get('spent'))}" if need.get("spent") else "") + ")"
            + (f" vs {len(plans)} plan{'s' if len(plans) != 1 else ''}: {plans[0]}" if plans else ""))


def _thinks(d: dict[str, Any]) -> str:
    th = d.get("thinks") or []
    return ", ".join(f"{t.get('role') or t.get('kind')} {t.get('forks')}f" + ("" if t.get("complete", True) else "!")
                     for t in th) or "-"


def rows(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per decision record, in file order; the heads carry the latest think of their role forward."""
    last: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for r in records:
        if r.get("type") != "decision":
            continue
        now = int((r.get("ids") or {}).get("tick", (r.get("state") or {}).get("tick", 0)) or 0)
        for t in r.get("thinks") or []:
            role = t.get("role") or t.get("kind")
            for head, roles in HEAD_ROLES.items():
                if role in roles:
                    last[head] = {"tick": int(t.get("tick", now) or now), "answer": str(t.get("answer") or ""),
                                  "curve": t.get("curve")}
        st = r.get("state") or {}
        out.append({"tick": now, "t": _s(now), "round": st.get("round"), "decision_id": (r.get("ids") or {}).get("decision_id"),
                    "kill": _kill(r, now, last), "threat": _threat(r, now, last), "cash": _cash(r),
                    "line": _line(r), "powers": _powers(r), "decision": _decision(r), "curve": _curve(r, now, last),
                    "fix": _fix(r), "thinks": _thinks(r), "phase": st.get("phase"), "candidates": _candidates(r)})
    return out


# ------------------------------------------------------------------------------------------------------------------
# rendering
# ------------------------------------------------------------------------------------------------------------------

def render(table: Sequence[dict[str, Any]], fmt: str = "md", *, width: int = 60, header: dict[str, Any] | None = None) -> str:
    """``md``: a markdown table (cells cut at ``width``); ``text``: aligned plain text; ``json``: the rows."""
    if fmt == "json":
        return json.dumps(list(table), indent=1)
    lines: list[str] = []
    if header:
        m = header.get("match") or {}
        v = header.get("versions") or {}
        lines.append(f"{'### ' if fmt == 'md' else ''}{m.get('match_id') or '?'}: {m.get('player') or '?'} side "
                     f"{m.get('side')} on {m.get('map')}, behaviour {str(v.get('behaviour_hash', ''))[:16]}, "
                     f"compute {v.get('compute_hash')}, champion {v.get('champion_id')}, commit {v.get('code_commit')}")
        lines.append("")
    if fmt == "md":
        lines.append("| " + " | ".join(h for _, h in COLUMNS) + " |")
        lines.append("|" + "---|" * len(COLUMNS))
        for row in table:
            lines.append("| " + " | ".join(_cut(str(row.get(k, "")), width).replace("|", "\\|") for k, _ in COLUMNS)
                         + " |")
        return "\n".join(lines)
    if fmt != "text":
        raise ValueError(f"format {fmt!r} (md | text | json)")
    cells = [[_cut(str(row.get(k, "")), width) for k, _ in COLUMNS] for row in table]
    widths = [max([len(h)] + [len(c[i]) for c in cells]) for i, (_, h) in enumerate(COLUMNS)]
    lines.append("  ".join(h.ljust(w) for (_, h), w in zip(COLUMNS, widths)).rstrip())
    lines.append("  ".join("-" * w for w in widths))
    for c in cells:
        lines.append("  ".join(x.ljust(w) for x, w in zip(c, widths)).rstrip())
    return "\n".join(lines)


def select(table: Sequence[dict[str, Any]], *, from_tick: int | None = None, to_tick: int | None = None,
           last: int | None = None, every: int = 1) -> list[dict[str, Any]]:
    out = [r for r in table if (from_tick is None or r["tick"] >= from_tick) and (to_tick is None or r["tick"] <= to_tick)]
    if every > 1:
        out = out[::every]
    if last:
        out = out[-last:]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", help="a decision log (.jsonl or .jsonl.gz)")
    ap.add_argument("--format", default="md", choices=("md", "text", "json"))
    ap.add_argument("--from-tick", type=int, default=None)
    ap.add_argument("--to-tick", type=int, default=None)
    ap.add_argument("--last", type=int, default=None, help="only the last N rows")
    ap.add_argument("--every", type=int, default=1, help="every K-th row")
    ap.add_argument("--width", type=int, default=60, help="cell width (md / text)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    from bloonsim.decision.declog import read_log

    recs = read_log(a.log)
    head = next((r for r in recs if r.get("type") == "header"), None)
    table = select(rows(recs), from_tick=a.from_tick, to_tick=a.to_tick, last=a.last, every=a.every)
    text = render(table, a.format, width=a.width, header=head)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        print(f"{len(table)} rows -> {a.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
