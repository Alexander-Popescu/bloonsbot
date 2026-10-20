"""Verdict flip rate across round seeds and start offsets (docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md G1 (c),
docs/REVIEW_PLAN_2026-10-19.md item 8; DESIGN.md "Verdict flip rate across seeds and start offsets").

A fork is one sample of the engine's randomness: the real game's tower RNG at the fork point is not what the fork
assumes, so the same question (same board, same plan, same reaction set) can get another verdict. This tool asks each
planted board's questions again on two axes and counts how often the verdict is not unanimous.

**The question of a plan** is the one the finder itself asked last for it (no re-derivation):

* hold side (``find_vulnerabilities`` on the B3 boards: defender player 1, the attacker's 12-plan lattice at 1500 $,
  tolerance 15, exhaustive budget, no pruning inference, start offset 0 only): the plan's final fork job, i.e. the
  plan with the reaction set of its final verdict (the armed set, or no reaction when it held without one) and the
  fork copy of the policy with the think's trigger, captured from the finder's own session (``_LogSession``). The
  allowance (natural leaks of the no-rush baseline before the plan's horizon, M1) is recomputed per sample from that
  sample's own baseline fork. Verdicts: held / broken / dead / unresolved (/ error);
* kill side (``find_kill`` on the test_killfinder Park boards: rounds 8 (900 $), 13 and 22 (4000 $), the attacker's
  16-plan lattice, the player's defender model: reactions tower_boost, red_hot_spikes, sell_buy, income, placements,
  3 lookahead sub-forks, reaction delay p10 = 72 ticks): per sample the no-reaction fork; a kill there is re-forked
  with every robustness set (``KillFinder.robust_sets``, Red Hot Spikes timed from this sample's own leak tick); a
  kill whose death comes at or after the sample's own no-rush natural leak is capped to unresolved (frozen defender,
  as ``find_kill``). Verdicts: kill (robust) / fragile / held / unresolved (/ error).

The reference sample (the unperturbed state, offset 0) must reproduce the finder's verdict (``ref_mismatch`` counts
the plans where it does not; 0 is expected).

**Seed axis (the knob).** ``perturb_rng(state, seed)``: on a copy of the state, every tower object of both fields
(towers, aircraft, sub-towers, power towers) gets a fresh MINSTD state (``TowerState.rng_state``; the engine's per-tower
RNG: projectile spread, PercentageChance, banana values, aircraft, RandomFire seeds, ...), drawn from a SplitMix64
stream of ``seed``; ``MatchState.rng`` (the non-game streams: ``side<i>.clock_seed`` of a tower placed mid-round,
``side<i>.libc_rand``, ``host.round_seed``, ``player<i>.mega_boost_seed``) is replaced by ``RngStreams(seed)``; the
held round seed (freeplay generation) is redrawn from it. Nothing else changes: towers, bloons, cash, queue, timers,
the plan and the policy are identical. The match seed alone (``MatchConfig.seed``) would not do: at a fork point it
only feeds those streams, and the round-start ``ReSeedTowers`` restarts every tower from the fixed Lehmer sequence
(``rng.tower_reseed_states``), so tower randomness inside a fork never depended on it. Not perturbed: the Lehmer state
of RandomFire tasks already running (``WeaponState.private``), a minor source. The perturbation lasts until the next
round start (which reseeds the towers from the fixed sequence), but the board has diverged by then.

**Offset axis.** ``vulnfinder.shift_plan(plan, k)`` for ``k`` in ``--offsets`` (default 0,6,18,36 =
``SearchConfig.threat_start_offsets``): the whole schedule ``k`` ticks later, same reaction set.

Per board and per axis (seeds: reference + N perturbed states at offset 0; offsets: the reference state at every
offset; both: every state x every offset): per plan the verdict counts, lives lost min / median / max, the first leak
tick relative to the shifted plan's first spawn (min / max / spread), unanimity and the majority share; per board the
flip rate (share of plans whose verdict is not unanimous). The margin report (``margins``): the agreement share a
majority-of-samples rule would need, and a lives margin (hold side: a hold counts only if the reference fork lost at
most ``tolerance - m`` lives; kill side: a non-kill counts only if the reference fork left the defender ``m`` lives,
and the lives a kill would have to survive in excess, ``kill_lives_needed``) with the smallest ``m`` that leaves no
flip among the plans it keeps.

    python tools/bench_flips.py --seeds 8 --workers 8 --out docs/decision/results/flips_<commit>
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "tests" / "decision"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

OFFSETS: tuple[int, ...] = (0, 6, 18, 36)
HOLD_BOARDS: tuple[str, ...] = ("base", "rhs", "farms")  # B3 (tests/decision/test_vulnfinder.py)
#: kill boards: name -> (round of the test_killfinder Park snapshot, attacker cash)
KILL_BOARDS: dict[str, tuple[int, float]] = {"park_r8": (8, 900.0), "park_r13": (13, 4000.0),
                                             "park_r22": (22, 4000.0)}
HOLD_ME = 1
HOLD_CASH = 1500.0
HOLD_TOL = 15
HOLD_PLANS = 12
KILL_SIDE = 1
KILL_PLANS = 16
KILL_REACTIONS: tuple[str, ...] = ("tower_boost", "red_hot_spikes", "sell_buy", "income")
HOLD_VERDICTS = ("held", "broken", "dead", "unresolved", "error")
KILL_VERDICTS = ("kill", "fragile", "held", "unresolved", "error")


# ------------------------------------------------------------------------------------------------------------------
# the seed knob
# ------------------------------------------------------------------------------------------------------------------

#: the seed knob in use (``--knob``): "redraw" (``perturb_rng``) or "advance" (``advance_rng``)
KNOB = "redraw"


def advance_rng(state: Any, seed: int) -> Any:
    """The smallest perturbation (``--knob advance``): a copy of ``state`` where every tower object's ``rng_state`` is
    advanced ``seed`` MINSTD steps (as if each tower had made ``seed`` draws the fork does not know of, e.g. cosmetic
    ones); the streams are unchanged."""
    from bloonsim.match.snapshot import clone_state
    from bloonsim.rng import minstd_next

    st = clone_state(state, drop_events=True)
    for side in st.sides:
        for tid in sorted(side.towers):
            t = side.towers[tid]
            x = int(t.rng_state) or 1
            for _ in range(int(seed)):
                x = minstd_next(x)
            t.rng_state = x
    return st


def _perturb(state: Any, seed: int) -> Any:
    return advance_rng(state, seed) if KNOB == "advance" else perturb_rng(state, seed)


def perturb_rng(state: Any, seed: int) -> Any:
    """A copy of ``state`` with the engine's randomness re-drawn from ``seed`` and every input identical (module
    docstring "Seed axis"): each tower object's ``rng_state`` (both fields, in (field, id) order), ``MatchState.rng``
    (``RngStreams(seed)``) and the held round seed."""
    from bloonsim.match.snapshot import clone_state
    from bloonsim.rng import RngStreams, Stream, fnv1a64, splitmix64

    st = clone_state(state, drop_events=True)
    g = Stream(state=splitmix64((int(seed) * 0x9E3779B97F4A7C15 ^ fnv1a64("bench_flips")) & ((1 << 64) - 1)))
    for side in st.sides:
        for tid in sorted(side.towers):
            side.towers[tid].rng_state = g.minstd_seed()
    st.rng = RngStreams(seed=int(g.next_u64() & 0x7FFFFFFFFFFFFFFF))
    if st.round.round_seed:
        st.round.round_seed = st.rng.get("host.round_seed").minstd_seed()
    return st


# ------------------------------------------------------------------------------------------------------------------
# capturing the finder's own jobs
# ------------------------------------------------------------------------------------------------------------------

class _LogSession:
    """An executor session that records every (job, record) the finder consumed (the jobs are not changed)."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.log: list[tuple[Any, Any]] = []

    @property
    def lookahead(self) -> int:
        return int(getattr(self.inner, "lookahead", 0))

    def prefetch(self, jobs: Iterable[Any]) -> None:
        self.inner.prefetch(jobs)

    def result(self, job: Any) -> Any:
        rec = self.inner.result(job)
        self.log.append((job, rec))
        return rec

    def results(self, jobs: Sequence[Any]) -> list[Any]:
        recs = self.inner.results(jobs)
        self.log.extend(zip(jobs, recs))
        return recs

    def close(self) -> None:
        self.inner.close()


