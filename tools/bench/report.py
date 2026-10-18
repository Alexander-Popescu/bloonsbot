"""Benchmark rows (tools.bench.training) -> markdown tables.  [perf]"""

from __future__ import annotations

import statistics
from typing import Any, Iterable

ENGINE_ORDER = ("py", "cpp", "cpp_full", "cpp_full_stale")


def merge(results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Merge ``run_training`` results from several processes (e.g. the py and the native engines)."""
    out: dict[str, Any] = {"rows": [], "env": {}, "parts": []}
    for res in results:
        out["rows"].extend(res["rows"])
        out["parts"].append({k: v for k, v in res.items() if k != "rows"})
        out["env"][",".join(res.get("engines", ["?"]))] = res.get("env", {})
    out["digest_checks"] = digest_checks(out["rows"])
    return out


def _key(r: dict[str, Any]) -> tuple:
    return (r["scenario"], r["map"], r["round"], r["phase"])


def digest_checks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per (scenario, map, round, phase): whether every exact engine ended the window on the same digest."""
    groups: dict[tuple, dict[str, str]] = {}
    for r in rows:
        if r.get("digest") and r["engine"] in ("py", "cpp", "cpp_full"):
            groups.setdefault(_key(r), {})[r["engine"]] = r["digest"]
    bad = [list(k) for k, d in groups.items() if len(set(d.values())) > 1]
    stale = {}
    for r in rows:
        if r["engine"] == "cpp_full_stale" and r.get("digest"):
            ref = groups.get(_key(r), {}).get("py")
            stale["/".join(map(str, _key(r)))] = None if ref is None else ref == r["digest"]
    return {"groups": len(groups), "compared": sum(1 for d in groups.values() if len(d) > 1), "mismatches": bad,
            "stale_equal_to_py": stale}


def _engines(rows: list[dict[str, Any]]) -> list[str]:
    present = {r["engine"] for r in rows}
    return [e for e in ENGINE_ORDER if e in present]


def _fmt_tps(r: dict[str, Any] | None) -> str:
    if r is None:
        return "-"
    if r.get("skipped"):
        return "n/a"
    s = f"{r['tps']:,.0f}" if r.get("tps") else "-"
    pt, n = r.get("python_ticks"), r.get("ticks")
    if pt is not None and n:
        if pt >= n:
            s += " (all py)"
        elif pt:
            s += f" ({100 * pt / n:.0f}% py)"
        else:
            s += " (native)"
    return s


def _fmt_clone(r: dict[str, Any] | None) -> str:
    if r is None or r.get("clone_ms") is None:
        return "-"
    s = f"{r['clone_ms']:.3f}"
    if r["engine"].startswith("cpp_full"):
        s += " (C++)" if r.get("native") else " (clone_state)"
    return s


def _index(rows: list[dict[str, Any]]) -> dict[tuple, dict[str, Any]]:
    return {(_key(r), r["engine"]): r for r in rows}


def _peaks(rs: list[dict[str, Any]]) -> str:
    pk: dict[str, int] = {}
    for r in rs:
        for k, v in (r.get("peaks") or {}).items():
            pk[k] = max(pk.get(k, 0), v)
    if not pk:
        return "-"
    return f"{pk.get('bloons', 0)} / {pk.get('projectiles', 0)} / {pk.get('towers', 0)}"


def meta_tables(rows: list[dict[str, Any]]) -> list[str]:
    meta = [r for r in rows if r["scenario"] == "meta_vs_meta"]
    if not meta:
        return []
    engines = _engines([r for r in meta if r["engine"] != "-"])
    idx = _index(meta)
    keys = sorted({(r["map"], r["round"]) for r in meta}, key=lambda k: (k[1], k[0]))
    out = []
    titles = {"step": "step, no players (ticks/s)", "players": "step, both scripted players every 6 ticks (ticks/s)",
              "rollout": "fork + rollout without players (ticks/s, fork included)", "clone": "clone (ms)"}
    for phase in ("step", "players", "rollout", "clone"):
        out.append(f"**meta_vs_meta: {titles[phase]}**")
        out.append("")
        hdr = "| map | round | towers | peak bloons / projectiles / towers | " + " | ".join(engines) + " |"
        out.append(hdr)
        out.append("|" + "---|" * (4 + len(engines)))
        for mp, rnd in keys:
            un = idx.get((("meta_vs_meta", mp, rnd, "unreached"), "-"))
            if un is not None:
                if phase == "step":
                    m = un.get("meta", {})
                    out.append(f"| {mp} | {rnd} | - | match ended in round {m.get('ended_round')} "
                               f"({m.get('result')}) |" + " - |" * len(engines))
                continue
            k = ("meta_vs_meta", mp, rnd, phase)
            rs = [idx[(k, e)] for e in engines if (k, e) in idx]
            tw = next((r.get("snap_towers") for r in rs), "-")
            peaks_from = [idx[(("meta_vs_meta", mp, rnd, phase if phase in ("step", "players") else "step"), e)]
                          for e in engines if (("meta_vs_meta", mp, rnd,
                                                phase if phase in ("step", "players") else "step"), e) in idx]
            cells = [(_fmt_clone if phase == "clone" else _fmt_tps)(idx.get((k, e))) for e in engines]
            out.append(f"| {mp} | {rnd} | {tw} | {_peaks(peaks_from)} | " + " | ".join(cells) + " |")
        # median line
        meds = []
        for e in engines:
            vals = [idx[(("meta_vs_meta", mp, rnd, phase), e)] for mp, rnd in keys
                    if (("meta_vs_meta", mp, rnd, phase), e) in idx]
            field = "clone_ms" if phase == "clone" else "tps"
            v = [r[field] for r in vals if r.get(field)]
            meds.append((f"{statistics.median(v):.3f}" if phase == "clone" else f"{statistics.median(v):,.0f}")
                        if v else "-")
        out.append("| **median** | | | | " + " | ".join(meds) + " |")
        out.append("")
    return out


def rush_table(rows: list[dict[str, Any]]) -> list[str]:
    rush = [r for r in rows if r["scenario"] == "rush" and r["phase"] == "step"]
    if not rush:
        return []
    engines = _engines(rush)
    idx = _index(rush)
    keys = sorted({(r["map"], r["round"]) for r in rush}, key=lambda k: (k[1], k[0]))
    out = ["**rush: forced sends + Bloon Boost against the meta boards, no players (ticks/s)**", "",
           "| map | round | rush | actions accepted (py) | peak bloons / projectiles / towers | " +
           " | ".join(engines) + " |", "|" + "---|" * (5 + len(engines))]
    for mp, rnd in keys:
        k = ("rush", mp, rnd, "step")
        rs = [idx[(k, e)] for e in engines if (k, e) in idx]
        first = rs[0] if rs else {}
        a = first.get("actions") or {}
        acc = f"{a.get('accepted', '-')}/{a.get('submitted', '-')}"
        if a.get("rejected"):
            acc += " " + ", ".join(f"{k2} x{v}" for k2, v in a["rejected"].items())
        out.append(f"| {mp} | {rnd} | {first.get('rush', '')} | {acc} | {_peaks(rs)} | " +
                   " | ".join(_fmt_tps(idx.get((k, e))) for e in engines) + " |")
    out.append("")
    return out


def field_table(rows: list[dict[str, Any]]) -> list[str]:
    fr = [r for r in rows if r["scenario"] in ("dense", "zoo", "idle")]
    if not fr:
        return []
    engines = _engines(fr)
    idx = _index(fr)
    out = ["**dense / zoo / idle fields (1 window, no players)**", "",
           "| field | round | peak bloons / projectiles / towers | " + " | ".join(f"{e} ticks/s" for e in engines) +
           " | " + " | ".join(f"{e} clone ms" for e in engines) + " |", "|" + "---|" * (3 + 2 * len(engines))]
    for sc in ("dense", "zoo", "idle"):
        rs = [r for r in fr if r["scenario"] == sc]
        if not rs:
            continue
        rnd = rs[0]["round"]
        k = (sc, "park", rnd, "step")
        kc = (sc, "park", rnd, "clone")
        out.append(f"| {sc} | {rnd} | {_peaks([idx[(k, e)] for e in engines if (k, e) in idx])} | " +
                   " | ".join(_fmt_tps(idx.get((k, e))) for e in engines) + " | " +
                   " | ".join(_fmt_clone(idx.get((kc, e))) for e in engines) + " |")
    out.append("")
    return out


def phase_table(rows: list[dict[str, Any]]) -> list[str]:
    ph = [r for r in rows if r["phase"] == "phases" and r.get("phases_us")]
    if not ph:
        return []
    out = []
    for e in _engines(ph):
        groups: dict[str, list[dict[str, Any]]] = {}
        for r in ph:
            if r["engine"] != e:
                continue
            g = f"meta round {r['round']}" if r["scenario"] == "meta_vs_meta" else r["scenario"]
            groups.setdefault(g, []).append(r)
        names: dict[str, float] = {}
        for rs in groups.values():
            for r in rs:
                for k, v in r["phases_us"].items():
                    names[k] = names.get(k, 0.0) + v
        cols = [n for n, _ in sorted(names.items(), key=lambda kv: -kv[1])]
        top, rest = cols[:6], cols[6:]
        out.append(f"**per-phase µs/tick, engine {e}** (mean over maps; window without players, timed by phase "
                   "overrides, which add a little overhead)")
        out.append("")
        out.append("| window | " + " | ".join(top) + " | other phases | sum of phases | wall µs/tick |")
        out.append("|" + "---|" * (len(top) + 4))
        order = sorted(groups, key=lambda g: (not g.startswith("meta"), int(g.split()[-1]) if g.startswith("meta")
                                              else 0, g))
        for g in order:
            rs = groups[g]

            def mean(name: str) -> float:
                return statistics.fmean(r["phases_us"].get(name, 0.0) for r in rs)
            other = sum(mean(n) for n in rest)
            tot = sum(mean(n) for n in cols)
            wall = statistics.fmean(r["us_tick"] for r in rs if r.get("us_tick"))
            out.append(f"| {g} | " + " | ".join(f"{mean(n):.0f}" for n in top) + f" | {other:.0f} | {tot:.0f} | "
                       f"{wall:.0f} |")
        out.append("")
    return out


def markdown(res: dict[str, Any]) -> str:
    rows = res["rows"]
    out = []
    env = res.get("env", {})
    out.append(f"Environment per engine group: {env}")
    out.append("")
    out += meta_tables(rows)
    out += rush_table(rows)
    out += field_table(rows)
    out += phase_table(rows)
    dc = res.get("digest_checks") or digest_checks(rows)
    out.append(f"Digest check: {dc['compared']} windows compared across engines, "
               f"{len(dc['mismatches'])} mismatches{(': ' + str(dc['mismatches'])) if dc['mismatches'] else ''}.")
    if dc.get("stale_equal_to_py"):
        out.append(f"Forced stage-2a towers (`cpp_full_stale`, not exact by design) digest equal to py: "
                   f"{dc['stale_equal_to_py']}.")
    return "\n".join(out) + "\n"
