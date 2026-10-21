"""Position dataset (branch ``act-batch``; ``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §4 "Position dataset",
``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §2.5 ``PositionRecord``; DESIGN "Batch forker and positions").

A *position* is a match state at a tick, described by what reproduces it: a recorded match (``MatchJob`` config +
the action stream ``pool.run_matches`` records with ``record_actions=True``) and the tick. The description is a
:class:`~.declog.PositionRecord` (``kind="match"``) in a JSONL file; the streams live next to it in a pickle (the
``Action`` objects and the ``MatchConfig`` are dataclasses, pickled as they are). Replaying the stream on the C++
engine up to the tick rebuilds the state exactly (the stream replays are digest-identical to the played match:
``tools/train_smoke.py --replay``), on any worker count.

    streams = record_streams(meta_jobs(256, maps=..., max_round=30), workers=16, gd=gd)     # a few hundred matches
    positions = sample_positions(streams, buckets=range(5, 31), per_bucket=1, sides=(0, 1), seed=1, workers=16)
    write_positions(path, positions, streams)                                                # <path>.positions.jsonl + .streams.pkl
    for pos, ms in replay_positions(positions, streams, workers=16, gd=gd):                  # replay-to-tick on a pool
        ...                                                                                   # ms: MatchState at pos.tick

**Sampler** (:func:`sample_positions`): per stream, one replay finds the first tick of every round (``round_starts``,
stepped in ``step`` ticks); for every *round bucket* ``r`` the stream reaches, ``per_bucket`` ticks are drawn from
``[start_r, start_{r+1})`` by a seeded ``numpy.random.SeedSequence([seed, match, r, k])`` draw (rounded to a
decision tick, a multiple of 6), one position per requested side. Deterministic for a (streams, buckets, seed) triple, independent of workers.

**Replay-to-tick** (:func:`replay_to_tick`): a strict ``Rollout`` over ``new_state(config)``; the stream's actions
stamped *before* the tick are submitted (an action stamped at the tick is a decision taken at that tick: the
position is the state before anyone acts at it), the match is stepped to the tick, the state exported once
(``clone_state(drop_events=True)``). A stream that ends before the tick gives ``None``. On a pool
(:func:`replay_positions`) one worker job replays one match once and exports every wanted tick of it, in a window of
matches ahead of the consumer.
"""

from __future__ import annotations

import dataclasses
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

from bloonsim.decision.declog import PositionRecord, clean

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.pool import MatchJob
    from bloonsim.match.state import MatchState

#: a decision tick: positions are sampled on multiples of it (the players' decision cadence)
DECISION_TICKS = 6
#: ticks between two reads of the round counter when a stream is replayed for its round starts
ROUND_STEP = 30
STREAMS_SUFFIX = ".streams.pkl"
POSITIONS_SUFFIX = ".positions.jsonl"


@dataclass(frozen=True, slots=True)
class Stream:
    """One recorded match: its configuration, the action stream (``(tick, player, Action)`` in submit order) and
    where it ended."""

    config: "MatchConfig"
    tag: str
    actions: tuple[tuple[int, int, Any], ...]
    end_tick: int
    end_round: int

    @property
    def seed(self) -> int:
        return int(self.config.seed)

    @property
    def map_name(self) -> str:
        return str(self.config.map_name)


# ------------------------------------------------------------------------------------------------------------------
# recording
# ------------------------------------------------------------------------------------------------------------------

def record_streams(jobs: Sequence["MatchJob"], *, workers: int | None = None, gd: "GameData | None" = None,
                   **pool_kw: Any) -> list[Stream]:
    """Play ``jobs`` on ``pool.run_matches`` with ``record_actions=True`` and return their streams, in job order."""
    from bloonsim.match.pool import run_matches

    jobs = [dataclasses.replace(j, record_actions=True) for j in jobs]
    out = run_matches(jobs, workers=workers, gd=gd, **pool_kw)
    return [Stream(config=j.config, tag=j.tag or f"{o.map_name}:{o.seed}", actions=tuple(o.action_log or ()),
                   end_tick=int(o.end_tick), end_round=int(o.end_round)) for j, o in zip(jobs, out)]


