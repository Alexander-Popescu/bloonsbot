"""Spend audit of the opponent-type prior's paired evaluation (branch ``train-optype-hooks``;
``docs/training/G4_STAGES45_PLAN_2026-10-23.md`` §3.5, §5.2 steps 5-6; ``docs/training/OPTYPE.md`` "Hooks").

    python3 -I tools/venv_run.py . tools/optype_audit.py --eval docs/training/runs/stage5/eval_s5.json \
        --logs docs/training/runs/stage5/eval_s5 [--out docs/training/results/stage5_audit.md] [--seed 1]

Reads the ``tools/evaluate.py --json`` summary (``records`` = the base arm, ``ablations[k].records`` = variant k, the
games of one index paired) and the decision logs of ``--log-dir`` (``g<i>_<map>_bot<side>[_v<k>].decisions.jsonl``,
``tools/death_audit.py``'s ``log_path``). Per game and arm, from the decision records:

* **defence spend** by rounds 13 / 18 / 22: the emitted purchases of kind ``fix`` (``FixAction``), ``build``
  (``BuildAction``, the margin's builds) and the ``reaction`` purchases whose key is a buy (``buy`` / ``sell_buy``),
  priced by the row's ``cost``, summed over the records of rounds <= the bucket;
* **eco** at rounds 13 / 22: ``cash + 20 x income`` of our side at the first record of that round or later;
* **kills sent**: the emitted ``send_plan`` rows (count and their rounds);
* the posterior's **top type** at rounds 8 / 13 / 18 (the record's ``optype.type``) against the **label** (the
  opponent member's type, ``bloonsim.train.optype.type_of_member``);
* **held-deaths** (``tools/death_audit.py``: a death after a held verdict on the killing family).

Then per variant the paired difference variant - base per game (the same index), per opponent member and type and
overall, with its mean and a bootstrap 95 % interval (``--boot`` resamples of the games, ``numpy.random.Generator``
seeded with ``--seed``). Wall clock never enters the numbers.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from numpy.random import PCG64, Generator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SPEND_ROUNDS = (13, 18, 22)
ECO_ROUNDS = (13, 22)
TYPE_ROUNDS = (8, 13, 18)
DEFENCE_KINDS = ("fix", "build")
METRICS = tuple(f"spend_r{r}" for r in SPEND_ROUNDS) + tuple(f"eco_r{r}" for r in ECO_ROUNDS) + ("kills",)


def _death_audit() -> Any:
    spec = importlib.util.spec_from_file_location("death_audit_for_optype", ROOT / "tools" / "death_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _iter_log(path: Path) -> Iterable[dict[str, Any]]:
    from bloonsim.decision.declog import iter_log

    return iter_log(path)


def is_defence(row: Mapping[str, Any]) -> bool:
    """A defence purchase of ``choices.emitted``: a fix, a margin build, a reaction that buys."""
    kind = str(row.get("kind", ""))
    if kind in DEFENCE_KINDS:
        return True
    if kind == "reaction":
        key = str(row.get("key", ""))
        return key.startswith(("buy", "sell_buy")) or ":buy" in key or "sell_buy" in key
    return False


def member_type(opponent: Any) -> str | None:
    """The type label of an opponent spec / member name (``train.optype.type_of_member`` of its last ``:`` part)."""
    if not opponent:
        return None
    from bloonsim.train.optype import type_of_member

    name = str(opponent)
    for cand in (name, name.split(":")[-1], name.split("@")[0].split(":")[-1]):
        try:
            t = type_of_member(cand)
        except (KeyError, ValueError):
            t = None
        if t:
            return t
    return None


def game_row(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """One game's numbers from its decision records (module docstring)."""
    spend = {r: 0.0 for r in SPEND_ROUNDS}
    eco: dict[int, float | None] = {r: None for r in ECO_ROUNDS}
    top: dict[int, str | None] = {r: None for r in TYPE_ROUNDS}
    kills: list[int] = []
    for rec in records:
        if rec.get("type") != "decision":
            continue
        st = rec.get("state") or {}
        rnd = int(st.get("round", 0) or 0)
        for row in (rec.get("choices") or {}).get("emitted") or ():
            cost = float(row.get("cost") or 0.0)
            if is_defence(row):
                for r in SPEND_ROUNDS:
                    if rnd <= r:
                        spend[r] += cost
            if row.get("kind") == "send_plan":
                kills.append(rnd)
        me = st.get("me") or {}
        for r in ECO_ROUNDS:
            if eco[r] is None and rnd >= r and me.get("cash") is not None:
                eco[r] = float(me.get("cash") or 0.0) + 20.0 * float(me.get("income") or 0.0)
        ot = rec.get("optype")
        if ot:
            for r in TYPE_ROUNDS:
                if top[r] is None and rnd >= r:
                    top[r] = ot.get("type")
    out: dict[str, Any] = {f"spend_r{r}": round(v, 2) for r, v in spend.items()}
    out.update({f"eco_r{r}": (round(v, 2) if v is not None else None) for r, v in eco.items()})
    out["kills"] = len(kills)
    out["kill_rounds"] = kills
    out.update({f"type_r{r}": v for r, v in top.items()})
    return out


def bootstrap(diffs: Sequence[float], *, n: int = 2000, seed: int = 1) -> dict[str, Any]:
    """Mean and the percentile bootstrap 95 % interval of ``diffs`` (None when empty)."""
    d = np.asarray([float(x) for x in diffs], dtype=np.float64)
    if d.size == 0:
        return {"n": 0, "mean": None, "lo": None, "hi": None}
    rng = Generator(PCG64(int(seed)))
    idx = rng.integers(0, d.size, size=(int(n), d.size))
    means = d[idx].mean(axis=1)
    return {"n": int(d.size), "mean": round(float(d.mean()), 3), "lo": round(float(np.quantile(means, 0.025)), 3),
            "hi": round(float(np.quantile(means, 0.975)), 3)}


