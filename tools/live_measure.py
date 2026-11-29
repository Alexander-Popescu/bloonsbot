"""Live timing from the session logs on disk, one table per question (review C2, H2, H3).

1. landing: ticks from the decision's state tick (``act.jsonl`` ``decision_id`` ``t<tick>``) to the game's event of the
   action (``effect.event_tick``), per action kind; beside the forks' ``react.DELAY_TICKS``.
2. pending: plan sessions (``*_plan``): actions with no result / no effect; the stretches in which the player issued
   nothing because an action was pending (from the decision to its last result, at most ``player.RETRY_TICKS``), and
   whether the first think after one found that our side does not hold.
3. think time: ``lat.jsonl`` ``think_ms`` of the plan sessions and ``issue_age_ms`` (state age at issue), and every
   ladder game's ``slowest_think_s`` under ``game_data/league/ladder/<version>``.

Usage: tools/live_measure.py [ladder version, default d14]
"""
from __future__ import annotations

import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

HZ = 60
ROOT = Path(__file__).resolve().parents[1]
DATA = next(p for p in (ROOT, *ROOT.parents) if (p / "game_data" / "live_sessions").is_dir()) / "game_data"


def q(xs: list[float], f: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(f * len(xs)))]


def row(name: str, xs: list[float], fmt: str = "{:.0f}") -> str:
    if not xs:
        return f"  {name:<28} n=0"
    return f"  {name:<28} n={len(xs):<5} median {fmt.format(q(xs, .5)):>7}  p90 {fmt.format(q(xs, .9)):>7}  max {fmt.format(max(xs)):>7}"


def jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with (gzip.open(p, "rt") if p.suffix == ".gz" else p.open()) as f:
        return [json.loads(x) for x in f if x.strip()]


def landing(sessions: list[Path]) -> None:
    from bloonsim.decision_core.react import DELAY_TICKS

    print(f"1. landing: decision state tick -> game event tick (forks and search assume {DELAY_TICKS})")
    for label, ss in (("plan sessions, from the decision's tick", [s for s in sessions if s.name.endswith("_plan")]),
                      ("all sessions, from the enactor's start of the action", sessions)):
        by: dict[str, list[float]] = defaultdict(list)
        for s in ss:
            at = {r["seq"]: r["tick"] for r in jl(s / "lat.jsonl")}  # the decision (lat seq) -> its state tick
            for r in jl(s / "act.jsonl"):
                ev = (r.get("effect") or {}).get("event_tick")
                if ev is not None:
                    by[r["kind"]].append(ev - (at.get(r["decision"], r["tick"]) if label[0] == "p" else r["tick"]))
        print(f" {label} ({len(ss)} sessions)")
        for k in sorted(by):
            print(row(k, by[k]))
        print(row("every kind", [x for v in by.values() for x in v]))
    from bloonsim.decision_core.react import PANEL_DELAY_TICKS, PANEL_KINDS

    print(f" panel actions by decision (forks assume {PANEL_DELAY_TICKS} each): the decision's state tick -> its first "
          "action's event; the event before -> each later action's event")
    for label, ss in (("arena sessions from 2026-11-26", [s for s in sessions if s.name >= "arena_20261126"
                                                          and s.name.startswith("arena_")]),
                      ("the last arena session", [s for s in sessions if s.name.startswith("arena_")][-1:])):
        first, later = [], []
        for s in ss:
            at = {r["seq"]: r["tick"] for r in jl(s / "lat.jsonl")}
            last: dict[int, int] = {}
            for r in jl(s / "act.jsonl"):
                ev = (r.get("effect") or {}).get("event_tick")
                if ev is None or r["kind"] not in PANEL_KINDS or r["decision"] not in at:
                    continue
                d = r["decision"]
                (later if d in last else first).append(ev - last.get(d, at[d]))
                last[d] = ev
        print(f" {label} ({len(ss)} sessions)")
        print(row("first action", first))
        print(row("each later action", later))
        for name, xs in (("first", first), ("later", later)):
            print(f"  {name}: p25 {q(xs, .25):.0f} p75 {q(xs, .75):.0f} mean {sum(xs) / max(1, len(xs)):.0f}" if xs else "")
    print(" plan sessions, the action's own frame -> first ring input -> last ring input -> game event, ticks at 60 Hz"
          " (check: verify ticks / wall ticks)")
    parts: dict[str, list[list[float]]] = defaultdict(lambda: [[], [], [], []])
    for s in sessions:
        if not s.name.endswith("_plan"):
            continue
        for r in jl(s / "act.jsonl"):
            ev = (r.get("effect") or {}).get("event_tick")
            if ev is None or r.get("t_first_input") is None or r.get("t_frame_source") is None:
                continue
            f, i0, i1 = r["t_frame_source"], r["t_first_input"], r["t_last_input"]
            p = parts[r["kind"]]
            p[0].append((i0 - f) * HZ)
            p[1].append((i1 - i0) * HZ)
            p[2].append(ev - r["tick"] - (i1 - f) * HZ)
            if r.get("t_verified") and r["t_verified"] > f:
                p[3].append((r["verify_tick"] - r["tick"]) / ((r["t_verified"] - f) * HZ))
    for k in sorted(parts):
        a, b, c, d = parts[k]
        print(f"  {k:<14} n={len(a):<3} frame->first input median {q(a, .5):5.1f} max {max(a):6.1f} | inputs "
              f"median {q(b, .5):5.1f} max {max(b):6.1f} | last input->event median {q(c, .5):5.1f} max "
              f"{max(c):6.1f} | check {q(d, .5):.2f}")
    since = [r["tick"] - r["since"] for s in sessions if s.name.endswith("_plan")
             for r in jl(s / "lat.jsonl") if r.get("kind") == "periodic" and r.get("since") is not None]
    print(row("live dispatch period (plan)", since))


