"""Cached meta-vs-meta snapshots for the training-shaped benchmarks.  [perf]

A snapshot is the ``MatchState`` of a scripted ``meta`` vs ``meta`` match (seed 13, decisions every 6 ticks, as the
goldens) at the first tick of a round, plus both players' internal state, so the benchmark can continue the match
with the same scripted players ("step with players") or without them.

Cache: ``scratch/bench_cache/<fingerprint12>_<strategy>-<hash8>_<map>_s<seed>_r<round>.pkl``. The hash covers the
strategy JSON and the opening book (both change the players' decisions). A cached file whose version or key does not
match is regenerated. A round the match never reaches (it ended earlier) is cached as an "unreached" marker.

The players hold closures (placement geometry) and the GameData, which do not pickle: a player is saved as its
attribute dict minus the GameData-derived members (``knowledge``, ``planner``, ``_fine_planner``, ``_gd`` ...), and
restored by building a fresh ``ScriptedPlayer``, calling ``reset(match.info(i))`` (which rebuilds those members
deterministically) and writing the saved attributes back. tests/bench checks that a restored continuation is
digest-identical to the live one.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pickle
import time
from pathlib import Path
from typing import Any, Callable, Iterable

CACHE_VERSION = 1
REPO = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = REPO / "scratch" / "bench_cache"
SEED = 13
DECISION_PERIOD = 6
STRATEGY = "meta"
#: ScriptedPlayer members rebuilt by reset() from the GameData (closures, the GameData itself) or the constructor
_PLAYER_EXCLUDE = frozenset({"knowledge", "planner", "_fine_planner", "_gd", "_knowledge_override", "_book", "cfg",
                             "info", "side_transform"})


def strategy_hash(strategy: str = STRATEGY) -> str:
    from bloonsim.maps_ai.book import BOOK_PATH
    from bloonsim.players.scripted import opponent_script

    h = hashlib.sha256()
    for p in (opponent_script(strategy), Path(BOOK_PATH)):
        h.update(p.read_bytes() if p.is_file() else b"-")
    return h.hexdigest()


def cache_key(gd: Any, map_name: str, rnd: int, strategy: str = STRATEGY, seed: int = SEED) -> dict[str, Any]:
    return {"version": CACHE_VERSION, "fingerprint": gd.fingerprint, "strategy": strategy,
            "strategy_hash": strategy_hash(strategy), "map": map_name, "seed": seed, "round": int(rnd)}


def cache_path(key: dict[str, Any], cache_dir: Path = DEFAULT_CACHE) -> Path:
    return Path(cache_dir) / (f"{key['fingerprint'][:12]}_{key['strategy']}-{key['strategy_hash'][:8]}_"
                              f"{key['map']}_s{key['seed']}_r{key['round']:02d}.pkl")


@dataclasses.dataclass
class Snapshot:
    key: dict[str, Any]
    reached: bool
    state_bytes: bytes = b""
    player_bytes: tuple[bytes, bytes] = (b"", b"")
    slots: tuple[tuple[int, int], tuple[int, int]] = ((0, 0), (0, 0))
    meta: dict[str, Any] = dataclasses.field(default_factory=dict)

    def state(self) -> Any:
        """A fresh, private ``MatchState`` (``config.core`` is None: set it per engine)."""
        return pickle.loads(self.state_bytes)

    def players(self, gd: Any, match: Any) -> tuple[Any, Any]:
        """Fresh ``PlayerSlot`` pair continuing the snapshot's scripted players on ``match``."""
        from bloonsim.match.runner import PlayerSlot
        from bloonsim.players.scripted import ScriptedPlayer, load_strategy

        out = []
        for i in (0, 1):
            p = ScriptedPlayer(load_strategy(self.key["strategy"]), gd=gd)
            p.reset(match.info(i))
            for k, v in pickle.loads(self.player_bytes[i]).items():
                setattr(p, k, v)
            nd, lo = self.slots[i]
            out.append(PlayerSlot(p, decision_period_ticks=DECISION_PERIOD, next_decision_tick=nd,
                                  last_observed_tick=lo))
        return out[0], out[1]


def _player_blob(p: Any) -> bytes:
    return pickle.dumps({k: v for k, v in vars(p).items() if k not in _PLAYER_EXCLUDE}, pickle.HIGHEST_PROTOCOL)


def field_counts(ms: Any) -> dict[str, int]:
    """Alive bloons, live projectiles, live tasks and towers over both fields."""
    bl = pr = ta = tw = 0
    for s in ms.sides:
        b = s.bloons
        n = int(b.n)
        bl += int(b.alive[:n].sum()) if n else 0
        ta += len(s.tasks)
        pr += sum(1 for t in s.tasks.values() if getattr(t, "kind", None) == "projectile")
        tw += len(s.towers)
    return {"bloons": bl, "projectiles": pr, "tasks": ta, "towers": tw}