def arm_rows(records: Sequence[Mapping[str, Any]], logs: Path | None, tag: str, da: Any) -> dict[Any, dict[str, Any]]:
    """index -> the game's row (its numbers, member, label, the held-death flag) for one arm."""
    deaths = {d["index"]: d for d in da.audit_arm(list(records), logs, tag)["rows"]}
    out: dict[Any, dict[str, Any]] = {}
    for r in records:
        lp = da.log_path(dict(r), logs, tag)
        row = game_row(_iter_log(lp)) if lp is not None else {}
        label = member_type(r.get("member") or r.get("opponent"))
        d = deaths.get(r.get("index"))
        row.update(index=r.get("index"), map=r.get("map"), bot_side=r.get("bot_side"),
                   member=r.get("member") or r.get("opponent"), label=label, log=str(lp) if lp else None,
                   death=d is not None, held_death=bool(d and d.get("held_death")))
        for k in TYPE_ROUNDS:
            row[f"type_ok_r{k}"] = (row.get(f"type_r{k}") == label) if label and row.get(f"type_r{k}") else None
        out[r.get("index")] = row
    return out


def paired(base: Mapping[Any, Mapping[str, Any]], var: Mapping[Any, Mapping[str, Any]], *, seed: int,
           boot: int) -> dict[str, Any]:
    """The variant - base differences per metric, overall and per member / type."""
    common = [i for i in base if i in var]
    groups: dict[str, list[Any]] = {"all": common}
    for i in common:
        groups.setdefault(f"member:{base[i].get('member')}", []).append(i)
        groups.setdefault(f"type:{base[i].get('label')}", []).append(i)
    out: dict[str, Any] = {}
    for g, idx in sorted(groups.items()):
        row: dict[str, Any] = {"games": len(idx)}
        for m in METRICS:
            diffs = [float(var[i][m]) - float(base[i][m]) for i in idx
                     if base[i].get(m) is not None and var[i].get(m) is not None]
            row[m] = bootstrap(diffs, n=boot, seed=seed)
        row["held_deaths"] = {"base": sum(1 for i in idx if base[i]["held_death"]),
                              "variant": sum(1 for i in idx if var[i]["held_death"])}
        for k in TYPE_ROUNDS:
            oks = [var[i][f"type_ok_r{k}"] for i in idx if var[i].get(f"type_ok_r{k}") is not None]
            row[f"type_acc_r{k}"] = round(sum(oks) / len(oks), 3) if oks else None
        out[g] = row
    return out


def audit(summary: Mapping[str, Any], logs: Path | None, *, seed: int = 1, boot: int = 2000) -> dict[str, Any]:
    da = _death_audit()
    base = arm_rows(list(summary.get("records") or []), logs, "", da)
    arms: dict[str, Any] = {"base": {"games": base}}
    for k, ab in enumerate(summary.get("ablations") or []):
        name = f"v{k + 1}:{ab.get('flag')}"
        var = arm_rows(list(ab.get("records") or []), logs, f"v{k + 1}", da)
        arms[name] = {"games": var, "paired": paired(base, var, seed=seed, boot=boot)}
    cfg = summary.get("config") or {}
    return {"schema": 1, "bot": cfg.get("bot"), "opponent": cfg.get("opponent"), "seed": int(seed), "boot": int(boot),
            "arms": arms}


def _fmt(b: Mapping[str, Any] | None) -> str:
    if not b or b.get("mean") is None:
        return "-"
    return f"{b['mean']:+.1f} [{b['lo']:+.1f}, {b['hi']:+.1f}]"


def to_md(out: Mapping[str, Any]) -> str:
    lines = [f"# Opponent-type audit: {out.get('bot')} vs {out.get('opponent')}", "",
             f"Paired difference variant - base per game (bootstrap 95 %, {out['boot']} resamples, seed "
             f"{out['seed']}). Defence spend = fix + build + reaction buys by the round; eco = cash + 20 x income.", ""]
    for name, arm in out["arms"].items():
        if "paired" not in arm:
            continue
        lines += [f"## {name}", "", "| group | games | spend r13 | spend r18 | spend r22 | eco r13 | eco r22 | kills | "
                  "held-deaths base / var | type acc r8 / r13 / r18 |", "|---|---|---|---|---|---|---|---|---|---|"]
        for g, row in arm["paired"].items():
            acc = " / ".join("-" if row[f"type_acc_r{k}"] is None else f"{row[f'type_acc_r{k}']:.2f}"
                             for k in TYPE_ROUNDS)
            lines.append(f"| {g} | {row['games']} | {_fmt(row['spend_r13'])} | {_fmt(row['spend_r18'])} | "
                         f"{_fmt(row['spend_r22'])} | {_fmt(row['eco_r13'])} | {_fmt(row['eco_r22'])} | "
                         f"{_fmt(row['kills'])} | {row['held_deaths']['base']} / {row['held_deaths']['variant']} | "
                         f"{acc} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eval", required=True, help="tools/evaluate.py --json summary (with --ablate arms)")
    ap.add_argument("--logs", default=None, help="the evaluation's --log-dir")
    ap.add_argument("--out", default=None, help="markdown output (+ .json next to it)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--boot", type=int, default=2000)
    a = ap.parse_args(argv)
    summary = json.loads(Path(a.eval).read_text(encoding="utf-8"))
    out = audit(summary, Path(a.logs) if a.logs else None, seed=a.seed, boot=a.boot)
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
