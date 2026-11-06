"""Player factories of the evaluation harness (``PlayerSpec.factory = "bloonsim.eval.players:player"``).

``player(spec, gd)`` reads ``spec.params`` (``(key, value)`` pairs) and builds, by ``kind``:

* ``scripted``: ``ScriptedPlayer`` of ``strategy`` (``meta``, ``easy``, ``pool:<name>`` = ``tests/ws7/strategies``,
  or a JSON path); ``build_until_round`` drops build steps whose ``min_round`` is later (a planted weakness for
  tests), ``rushes=False`` drops its scheduled rushes;
* ``search``: the root player (:class:`bloonsim.search.player.RootPlayer`, W10: ``search.root.decide`` every
  decision period and on every event, forks bound to the match's Rollout by the pool); ``loadout="map"`` makes it
  play the match's loadout (set by the harness; :func:`loadout` with the map); the ``preset`` is the deleted decision
  player's and is ignored;
* ``factory``: ``params["factory"]`` (``"module:function"``) called as ``fn(spec, gd)`` -- any other player;
* ``replay``: interface stub (:class:`ReplayPlayer`);
* ``pro``: :class:`bloonsim.players.pro.ProReplayPlayer` on the record / slot the harness chose (``dataset``,
  ``match_id``, ``slot``, ``name``, ``rank``, ``side`` and the spec's options).

The best-response kill-finder opponent (``br``) and the ``line=`` scripted line player were deleted with the
decision player's kill scans (W10).

Every player is wrapped in a :class:`Recorder`, whose ``eval_report()`` (returned by the pool in
``MatchOutcome.reports``) holds the player's leaks. Reports are deterministic (no wall times).
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.match.pool import PlayerSpec
    from bloonsim.players.base import MatchInfo

FACTORY = "bloonsim.eval.players:player"


# ----------------------------------------------------------------------------------------------------------------
# recorder
# ----------------------------------------------------------------------------------------------------------------

class Recorder:
    """Forwards everything to the wrapped player and records its own lives per observation: ``leaks`` =
    ``(tick, round, lives lost since the previous observation)`` (tick granularity = the decision period).

    ``log_dir`` (``EvalConfig.log_dir``; the ``log_dir`` / ``log_game`` / ``log_seed`` params of the player spec):
    a decision player (anything with a ``log_sink`` attribute) writes its decision log to
    ``<log_dir>/<game>.decisions.jsonl``; the file is closed when the pool collects ``eval_report()`` at the end of
    the match."""

    def __init__(self, inner: Any, *, log_dir: str | None = None, game: str | None = None,
                 seed: int | None = None, follow_loadout: bool = False) -> None:
        self.inner = inner
        self.name = getattr(inner, "name", type(inner).__name__)
        self._leaks: list[tuple[int, int, int]] = []
        self._last: int | None = None
        self.log_dir = log_dir
        self.game = game
        self.seed = seed
        self._sink: Any = None
        #: ``loadout=map`` (``decision/loadouts.py``): at ``reset`` the player follows the match's loadout
        #: (``MatchInfo.my_towers``, which the harness set to the table's choice for the map / side)
        self.follow_loadout = bool(follow_loadout)

    def __getattr__(self, key: str) -> Any:  # only for attributes the recorder does not have (bind_match, cfg, ...)
        if key == "inner":
            raise AttributeError(key)
        return getattr(self.inner, key)

    @property
    def log_path(self) -> Any:
        if not self.log_dir:
            return None
        from pathlib import Path

        game = str(self.game or self.name)
        for ch in ":,= /":
            game = game.replace(ch, "_")
        return Path(self.log_dir) / f"{game}.decisions.jsonl"

    def reset(self, info: "MatchInfo") -> None:
        self._leaks = []
        self._last = None
        if self.log_dir and hasattr(self.inner, "log_sink"):
            from bloonsim.decision.declog import FileSink

            self._close_log()
            self._sink = FileSink(self.log_path)
            self.inner.log_sink = self._sink
            self.inner.log_match_id = str(self.game or self.name)
            self.inner.log_seed = self.seed
        if self.follow_loadout:
            from bloonsim.decision.loadouts import follow

            follow(self.inner, info.my_towers)
        self.inner.reset(info)

    def _close_log(self) -> None:
        if self._sink is None:
            return
        log = getattr(self.inner, "log", None)
        if log is not None:
            log.close()  # closes the sink
        else:
            self._sink.close()
        self._sink = None

    def act(self, obs: "Observation") -> Sequence["Action"]:
        lives = obs.me.lives
        if lives is not None:
            if self._last is not None and lives < self._last:
                self._leaks.append((obs.tick, obs.round, self._last - lives))
            self._last = lives
        return self.inner.act(obs)

    def eval_report(self) -> dict[str, Any]:
        self._close_log()
        rep: dict[str, Any] = {"name": self.name, "leaks": list(self._leaks)}
        if self.log_dir and hasattr(self.inner, "log_sink"):
            rep["decision_log"] = str(self.log_path)
        inner = getattr(self.inner, "eval_report", None)
        if inner is not None:
            rep.update(inner())
        return rep


_NUM = re.compile(r"\d+")


def key_family(key: str) -> str:
    """A rush key -> its family label: the variant names without counts and variant numbers, the spacing when not
    all-out, ``+boost`` (``"4xZebraGroup1+2xRainbowGroup1|spaced:2|boost:first"`` ->
    ``"ZebraGroup+RainbowGroup spaced:2 +boost"``)."""
    parts = key.split("|")
    names = []
    for tok in parts[0].split("+"):
        m = re.match(r"^\d+x(.+)$", tok) or re.match(r"^(.+?)x\d+", tok)
        name = _NUM.sub("", m.group(1) if m else tok)
        if name and name.lower() not in ("boost", "camo", "regrow") and name not in names:
            names.append(name)
    low = key.lower()
    out = "+".join(names) or key
    if "camo" in low:
        out += " camo"
    if "regrow" in low:
        out += " regrow"
    spacing = parts[1] if len(parts) > 1 else "allout"
    if spacing != "allout":
        out += f" {spacing}"
    if "boost" in low:
        out += " +boost"
    return out


# ----------------------------------------------------------------------------------------------------------------
# replay stub
# ----------------------------------------------------------------------------------------------------------------

class ReplayPlayer:
    """**Interface stub** for replay-driven opponents (human replays are another agent's work).

    Contract: ``ReplayPlayer(path, gd=gd)`` loads a recorded human game (one side's timestamped actions plus the
    map / loadout), ``reset(info)`` picks the side and checks the map and loadout, ``act(obs)`` returns the recorded
    actions whose time has come (re-anchored to round starts so a different opponent does not shift the build),
    and adapts placements that the evaluated bot's board makes illegal. The harness needs nothing else: the
    loadout comes from ``cfg.towers`` (the recorded loadout), results from the pool."""

    def __init__(self, path: str, *, gd: Any = None) -> None:
        raise NotImplementedError(
            f"replay opponents are not implemented yet (replay {path!r}); see bloonsim.eval.players.ReplayPlayer")


# ----------------------------------------------------------------------------------------------------------------
# factory
# ----------------------------------------------------------------------------------------------------------------

def scripted_config(strategy: str, *, tower_powers: bool = True, build_until_round: int | None = None,
                    rushes: bool = True) -> Any:
    from bloonsim.decision.arena import strategy_config
    from bloonsim.players.scripted import PowerPolicy

    cfg = strategy_config(strategy)
    if not tower_powers:
        cfg = dataclasses.replace(cfg, tower_boost=PowerPolicy(enabled=False), red_hot_spikes=PowerPolicy(enabled=False))
    if build_until_round is not None:
        cfg = dataclasses.replace(cfg, build=tuple(s for s in cfg.build if s.min_round <= int(build_until_round)))
    if not rushes:
        cfg = dataclasses.replace(cfg, rushes=(), rush_schedule=())
    return cfg


def _default_towers() -> tuple[str, ...]:
    """The root player's default loadout (the decision player's base config, ``decision.lines.BOT_BASE``)."""
    from bloonsim.decision.arena import strategy_config
    from bloonsim.decision.lines import BOT_BASE

    try:
        return tuple(strategy_config(BOT_BASE).towers)
    except Exception:  # noqa: BLE001 - no base config: the meta strategy's
        return tuple(strategy_config("meta").towers)


def build_inner(spec: "PlayerSpec", gd: "GameData") -> Any:
    p = dict(spec.params)
    kind = p.pop("kind", "scripted")
    if kind == "scripted":
        from bloonsim.players.scripted import ScriptedPlayer

        cfg = scripted_config(p.pop("strategy", spec.strategy), tower_powers=spec.tower_powers,
                              build_until_round=p.pop("build_until_round", None), rushes=p.pop("rushes", True))
        return ScriptedPlayer(cfg, gd=gd)
    if kind == "search":
        from bloonsim.search.player import RootPlayer

        return RootPlayer(gd, workers=int(p.pop("fork_workers", 0) or 0), towers=_default_towers())
    if kind == "br":
        raise ValueError("the best-response kill-finder opponent (br) was deleted with the kill scans (W10)")
    if kind == "factory":
        from bloonsim.engine.phases import resolve

        return resolve(p["factory"])(spec, gd)
    if kind == "replay":
        return ReplayPlayer(p.get("path", ""), gd=gd)
    if kind == "pro":  # one recorded pro slot's inputs, open loop (players/pro.py; the harness picked the record)
        from bloonsim.players.pro import ProReplayPlayer

        return ProReplayPlayer.from_params(p, gd)
    raise ValueError(f"unknown player kind {kind!r}")


def player(spec: "PlayerSpec", gd: "GameData") -> Recorder:
    """The pool factory: :func:`build_inner` wrapped in a :class:`Recorder` (the ``log_dir`` / ``log_game`` /
    ``log_seed`` params are the recorder's, never the player's). ``obs_noise`` (an
    :class:`~bloonsim.eval.noise.ObsNoiseSpec` string) with ``obs_noise_seed`` (the match seed): the player sees
    its Observations through a :class:`~bloonsim.eval.noise.NoisyPlayer` inside the Recorder (no wrapper when the
    spec is empty)."""
    p = dict(spec.params)
    log_dir = p.pop("log_dir", None)
    game = p.pop("log_game", None)
    seed = p.pop("log_seed", None)
    obs_noise = p.pop("obs_noise", None)
    noise_seed = p.pop("obs_noise_seed", None)
    lo = p.pop("loadout", None)  # ``loadout=map``: decision/loadouts.py (the Recorder makes the player follow it)
    if lo is not None and (lo != "map" or p.get("kind") != "search"):
        raise ValueError(f"player param loadout={lo!r}: only 'map', on a decision-player (search) spec")
    ln = p.pop("line", None)
    if ln is not None and p.get("kind") != "search":
        raise ValueError(f"player param line={ln!r}: only on a decision-player (search) spec")
    # [W10] ``line=`` (a ``proline`` seat's recorded line reference) names the record the seat was drawn from; the
    # root player plays its own decisions on that record's loadout, sides and rules (the line player was deleted)
    if len(p) != len(spec.params):
        spec = dataclasses.replace(spec, params=tuple(sorted(p.items())))
    inner = build_inner(spec, gd)
    if obs_noise:
        from bloonsim.eval.noise import wrap

        inner = wrap(inner, str(obs_noise), noise_seed)
    return Recorder(inner, log_dir=log_dir, game=game, seed=seed, follow_loadout=lo == "map")


def loadout(spec: "PlayerSpec", gd: "GameData", map_name: str | None = None,
            side: str | None = None) -> tuple[str, ...]:
    """The tower loadout of the player ``spec`` builds (its strategy's tower list); a ``loadout=map`` spec with
    ``map_name`` given: ``decision.loadouts.choose(map_name, side)`` (the tower list when the table has no row)."""
    p = player(spec, gd)
    cfg = getattr(p, "cfg", None)
    towers = tuple(getattr(cfg, "towers", ()) or ())
    if not towers:
        raise ValueError(f"player {p.name!r} has no tower list (cfg.towers); give the factory player one")
    if map_name is not None and dict(spec.params).get("loadout") == "map":
        from bloonsim.decision.loadouts import choose

        return choose(map_name, side, fallback=towers)
    return towers
