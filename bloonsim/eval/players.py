"""Player factories of the evaluation harness (``PlayerSpec.factory = "bloonsim.eval.players:player"``).

``player(spec, gd)`` reads ``spec.params`` (``(key, value)`` pairs) and builds, by ``kind``:

* ``scripted``: ``ScriptedPlayer`` of ``strategy`` (``meta``, ``easy``, ``pool:<name>`` = ``tests/ws7/strategies``,
  or a JSON path); ``build_until_round`` drops build steps whose ``min_round`` is later (a planted weakness for
  tests), ``rushes=False`` drops its scheduled rushes;
* ``search``: the decision player (:class:`bloonsim.decision.player.SearchPlayer`) with ``preset`` (a
  :func:`bloonsim.decision.config.preset` string such as ``"default"`` or ``"default,kill_save_payouts=3"``);
  thinks run inline, bound to the match's Rollout by the pool; ``loadout="map"`` makes it play the match's loadout
  (the per-map table of :mod:`bloonsim.decision.loadouts`, set by the harness; :func:`loadout` with the map);
  ``line="<path>" | "pro_full:<match>/<slot>"`` makes it play that stored line on every map, with the line's
  scheduled rushes, and bring the line's towers (``decision.planner.install_line``; a ``pro_full:`` line is the
  full recorded line of a pro slot, ``decision.prolines.full_line``, built on demand when its file is missing);
* ``br``: :class:`BestResponsePlayer` with ``finder`` (``killfinder`` = the exact kill finder, default |
  ``greedy`` = the fallback stub | ``external``) plus options (``SearchConfig`` overrides for the
  first two, :class:`~bloonsim.eval.killfinder.GreedyKillFinder` arguments for the stub);
* ``factory``: ``params["factory"]`` (``"module:function"``) called as ``fn(spec, gd)`` -- any other player;
* ``replay``: interface stub (:class:`ReplayPlayer`);
* ``pro``: :class:`bloonsim.players.pro.ProReplayPlayer` on the record / slot the harness chose (``dataset``,
  ``match_id``, ``slot``, ``name``, ``rank``, ``side`` and the spec's options).

Every player is wrapped in a :class:`Recorder`, whose ``eval_report()`` (returned by the pool in
``MatchOutcome.reports``) holds the player's leaks and, for a best-response player, its attempts. Reports are
deterministic (no wall times).
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.decision.player import KillOrder, ScriptedBasePlayer
from bloonsim.eval.killfinder import GreedyKillFinder, KillFinder, external_finder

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
    a decision player (anything with a ``log_sink`` attribute: ``SearchPlayer`` and its best-response subclass)
    writes its decision / fork log (:mod:`bloonsim.decision.declog`) to ``<log_dir>/<game>.decisions.jsonl``; the
    file is closed with the ``summary`` record when the pool collects ``eval_report()`` at the end of the match."""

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
            log.close()  # writes the summary record, closes the sink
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


# ----------------------------------------------------------------------------------------------------------------
# best-response opponent
# ----------------------------------------------------------------------------------------------------------------

