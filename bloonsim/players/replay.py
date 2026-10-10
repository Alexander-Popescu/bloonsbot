"""Replays: record and play back action logs.  [WS5]

A replay file holds ``MatchConfig``, ``GameData.fingerprint``, the per-player ``StampedAction`` lists, and
optional periodic digests. Playing it back must reproduce every digest (determinism test). Human UI sessions
are recorded the same way, so any played game can be re-simulated and debugged.

Two ways to play a log back:
* :func:`play_back` resubmits every action at its recorded *submit* tick in the recorded order, so action ``seq``
  numbers and the pending-action list match the original at every tick. It reproduces every digest of any run.
* :class:`ReplayPlayer` is a ``Player``: it returns a player's recorded actions at their stamped ticks. Driven
  with decision period 1 and reaction delay 0 it reproduces runs that were themselves recorded with reaction delay
  0 (e.g. the human UI).

File format: JSON, ``{"format": "bloonsim-replay", "version": 1, ...}``. Dataclasses and enums are encoded with
their class name and decoded through a whitelist (no arbitrary imports).
"""

from __future__ import annotations

import dataclasses
import enum
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.match.actions import StampedAction
from bloonsim.match.config import MatchConfig

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.match import Match
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo

FORMAT = "bloonsim-replay"
VERSION = 1


