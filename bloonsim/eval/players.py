"""Player factories of the evaluation harness (``PlayerSpec.factory = "bloonsim.eval.players:player"``).

``player(spec, gd)`` reads ``spec.params`` (``(key, value)`` pairs) and builds, by ``kind``:

* ``scripted``: ``ScriptedPlayer`` of ``strategy`` (``meta``, ``easy``, ``pool:<name>`` = ``tests/ws7/strategies``,
  or a JSON path); ``build_until_round`` drops build steps whose ``min_round`` is later (a planted weakness for
  tests), ``rushes=False`` drops its scheduled rushes;
* ``search``: the decision player (:class:`bloonsim.decision.player.SearchPlayer`) with ``preset`` (a
  :func:`bloonsim.decision.config.preset` string such as ``"default"`` or ``"default,kill_lives_margin=0.3"``);
  thinks run inline, bound to the match's Rollout by the pool;
* ``br``: :class:`BestResponsePlayer` with ``finder`` (``greedy`` | ``search`` | ``auto``) plus finder options;
* ``factory``: ``params["factory"]`` (``"module:function"``) called as ``fn(spec, gd)`` -- any other player;
* ``replay``: interface stub (:class:`ReplayPlayer`).

Every player is wrapped in a :class:`Recorder`, whose ``eval_report()`` (returned by the pool in
``MatchOutcome.reports``) holds the player's leaks and, for a best-response player, its attempts. Reports are
deterministic (no wall times).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.decision.player import KillOrder, SearchPlayer
from bloonsim.eval.killfinder import GreedyKillFinder, KillFinder, external_finder, family_of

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
    ``(tick, round, lives lost since the previous observation)`` (tick granularity = the decision period)."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = getattr(inner, "name", type(inner).__name__)
        self._leaks: list[tuple[int, int, int]] = []
        self._last: int | None = None

    def __getattr__(self, key: str) -> Any:  # only for attributes the recorder does not have (bind_match, cfg, ...)
        if key == "inner":
            raise AttributeError(key)
        return getattr(self.inner, key)

    def reset(self, info: "MatchInfo") -> None:
        self._leaks = []
        self._last = None
        self.inner.reset(info)

    def act(self, obs: "Observation") -> Sequence["Action"]:
        lives = obs.me.lives
        if lives is not None:
            if self._last is not None and lives < self._last:
                self._leaks.append((obs.tick, obs.round, self._last - lives))
            self._last = lives
        return self.inner.act(obs)

    def eval_report(self) -> dict[str, Any]:
        rep: dict[str, Any] = {"name": self.name, "leaks": list(self._leaks)}
        inner = getattr(self.inner, "eval_report", None)
        if inner is not None:
            rep.update(inner())
        return rep


# ----------------------------------------------------------------------------------------------------------------
# best-response opponent
# ----------------------------------------------------------------------------------------------------------------

class BestResponsePlayer(SearchPlayer):
    """An eco line (``base`` strategy without its scheduled rushes) plus a kill finder against the evaluated bot.

    ``finder`` = a :class:`bloonsim.eval.killfinder.KillFinder` (greedy stub, dec-kill's finder): asked at every
    decision while no rush is in progress; a plan becomes a ``KillOrder`` (the decision player's machinery) and an
    attempt. ``finder="search"``: no external finder; the decision layer's own fork-verified kill check runs
    (``SearchPlayer`` with ``attack=True, defence=False``) and its kill orders are the attempts."""

    name = "br"

    def __init__(self, finder: KillFinder | str, *, gd: "GameData | None" = None, base: str = "meta",
                 preset_name: str = "attack_only") -> None:
        from bloonsim.decision.config import preset

        self.finder: KillFinder | None = None if finder == "search" else finder  # type: ignore[assignment]
        label = "search" if self.finder is None else self.finder.name
        scfg = preset(preset_name if self.finder is None else "off")
        scfg = dataclasses.replace(scfg, name=f"br-{label}", base=base, base_rushes=False)
        super().__init__(scfg, gd=gd, name=f"br:{label}")
        self.attempts: list[dict[str, Any]] = []

    def reset(self, info: "MatchInfo") -> None:
        super().reset(info)
        self.attempts = []
        if self.finder is not None:
            self.finder.reset(info)

    def _act(self, obs: "Observation") -> Sequence["Action"]:
        if (self.finder is not None and self.info is not None and not obs.match_over
                and obs.tick >= self._next_think and self._kill is None):
            plan = self.finder.find(obs, self)
            if plan is not None and plan.sends:
                dt = self._dt()
                self._kill = KillOrder(sends=list(plan.sends), boost=plan.boost, created=obs.tick,
                                       expires=obs.tick + int(round(plan.expires_s / dt)), label=plan.label,
                                       cost=plan.cost)
                self.attempts.append({"tick": obs.tick, "round": obs.round, "family": plan.family,
                                      "label": plan.label, "cost": round(plan.cost, 1), "lethal": plan.lethal,
                                      "target_lives": obs.opponent.lives})
        return super()._act(obs)

    def _eco(self, obs: "Observation", budget: Any, out: list) -> None:
        if self.finder is not None and self.finder.saving(obs, self):
            return
        super()._eco(obs, budget, out)

    def eval_report(self) -> dict[str, Any]:
        if self.finder is not None:
            return {"br": {"finder": self.finder.name, "verified": bool(self.finder.verified),
                           "attempts": list(self.attempts),
                           "lethal_found": any(a["lethal"] for a in self.attempts),
                           "checkpoints": list(getattr(self.finder, "checkpoints", ()))}}
        # search: kill orders "t<tick> r<round> kill <key> $<cost>", lethal verdicts from the kill thinks
        attempts = []
        for o in self.orders:
            parts = o.split()
            if len(parts) >= 4 and parts[2] == "kill":
                key = parts[3]
                attempts.append({"tick": int(parts[0][1:]), "round": int(parts[1][1:]), "family": _key_family(key),
                                 "label": key, "cost": float(parts[4].lstrip("$")) if len(parts) > 4 else 0.0,
                                 "lethal": True, "target_lives": None})
        lethal = any(t.kind == "kill" and t.outcome.startswith("lethal") for t in self.thinks)
        return {"br": {"finder": "search", "verified": True, "attempts": attempts, "lethal_found": lethal,
                       "kill_thinks": sum(1 for t in self.thinks if t.kind == "kill")}}


def _key_family(key: str) -> str:
    """``RushOption.key`` (e.g. ``"ZebraGroup1x4+regrow+boost"``) -> family label."""
    name = key.split("x", 1)[0] if "x" in key else key
    rest = key.lower()
    return family_of(name, camo="camo" in rest, regrow="regrow" in rest, boost="boost" in rest)


def make_finder(name: str, params: dict[str, Any]) -> KillFinder | str:
    """``greedy`` -> the stub; ``search`` -> the decision layer's kill check; ``auto`` -> dec-kill's finder if it
    exists, else the stub."""
    if name == "search":
        return "search"
    if name == "auto":
        ext = external_finder(params)
        if ext is not None:
            return ext
        name = "greedy"
    if name != "greedy":
        raise ValueError(f"unknown kill finder {name!r} (greedy | search | auto)")
    return GreedyKillFinder(**params)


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


def build_inner(spec: "PlayerSpec", gd: "GameData") -> Any:
    p = dict(spec.params)
    kind = p.pop("kind", "scripted")
    if kind == "scripted":
        from bloonsim.players.scripted import ScriptedPlayer

        cfg = scripted_config(p.pop("strategy", spec.strategy), tower_powers=spec.tower_powers,
                              build_until_round=p.pop("build_until_round", None), rushes=p.pop("rushes", True))
        return ScriptedPlayer(cfg, gd=gd)
    if kind == "search":
        from bloonsim.decision.config import preset

        return SearchPlayer(preset(p.pop("preset", "default")), gd=gd)
    if kind == "br":
        finder = make_finder(p.pop("finder", "greedy"), {k: v for k, v in p.items() if k not in ("base",)})
        return BestResponsePlayer(finder, gd=gd, base=p.get("base", "meta"))
    if kind == "factory":
        from bloonsim.engine.phases import resolve

        return resolve(p["factory"])(spec, gd)
    if kind == "replay":
        return ReplayPlayer(p.get("path", ""), gd=gd)
    raise ValueError(f"unknown player kind {kind!r}")


def player(spec: "PlayerSpec", gd: "GameData") -> Recorder:
    """The pool factory: :func:`build_inner` wrapped in a :class:`Recorder`."""
    return Recorder(build_inner(spec, gd))


def loadout(spec: "PlayerSpec", gd: "GameData") -> tuple[str, ...]:
    """The tower loadout of the player ``spec`` builds (its strategy's tower list)."""
    p = player(spec, gd)
    cfg = getattr(p, "cfg", None)
    towers = tuple(getattr(cfg, "towers", ()) or ())
    if not towers:
        raise ValueError(f"player {p.name!r} has no tower list (cfg.towers); give the factory player one")
    return towers
