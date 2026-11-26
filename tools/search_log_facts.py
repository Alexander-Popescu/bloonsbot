"""Diagnostic (not committed): facts of one search run from its printed stage output: per stage the plans valued,
the best and the gain; the beams rebuilt by ``search.search``'s rules from the printed (rounded) values; per layer
kid its parent(s) and the change; per change kind the count valued, in a beam, a layer's best; the winner's line
back to the enumeration; duplicate words."""

from __future__ import annotations

import re
import sys
from collections import Counter

LINE = re.compile(r"^(-?\d+) \[(.*?)\] \[(.*?)\]: .* \((\S+) s, (\d+) forks\)$")


def items(s: str) -> tuple:
    return tuple(x for x in s.split(", ") if x)


def opening(d: tuple) -> tuple:
    out = []
    for x in d:
        m = re.match(r"(\w+)", x)
        r = re.search(r" by r(\d+)$", x)
        out.append((m.group(1), r and int(r.group(1))))
    return tuple(out)


def timing(d: tuple):
    return next((int(r.group(1)) for x in d for r in [re.search(r" by r(\d+)$", x)] if r), None)


def change(p: tuple, c: tuple):
    """(kind, item, position) when ``c`` is ``p`` with one change, else None."""
    for li in (0, 1):
        if p[1 - li] != c[1 - li]:
            continue
        a, b = p[li], c[li]
        side = ("economy", "defence")[li]
        if len(b) == len(a) + 1:
            for j in range(len(b)):
                if a == b[:j] + b[j + 1:]:
                    return (f"{side} {'append' if j == len(a) else 'insert'} {kind(b[j])}", b[j], j)
        if len(b) == len(a) - 1:
            for j in range(len(a)):
                if b == a[:j] + a[j + 1:]:
                    return (f"{side} remove {kind(a[j])}", a[j], j)
        if len(b) == len(a):
            diff = [j for j in range(len(a)) if a[j] != b[j]]
            if len(diff) == 1:
                j = diff[0]
                return (f"{side} replace {kind(a[j])}->{kind(b[j])}", f"{a[j]} -> {b[j]}", j)
    return None


def kind(x: str) -> str:
    if x.startswith("eco"):
        return "eco"
    if " at " in x:
        return x.split(" at ")[0] + " buy" + (" (round)" if " by r" in x else "")
    return x.split(" ")[0] + " tier" + (" (round)" if " by r" in x else "")


def main() -> int:
    lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
    nd = int(sys.argv[2]) if len(sys.argv) > 2 else 0  # the fixed defence items (the result's "fixed")
    val, order, stages, cur, cost = {}, [], [], [], {}
    words = Counter()
    for ln in lines:
        m = LINE.match(ln)
        if m:
            key = (items(m.group(2)), items(m.group(3)))
            words[key] += 1
            if key not in val:
                val[key] = int(m.group(1))
                order.append(key)
                cost[key] = (float(m.group(4)), int(m.group(5)))
            cur.append(key)
        elif ln.startswith(("enumerated:", "spot pass and the top", "layer:", "spot pass on the best")):
            stages.append((ln, cur))
            cur = []
    print(f"distinct plans {len(val)}; lines {sum(words.values())}; word lists printed twice or more: "
          f"{sum(1 for k, n in words.items() if n > 1)}")
    best, beams, layer_best, parents = None, [], [], {}
    enum = stages[0][1]
    for i, (ln, ks) in enumerate(stages):
        b = max((val[k] for k in ks), default=None)
        top = max(val[k] for k in order[:order.index(ks[-1]) + 1]) if ks else best
        print(f"stage {i}: {ln.split(',')[0]}: {len(ks)} valued, best of stage {b}, best so far {top}, "
              f"gain {None if best is None or top is None else top - best}")
        best = top
    # beams by search.search's rules (rounded values: ties at a whole dollar in valuation order)
    seen = order[:order.index((stages[1][1] or stages[0][1])[-1]) + 1]
    ranked = sorted(seen, key=lambda k: -val[k])
    beam = ranked[:3] + [c for c in {opening(c[1][nd:]): c for c in reversed(ranked)}.values() if c not in ranked[:3]]
    beams.append(beam)
    tags = {}
    layers = [s for s in stages[2:] if s[0].startswith("layer:")]
    for li, (ln, ks) in enumerate(layers, 1):
        prev = beams[-1]
        rk = {p: ("top3 #%d" % (prev.index(p) + 1) if prev.index(p) < 3 else "best of opening/timing") for p in prev}
        for k in ks:
            ps = [(p, change(p, k)) for p in prev if change(p, k)]
            parents[k] = [(p, ch, rk[p]) for p, ch in ps]
            for _p, ch, _r in parents[k]:
                tags.setdefault(k, set()).add(ch[0])
        ranked = sorted(ks, key=lambda k: -val[k])
        beam = ranked[:3] + [c for c in {timing(c[1][nd:]): c for c in reversed(ranked)}.values() if c not in ranked[:3]]
        beams.append(beam)
        layer_best.append(ranked[0])
        lb = ranked[0]
        print(f"layer {li}: best {val[lb]} {lb}; from " + "; ".join(f"{ch} (parent {val[p]}, {r})" for p, ch, r in parents[lb]))
        print(f"  beam: " + "; ".join(str(val[c]) for c in beam))
    # per kind
    valued, inbeam, bests = Counter(), Counter(), Counter()
    beamset = {c for b in beams[1:] for c in b}
    for k, ts in tags.items():
        for t in ts:
            valued[t] += 1
            inbeam[t] += k in beamset
            bests[t] += k in layer_best
    print("per kind (valued / in a beam / a layer's best):")
    for t in sorted(valued, key=lambda t: -valued[t]):
        print(f"  {t}: {valued[t]} / {inbeam[t]} / {bests[t]}")
    print(f"layer kids with no parent found in the rebuilt beam: {sum(1 for k in parents if not parents[k])}")
    # the winner's line
    win = max(val, key=lambda k: val[k])
    chain, k = [win], win
    while k in parents and parents[k]:
        k = parents[k][0][0]
        chain.append(k)
    print("winner's line, back to its root:")
    for k in chain:
        print(f"  {val[k]} {k}")
    er = sorted(enum, key=lambda k: -val[k])
    root = chain[-1]
    print(f"root in the enumeration: rank {er.index(root) + 1 if root in er else 'not enumerated'} of {len(er)}")
    print(f"enumerated dead {sum(val[k] < -1e14 for k in enum)}, past the spare {sum(-1e14 <= val[k] < -1e8 for k in enum)}")
    print(f"all plans: within the spare {sum(val[k] >= -1e8 for k in val)}, past the spare "
          f"{sum(-1e14 <= val[k] < -1e8 for k in val)}, dead {sum(val[k] < -1e14 for k in val)}")
    secs = [cost[k][0] for k in val]
    print(f"seconds per plan: mean {sum(secs) / max(1, len(secs)):.1f}, max {max(secs, default=0)}")
    for k in sorted(val, key=lambda k: -cost[k][0])[:5]:
        print(f"  expensive: {cost[k][0]} s, {cost[k][1]} forks, value {val[k]}: {k}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