def write_streams(path: str | Path, streams: Sequence[Stream]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as fh:
        pickle.dump(list(streams), fh, pickle.HIGHEST_PROTOCOL)
    return p


def read_streams(path: str | Path) -> list[Stream]:
    with open(path, "rb") as fh:
        return list(pickle.load(fh))


# ------------------------------------------------------------------------------------------------------------------
# replay
# ------------------------------------------------------------------------------------------------------------------

def _rollout(config: "MatchConfig", gd: "GameData") -> Any:
    from bloonsim.fast import Rollout
    from bloonsim.match.match import new_state
    from bloonsim.match.pool import _native_config

    return Rollout(new_state(_native_config(config), gd), gd, copy=False, require_native=True)


def _submit_before(r: Any, actions: Iterable[tuple[int, int, Any]], tick: int | None) -> int:
    n = 0
    for t, player, action in actions:
        if tick is not None and int(t) >= int(tick):
            continue
        r.submit(int(player), action, at_tick=int(t))
        n += 1
    return n


def round_starts(config: "MatchConfig", actions: Sequence[tuple[int, int, Any]], gd: "GameData", *,
                 step: int = ROUND_STEP, max_tick: int | None = None) -> tuple[dict[int, int], int]:
    """Replay the stream once: ``({round: first tick seen in it}, end tick)``. The round counter is read every
    ``step`` ticks, so a start is late by less than ``step`` ticks (the sampler keeps that margin)."""
    r = _rollout(config, gd)
    _submit_before(r, actions, None)
    starts: dict[int, int] = {int(r.round): int(r.tick)}
    last = int(r.round)
    while not r.over and (max_tick is None or r.tick < max_tick):
        r.step(max(1, int(step)))
        cur = int(r.round)
        if cur != last:
            for k in range(last + 1, cur + 1):
                starts.setdefault(k, int(r.tick))
            last = cur
    return starts, int(r.tick)


def replay_to_tick(config: "MatchConfig", actions: Sequence[tuple[int, int, Any]], tick: int,
                   gd: "GameData") -> "MatchState | None":
    """The match state at ``tick`` (module docstring); None when the match ended before it."""
    return _replay_ticks(config, actions, (int(tick),), gd)[0]


def _replay_ticks(config: "MatchConfig", actions: Sequence[tuple[int, int, Any]], ticks: Sequence[int],
                  gd: "GameData") -> list["MatchState | None"]:
    """The states at several ticks of one stream from one replay (ticks in any order; None past the end)."""
    from bloonsim.match.snapshot import clone_state

    order = sorted(set(int(t) for t in ticks))
    out: dict[int, Any] = {}
    r = _rollout(config, gd)
    acts = sorted(actions, key=lambda a: (int(a[0]),))  # submit order within a tick is kept (stable sort)
    i = 0
    for t in order:
        while i < len(acts) and int(acts[i][0]) < t:
            r.submit(int(acts[i][1]), acts[i][2], at_tick=int(acts[i][0]))
            i += 1
        while not r.over and r.tick < t:
            r.step(t - r.tick)
        if r.over and r.tick < t:
            out[t] = None
            continue
        if r.tick != t:
            out[t] = None
            continue
        out[t] = clone_state(r.state, drop_events=True)
    return [out[int(t)] for t in ticks]


# ------------------------------------------------------------------------------------------------------------------
# a small spawn pool for replays (the match pool's worker initialiser; inline with workers=0)
# ------------------------------------------------------------------------------------------------------------------

def _call(name: str, args: tuple) -> Any:
    from bloonsim.match import pool as mpool

    err = mpool._W.get("init_error")
    if err is not None:
        raise RuntimeError(f"replay worker start failed: {err[0]}: {err[1]}\n{err[2]}")
    fn = globals()[name]
    return fn(*args, mpool._W["gd"])


def _pool_map(name: str, items: Sequence[tuple], *, workers: int, gd: "GameData",
              window: int | None = None) -> Iterator[Any]:
    """``fn(*item, gd)`` for every item, results in order; on ``workers`` spawn processes (``window`` items submitted
    ahead of the consumer, default 2 x workers) or inline with ``workers == 0``."""
    if int(workers) <= 0:
        for it in items:
            yield globals()[name](*it, gd)
        return
    import multiprocessing as mp
    from collections import deque
    from concurrent.futures import ProcessPoolExecutor

    from bloonsim.match import pool as mpool

    n = max(1, min(int(workers), len(items)))
    ahead = max(n, int(window or 2 * n))
    ctx = mp.get_context("spawn")
    gd_bytes = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL)
    ex = ProcessPoolExecutor(max_workers=n, mp_context=ctx, initializer=mpool._init_worker,
                             initargs=(None, None, None, gd.fingerprint, gd_bytes, None))
    try:
        pending: deque = deque()
        it = iter(items)
        for item in it:
            pending.append(ex.submit(_call, name, item))
            if len(pending) >= ahead:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()
    finally:
        ex.shutdown(wait=True, cancel_futures=True)