def pending(sessions: list[Path]) -> None:
    from bloonsim.decision_core.player import RETRY_TICKS

    print(f"\n2. pending (plan sessions; a pending action is dropped after {RETRY_TICKS} ticks)")
    for s in sessions:
        if not s.name.endswith("_plan"):
            continue
        acts = [r for r in jl(s / "act.jsonl") if r["kind"] != "Housekeep"]
        dec = [r for r in jl(s / "dec.jsonl.gz") if r.get("type") == "plan"]
        lat = [r for r in jl(s / "lat.jsonl") if r.get("kind") == "periodic"]
        at = {r["seq"]: r["tick"] for r in jl(s / "lat.jsonl")}
        issued, seen, lost = defaultdict(int), defaultdict(int), defaultdict(int)
        n_of: dict[tuple[int, str], int] = defaultdict(int)  # (decision tick, kind) -> enacted
        for r in acts:
            seen[r["kind"]] += 1
            lost[r["kind"]] += r.get("effect") is None or not r.get("ok")
            n_of[at.get(r["decision"], r["tick"]), r["kind"]] += 1
        gone = []
        for r in dec:
            ks = [a.split("(")[0] for a in r["acts"]]
            for k in set(ks):
                issued[k] += ks.count(k)
                if ks.count(k) > n_of[r["tick"], k]:
                    gone.append(f"t{r['tick']} {k} issued {ks.count(k)}, enacted {n_of[r['tick'], k]}")
        print(f" {s.name}: issued (dec) / enacted (act) / enacted with no result or effect, per kind")
        for k in sorted(set(issued) | set(seen)):
            print(f"  {k:<28} {issued[k]:>4} / {seen[k]:>4} / {lost[k]:>4}")
        for x in gone:
            print("   not all enacted:", x)
        res: dict[int, int] = defaultdict(int)  # decision tick -> its last result tick
        for r in acts:
            t = at.get(r["decision"], r["tick"])
            res[t] = max(res[t], int(r.get("verify_tick") or r["tick"]))
        lens, over, late, blocked = [], 0, [], 0
        for t, v in sorted(res.items()):
            end = min(v, t + RETRY_TICKS)
            over += v > t + RETRY_TICKS
            lens.append(end - t)
            miss = [r["tick"] for r in lat if t < r["tick"] < end]  # dispatches the pending action kept from thinking
            blocked += bool(miss)
            nxt = next((r for r in dec if r["tick"] >= end), None)
            prev = next((r for r in reversed(dec) if r["tick"] <= t), None)
            if miss and nxt and "does not hold" in nxt["weighing"][0]:
                late.append(f"t{t}-{end} dispatches skipped {miss}; next think t{nxt['tick']}: {nxt['weighing'][0]}; "
                            f"lives {prev['state']['me']['lives']}->{nxt['state']['me']['lives']}, "
                            f"cash then {nxt['state']['me']['cash']:.0f}")
        print(row("pending stretch, ticks", lens))
        print(f"  stretches cut at {RETRY_TICKS} ticks with the result still on its way: {over}")
        print(f"  stretches that skipped at least one dispatch: {blocked}; of them followed by a think that found "
              f"'does not hold': {len(late)}")
        for x in late:
            print("   ", x)


