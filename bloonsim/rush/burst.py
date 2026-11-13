"""The pros' rush burst: the order of a mixed rush, the send-to-send gaps inside it, the Bloon Boost's lead
(``rush_burst.json``, built from the real-match dataset by :func:`build`).

Owner, 2026-11-04: "dont send everything on the same tick remember somewhat human behavior"; "half a second between
each send is not human at all thats incredibly slow you literally have real data"; "moab was first right". What the
pro recordings say (``python -m bloonsim.rush.burst build``; the pro rooms of ``trace.propos.select_records``,
a rush = ``dataset_tables.rush_events``, its sends the cluster of one player's sends at most ``RUSH_GAP_TICKS``
apart):

* **gaps**: consecutive sends of one rush at most :data:`WINDOW_TICKS` (2 s) apart, by kind: ``same`` (the same set
  and modifiers again) and ``change`` (another set); their 5 % quantile grid, sampled by inverse CDF;
* **order**: a mixed rush (MOAB-class and smaller bloons) starts with the MOAB-class send in most rushes
  (``order.moab_first_share``);
* **boost**: the Bloon Boost of a boosted rush is fired ``boost_lead`` ticks before its first send (activations up
  to 10 s before the first send; the share fired after the first send is ``boost.after_share``). With
  ``powers.boost_timing`` "exit" (owner, 2026-11-05) the anchor send goes first and the boost right before that bloon
  comes out of the send queue (:func:`exit_boost_tick`).

The kill lattice's ``human`` spacing (``rushes.SpacingOption``) draws one gap per consecutive pair of a plan's sends
from these grids (a seeded draw per plan composition, so the same plan has the same schedule in every think, in the
plan cache and in the order), and the kill fork buys at those ticks: the burst's duration is in the verdict. The
plan exposes the schedule as data (``rushes.RushPlan.burst``; the kill order's ``KillOrder.schedule``): the live
executor paces the inputs from it (branch live-human-timing), the decision layer only plans them.
"""

from __future__ import annotations

import json
import zlib
from bisect import bisect_left
from pathlib import Path
from typing import Any, Sequence

from bloonsim.rng import Stream, splitmix64


def _stream(seed: int) -> Stream:
    """The plan's seeded draw (``bloonsim.rng.Stream``: the project's deterministic non-game generator)."""
    return Stream(state=splitmix64(int(seed)))

#: the data file (git-tracked; rebuilt by :func:`main`)
DATA_FILE = Path(__file__).with_name("rush_burst.json")
#: consecutive rush sends further apart than this are not one burst (the owner's 2 s window)
WINDOW_TICKS = 120
#: a Bloon Boost counts as the rush's when fired within this many ticks before its first send
BOOST_BEFORE_TICKS = 600
#: the quantile grid (percent) of every distribution in the file
GRID: tuple[int, ...] = tuple(range(0, 101, 5))
MOAB_BLOONS = frozenset({"MOAB", "BFB", "ZOMG", "DDT"})
#: the boost lead is drawn from the lead distribution's quantiles 0 .. this (see :func:`gaps_for`)
LEAD_MAX_U = 0.5
#: the fallback when the data file is absent (the grids of the 2026-11-04 build: 285 pro matches, 3245 rushes)
_FALLBACK: dict[str, Any] = {
    "gaps": {"same": {"grid": [0, 4, 7, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 14, 15, 19, 23, 28, 41, 55, 120]},
             "change": {"grid": [2, 13, 18, 24, 29, 33, 38, 42, 47, 52, 56, 61, 65, 70, 76, 82, 88, 96, 102, 110,
                                 120]}},
    "boost": {"lead": {"grid": [3, 11, 15, 16, 18, 20, 22, 27, 39, 58, 68, 97, 135, 162, 217, 260, 297, 370, 400,
                                485, 593]}},
    "order": {"moab_first_share": 0.9022},
}