# ------------------------------------------------------------------------------------------------------------------
# the sampler
# ------------------------------------------------------------------------------------------------------------------

def _round_starts_job(config: Any, actions: Any, step: int, gd: "GameData") -> tuple[dict[int, int], int]:
    return round_starts(config, actions, gd, step=step)


def _replay_job(config: Any, actions: Any, ticks: tuple[int, ...], gd: "GameData") -> bytes:
    from bloonsim.decision.forkpool import dumps

    return dumps(_replay_ticks(config, actions, ticks, gd), gd)


def config_dict(config: "MatchConfig") -> dict[str, Any]:
    """The configuration as the record's ``config`` group (JSON; the pickle keeps the real object)."""
    return clean(dataclasses.asdict(config))


def position_id(pos: PositionRecord) -> str:
    """The id every record of a position carries: ``<kind>:<match>:<round>:p<side>:t<tick>``."""
    return f"{pos.name}:p{pos.side}" + (f":t{pos.tick}" if pos.tick is not None else "")


def _draw(seed: int, match: int, rnd: int, k: int, slots: int) -> int:
    """One integer in ``[0, slots)`` from the seeded sequence ``(seed, match, round, k)``: the same draw in every
    process and on every worker count (the harness seeds its jitter the same way; the `random` module is not used in
    simulation code, `tests/conformance/test_registries.py`)."""
    from numpy.random import PCG64, Generator, SeedSequence

    return int(Generator(PCG64(SeedSequence([int(seed), int(match), int(rnd), int(k)]))).integers(int(slots)))