def _executor(gd: Any, workers: int) -> Any:
    from bloonsim.decision.forkpool import InProcessExecutor, shared_pool

    return shared_pool(int(workers), gd) if workers else InProcessExecutor()


def _batch(executor: Any, forker: Any, jobs: Sequence[Any]) -> list[Any]:
    """Records of ``jobs`` on ``forker``'s base (one session, all jobs started at once on a pool)."""
    if not jobs:
        return []
    s = executor.open(forker)
    try:
        return s.results(list(jobs))
    finally:
        s.close()


def _allow(leaks: Sequence[tuple[int, int]], forker: Any, plan: Any) -> int:
    """M1: the baseline's lives lost before ``plan``'s horizon ends (``find_vulnerabilities.allow_for``)."""
    cut = forker.horizon_end(plan) - int(forker.tick0)
    return max((int(n) for t, n in leaks if int(t) < cut), default=0)


# ------------------------------------------------------------------------------------------------------------------
# hold side
# ------------------------------------------------------------------------------------------------------------------

def hold_questions(gd: Any, ms: Any, plans: Sequence[Any], executor: Any, *, me: int = HOLD_ME,
                   cash: float = HOLD_CASH, tolerance: int = HOLD_TOL, policy: Any = None) -> tuple[Any, dict, Any]:
    """Run ``find_vulnerabilities`` once (exhaustive, no pruning, offset 0) and return (report, {plan key: the
    plan's final job}, the baseline job)."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import VulnBudget, VulnForker, eco_stream, find_vulnerabilities

    pol = policy if policy is not None else ReactionPolicy(gd, me, ReactionConfig())
    vf = VulnForker(ms, me, gd, sim_s=15.0, attacker_cash=cash, tolerance=tolerance, executor=executor)
    vf.set_eco_stream(eco_stream(pol, ms, me, gd))
    log = _LogSession(executor.open(vf))
    vf._session = log
    try:
        rep = find_vulnerabilities(ms, me, plans, pol, VulnBudget(max_forks=10 ** 6, max_ticks=None, prune=False),
                                   gd=gd, opp_cash=cash, tolerance=tolerance, forker=vf, start_offsets=(0,))
    finally:
        vf.close()
    jobs: dict[tuple, Any] = {}
    base_job = None
    for job, _ in log.log:
        if job.plan is None:
            base_job = job
        elif job.escalation == 0:
            jobs[(job.plan.key, tuple(job.plan.purchase_ticks), job.set_key)] = job
    final = {}
    for v in rep.vulns:
        o = v.outcome or v.base
        if o is None:
            continue
        j = jobs.get((v.plan.key, tuple(v.plan.purchase_ticks), o.set_key))
        if j is not None:
            final[v.plan.key] = j
    return rep, final, base_job


def _hold_samples(gd: Any, ms: Any, final: dict, base_job: Any, executor: Any, *, me: int, cash: float,
                  tolerance: int, eco: Sequence[tuple[int, str]], offsets: Sequence[int]) -> dict:
    """{plan key: {offset: (verdict, lives lost, leak tick rel. to first spawn, set key)}} on ``ms``."""
    from bloonsim.decision.vulnfinder import VulnForker, shift_plan

    vf = VulnForker(ms, me, gd, sim_s=15.0, attacker_cash=cash, tolerance=tolerance)
    if eco:
        vf.set_eco_stream(eco)
    kmax = max(offsets)
    hz = max([vf.horizon_end(shift_plan(j.plan, kmax)) for j in final.values()] + [vf.horizon_end(None)])
    leaks: tuple = ()
    if base_job is not None:
        b = _batch(executor, vf, [replace(base_job, end_tick=hz)])[0]
        leaks = tuple(b.leaks)
    jobs, keys = [], []
    for key, j0 in final.items():
        for k in offsets:
            p = shift_plan(j0.plan, k)
            jobs.append(replace(j0, plan=p, allowance=_allow(leaks, vf, p), end_tick=None, escalation=0))
            keys.append((key, k, p.first_spawn_tick, j0.set_key))
    out: dict[str, dict[int, tuple]] = {}
    for (key, k, fs, sk), r in zip(keys, _batch(executor, vf, jobs)):
        leak = None if r.leak_tick is None else int(r.leak_tick) - int(fs)
        out.setdefault(key, {})[k] = (r.verdict, int(r.lives_lost), leak, sk)
    return out


def hold_flips(gd: Any, ms: Any, plans: Sequence[Any], *, seeds: Sequence[int], offsets: Sequence[int] = OFFSETS,
               executor: Any = None, me: int = HOLD_ME, cash: float = HOLD_CASH, tolerance: int = HOLD_TOL,
               label: str = "board", log: Callable[[str], None] = print) -> dict:
    """The hold-side flip report of one board (module docstring)."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import eco_stream

    ex = executor if executor is not None else _executor(gd, 0)
    t0 = time.perf_counter()
    pol = ReactionPolicy(gd, me, ReactionConfig())
    rep, final, base_job = hold_questions(gd, ms, plans, ex, me=me, cash=cash, tolerance=tolerance, policy=pol)
    eco = tuple(eco_stream(pol, ms, me, gd))
    ref_verdict = {v.plan.key: v.verdict for v in rep.vulns}
    states = [("ref", ms)] + [(f"s{s}", _perturb(ms, s)) for s in seeds]
    samples: dict[str, dict[tuple[str, int], tuple]] = {k: {} for k in final}
    for name, st in states:
        res = _hold_samples(gd, st, final, base_job, ex, me=me, cash=cash, tolerance=tolerance, eco=eco,
                            offsets=offsets)
        for key, by_k in res.items():
            for k, rec in by_k.items():
                samples[key][(name, k)] = rec
    wall = time.perf_counter() - t0
    out = _report("hold", label, samples, [n for n, _ in states], offsets, HOLD_VERDICTS, ref_verdict,
                  threshold=tolerance, wall=wall, lives0=int(ms.players[me].lives))
    out["armed"] = rep.armed_key
    out["finder_forks"] = rep.forks
    log(_line(out))
    return out