class BestResponsePlayer(ScriptedBasePlayer):
    """An eco line (``base`` strategy without its scheduled rushes, no threat checks, its scripted power reflexes
    and reactive-defence alert: ``ScriptedBasePlayer``, unchanged by the decision player's spend decision) plus a
    kill finder aimed at the evaluated bot's board.

    * ``finder="killfinder"`` (default): the exact kill finder (:mod:`bloonsim.decision.killfinder`, every plan of
      the rush lattice of :mod:`bloonsim.decision.rushes` forked against the bot's board from the belief, the bot's
      Tower Boost / Red Hot Spikes / sell-and-upgrade reactions; a kill must survive them) through ``SearchPlayer``
      with ``attack=True, defence=False`` (no kill curve: ``kill_save_payouts=0``, the yardstick as before);
      its kill orders are the attempts, its "lethal" thinks the kills found. ``overrides``: ``SearchConfig`` fields
      (``kill_finder_forks``, ``kill_period_s``, ...; ``kill_save_payouts=2`` gives it save-for-kill);
    * a :class:`bloonsim.eval.killfinder.KillFinder` object (the greedy **fallback stub**, or a finder another agent
      plugs in): asked at every decision while no rush is in progress; a plan becomes a ``KillOrder`` (the decision
      player's machinery) and an attempt.

    The exploiter class v0 (killfinder mode only; :mod:`bloonsim.eval.exploit`, ``docs/training/EXPLOITERS.md``):
    ``genome`` (an :class:`~bloonsim.eval.exploit.ExploiterGenome`: its line attached with ``set_line`` before
    ``reset``, its base, bank, trigger and kill settings), ``bank`` (:class:`~bloonsim.eval.exploit.BankSchedule`)
    and ``trigger`` (:class:`~bloonsim.eval.exploit.TriggerSpec`) override the genome's; explicit ``overrides`` win
    over the genome's kill settings. Without any of them the player is the plain ``br`` (byte-equal)."""

    name = "br"

    def __init__(self, finder: KillFinder | str, *, gd: "GameData | None" = None, base: str | None = None,
                 overrides: dict[str, Any] | None = None, genome: Any = None, bank: Any = None,
                 trigger: Any = None) -> None:
        from bloonsim.decision.config import preset

        mode = finder if isinstance(finder, str) else None
        if mode not in (None, "killfinder"):
            raise ValueError(f"unknown best-response mode {finder!r}")
        if not mode and (genome is not None or bank is not None or trigger is not None):
            raise ValueError("genome / bank / trigger need the exact kill finder (br:killfinder)")
        self.finder: KillFinder | None = None if mode else finder  # type: ignore[assignment]
        self.mode = mode or self.finder.name  # type: ignore[union-attr]
        self.genome = genome
        self.bank = bank if bank is not None else (genome.bank if genome is not None else None)
        self.trigger_spec = trigger if trigger is not None else (genome.trigger if genome is not None else None)
        if base is None:
            base = genome.base if genome is not None else "meta"
        if genome is not None and genome.kill:
            overrides = {**dict(genome.kill), **dict(overrides or {})}
        scfg = preset("attack_only" if mode else "off")
        # no threat checks: the scripted power reflexes of the base strategy defend (vuln_finder off; with it on
        # they would be replaced by a reaction policy that only threat thinks arm)
        kw: dict[str, Any] = dict(name=f"br-{self.mode}", base=base, vuln_finder=False, kill_save_payouts=0)
        if mode and overrides:
            kw.update({k: type(getattr(scfg, k))(v) for k, v in overrides.items()})
        scfg = dataclasses.replace(scfg, **kw)
        super().__init__(scfg, gd=gd, name=f"br:{self.mode}")
        self.attempts: list[dict[str, Any]] = []
        if genome is not None and genome.line is not None:
            from bloonsim.decision.lines import line_from_dict

            self.set_line(line_from_dict(genome.line))
            self.cfg = dataclasses.replace(self.cfg, rushes=(), rush_schedule=())  # kills are the kill finder's
            self._init_state()
        self._exploit_init()

    @property
    def exploiting(self) -> bool:
        """A genome, a bank schedule or a trigger is set (the stage-1 exploiter knobs)."""
        return self.genome is not None or self.bank is not None or self.trigger_spec is not None

    def _exploit_init(self) -> None:
        self.trigger = self.trigger_spec.build() if self.trigger_spec is not None else None
        #: the bank's decisions: eco skipped, build steps paused, the forced kill think at ``until_round``
        self.bank_log: dict[str, Any] = {"eco_held": 0, "builds_paused": 0, "forced": []}
        self._bank_released = False
        #: every forced kill think: (tick, round, reason)
        self.forced: list[tuple[int, int, str]] = []

    def reset(self, info: "MatchInfo") -> None:
        super().reset(info)
        self.attempts = []
        if self.finder is not None:
            self.finder.reset(info)
        self._exploit_init()

    def _force_kill(self, obs: "Observation", why: str) -> None:
        """A kill think at this decision (the release path of ``SearchPlayer._save_for_kill``): due now, the skip
        signature cleared; a kill think already running finishes first (its result is applied, then this one runs)."""
        self._next_kill = int(obs.tick)
        self._kill_sig = None
        self.forced.append((int(obs.tick), int(obs.round), why))

    def _exploit_pre(self, obs: "Observation") -> None:
        """The bank's forced think at the first decision of ``until_round`` and the trigger's observation (every
        decision, before the thinks)."""
        b = self.bank
        if b is not None and not self._bank_released and int(obs.round) >= int(b.until_round):
            self._bank_released = True
            self.bank_log["forced"].append([int(obs.tick), int(obs.round)])
            self._force_kill(obs, "bank")
        t = self.trigger
        if t is not None and t.observe(obs, self):
            self._force_kill(obs, t.kind)

    def _kill_step(self, obs: "Observation", event: Any = None) -> None:
        t = self.trigger
        if t is not None and self._kill is None and t.bait_due(obs):
            self._bait(obs, t)
        super()._kill_step(obs, event)

    def _bait(self, obs: "Observation", t: Any) -> None:
        """``bait``: the cheapest plan of our kill lattice whose cost <= ``frac`` x our free cash, sent as a kill
        order with gate ``GateRef("exploit", "bait", "none")`` (no kill verdict: a bait, not a kill)."""
        from bloonsim.decision.actions import GateRef

        cfg = self.scfg
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending) - self._react_spend
        cap = float(t.params["frac"]) * cash
        belief = self._belief("kill")
        lat = self._lattice(belief, obs.player, obs.tick, cash=cash, income=float(obs.me.income or 0.0),
                            horizon_s=cfg.kill_horizon_s, spacing_options=cfg.kill_finder_spacings,
                            max_pairs=cfg.kill_finder_pairs)
        fits = [p for p in lat.plans(cfg.kill_finder_plans) if float(p.cost) <= cap + 1e-9]
        if not fits:
            return
        plan = min(fits, key=lambda p: (float(p.cost), p.key))
        self._kill = self._order_from_plan(plan, obs.tick, gate=GateRef("exploit", "bait", "none"), source="bait",
                                           obs=obs)
        self.orders.append(f"t{obs.tick} r{obs.round} bait {plan.key} ${float(plan.cost):.0f}")
        t.bait_sent(obs, plan.key, float(plan.cost), cash)

    def _build(self, obs: "Observation", budget: Any, out: list) -> None:
        b = self.bank
        if b is not None and b.builds == "pause" and b.active(obs.round) and not self._alerted(obs):
            i = self._next_step(obs)
            if i is not None and i < len(self.cfg.build) and obs.round < self.cfg.build[i].deadline():
                self.bank_log["builds_paused"] += 1
                return
        super()._build(obs, budget, out)

    def _act(self, obs: "Observation") -> Sequence["Action"]:
        if self.exploiting and self.info is not None and not obs.match_over:
            self._exploit_pre(obs)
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
        b = self.bank
        if b is not None and b.active(obs.round):
            self.bank_log["eco_held"] += 1
            return
        super()._eco(obs, budget, out)

    def _exploit_report(self) -> dict[str, Any]:
        """The exploiter rows of ``eval_report()["br"]`` (only when :attr:`exploiting`)."""
        from bloonsim.eval.exploit import genome_sha16

        g = self.genome
        rep: dict[str, Any] = {"genome": {"name": g.name, "sha16": genome_sha16(g)} if g is not None else None,
                               "bank": ({**self.bank.to_dict(), **{k: (list(v) if isinstance(v, list) else v)
                                                                    for k, v in self.bank_log.items()}}
                                        if self.bank is not None else None),
                               "trigger": self.trigger.row() if self.trigger is not None else None,
                               "forced": [list(f) for f in self.forced]}
        return rep

    def eval_report(self) -> dict[str, Any]:
        if self.finder is not None:
            return {"br": {"finder": self.finder.name, "verified": bool(self.finder.verified),
                           "attempts": list(self.attempts),
                           "lethal_found": any(a["lethal"] for a in self.attempts),
                           "checkpoints": list(getattr(self.finder, "checkpoints", ()))}}
        # kill orders "t<tick> r<round> kill <key> $<cost>", lethal verdicts from the kill thinks
        attempts = []
        for o in self.orders:
            parts = o.split()
            # only sent kills ("kill issued / expired / dropped <key>: ..." lines report what became of them)
            if len(parts) >= 4 and parts[2] == "kill" and (len(parts) == 4 or parts[4].startswith("$")):
                key = parts[3]
                attempts.append({"tick": int(parts[0][1:]), "round": int(parts[1][1:]), "family": key_family(key),
                                 "label": key, "cost": float(parts[4].lstrip("$")) if len(parts) > 4 else 0.0,
                                 "lethal": True, "target_lives": None})
        kills = [t for t in self.thinks if t.kind == "kill"]
        out = {"finder": self.mode, "verified": True, "attempts": attempts,
               "lethal_found": any(t.outcome.startswith("lethal") for t in kills),
               "kill_thinks": len(kills), "kill_forks": sum(t.forks for t in kills),
               "first_lethal_round": next((t.round for t in kills if t.outcome.startswith("lethal")), None)}
        if self.exploiting:
            out.update(self._exploit_report())
        return {"br": out}


