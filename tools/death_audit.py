"""Death audit of a paired evaluation (branch ``train-value``; G4 plan §3.8 "Death audit", §5.3 step 4;
docs/training/VALUE.md).

    python3 -I tools/venv_run.py . tools/death_audit.py --eval docs/training/runs/s3a/eval_br.json \
        --logs docs/training/runs/s3a/eval_br [--out docs/training/results/stage3_death_audit.md]

Reads the ``tools/evaluate.py --json`` summary (``records`` = the base arm, ``ablations[k].records`` = variant k)
and the decision logs of ``--log-dir`` (``g<i>_<map>_bot<side>[_v<k>].decisions.jsonl``). For every bot death
(score 0, reason ``lives``): the **killing family** (``br.killed_by``; else the family of the last rush event the
bot's log saw before the death: ``eval.players.key_family`` of its waves), and the **last verdict** on that family
before the death: the latest think (fork records of kind ``vuln``: threat / event / survive / race / gate roles,
grouped by query) that forked a plan of the family; the family was judged **held** there when every one of its
plans in that think has a ``held`` fork (under some reaction set). A death after a held verdict is a
**held-death** (the stage-3 criterion: no death to a rush the finder judged held). Matching is on the exact family
string, else on its bloon-set part (the names before the spacing / boost suffixes; ``match`` says which).
Output: per arm the deaths by round (and in rounds 19-23), the held-deaths with their verdict rows, the deaths
without a log or without a verdict on their family.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LATE = range(19, 24)


def _family(key: str) -> str:
    from bloonsim.eval.players import key_family

    return key_family(str(key))


def _base(family: str) -> str:
    return str(family).split(" ")[0]


def _iter_log(path: Path) -> Iterable[dict[str, Any]]:
    from bloonsim.decision.declog import iter_log

    return iter_log(path)


def log_path(rec: dict[str, Any], logs: Path | None, tag: str) -> Path | None:
    cands = []
    if rec.get("decision_log"):
        p = Path(rec["decision_log"])
        cands.append(p)
        if logs is not None:
            cands.append(logs / p.name)
    if logs is not None:
        name = f"g{rec['index']}_{rec['map']}_bot{rec['bot_side']}" + (f"_{tag}" if tag else "")
        cands.append(logs / f"{name}.decisions.jsonl")
        cands.append(logs / f"{name}.decisions.jsonl.gz")
    return next((p for p in cands if p.exists()), None)


def scan_log(path: Path, end_tick: int) -> dict[str, Any]:
    """The rush events and the vuln-fork thinks of a decision log up to ``end_tick``."""
    events: dict[int, dict[str, Any]] = {}
    thinks: dict[str, dict[str, Any]] = {}
    for r in _iter_log(path):
        t = r.get("type")
        if t == "decision":
            for e in r.get("events") or ():
                tk = int(e.get("tick", -1))
                if 0 <= tk <= end_tick:
                    events[tk] = e
        elif t == "fork" and r.get("kind") == "vuln":
            ctx, q, ids = r.get("context") or {}, r.get("question") or {}, r.get("ids") or {}
            tk = int(ctx.get("tick", ids.get("tick", -1)) or -1)
            if tk < 0 or tk > end_tick:
                continue
            role = str(ids.get("role", "threat"))
            qid = str(ids.get("query_id") or f"{role}@{tk}")
            plan = str((q.get("plan") or {}).get("key", ""))
            if not plan:
                continue
            th = thinks.setdefault(qid, {"query_id": qid, "role": role, "tick": tk, "plans": {}})
            held = str((r.get("answer") or {}).get("verdict", "")) == "held"
            th["plans"][plan] = th["plans"].get(plan, False) or held
    return {"events": [events[k] for k in sorted(events)], "thinks": sorted(thinks.values(),
                                                                            key=lambda x: (x["tick"], x["query_id"]))}


def last_verdict(thinks: list[dict[str, Any]], family: str) -> dict[str, Any] | None:
    """The latest think that forked the family (exact, else by its bloon-set part)."""
    for match in ("exact", "base"):
        for th in reversed(thinks):
            plans = {p: h for p, h in th["plans"].items()
                     if (_family(p) == family if match == "exact" else _base(_family(p)) == _base(family))}
            if plans:
                return {"query_id": th["query_id"], "role": th["role"], "tick": th["tick"], "match": match,
                        "held": all(plans.values()), "plans": plans}
    return None


def audit_arm(records: list[dict[str, Any]], logs: Path | None, tag: str) -> dict[str, Any]:
    deaths = []
    for r in records:
        if not (float(r.get("score", 1.0)) == 0.0 and r.get("reason") == "lives"):
            continue
        end = int(r.get("end_tick") or 0)
        row: dict[str, Any] = {"index": r.get("index"), "map": r.get("map"), "bot_side": r.get("bot_side"),
                               "end_round": r.get("end_round"), "end_tick": end, "opponent": r.get("opponent"),
                               "family": None, "family_source": None, "verdict": None, "held_death": False,
                               "log": None}
        br = r.get("br") or {}
        if br.get("killed_by"):
            row["family"], row["family_source"] = str(br["killed_by"]), "br.killed_by"
        lp = log_path(r, logs, tag)
        if lp is not None:
            row["log"] = str(lp)
            sc = scan_log(lp, end)
            if row["family"] is None and sc["events"]:
                ev = sc["events"][-1]
                waves = ev.get("waves") or []
                if waves:
                    row["family"] = _family("+".join(str(w) for w in waves))
                    row["family_source"] = f"rush event t{ev.get('tick')}"
            if row["family"] is not None:
                v = last_verdict(sc["thinks"], row["family"])
                row["verdict"] = v
                row["held_death"] = bool(v is not None and v["held"])
        deaths.append(row)
    by_round = Counter(int(d["end_round"] or 0) for d in deaths)
    return {"games": len(records), "deaths": len(deaths), "late_deaths": sum(by_round[k] for k in LATE),
            "by_round": dict(sorted(by_round.items())), "held_deaths": [d for d in deaths if d["held_death"]],
            "no_log": sum(1 for d in deaths if d["log"] is None),
            "no_verdict": sum(1 for d in deaths if d["log"] is not None and d["verdict"] is None),
            "rows": deaths}


def audit(summary: dict[str, Any], logs: Path | None) -> dict[str, Any]:
    arms = {"base": audit_arm(list(summary.get("records") or []), logs, "")}
    for k, ab in enumerate(summary.get("ablations") or []):
        arms[f"v{k + 1}:{ab.get('flag')}"] = audit_arm(list(ab.get("records") or []), logs, f"v{k + 1}")
    return {"bot": (summary.get("config") or {}).get("bot"), "opponent": (summary.get("config") or {}).get("opponent"),
            "arms": arms}


def to_md(out: dict[str, Any]) -> str:
    lines = [f"# Death audit: {out.get('bot')} vs {out.get('opponent')}", "",
             "| arm | games | deaths | rounds 19-23 | held-deaths | no log | no verdict | deaths by round |",
             "|---|---|---|---|---|---|---|---|"]
    for name, a in out["arms"].items():
        br = ", ".join(f"r{k}: {v}" for k, v in a["by_round"].items()) or "-"
        lines.append(f"| {name} | {a['games']} | {a['deaths']} | {a['late_deaths']} | {len(a['held_deaths'])} | "
                     f"{a['no_log']} | {a['no_verdict']} | {br} |")
    for name, a in out["arms"].items():
        if not a["held_deaths"]:
            continue
        lines += ["", f"## Held-deaths ({name})", "", "| game | map | round | family | verdict (role, tick, query) |",
                  "|---|---|---|---|---|"]
        for d in a["held_deaths"]:
            v = d["verdict"]
            lines.append(f"| g{d['index']} | {d['map']} | {d['end_round']} | {d['family']} ({d['family_source']}) | "
                         f"{v['role']} t{v['tick']} {v['query_id']} ({v['match']}) |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eval", required=True, help="tools/evaluate.py --json summary")
    ap.add_argument("--logs", default=None, help="the evaluation's --log-dir")
    ap.add_argument("--out", default=None, help="markdown output (+ .json next to it)")
    a = ap.parse_args(argv)
    summary = json.loads(Path(a.eval).read_text(encoding="utf-8"))
    out = audit(summary, Path(a.logs) if a.logs else None)
    md = to_md(out)
    print(md)
    if a.out:
        o = Path(a.out)
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_text(md + "\n", encoding="utf-8")
        o.with_suffix(".json").write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