def make_snapshot(m: Any, slots: Any, key: dict[str, Any]) -> Snapshot:
    from bloonsim.match.snapshot import clone_state

    ms = clone_state(m.state)
    ms.config = dataclasses.replace(ms.config, core=None)
    meta = {"tick": ms.tick, "round": ms.round.current, "lives": [p.lives for p in ms.players],
            "cash": [round(float(p.cash), 1) for p in ms.players], **field_counts(ms),
            "tower_types": sorted({f"{t.type_name}{''.join(map(str, t.upgrade_seq))}"
                                   for s in ms.sides for t in s.towers.values()})}
    return Snapshot(key=key, reached=True, state_bytes=pickle.dumps(ms, pickle.HIGHEST_PROTOCOL),
                    player_bytes=(_player_blob(slots[0].player), _player_blob(slots[1].player)),
                    slots=tuple((s.next_decision_tick, s.last_observed_tick) for s in slots),  # type: ignore[arg-type]
                    meta=meta)


def save(snap: Snapshot, cache_dir: Path = DEFAULT_CACHE) -> Path:
    p = cache_path(snap.key, cache_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(pickle.dumps(snap, pickle.HIGHEST_PROTOCOL))
    tmp.replace(p)
    return p


def config_is_current(ms: Any) -> bool:
    """False when a pickled state's config dataclasses predate the current fields.

    A pickle made before a field was added (``UnknownsConfig.round_timer_list``, 2026-10) unpickles without error
    and fails later, in ``dataclasses.replace``; the loaders treat it as stale and regenerate."""
    def ok(obj: Any) -> bool:
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            for f in dataclasses.fields(obj):
                if not hasattr(obj, f.name) or not ok(getattr(obj, f.name)):
                    return False
        return True
    return ok(getattr(ms, "config", None))


def load(key: dict[str, Any], cache_dir: Path = DEFAULT_CACHE) -> Snapshot | None:
    p = cache_path(key, cache_dir)
    if not p.is_file():
        return None
    try:
        snap = pickle.loads(p.read_bytes())
        if not isinstance(snap, Snapshot) or snap.key != key:
            return None
        if snap.reached and not config_is_current(snap.state()):
            return None
    except Exception:  # noqa: BLE001 - a stale pickle (engine classes changed): regenerate
        return None
    return snap


def meta_match(gd: Any, map_name: str, max_round: int | None, strategy: str = STRATEGY, seed: int = SEED,
               core: str | None = None) -> tuple[Any, Any]:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    a, b = load_strategy(strategy), load_strategy(strategy)
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(tuple(a.towers)), Loadout(tuple(b.towers))), seed=seed,
                      max_round=max_round, core=core)
    m = Match.new(cfg, gd)
    slots = (PlayerSlot(ScriptedPlayer(a, gd=gd), decision_period_ticks=DECISION_PERIOD),
             PlayerSlot(ScriptedPlayer(b, gd=gd), decision_period_ticks=DECISION_PERIOD))
    start_players(m, slots)
    return m, slots


def ensure(gd: Any, map_name: str, rounds: Iterable[int], *, strategy: str = STRATEGY, seed: int = SEED,
           cache_dir: Path = DEFAULT_CACHE, core: str | None = "cpp",
           log: Callable[[str], None] = print) -> dict[int, Snapshot]:
    """The snapshots of ``rounds`` on ``map_name`` (cached, else generated by playing the match once; the C++ hot
    loops are digest-identical to the Python engine, so ``core`` only changes the generation time)."""
    from bloonsim import core as _core
    from bloonsim.match.runner import drive

    if core == "cpp" and not _core.available():
        core = None
    rounds = sorted(set(int(r) for r in rounds))
    out: dict[int, Snapshot] = {}
    want = []
    for r in rounds:
        key = cache_key(gd, map_name, r, strategy, seed)
        snap = load(key, cache_dir)
        if snap is None:
            want.append(r)
        else:
            out[r] = snap
    if not want:
        return out
    t0 = time.perf_counter()
    m, slots = meta_match(gd, map_name, max(want) + 2, strategy, seed, core)
    left = list(want)
    while left and m.result is None:
        drive(m, slots, 1)
        while left and m.state.round.current >= left[0]:
            r = left.pop(0)
            snap = make_snapshot(m, slots, cache_key(gd, map_name, r, strategy, seed))
            snap.meta["generated_s"] = round(time.perf_counter() - t0, 1)
            save(snap, cache_dir)
            out[r] = snap
            log(f"  snapshot {map_name} round {r}: tick {snap.meta['tick']}, towers {snap.meta['towers']}, "
                f"bloons {snap.meta['bloons']}, lives {snap.meta['lives']} ({snap.meta['generated_s']} s)")
    for r in left:
        res = m.state.result
        snap = Snapshot(key=cache_key(gd, map_name, r, strategy, seed), reached=False,
                        meta={"ended_round": m.state.round.current, "ended_tick": m.state.tick,
                              "result": None if res is None else f"winner={res.winner} reason={res.reason}"})
        save(snap, cache_dir)
        out[r] = snap
        log(f"  snapshot {map_name} round {r}: not reached ({snap.meta})")
    return out
