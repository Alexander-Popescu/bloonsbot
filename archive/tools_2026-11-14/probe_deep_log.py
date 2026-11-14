"""Probe (B3 / B4 / B6, 2026-11-13): the deep rows of a table-core decision log (``--decision-log`` of
``tools/league.py takeover one``). Reading only.

Per decision: tick, lives, cash, the DefenceLab root (gen, its forks so far, the deep rows enumerated / read / their
forks), the decision, the hold's expected leak; then every logged ANSWER row (the 20 best: ``record.TOP_N``) that is
deep or fires an ability, with its expected leak (``rules.expected_leak``), P(death), base tick, refused / shared and
its note. At the end: per root its last-seen forks and deep counts, and the decisions that chose a deep row or fired
an ability.

Usage: tools/probe_deep_log.py LOG.jsonl [--all]   (--all: every decision line, not only those with deep rows)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _acts(row: dict) -> list[dict]:
    spec = row.get("spec") or {}
    return [a for _o, a in spec.get("actions") or () if isinstance(a, dict)]


def main(argv: list[str]) -> int:
    from bloonsim.decision_core.record import read
    from bloonsim.decision_core.rules import expected_leak

    if not argv:
        print(__doc__)
        return 2
    show_all = "--all" in argv
    path = [a for a in argv if not a.startswith("--")][0]
    rows = read(path)
    roots: dict[int, dict] = {}
    chosen: list[str] = []
    for rec in rows:
        lab = (rec.get("lab") or {}).get("defence") or {}
        gen = lab.get("gen")
        if gen is not None:
            roots[int(gen)] = {"tick": lab.get("tick"), "forks": lab.get("forks"), "answers": lab.get("answers"),
                               "deep_enumerated": lab.get("deep_enumerated"), "deep_forked": lab.get("deep_forked"),
                               "deep_forks": lab.get("deep_forks"), "done": lab.get("done")}
        lives = (rec.get("lives") or [None])[0] or 150
        d = rec.get("decision") or {}
        p1 = d.get("p1") or {}
        answers = (rec.get("tables") or {}).get("answer") or []
        deep = []
        for r in answers:
            spec = r.get("spec") or {}
            fires = [a for a in _acts(r) if a.get("type") == "UseAbility"]
            if not spec.get("deep") and not fires:
                continue
            try:
                lk = expected_leak(r, lives=int(lives))
            except Exception as e:  # noqa: BLE001
                lk = f"{type(e).__name__}"
            deep.append((r, lk, fires))
        keys = d.get("keys") or {}
        key = next(iter(keys.values()), "hold") if keys else "hold"
        acts = [a for _o, a in (d.get("actions") or ())] if isinstance(d.get("actions"), list) else []
        fired = any(isinstance(a, dict) and a.get("type") == "UseAbility" for a in acts)
        if "deep" in str(key) or fired or p1.get("swap_sold"):
            chosen.append(f"t{rec.get('tick')} {d.get('how')} {key} fired={fired} swap_sold={p1.get('swap_sold')} "
                          f"| {str(d.get('reason'))[:300]}")
        if not deep and not show_all:
            continue
        print(f"t{rec.get('tick')} lives {rec.get('lives')} cash {rec.get('cash')} | gen {gen} root t{lab.get('tick')} "
              f"forks {lab.get('forks')} answers {lab.get('answers')} deep {lab.get('deep_enumerated')}/"
              f"{lab.get('deep_forked')}/{lab.get('deep_forks')} | hold leak {p1.get('hold_expected_leak')} "
              f"P {p1.get('hold_p_death')} | {d.get('how')} {key}")
        for r, lk, fires in deep:
            print(f"    {r.get('key')} base t{r.get('base_tick')} leak {lk if isinstance(lk, str) else round(lk, 1)} "
                  f"P {round(float(r.get('p_death_expected') or 0), 3)} cost {r.get('cost')} "
                  f"refused {r.get('refused')} shared {r.get('shared_with')} fires {len(fires)} "
                  f"| {'; '.join(str(n) for n in (r.get('notes') or [])[-2:])[:240]}")
    print("roots (last seen): gen tick forks answers deep_enumerated deep_forked deep_forks done")
    for g, v in sorted(roots.items()):
        print(f"  {g} t{v['tick']} {v['forks']} {v['answers']} {v['deep_enumerated']} {v['deep_forked']} "
              f"{v['deep_forks']} {v['done']}")
    print("decisions with a deep row, an ability or a swap sale:")
    for c in chosen:
        print("  " + c)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