# ------------------------------------------------------------------------------------------------------------------
# kill side
# ------------------------------------------------------------------------------------------------------------------

def _kill_forker(gd: Any, ms: Any, *, side: int, cash: float, reactions: Sequence[str], delay: int) -> Any:
    from bloonsim.decision.killfinder import DEFENDER_FORKS, KillFinder

    return KillFinder(ms, side, gd, sim_s=30.0, reactions=reactions, attacker_cash=cash, reaction_delay=delay,
                      places=True, defender_forks=DEFENDER_FORKS)


def _kill_samples(gd: Any, ms: Any, plans: Sequence[Any], executor: Any, *, side: int, cash: float,
                  reactions: Sequence[str], delay: int, offsets: Sequence[int]) -> dict:
    """{plan key: {offset: (verdict, lives taken, leak tick rel. to first spawn, lives before)}} on ``ms``."""
    from bloonsim.decision.vulnfinder import shift_plan

    kf = _kill_forker(gd, ms, side=side, cash=cash, reactions=reactions, delay=delay)
    kmax = max(offsets)
    hz = max([kf.horizon_end(shift_plan(p, kmax)) for p in plans] + [kf.horizon_end(None)])
    b = _batch(executor, kf, [kf.kill_job(None, end_tick=hz)])[0]
    natural = b.leak_tick if not (b.verdict == "kill" and b.death_tick is not None
                                  and b.death_tick < kf.horizon_end(None)) else None

    def capped(f: Any) -> str:
        if f.verdict == "kill" and natural is not None and f.death_tick is not None and f.death_tick >= natural:
            return "unresolved"
        return f.verdict

    items = [(p, k, shift_plan(p, k)) for p in plans for k in offsets]
    first = _batch(executor, kf, [kf.kill_job(q) for _, _, q in items])
    sets = kf.robust_sets()
    second_jobs, second_idx = [], []
    for i, ((p, k, q), f) in enumerate(zip(items, first)):
        if capped(f) == "kill" and sets:
            for rs in sets:
                second_jobs.append(kf.kill_job(q, rs, leak_hint=f.leak_tick))
                second_idx.append(i)
    second: dict[int, list[Any]] = {}
    for i, r in zip(second_idx, _batch(executor, kf, second_jobs)):
        second.setdefault(i, []).append(r)
    out: dict[str, dict[int, tuple]] = {}
    for i, ((p, k, q), f) in enumerate(zip(items, first)):
        v0 = capped(f)
        dec = f
        if v0 == "kill" and sets:
            rs = second.get(i, [])
            bad = [r for r in rs if capped(r) != "kill"]
            verdict = "fragile" if bad else "kill"
            if bad:
                dec = bad[0]
        else:
            verdict = v0 if v0 in ("kill", "held", "unresolved", "error") else "unresolved"
        leak = None if f.leak_tick is None else int(f.leak_tick) - int(q.first_spawn_tick)
        out.setdefault(p.key, {})[k] = (verdict, int(dec.lives_taken), leak, int(dec.lives_before))
    return out