def _quantile_grid(xs: Sequence[float]) -> list[float]:
    s = sorted(float(x) for x in xs)
    if not s:
        return []
    out = []
    for q in GRID:
        pos = (len(s) - 1) * q / 100.0
        lo = int(pos)
        hi = min(lo + 1, len(s) - 1)
        out.append(round(s[lo] + (s[hi] - s[lo]) * (pos - lo), 3))
    return out


def _summary(xs: Sequence[float]) -> dict[str, Any]:
    g = _quantile_grid(xs)
    out: dict[str, Any] = {"n": len(xs), "grid": g}
    if g:
        out.update(p10=g[2], p25=g[5], p50=g[10], p75=g[15], p90=g[18])
    return out


def build(recs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The table from dataset records (``trace.dataset.load_matches``; pass the pro rooms only)."""
    from bloonsim.trace import dataset_tables as DT

    same: list[int] = []
    change: list[int] = []
    lead: list[int] = []
    after = 0
    boosted = 0
    moab_first = mixed = rushes = 0
    for rec in recs:
        if not DT.sends_attributed(rec):
            continue
        starts = {(e["sender"], e["tick"]) for e in DT.rush_events(rec)}
        acts = rec["actions"]
        for p in (0, 1):
            sends = [s for s in rec["sends"] if s["p"] == p]
            clusters: list[list[dict[str, Any]]] = []
            for s in sends:
                if clusters and s["tick"] - clusters[-1][-1]["tick"] <= DT.RUSH_GAP_TICKS:
                    clusters[-1].append(s)
                else:
                    clusters.append([s])
            boosts = sorted(a["tick"] for a in acts
                            if a["p"] == p and a["type"] == "ActivatePower" and a.get("category") == "Bloon")
            for c in clusters:
                if (p, c[0]["tick"]) not in starts:
                    continue  # not a rush (dataset_tables.rush_events' cost rule)
                rushes += 1
                for a, b in zip(c, c[1:]):
                    g = int(b["tick"]) - int(a["tick"])
                    if g > WINDOW_TICKS:
                        continue
                    key_a = (a["bloonset"], bool(a["camo"]), bool(a["regen"]))
                    key_b = (b["bloonset"], bool(b["camo"]), bool(b["regen"]))
                    (same if key_a == key_b else change).append(g)
                t0, t1 = int(c[0]["tick"]), int(c[-1]["tick"])
                before = [b for b in boosts if t0 - BOOST_BEFORE_TICKS <= b <= t0]
                inside = [b for b in boosts if t0 < b <= t1]
                if before:
                    boosted += 1
                    lead.append(t0 - before[-1])
                elif inside:
                    boosted += 1
                    after += 1
                m = [i for i, s in enumerate(c) if s["bloon"] in MOAB_BLOONS]
                o = [i for i, s in enumerate(c) if s["bloon"] not in MOAB_BLOONS]
                if m and o:
                    mixed += 1
                    moab_first += int(m[0] < o[0])
    return {
        "schema": "bloonsim-rush-burst", "version": 1,
        "meta": {"matches": len(recs), "rushes": rushes, "window_ticks": WINDOW_TICKS,
                 "rush_gap_ticks": int(DT.RUSH_GAP_TICKS), "grid_percent": list(GRID), "units": "ticks (1/60 s)",
                 "tool": "python -m bloonsim.rush.burst build", "rooms": "pro"},
        "gaps": {"same": _summary(same), "change": _summary(change)},
        "boost": {"lead": _summary(lead), "boosted_rushes": boosted,
                  "after_share": round(after / boosted, 4) if boosted else None},
        "order": {"mixed_rushes": mixed, "moab_first": moab_first,
                  "moab_first_share": round(moab_first / mixed, 4) if mixed else None},
    }


_TABLE: list[dict[str, Any]] = []


def table() -> dict[str, Any]:
    """The table (``rush_burst.json``; the built-in fallback when the file is absent), loaded once."""
    if not _TABLE:
        try:
            _TABLE.append(json.loads(DATA_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            _TABLE.append(_FALLBACK)
    return _TABLE[0]


def _grid(kind: str) -> list[float]:
    t = table()
    if kind == "boost":
        return list(t["boost"]["lead"]["grid"])
    return list(t["gaps"][kind]["grid"])


def sample(grid: Sequence[float], u: float) -> float:
    """Inverse CDF of a quantile grid (:data:`GRID`) at ``u`` in [0, 1]: linear between the grid points."""
    if not grid:
        return 0.0
    x = max(0.0, min(1.0, float(u))) * 100.0
    i = min(len(GRID) - 2, max(0, bisect_left(GRID, x) - 1))
    lo, hi = GRID[i], GRID[i + 1]
    f = (x - lo) / (hi - lo) if hi > lo else 0.0
    return float(grid[i]) + (float(grid[i + 1]) - float(grid[i])) * f


def plan_seed(key: str) -> int:
    """The draw's seed of a plan: a pure function of its composition (same plan, same schedule)."""
    return zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF


#: [perf] (seed key, the keys) -> :func:`gaps_for`'s answer: a pure function of them and of the table (its own seeded
#: stream per call; the table loaded once), so a repeated ask is the same tuple. Emptied when the table object changes
#: (``_GAPS_TABLE`` pins the one the entries were drawn from) or when it grows past the size
_GAPS: dict[tuple, tuple[tuple[int, ...], int]] = {}
_GAPS_TABLE: list[dict[str, Any]] = []
_GAPS_SIZE = 16384


def gaps_for(keys: Sequence[str], seed_key: str) -> tuple[tuple[int, ...], int]:
    """(the minimum gap in ticks before each send after the first, the Bloon Boost's lead in ticks) of a burst whose
    sends are the catalogue variants ``keys`` in order: one draw per pair from the ``same`` / ``change`` grid, at
    least one tick (one send per tick: the game's input rate)."""
    t = table()
    if not _GAPS_TABLE or _GAPS_TABLE[0] is not t:
        _GAPS.clear()
        _GAPS_TABLE[:] = [t]
    ck = (seed_key, tuple(keys))
    hit = _GAPS.get(ck)
    if hit is not None:
        return hit
    out = _gaps_for(keys, seed_key)
    if len(_GAPS) >= _GAPS_SIZE:
        _GAPS.clear()
    _GAPS[ck] = out
    return out


def _gaps_for(keys: Sequence[str], seed_key: str) -> tuple[tuple[int, ...], int]:
    """:func:`gaps_for` without the memo (the computation)."""
    rng = _stream(plan_seed(seed_key))
    same, change = _grid("same"), _grid("change")
    out = []
    for a, b in zip(keys, keys[1:]):
        out.append(max(1, int(round(sample(same if a == b else change, rng.random())))))
    # the lower half of the lead distribution (3 .. 68 ticks in the 2026-11-04 build): its upper half (up to 10 s
    # before the first send) spends most of the 12 s boost window before the first bloon spawns
    lead = max(1, int(round(sample(_grid("boost"), LEAD_MAX_U * rng.random()))))
    return tuple(out), lead


#: [dec-boost-timing] the pros' Bloon Boost -> MOAB-class send gap in ticks, in one rush (285 pro matches, the
#: speed boosts BloonPower_Boost / ImprovedBoost, the last boost at or before the rush's first MOAB-class send, from
#: 600 ticks before the rush's first send): n 22, p10 13.5, p25 42.2, p50 174.5, p75 396, p90 553. A no-blimp rush,
#: boost -> first send: n 139, p10 15, p25 20, p50 63, p75 245.5, p90 386.6. (u, ticks) points of the lower half.
MOAB_LEAD_Q: tuple[tuple[float, float], ...] = ((0.10, 13.5), (0.25, 42.2), (0.50, 174.5))
FIRST_LEAD_Q: tuple[tuple[float, float], ...] = ((0.10, 15.0), (0.25, 20.0), (0.50, 63.0))
#: the Bloon Boost window (s): a sent bloon spawned t s after the cast is boosted for 12 - t s only
#: (``engine.tasks.powers_bloon`` step 6). The lead is capped at (window - the anchor bloon's crossing) so the boost
#: covers it; a MOAB-class crossing (unboosted 15.3 s on the_rift, 21.8-22.5 s on ying_yang / concrete_alley / park /
#: swamp; at x1.4 still above 12 s on all but the_rift) exceeds the window, so the cap is at most 0 and the lead is
#: the pros' p10: the boost immediately before the MOAB (owner, 2026-11-04: "the bloon boost is too early it should
#: be timed right before the moab comes out")
BOOST_WINDOW_S = 12.0
DEFAULT_COVER_CAP_TICKS = 0


def _interp(q: Sequence[tuple[float, float]], u: float) -> float:
    for (u0, x0), (u1, x1) in zip(q, q[1:]):
        if u <= u1:
            return x0 + (x1 - x0) * (u - u0) / (u1 - u0)
    return q[-1][1]


def boost_lead(seed_key: str, blimp: bool, cover_cap_ticks: int | None = DEFAULT_COVER_CAP_TICKS) -> int:
    """[dec-boost-timing] The Bloon Boost's lead in ticks before its anchor send (the plan's first MOAB-class send,
    ``blimp``; else its first send): drawn from the pros' gap between their p10 and p50 (:data:`MOAB_LEAD_Q` /
    :data:`FIRST_LEAD_Q`, a seeded draw per plan), then capped at ``max(p10, cover_cap_ticks)`` (the window minus
    the anchor's crossing; None = no cap)."""
    ck = (seed_key, bool(blimp), cover_cap_ticks)
    hit = _LEADS.get(ck)
    if hit is not None:
        return hit
    q = MOAB_LEAD_Q if blimp else FIRST_LEAD_Q
    rng = _stream(plan_seed(seed_key + "|boost"))
    lead = _interp(q, q[0][0] + (q[-1][0] - q[0][0]) * rng.random())
    if cover_cap_ticks is not None:
        lead = min(lead, max(q[0][1], float(cover_cap_ticks)))
    out = max(1, int(round(lead)))
    if len(_LEADS) >= _GAPS_SIZE:
        _LEADS.clear()
    _LEADS[ck] = out
    return out


#: [perf] (seed key, blimp, cap) -> :func:`boost_lead` (a pure function of them: its own seeded stream per call, the
#: module's constant quantile points)
_LEADS: dict[tuple, int] = {}


#: [boost-exit] owner, 2026-11-05 (Ceramic Crucible): "you have the bloon boost delay wrong, it should send the moab
#: and then delay the boost so the boost occurs right before the bloon exits, dynamically selected based on bloon
#: delay". The Bloon Boost is a spawn modifier (``engine.tasks.powers_bloon``: applied in ``CBloonManager::Add`` to a
#: bloon spawned while it lasts, 12 s from the cast; a bloon already on the track is never boosted), so the exit that
#: matters is the anchor bloon's exit from the send queue onto his track: its wave's start (``dispatch``: arrival =
#: purchase + latency, after the queue ahead of it pops) + the wave's first spawn. ``exit`` timing: the anchor send
#: first, the boost ``margin`` ticks before that spawn (never before the anchor send + 1), so the 12 s window starts
#: at the bloon's exit instead of running down while it waits in the queue; ``first`` = the lead before the send.
BOOST_TIMINGS: tuple[str, ...] = ("first", "exit")
#: the default margin (ticks) between the boost and the anchor's spawn: one live enactor input (pro.json
#: ``threat.react_input_s`` 0.7 s), so a late power click still lands before the bloon comes out
DEFAULT_EXIT_MARGIN_TICKS = 42
_BOOST_CFG: list[tuple[str, int]] = []


def _pro_powers() -> dict[str, Any]:
    try:
        d = json.loads((Path(__file__).resolve().parents[1] / "behaviour" / "behaviours" / "pro.json")
                       .read_text(encoding="utf-8"))
        return dict(d.get("powers") or {})
    except (OSError, ValueError, AttributeError):
        return {}


def boost_cfg() -> tuple[str, int]:
    """[boost-exit] (``powers.boost_timing``, ``powers.boost_exit_margin_ticks``) of pro.json, read once (the live
    behaviour; ``first`` / the default margin when absent); :func:`set_boost_timing` overrides it."""
    if not _BOOST_CFG:
        pw = _pro_powers()
        mode = str(pw.get("boost_timing", "first") or "first")
        _BOOST_CFG.append((mode if mode in BOOST_TIMINGS else "first",
                           max(0, int(pw.get("boost_exit_margin_ticks", DEFAULT_EXIT_MARGIN_TICKS)))))
    return _BOOST_CFG[0]


def boost_timing() -> str:
    return boost_cfg()[0]


def set_boost_timing(mode: str | None, margin_ticks: int | None = None) -> None:
    """Override the timing (tests / a behaviour without pro.json); None = back to pro.json."""
    _BOOST_CFG.clear()
    if mode is not None:
        if mode not in BOOST_TIMINGS:
            raise ValueError(f"boost timing {mode!r} not one of {BOOST_TIMINGS}")
        _BOOST_CFG.append((mode, DEFAULT_EXIT_MARGIN_TICKS if margin_ticks is None else max(0, int(margin_ticks))))


def exit_boost_tick(purchase_ticks: Sequence[int], anchor: int, spawn_tick: int,
                    margin_ticks: int | None = None) -> int | None:
    """[boost-exit] The Bloon Boost tick of an ``exit`` plan: ``spawn_tick`` (the anchor bloon's exit from the send
    queue) - ``margin_ticks``, never before the anchor's send + 1 (the send goes first). None when it cannot help:
    the clamped tick is not before the spawn (no queue delay: the ``first`` timing is the one right before the exit).
    A tick after the last send is kept (a single MOAB / BFB / ZOMG send, then the boost when the blimp leaves his
    queue): ``actions.SendPlanAction`` emits it as its own step after the sends (``RushPlan.boost_index`` = the
    number of sends)."""
    if not purchase_ticks or not 0 <= anchor < len(purchase_ticks):
        return None
    m = boost_cfg()[1] if margin_ticks is None else max(0, int(margin_ticks))
    bt = max(int(spawn_tick) - m, int(purchase_ticks[anchor]) + 1)
    if bt >= int(spawn_tick):
        return None
    return bt


#: [t4-burst-exec] a kill order whose inputs fall more than this many s behind its schedule is cancelled whole
#: (``live.enact.KillBurstGuard``; overhaul plan 2026-11-05 §3 "send execution = the plan")
SLIP_CANCEL_S = 3.0


def human_gap_s(same: bool, ticks_per_s: float = 60.0) -> float:
    """[t4-burst-exec] The pros' median gap (s) between two consecutive sends of one rush (``same``: the same set and
    modifiers again, else another set; the ``gaps`` grids' p50): the schedule a kill send outside the decision's
    fitted burst (a later decision's send of the same order) is held to. A cooldown drip (one send per 144 ticks)
    falls behind it by more than :data:`SLIP_CANCEL_S` within a few sends."""
    g = _grid("same" if same else "change")
    return max(1.0, sample(g, 0.5)) / float(ticks_per_s)


def moab_first() -> bool:
    """The pros' order of a mixed rush: the MOAB-class send first (``order.moab_first_share`` >= 0.5)."""
    share = table().get("order", {}).get("moab_first_share")
    return share is None or float(share) >= 0.5


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="the pros' rush burst table (rush_burst.json)")
    ap.add_argument("cmd", choices=("build", "show"))
    ap.add_argument("--dataset", default=None, help="dataset directory (default: game_data/datasets/real_matches)")
    ap.add_argument("--out", default=str(DATA_FILE))
    a = ap.parse_args(argv)
    if a.cmd == "show":
        print(json.dumps(table(), indent=1))
        return 0
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.propos import select_records

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    recs, _ = select_records(list(DS.load_matches(ds)), "pro")
    data = build(recs)
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {len(recs)} pro matches, {data['meta']['rushes']} rushes")
    print(json.dumps({k: v for k, v in data.items() if k != "meta"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