def sample_positions(streams: Sequence[Stream], *, buckets: Iterable[int] = range(5, 31), per_bucket: int = 1,
                     sides: Sequence[int] = (0, 1), seed: int = 1, workers: int = 0, gd: "GameData | None" = None,
                     streams_path: str | Path | None = None, step: int = ROUND_STEP,
                     behaviour_hash: str | None = None) -> list[PositionRecord]:
    """Positions by round bucket from ``streams`` (module docstring). ``buckets``: the rounds; ``per_bucket``: ticks
    drawn per (stream, round); ``sides``: a record per side; ``streams_path``: the pickle the records point to
    (``source.streams``); ``workers``: the round-start replays run on that many processes (0: inline)."""
    from bloonsim.analysis._core import get_gd

    gd = get_gd(gd)
    want = sorted(set(int(b) for b in buckets))
    items = [(s.config, s.actions, int(step)) for s in streams]
    out: list[PositionRecord] = []
    for i, (s, (starts, end_tick)) in enumerate(zip(streams, _pool_map("_round_starts_job", items, workers=workers,
                                                                        gd=gd))):
        src = {"streams": str(streams_path) if streams_path is not None else None, "match": i, "tag": s.tag,
               "seed": s.seed, "end_tick": int(end_tick), "end_round": int(s.end_round)}
        cfg = config_dict(s.config)
        for rnd in want:
            if rnd not in starts:
                continue
            start = int(starts[rnd])
            nxt = int(starts.get(rnd + 1, end_tick))
            # the round counter was read every ``step`` ticks: keep that margin away from the next round's start
            hi = min(nxt - int(step), int(end_tick) - 1)
            if hi < start:
                continue
            lo = -(-start // DECISION_TICKS) * DECISION_TICKS  # the first decision tick at or after the start
            if lo > hi:
                lo = start
            slots = max(1, (hi - lo) // DECISION_TICKS + 1)
            for k in range(max(1, int(per_bucket))):
                t = lo + _draw(seed, i, rnd, k, slots) * DECISION_TICKS
                t = min(max(lo, t), hi)
                for side in sides:
                    out.append(PositionRecord(kind="match", map=s.map_name, side=int(side),
                                              params={"match": i, "round": rnd, "k": k} if per_bucket > 1
                                              else {"match": i, "round": rnd},
                                              config=cfg, source=dict(src), tick=int(t),
                                              behaviour_hash=behaviour_hash))
    return out


def replay_positions(positions: Sequence[PositionRecord], streams: Sequence[Stream], *, workers: int = 0,
                     gd: "GameData | None" = None, window: int | None = None
                     ) -> Iterator[tuple[PositionRecord, "MatchState | None"]]:
    """``(position, state)`` for every position in the given order: one replay per match on ``workers`` processes
    (inline with 0), exporting every wanted tick of it; ``window`` matches are replayed ahead of the consumer."""
    from bloonsim.analysis._core import get_gd
    from bloonsim.decision.forkpool import loads

    gd = get_gd(gd)
    by_match: dict[int, list[int]] = {}
    order: list[int] = []
    for p in positions:
        m = int(p.source["match"])
        if m not in by_match:
            by_match[m] = []
            order.append(m)
        if p.tick is not None and int(p.tick) not in by_match[m]:
            by_match[m].append(int(p.tick))
    items = [(streams[m].config, streams[m].actions, tuple(by_match[m])) for m in order]
    pos_of: dict[int, list[PositionRecord]] = {}
    for p in positions:
        pos_of.setdefault(int(p.source["match"]), []).append(p)
    for m, blob in zip(order, _pool_map("_replay_job", items, workers=workers, gd=gd, window=window)):
        states = loads(blob, gd)
        at = dict(zip(by_match[m], states))
        for p in pos_of[m]:
            yield p, (at.get(int(p.tick)) if p.tick is not None else None)


# ------------------------------------------------------------------------------------------------------------------
# files
# ------------------------------------------------------------------------------------------------------------------

def write_positions(path: str | Path, positions: Sequence[PositionRecord],
                    streams: Sequence[Stream] | None = None) -> tuple[Path, Path | None]:
    """``<path>.positions.jsonl`` (one ``PositionRecord`` per line) and, with ``streams``, ``<path>.streams.pkl``;
    every record's ``source.streams`` is set to the pickle's name."""
    from bloonsim.decision.declog import JsonlWriter

    base = Path(path)
    pj = base.with_name(base.name + POSITIONS_SUFFIX)
    ps = None
    if streams is not None:
        ps = write_streams(base.with_name(base.name + STREAMS_SUFFIX), streams)
    with JsonlWriter(pj) as w:
        for p in positions:
            d = p.to_dict()
            if ps is not None:
                d["source"] = {**d["source"], "streams": ps.name}
            w.write(d)
    return pj, ps


def read_positions(path: str | Path) -> tuple[list[PositionRecord], list[Stream] | None]:
    """The positions of ``<path>.positions.jsonl`` (or the file itself) and the streams their ``source`` names
    (looked up next to the file; None when absent)."""
    from bloonsim.decision.declog import read_log

    p = Path(path)
    if not p.name.endswith(POSITIONS_SUFFIX) and not p.exists():
        p = p.with_name(p.name + POSITIONS_SUFFIX)
    positions = [PositionRecord.from_dict(d) for d in read_log(p) if d.get("type") == "position"]
    names = {str(q.source.get("streams")) for q in positions if q.source.get("streams")}
    streams = None
    if len(names) == 1:
        sp = p.with_name(next(iter(names)))
        if sp.exists():
            streams = read_streams(sp)
    return positions, streams


__all__ = ["DECISION_TICKS", "POSITIONS_SUFFIX", "ROUND_STEP", "STREAMS_SUFFIX", "Stream", "config_dict",
           "position_id", "read_positions", "read_streams", "record_streams", "replay_positions", "replay_to_tick",
           "round_starts", "sample_positions", "write_positions", "write_streams"]