def kill_flips(gd: Any, ms: Any, plans: Sequence[Any], *, seeds: Sequence[int], offsets: Sequence[int] = OFFSETS,
               executor: Any = None, side: int = KILL_SIDE, cash: float = 4000.0,
               reactions: Sequence[str] = KILL_REACTIONS, delay: int | None = None, label: str = "board",
               log: Callable[[str], None] = print, check_finder: bool = True) -> dict:
    """The kill-side flip report of one board (module docstring)."""
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill

    ex = executor if executor is not None else _executor(gd, 0)
    d = defender_delay()[0] if delay is None else int(delay)
    t0 = time.perf_counter()
    ref_verdict: dict[str, str] = {}
    forks = 0
    if check_finder:
        kf = _kill_forker(gd, ms, side=side, cash=cash, reactions=reactions, delay=d)
        kf.executor = ex
        res = find_kill(ms, side, plans, KillBudget(max_forks=10 ** 6, refine_forks=0, stop_at_first_robust=False,
                                                    prune_margin=None, cost_prune=False, report_reactions=False,
                                                    baseline=True), gd=gd, finder=kf)
        kf.close()
        forks = res.forks
        for v in res.evaluated:
            ref_verdict[v.plan.key] = ("kill" if v.robust else "fragile") if v.verdict == "kill" else v.verdict
    states = [("ref", ms)] + [(f"s{s}", _perturb(ms, s)) for s in seeds]
    samples: dict[str, dict[tuple[str, int], tuple]] = {p.key: {} for p in plans}
    for name, st in states:
        res2 = _kill_samples(gd, st, plans, ex, side=side, cash=cash, reactions=reactions, delay=d, offsets=offsets)
        for key, by_k in res2.items():
            for k, rec in by_k.items():
                samples[key][(name, k)] = rec
    wall = time.perf_counter() - t0
    out = _report("kill", label, samples, [n for n, _ in states], offsets, KILL_VERDICTS, ref_verdict,
                  threshold=0, wall=wall, lives0=int(ms.players[side].lives))
    out["finder_forks"] = forks
    out["reaction_delay"] = d
    log(_line(out))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the report