def think(sessions: list[Path], version: str) -> None:
    print("\n3. think time (ticks at 60 Hz)")
    ms = [r["think_ms"] for s in sessions if s.name.endswith("_plan") for r in jl(s / "lat.jsonl")
          if r.get("think_ms") is not None]
    age = [r["issue_age_ms"] for s in sessions if s.name.endswith("_plan") for r in jl(s / "lat.jsonl")
           if r.get("issue_age_ms") is not None]
    print(row("live think, s", [x / 1000 for x in ms], "{:.3f}"))
    print(row("live think, ticks", [x * HZ / 1000 for x in ms], "{:.1f}"))
    print(f"  live thinks over 30 ticks: {sum(x * HZ / 1000 > 30 for x in ms)}, over 60: "
          f"{sum(x * HZ / 1000 > 60 for x in ms)}")
    print(row("live state age at issue, ticks", [x * HZ / 1000 for x in age], "{:.1f}"))
    print(f"  issues with the state older than 30 ticks: {sum(x * HZ / 1000 > 30 for x in age)}")
    old = [r["think_ms"] for s in sessions if not s.name.endswith("_plan") for r in jl(s / "lat.jsonl")
           if r.get("think_ms") is not None]
    print(row("older cores' think, ticks", [x * HZ / 1000 for x in old], "{:.1f}"))

    def find(o):
        if isinstance(o, dict):
            if "slowest_think_s" in o:
                yield o
            for v in o.values():
                yield from find(v)
        elif isinstance(o, list):
            for v in o:
                yield from find(v)

    rep = [r for p in sorted((DATA / "league" / "ladder" / version).rglob("*.ladder.json"))
           for r in find(json.loads(p.read_text()))]
    sl = [float(r["slowest_think_s"]) for r in rep]
    print(row(f"ladder {version} slowest, s", sl, "{:.3f}"))
    print(row(f"ladder {version} slowest, ticks", [x * HZ for x in sl], "{:.1f}"))
    print(f"  ladder games whose slowest think is over 30 ticks: {sum(x * HZ > 30 for x in sl)}")


def seats(dirs: list[str], fids: list[str]) -> None:
    """``seats <round dir>... -- <fid>...``: per seat and round dir, the bot's lives and economy at each snapshot, and
    per action kind the ticks from the decision (the latest ``plan`` record at or before its landing whose acts
    hold that kind) to its landing (``bot_actions``)."""
    for fid in fids:
        name = fid.replace("/", "_").replace("~", "_")
        for d in dirs:
            p = Path(d) / f"{name}.ladder.json"
            g = json.loads(p.read_text())
            print(f"{fid} {p.parent.parent.parent.name}: end {g['end']}")
            for k, sn in sorted(g["snaps"].items(), key=lambda x: int(x[0])):
                b = sn["bot"]
                print(f"  snap {k} t{b['tick']} r{b['round']}: lives {b['lives']} cash {b['cash']:.0f} income "
                      f"{b['income']:.0f} liquid {b['liquid']:.0f} def {b['def_value']:.0f} farms {b['farms']} "
                      f"farm_rate {b['farm_rate']:.0f}")
            dec = [r for r in jl(p.with_suffix("").with_suffix(".jsonl.gz")) if r.get("type") == "plan" and r["acts"]]
            gap: dict[str, list[int]] = defaultdict(list)
            for a in g["bot_actions"]:
                land, kind = int(a[0]), str(a[2])
                r = next((r for r in reversed(dec) if r["tick"] <= land and any(x.startswith(kind) for x in r["acts"])),
                         None)
                if r is not None:
                    gap[kind].append(land - r["tick"])
            for k in sorted(gap):
                print(f"  decision -> landing {k:<14} {sorted(gap[k])}")