@dataclass(slots=True)
class ReplayLog:
    config: MatchConfig
    data_fingerprint: str
    actions: list[StampedAction] = field(default_factory=list)
    digests: dict[int, str] = field(default_factory=dict)  # tick -> state digest
    #: per action (same index): the tick at which it was submitted (``Match.action_log``)  # [WS5]
    submit_ticks: list[int] = field(default_factory=list)
    #: final tick of the recorded run (None if unknown)
    end_tick: int | None = None

    @classmethod
    def from_match(cls, match: "Match") -> "ReplayLog":
        """Snapshot a Match's action log and recorded digests."""
        return cls(config=match.state.config, data_fingerprint=match.gd.fingerprint,
                   actions=[sa for _, sa in match.action_log], submit_ticks=[t for t, _ in match.action_log],
                   digests=dict(match.digests), end_tick=match.tick)

    def actions_of(self, player: int) -> list[StampedAction]:
        return [sa for sa in self.actions if sa.player == player]

    def to_json(self) -> dict[str, Any]:
        return {"format": FORMAT, "version": VERSION, "config": _enc(self.config),
                "data_fingerprint": self.data_fingerprint,
                "actions": [_enc(sa) for sa in self.actions], "submit_ticks": list(self.submit_ticks),
                "digests": {str(k): v for k, v in sorted(self.digests.items())}, "end_tick": self.end_tick}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "ReplayLog":
        if d.get("format") != FORMAT:
            raise ValueError("not a bloonsim replay")
        if d.get("version") != VERSION:
            raise ValueError(f"unsupported replay version {d.get('version')!r}")
        return cls(config=_dec(d["config"]), data_fingerprint=d["data_fingerprint"],
                   actions=[_dec(a) for a in d["actions"]], submit_ticks=[int(t) for t in d.get("submit_ticks", [])],
                   digests={int(k): v for k, v in d.get("digests", {}).items()}, end_tick=d.get("end_tick"))

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(self.to_json(), indent=1, sort_keys=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ReplayLog":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


class ReplayPlayer:
    """Returns the recorded actions of one player at their recorded ticks (requires reaction delay 0,
    decision period 1)."""

    name = "replay"

    def __init__(self, log: ReplayLog, player: int) -> None:
        self.log = log
        self.player = player
        self._by_tick: dict[int, list["Action"]] = {}

    def reset(self, info: "MatchInfo") -> None:
        if self.log.data_fingerprint and info.data_fingerprint and self.log.data_fingerprint != info.data_fingerprint:
            raise ValueError("replay was recorded with different game data")
        self._by_tick = {}
        for sa in sorted(self.log.actions_of(self.player), key=lambda a: (a.tick, a.seq)):
            self._by_tick.setdefault(sa.tick, []).append(sa.action)

    def act(self, obs: "Observation") -> Sequence["Action"]:
        return tuple(self._by_tick.pop(obs.tick, ()))


def play_back(log: ReplayLog, gd: "GameData", *, until_tick: int | None = None, check_digests: bool = True,
              **match_options: Any) -> "Match":
    """Re-run a log exactly (submit ticks and order preserved). With ``check_digests`` every recorded digest is
    compared (``AssertionError`` on the first mismatch). Stops at ``until_tick`` (default: the recorded end tick,
    or the match result)."""
    from bloonsim.match.match import Match

    if log.data_fingerprint and log.data_fingerprint != gd.fingerprint:
        raise ValueError("replay was recorded with different game data")
    if log.submit_ticks and len(log.submit_ticks) != len(log.actions):
        raise ValueError("submit_ticks and actions differ in length")
    opts = dict(match_options)
    every = _digest_period(log.digests)
    if check_digests and every and "digest_every" not in opts:
        opts["digest_every"] = every
    match = Match.new(log.config, gd, **opts)
    submit = log.submit_ticks or [sa.tick for sa in log.actions]
    entries = sorted(zip(submit, log.actions), key=lambda e: e[1].seq)
    end = until_tick if until_tick is not None else log.end_tick
    i = 0
    while match.result is None:
        while i < len(entries) and entries[i][0] <= match.tick:
            sa = entries[i][1]
            match.submit(sa.player, [sa.action], at_tick=sa.tick)
            i += 1
        if end is not None and match.tick >= end:
            break
        if end is None and i >= len(entries) and not match.state.pending_actions:
            break
        match.step()
        if check_digests:
            want = log.digests.get(match.tick)
            if want is not None and match.digests.get(match.tick) != want:
                raise AssertionError(f"replay digest mismatch at tick {match.tick}")
    return match


def _digest_period(digests: dict[int, str]) -> int | None:
    ticks = sorted(t for t in digests if t > 0)
    if not ticks:
        return None
    from math import gcd

    g = 0
    for t in ticks:
        g = gcd(g, t)
    return g or None


# ---- JSON encoding with a class whitelist ----

def _registry() -> dict[str, type]:
    from bloonsim.match import actions as A
    from bloonsim.match import config as C
    from bloonsim.unknowns import UnknownsConfig

    classes: list[type] = [StampedAction, C.Loadout, C.MatchConfig, C.VisibilityConfig, C.Visibility, UnknownsConfig]
    classes += list(A.ACTION_TYPES)
    return {c.__name__: c for c in classes}


def _enc(obj: Any) -> Any:
    if isinstance(obj, enum.Enum):
        return {"__enum__": type(obj).__name__, "value": obj.value}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {"__dc__": type(obj).__name__,
                **{f.name: _enc(getattr(obj, f.name)) for f in dataclasses.fields(obj)}}
    if isinstance(obj, tuple):
        return {"__tuple__": [_enc(x) for x in obj]}
    if isinstance(obj, list):
        return [_enc(x) for x in obj]
    if isinstance(obj, dict):
        if all(isinstance(k, str) for k in obj):
            return {"__dict__": {k: _enc(v) for k, v in obj.items()}}
        return {"__items__": [[_enc(k), _enc(v)] for k, v in obj.items()]}
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    raise TypeError(f"cannot encode {type(obj).__qualname__} in a replay")


def _dec(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_dec(x) for x in obj]
    if not isinstance(obj, dict):
        return obj
    reg = _registry()
    if "__enum__" in obj:
        cls = reg[obj["__enum__"]]
        return cls(obj["value"])
    if "__dc__" in obj:
        cls = reg.get(obj["__dc__"])
        if cls is None:
            raise ValueError(f"replay: class {obj['__dc__']!r} is not allowed")
        kwargs = {k: _dec(v) for k, v in obj.items() if k != "__dc__"}
        return cls(**kwargs)
    if "__tuple__" in obj:
        return tuple(_dec(x) for x in obj["__tuple__"])
    if "__dict__" in obj:
        return {k: _dec(v) for k, v in obj["__dict__"].items()}
    if "__items__" in obj:
        return {_dec(k): _dec(v) for k, v in obj["__items__"]}
    raise ValueError(f"replay: unexpected object {sorted(obj)!r}")