# ------------------------------------------------------------------------------------------------------------------

def _plan_axis(recs: list[tuple], verdicts: Sequence[str]) -> dict:
    vs = [r[0] for r in recs]
    counts = {v: vs.count(v) for v in verdicts if vs.count(v)}
    for v in set(vs) - set(verdicts):
        counts[v] = vs.count(v)
    maj, n_maj = max(counts.items(), key=lambda kv: (kv[1], -list(verdicts).index(kv[0])
                                                      if kv[0] in verdicts else 0))
    lives = sorted(r[1] for r in recs)
    leaks = sorted(r[2] for r in recs if r[2] is not None)
    return {"n": len(recs), "counts": counts, "unanimous": len(counts) == 1, "majority": maj,
            "majority_share": round(n_maj / len(recs), 3),
            "lives": [lives[0], statistics.median(lives), lives[-1]],
            "leak_rel": [leaks[0], leaks[-1], leaks[-1] - leaks[0]] if leaks else None,
            "leaked": f"{len(leaks)}/{len(recs)}"}


def _margins(side: str, plans: dict, ref: dict, axis: str, threshold: int, lives0: int) -> dict:
    """The margin report of one axis (module docstring)."""
    rows = [(k, p[axis], ref[k]) for k, p in plans.items() if k in ref]
    shares = sorted(p["majority_share"] for _, p, _ in rows)
    out: dict[str, Any] = {"agreement_share_min": shares[0] if shares else None,
                           "agreement_share_hist": {f">={q}": sum(1 for s in shares if s >= q)
                                                    for q in (1.0, 0.9, 0.75, 0.6, 0.5)}}
    # lives margin: dist = how far the reference sample is from the verdict boundary, in lives
    pos = "held" if side == "hold" else None
    trusted = []
    for k, p, r in rows:
        v, lost = r[0], r[1]
        if side == "hold":
            if v == pos:
                trusted.append((threshold - lost, p["unanimous"], k))
        else:
            if v not in ("kill", "fragile"):
                trusted.append((r[3] - lost, p["unanimous"], k))  # lives the defender kept
    trusted.sort()
    m_need = 0
    for dist, unan, _ in trusted:
        if not unan:
            m_need = max(m_need, dist + 1)
    kept = [t for t in trusted if t[0] >= m_need]
    out["lives_margin"] = {"applies_to": "held" if side == "hold" else "non-kill",
                           "plans": len(trusted), "flipped": sum(1 for t in trusted if not t[1]),
                           "m_needed": m_need, "kept_at_m": len(kept),
                           "flipped_dist": sorted(t[0] for t in trusted if not t[1])}
    if side == "kill":
        need = []
        for k, p, r in rows:
            if r[0] == "kill" and not p["unanimous"]:
                lives = p["lives"]
                need.append(lives0 - lives[0])  # lives the luckiest non-kill sample left the defender
        out["kill_lives_needed"] = {"flipped_kills": len(need), "max": max(need, default=0),
                                    "max_frac": round(max(need, default=0) / max(1, lives0), 3)}
    return out


