"""[trace-seed] The round-factory seed of a traced match, solved from the Cobra bloon adjustments it shows.

The seed (``RoundState.round_seed``: the global ``CRoundFactory+0xa8``, one ``clock()`` value per app session, sent
with every ``SHostStartingARound``) is not in a trace. A record carries it (``league.validity.apply_round_seed``); a
trace replay has only the simulator's own draw. It matters where the game reads it: ``CBloonManager::
ApplyBloonAdjustments`` (``engine.spawning.apply_bloon_adjustments``) seeds MINSTD with ``spawn counter + seed`` for
every natural spawn on a field facing a Cobra's BloonAdjustment task, and the draws pick camo / regen / rank-up. So a
trace with a Cobra diverges at the first adjusted spawn unless the seed is the game's (offside 230748 field 0, round 6,
frame 3807: a Yellow made Regen in the game, Camo in the simulator).

:func:`solve_from_trace` runs the replay once (no comparison), logs every adjusted natural spawn (spawn counter, the
opponent's adjustment count, the wave's bloon / camo / regen) and pairs it with the bloon that appeared in the same
frame at the same position among that frame's new bloons; :func:`solve` then searches every MINSTD seed
(``[0, 2^31 - 1)``, numpy, in chunks) for the ones that reproduce each observed outcome, in time order. An observation
that no surviving candidate explains ends the search there (the replay has diverged for another reason by then).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

from bloonsim.rng import MINSTD_MODULUS, MINSTD_MULTIPLIER

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig

#: informative observations collected before the solve (each one keeps about a third of the candidates)
WANT_INFORMATIVE = 150
#: candidates per numpy chunk
CHUNK = 1 << 24


@dataclass(frozen=True, slots=True)
class AdjustObs:
    """One adjusted natural spawn: the simulator's inputs to ApplyBloonAdjustments and the game's outcome."""

    tick: int  # sim tick after the step that spawned it
    slot: int
    counter: int
    count: int
    bloon: str
    camo: bool
    regen: bool
    real_bloon: str
    real_camo: bool
    real_regen: bool

    def informative(self) -> bool:
        m = self.counter % 5
        return any(m == ((5 - k) & 0xFFFFFFFF) % 5 for k in range(self.count))


def _rank_chain(bloon: str, n: int) -> list[str]:
    from bloonsim.engine.spawning import RANK_UP

    out = [bloon]
    for _ in range(n):
        out.append(RANK_UP.get(out[-1], out[-1]))
    return out


def _filter(cands: Any, ob: AdjustObs) -> Any:
    """The candidates (int64 numpy array of seeds) that give ``ob``'s outcome."""
    import numpy as np

    M, A = MINSTD_MODULUS, MINSTD_MULTIPLIER
    m = ob.counter % 5
    ks = [k for k in range(ob.count) if m == ((5 - k) & 0xFFFFFFFF) % 5]
    n_draws = sum(k // 5 + 1 for k in ks)
    chain = _rank_chain(ob.bloon, n_draws)
    not_red = np.array([b != "Red" for b in chain])
    if ob.real_bloon not in chain:
        return cands[:0]
    # a rank-up past the top of the chain keeps the bloon (RANK_UP.get(b, b)): every rank naming the real bloon fits
    hit = np.array([b == ob.real_bloon for b in chain])
    camo = np.full(cands.shape, ob.camo)
    regen = np.full(cands.shape, ob.regen)
    rank = np.zeros(cands.shape, dtype=np.int64)
    base = ((cands + ob.counter) % (1 << 32)) % M
    base = np.where(base == 0, 1, base)
    for k in ks:
        s = base.copy()
        for _ in range(k // 5 + 1):
            s = (s * A) % M
            pick = s % 3
            is_regen = (pick == 1) & not_red[rank]
            camo |= pick == 0
            regen |= is_regen
            rank += ((pick != 0) & ~is_regen).astype(np.int64)
    ok = (camo == ob.real_camo) & (regen == ob.real_regen) & hit[rank]
    return cands[ok]


def solve(obs: Sequence[AdjustObs], *, chunk: int = CHUNK) -> tuple[list[int], int]:
    """The seeds in ``[0, 2^31 - 1)`` consistent with the longest prefix of ``obs`` (in time order) that any seed
    explains, and that prefix's length: an observation no candidate explains comes after the replay diverged for
    another reason, so the search keeps the deepest survivors (one pass over the seed range). The seed is applied as
    ``(counter + seed) mod 2^32``; a seed in ``[1, 2^31 - 2]`` (``Stream.minstd_seed``) is what the game's clock value
    reduces to."""
    import numpy as np

    info = [o for o in obs if o.informative()]
    if not info:
        return [], 0
    best_depth, best = -1, []
    for lo in range(0, MINSTD_MODULUS, chunk):
        c = np.arange(lo, min(lo + chunk, MINSTD_MODULUS), dtype=np.int64)
        depth = 0
        for ob in info:
            nc = _filter(c, ob)
            if not len(nc):
                break
            c = nc
            depth += 1
        if depth > best_depth:
            best_depth, best = depth, [c]
        elif depth == best_depth:
            best.append(c)
    return [int(x) for arr in best for x in arr], best_depth


def collect(config: "MatchConfig", gd: "GameData", actions: Sequence[Any], frames: Callable[[], Iterable[Any]], *,
            offset: int, tower_ref: str, max_ticks: int | None = None,
            want: int = WANT_INFORMATIVE) -> list[AdjustObs]:
    """Run the replay (``actions`` as ``trace.diff.run_diff`` submits them, no comparison) and pair each adjusted
    natural spawn with the trace's bloon (same frame, same position among the frame's new bloons on that field)."""
    from bloonsim.engine import spawning as SP
    from bloonsim.trace import diff as D
    from bloonsim.trace.view import bloon_name, status_names

    match, _rr = D._new_match(config, gd, tower_ref, [a for a in actions if a.late],
                              [a for a in actions if a.rng_after])
    ms = match.state
    spawned: list[tuple[int, int | None, tuple | None]] = []  # (slot, bloon id, adjustment inputs or None)
    orig = SP.tick_wave

    def tick_wave(side, gd_, ctx, w):  # noqa: ANN001, ANN202
        cnt = SP.adjustment_count(ctx.ms, side.index) if not w.sent else 0
        before = side.spawner.spawn_counter
        bid = orig(side, gd_, ctx, w)
        if bid is not None:
            adj = (side.spawner.spawn_counter, cnt, w.bloon, bool(w.camo), bool(w.regrow)) \
                if (cnt and side.spawner.spawn_counter != before) else None
            spawned.append((side.index, bid, adj))
        return bid

    queue = sorted((a for a in actions if not a.late), key=lambda a: a.tick)
    qi = 0
    pending: list[tuple[int, int, int, tuple]] = []  # (tick, slot, index among the tick's new bloons, adj)
    n_info = 0
    SP.tick_wave = tick_wave
    try:
        limit = max_ticks if max_ticks is not None else 60 * 60 * 90
        while ms.result is None and ms.tick < limit and n_info < want:
            while qi < len(queue) and queue[qi].tick <= ms.tick:
                ta = queue[qi]
                if ta.tracker_only:
                    D.use_power_tracker(ms, ta)
                else:
                    match.submit(ta.player, [ta.action], at_tick=ms.tick)
                qi += 1
            spawned.clear()
            match.step()
            per_slot: dict[int, int] = {}
            for slot, _bid, adj in spawned:
                i = per_slot.get(slot, 0)
                per_slot[slot] = i + 1
                if adj is not None:
                    pending.append((ms.tick, slot, i, adj))
                    m = adj[0] % 5
                    if any(m == ((5 - k) & 0xFFFFFFFF) % 5 for k in range(adj[1])):
                        n_info += 1
    finally:
        SP.tick_wave = orig
    if not pending:
        return []
    # the trace frames of those ticks: trace tick = sim tick + offset - 1 (run_diff's ``target = t - offset + 1``)
    need: dict[int, set[int]] = {}
    for t_, s_, _i, _a in pending:
        need.setdefault(s_, set()).update((t_ + offset - 1, t_ + offset - 2))
    seen_ids: dict[tuple[int, int], list[tuple[int, str, tuple[str, ...]]]] = {}
    prev_ids: dict[int, set[int]] = {0: set(), 1: set()}
    for fr in frames():
        s = fr.slot
        alive = [b for b in fr.bloons if not b["removed"]]
        ids = {int(b["id"]) for b in alive}
        if fr.tick in need.get(s, ()):
            # a spawn enters at the path start (distance 0); a pop's children are new ids where their parent was
            new = [(int(b["id"]), bloon_name(b["type"]), status_names(b["status_mask"])) for b in alive
                   if int(b["id"]) not in prev_ids[s] and float(b["distance"]) == 0.0]
            seen_ids[(s, fr.tick)] = new
        prev_ids[s] = ids
    out: list[AdjustObs] = []
    for t_, s_, i, (counter, cnt, bloon, camo, regen) in pending:
        new = seen_ids.get((s_, t_ + offset - 1))
        if not new or i >= len(new):
            continue
        _id, real_b, sts = new[i]
        out.append(AdjustObs(t_, s_, counter, cnt, bloon, camo, regen, real_b, "Camo" in sts, "Regen" in sts))
    return out


def solve_from_trace(config: "MatchConfig", gd: "GameData", actions: Sequence[Any],
                     frames: Callable[[], Iterable[Any]], *, offset: int, tower_ref: str,
                     max_ticks: int | None = None) -> tuple[int | None, str]:
    """The trace's round seed (``None`` when no adjusted spawn is seen or no unique seed fits) and a note."""
    obs = collect(config, gd, actions, frames, offset=offset, tower_ref=tower_ref, max_ticks=max_ticks)
    info = [o for o in obs if o.informative()]
    if not info:
        return None, "round seed: no Cobra bloon adjustment in the replay (the simulator's own seed)"
    cands, used = solve(obs)
    if len(cands) == 1:
        return cands[0], (f"round seed {cands[0]}: solved from {used} / {len(info)} Cobra-adjusted spawns "
                          f"(first at sim tick {info[0].tick}, field {info[0].slot})")
    if not cands:
        return None, f"round seed: no seed fits the {len(info)} Cobra-adjusted spawns (the simulator's own seed)"
    return cands[0], (f"round seed {cands[0]}: {len(cands)} seeds fit {used} Cobra-adjusted spawns "
                      f"(the smallest taken; ambiguous)")