_NUM = re.compile(r"\d+")


def key_family(key: str) -> str:
    """A rush key -> its family label: the variant names without counts and variant numbers, the spacing when not
    all-out, ``+boost``. Kill finder keys (``"4xZebraGroup1+2xRainbowGroup1|spaced:2|boost:first"``) and legacy
    ``RushOption`` keys both map to readable groups (``"ZebraGroup+RainbowGroup spaced:2 +boost"``)."""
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


def make_finder(name: str, params: dict[str, Any]) -> KillFinder | str:
    """``killfinder`` (also ``auto``, ``search``) -> the exact kill finder of ``decision.killfinder``; ``greedy`` ->
    the fallback stub (no simulation); ``external`` -> a finder from ``decision.killfinder.make_eval_finder`` when
    one exists (else the exact finder). (``legacy``, the homogeneous ``search.kill_check``, was removed 2026-10-19.)"""
    if name in ("killfinder", "auto", "search"):
        return "killfinder"
    if name == "external":
        ext = external_finder(params)
        return ext if ext is not None else "killfinder"
    if name != "greedy":
        raise ValueError(f"unknown kill finder {name!r} (killfinder | greedy | external)")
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
        # the one construction path of the decision player, shared with the live loop (decision/decider.py): the
        # Decider's default executor is the player's own (``SearchConfig.fork_workers`` at reset), its hashes are
        # stamped into the records the Recorder's sink receives
        from bloonsim.decision.decider import Decider

        return Decider.from_preset(p.pop("preset", "default")).build(gd)
    if kind == "br":
        from bloonsim.eval.exploit import pop_exploit_params

        base = p.pop("base", None)
        name = p.pop("finder", "killfinder")
        ex = pop_exploit_params(p)  # genome, bank_until / bank_from / bank_builds, trigger (+ trigger.<param>)
        finder = make_finder(name, p)
        if isinstance(finder, str):  # killfinder: the remaining options are SearchConfig overrides
            return BestResponsePlayer(finder, gd=gd, base=base, overrides=p, **ex)
        if ex:
            raise ValueError(f"{sorted(ex)} need the exact kill finder (br:killfinder), not {name!r}")
        return BestResponsePlayer(finder, gd=gd, base=base or "meta")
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
    line_ref = p.pop("line", None)  # ``line=<path | pro_full:<match>/<slot>>``: a stored line with its rushes
    if line_ref is not None and (p.get("kind") != "search" or lo is not None):
        raise ValueError(f"player param line={line_ref!r}: only on a decision-player (search) spec, without loadout=")
    if len(p) != len(spec.params):
        spec = dataclasses.replace(spec, params=tuple(sorted(p.items())))
    if line_ref is not None:
        # [overhaul v2] a line played as a script (the proline opponent) is the scripted-base player with the preset:
        # the decision player never plays a line step
        from bloonsim.decision.config import preset
        from bloonsim.decision.player import ScriptedBasePlayer

        pre = str(p.get("preset", "default"))
        inner = ScriptedBasePlayer(preset(pre), gd=gd, name=f"search:{pre.split(',', 1)[0] or 'default'}")
    else:
        inner = build_inner(spec, gd)
    if line_ref is not None:
        # the player plays that line with its scheduled rushes and brings its towers (``cfg.towers``: the
        # harness's loadout of this player, :func:`loadout`); a ``pro_full:`` line missing on disk is built first
        from bloonsim.decision.planner import install_line
        from bloonsim.decision.prolines import resolve_line

        line, source = resolve_line(str(line_ref))
        install_line(inner, line, source=source, rushes=True)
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