def _report(side: str, label: str, samples: dict, states: list[str], offsets: Sequence[int],
            verdicts: Sequence[str], ref_verdict: dict, *, threshold: int, wall: float, lives0: int) -> dict:
    axes = {"seeds": [(s, 0) for s in states], "offsets": [("ref", k) for k in offsets],
            "both": [(s, k) for s in states for k in offsets]}
    plans: dict[str, dict] = {}
    ref_rec: dict[str, tuple] = {}
    mism = []
    for key, recs in samples.items():
        if not recs:
            continue
        ref_rec[key] = recs[("ref", 0)]
        plans[key] = {ax: _plan_axis([recs[c] for c in cells], verdicts) for ax, cells in axes.items()}
        plans[key]["ref"] = list(ref_rec[key][:3])
        if ref_verdict and ref_verdict.get(key) is not None and ref_verdict[key] != ref_rec[key][0]:
            mism.append((key, ref_verdict[key], ref_rec[key][0]))
    n = len(plans)
    flip = {ax: round(sum(1 for p in plans.values() if not p[ax]["unanimous"]) / max(1, n), 3) for ax in axes}
    flips_n = {ax: sum(1 for p in plans.values() if not p[ax]["unanimous"]) for ax in axes}
    ref_counts: dict[str, int] = {}
    for r in ref_rec.values():
        ref_counts[r[0]] = ref_counts.get(r[0], 0) + 1
    return {"side": side, "board": label, "plans": n, "samples": {ax: len(c) for ax, c in axes.items()},
            "states": states, "offsets": list(offsets), "wall_s": round(wall, 1), "lives0": lives0,
            "threshold": threshold, "ref_verdicts": ref_counts, "ref_mismatch": mism, "flip_rate": flip,
            "flips": flips_n, "margins": {ax: _margins(side, plans, ref_rec, ax, threshold, lives0) for ax in axes},
            "per_plan": plans}