def late(sessions: list[Path]) -> None:
    """``late``: placements and upgrades with input sent: seconds from the last ring input to the game's event
    (``effect.event_tick`` - the frame's tick, less the frame -> last input wall time), against the verification
    bound (``screen.actuator.DEFAULT_VERIFY_BOUNDS``): landed after the bound (late) and never landed (lost: no
    effect, not refused, not dropped)."""
    from bloonsim.screen.actuator import DEFAULT_VERIFY_BOUNDS

    for kind in ("PlaceTower", "UpgradeTower"):
        bound = float(DEFAULT_VERIFY_BOUNDS.get(kind, DEFAULT_VERIFY_BOUNDS["*"]))
        landed, lost, failed_landed = [], 0, 0
        for s in sessions:
            for r in jl(s / "act.jsonl"):
                if r["kind"] != kind or r.get("t_last_input") is None or r.get("t_frame_source") is None:
                    continue
                ev = (r.get("effect") or {}).get("event_tick")
                if ev is not None:
                    landed.append((ev - r["tick"]) / HZ - (r["t_last_input"] - r["t_frame_source"]))
                    failed_landed += not r.get("ok")
                elif not r.get("rejected") and not r.get("dropped"):
                    lost += 1
        n_late = sum(x > bound for x in landed)
        print(f"{kind}: bound {bound:g} s | landed {len(landed)}: last input -> event s median "
              f"{q(landed, .5) if landed else None:.3f} p99 {q(landed, .99) if landed else None:.3f} max "
              f"{max(landed, default=0):.3f} | landed after the bound {n_late} | reported not ok but landed "
              f"{failed_landed} | input sent, never landed {lost}")


def lost(sessions: list[Path]) -> None:
    """``lost``: one line per placement whose input was sent and that never landed (no effect, not refused, not
    dropped): session, decision tick, the action, ok, its reason, seconds since the previous action's last input."""
    for s in sessions:
        prev = None
        for r in jl(s / "act.jsonl"):
            if r["kind"] == "PlaceTower" and r.get("t_last_input") is not None \
                    and (r.get("effect") or {}).get("event_tick") is None and not r.get("rejected") \
                    and not r.get("dropped"):
                gap = None if prev is None else r["t_first_input"] - prev
                print(f"{s.name} t{r['tick']} {r['action']} ok {r.get('ok')} gap "
                      f"{'-' if gap is None else f'{gap:.2f}'} s | {str(r.get('reason') or '')[:150]}")
            if r.get("t_last_input") is not None:
                prev = r["t_last_input"]


def main() -> None:
    if sys.argv[1:2] in (["late"], ["lost"]):
        f = late if sys.argv[1] == "late" else lost
        f(sorted(p for p in (DATA / "live_sessions").iterdir() if (p / "act.jsonl").exists()))
        return
    if sys.argv[1:2] == ["seats"]:
        i = sys.argv.index("--")
        seats(sys.argv[2:i], sys.argv[i + 1:])
        return
    sessions = sorted(p for p in (DATA / "live_sessions").iterdir() if (p / "act.jsonl").exists())
    landing(sessions)
    pending(sessions)
    think(sessions, sys.argv[1] if len(sys.argv) > 1 else "d14")


if __name__ == "__main__":
    main()