def _line(r: dict) -> str:
    return (f"{r['side']} {r['board']}: {r['plans']} plans, ref {r['ref_verdicts']}, flip rate seeds "
            f"{r['flip_rate']['seeds']} offsets {r['flip_rate']['offsets']} both {r['flip_rate']['both']}, "
            f"ref mismatch {len(r['ref_mismatch'])}, wall {r['wall_s']} s")


def _cnt(c: dict) -> str:
    return " ".join(f"{k}:{v}" for k, v in c.items())


def markdown(res: dict) -> str:
    """The summary tables (boards, then the non-unanimous plans with their distributions)."""
    L = [f"# Verdict flip rate across seeds and start offsets ({res['date']}, commit {res['commit']})", "",
         f"Tool: `tools/bench_flips.py`; seeds {res['seeds']} (perturbed states, plus the reference), offsets "
         f"{res['offsets']}, {res['workers']} workers, total wall {res['wall_s']} s. Seed knob: "
         + ("`advance_rng` (each tower's `rng_state` advanced N MINSTD steps for seed N; streams unchanged)"
            if res.get("knob") == "advance" else
            "`perturb_rng` (every tower's `rng_state` and the `MatchState.rng` streams re-drawn)")
         + "; DESIGN.md \"Verdict flip rate across seeds and start offsets\".", "",
         "| side | board | plans | ref verdicts | flip seeds | flip offsets | flip both | lives margin m (seeds / "
         "offsets / both) | kept at m (both) | kill lives needed (both) | ref mismatch | wall s |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["boards"]:
        fr, fl, mg = r["flip_rate"], r["flips"], r["margins"]
        lm = " / ".join(str(mg[a]["lives_margin"]["m_needed"]) for a in ("seeds", "offsets", "both"))
        kept = f"{mg['both']['lives_margin']['kept_at_m']}/{mg['both']['lives_margin']['plans']}"
        kl = mg["both"].get("kill_lives_needed")
        kls = f"{kl['max']} ({kl['flipped_kills']} kills)" if kl else "-"
        L.append(f"| {r['side']} | {r['board']} | {r['plans']} | {_cnt(r['ref_verdicts'])} | "
                 f"{fl['seeds']} ({fr['seeds']:.0%}) | {fl['offsets']} ({fr['offsets']:.0%}) | "
                 f"{fl['both']} ({fr['both']:.0%}) | {lm} | {kept} | {kls} | {len(r['ref_mismatch'])} | "
                 f"{r['wall_s']} |")
    L += ["", "Lives margin m: hold side, a hold counts only if the reference fork lost at most tolerance - m lives; "
          "kill side, a non-kill counts only if the reference fork left the defender at least m lives; m is the "
          "smallest value with no flip among the plans kept. Kill lives needed: the most lives a non-kill sample "
          "left the defender on a plan whose reference verdict is kill.", "",
          "## Non-unanimous plans (axis both)", "",
          "| side | board | plan | ref (verdict, lives, leak) | seeds | offsets | both | lives min/med/max (both) | "
          "leak rel min/max (both) |", "|---|---|---|---|---|---|---|---|---|"]
    for r in res["boards"]:
        for key, p in r["per_plan"].items():
            if p["both"]["unanimous"]:
                continue
            lk = p["both"]["leak_rel"]
            L.append(f"| {r['side']} | {r['board']} | `{key}` | {p['ref'][0]}, {p['ref'][1]}, {p['ref'][2]} | "
                     f"{_cnt(p['seeds']['counts'])} | {_cnt(p['offsets']['counts'])} | {_cnt(p['both']['counts'])} | "
                     f"{'/'.join(str(x) for x in p['both']['lives'])} | "
                     f"{'-' if lk is None else f'{lk[0]}/{lk[1]}'} |")
    L += ["", "## Agreement share (axis both): plans whose majority verdict has at least this share of the samples",
          "", "| side | board | " + " | ".join(f">={q}" for q in (1.0, 0.9, 0.75, 0.6, 0.5)) + " | min share |",
          "|---|---|---|---|---|---|---|---|"]
    for r in res["boards"]:
        h = r["margins"]["both"]["agreement_share_hist"]
        L.append(f"| {r['side']} | {r['board']} | " + " | ".join(str(h[f'>={q}']) for q in (1.0, 0.9, 0.75, 0.6, 0.5))
                 + f" | {r['margins']['both']['agreement_share_min']} |")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------------------------
# boards
# ------------------------------------------------------------------------------------------------------------------

def hold_board(gd: Any, kind: str) -> tuple[Any, list[Any]]:
    import test_vulnfinder as tv

    from bloonsim.decision.rushes import lattice_for_state

    ms = tv.board(gd, kind)
    plans = lattice_for_state(ms, 1 - HOLD_ME, gd, cash=HOLD_CASH, max_variants=6, max_pairs=4,
                              spacing_options="allout").plans(HOLD_PLANS)
    return ms, plans


def kill_board(gd: Any, name: str) -> tuple[Any, list[Any], float]:
    import test_killfinder as tk

    from bloonsim.decision.rushes import lattice_for_state

    rnd, cash = KILL_BOARDS[name]
    ms = tk.boards(gd, "park")[rnd]
    plans = lattice_for_state(ms, 1 - KILL_SIDE, gd, cash=cash, max_variants=4, max_pairs=2).plans(KILL_PLANS)
    return ms, plans, cash


def _commit() -> str:
    import subprocess

    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "local"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seeds", type=int, default=8, help="perturbed states per board (seeds 1..N)")
    ap.add_argument("--offsets", default=",".join(str(k) for k in OFFSETS))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--hold", default=",".join(HOLD_BOARDS), help="B3 boards ('' = none)")
    ap.add_argument("--kill", default=",".join(KILL_BOARDS), help="kill boards ('' = none)")
    ap.add_argument("--out", default="", help="path prefix: writes <prefix>.json and <prefix>.md")
    ap.add_argument("--commit", default="")
    ap.add_argument("--knob", choices=("redraw", "advance"), default="redraw",
                    help="seed knob: redraw every RNG state (perturb_rng) or advance each tower's by N steps")
    a = ap.parse_args()
    global KNOB
    KNOB = a.knob
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.vulnfinder import parse_offsets

    gd = load_game_data()
    ex = _executor(gd, a.workers)
    seeds = list(range(1, a.seeds + 1))
    offs = parse_offsets(a.offsets)
    t0 = time.perf_counter()
    boards = []
    for kind in [k for k in a.hold.split(",") if k]:
        ms, plans = hold_board(gd, kind)
        boards.append(hold_flips(gd, ms, plans, seeds=seeds, offsets=offs, executor=ex, label=kind))
    for name in [k for k in a.kill.split(",") if k]:
        ms, plans, cash = kill_board(gd, name)
        boards.append(kill_flips(gd, ms, plans, seeds=seeds, offsets=offs, executor=ex, cash=cash, label=name))
    res = {"date": time.strftime("%Y-%m-%d"), "commit": a.commit or _commit(), "knob": KNOB, "seeds": len(seeds),
           "offsets": list(offs), "workers": a.workers, "wall_s": round(time.perf_counter() - t0, 1),
           "boards": boards}
    md = markdown(res)
    print("\n" + md)
    if a.out:
        Path(a.out + ".json").write_text(json.dumps(res, indent=1, default=str) + "\n")
        Path(a.out + ".md").write_text(md)
        print(f"wrote {a.out}.json / .md")


if __name__ == "__main__":
    main()
