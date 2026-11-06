"""Eco/build lines: the parametrised plan the planner searches over (``decision/planner.py``).

A :class:`Line` is what a scripted strategy encodes, made explicit and searchable:

* **eco windows** (:class:`EcoWindow`): from a round on, which eco policy runs (send choice, ``start_round`` /
  ``stop_round``, ``min_eco_per_dollar``, ``max_income``) and how much cash it keeps back (``reserve``). Window
  ``i`` applies for ``from_round_i <= round < from_round_{i+1}``; the first window starts at round 0. The cadence of
  the eco is the window boundaries plus their reserves (a reserve of $300 means "eco only with cash beyond $300");
* **build steps** (:class:`LineStep`): place / upgrade / sell / target / withdraw in purchase order (the
  ``BuildStep`` of ``players/scripted.py``), with trigger conditions: earliest round ``min_round``, deadline
  ``by_round`` (urgent from then on: its cost is reserved and eco stops until it is bought) and ``min_cash`` (a
  non-urgent step waits until cash reaches it). Positions come from the map's placement candidates: the opening
  book's spots of the tower type (``book_slot``: the k-th book spot of that type on the player's side, so a line is
  side-independent), an explicit ``position``, or a ``SpotPlanner`` policy (``spot``). Farm and bank timing are build
  steps of the farm tower;
* **boost policy**: ``ScriptConfig.tower_boost`` / ``red_hot_spikes`` (in :attr:`Line.base`);
* everything else a ``ScriptConfig`` carries (reactive defence, bananas, queue limits, scheduled rushes) in
  :attr:`Line.base`. The planner's lines carry no scheduled rushes: kills are the kill finder's job.

Every scripted strategy is a line (:func:`line_from_config`): ``line_from_config(load_strategy("meta")).to_config()
== load_strategy("meta")``. The hand-built scripts are OPPONENT scripts (``bloonsim/eval/opponents``,
:func:`strategy_line`); the decision player never plays one (owner 2026-11-05, spec §5 (f)): its base is
:func:`bot_config` (no build, no rush) and a map / loadout without a pro line plays :func:`bot_line` (no line prior).

A line is executed by :class:`LinePlayer` (a ``ScriptedPlayer`` whose eco policy follows the windows, whose steps
honour ``min_cash`` and ``book_slot``). :class:`LineMixin` adds the same to any ``ScriptedPlayer`` subclass
(``decision.player.SearchPlayer`` uses it for the in-match planner). Lines are plain frozen data (picklable,
compared by equality, never hashed) and round-trip through JSON (:func:`line_to_dict` / :func:`line_from_dict`).
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from bloonsim.players.scripted import (BuildStep, EcoPolicy, ScriptConfig, ScriptedPlayer, config_from_dict,
                                       load_strategy, validate_config)

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo

PLANS_DIR = Path(__file__).with_name("plans")
#: [B1 2026-11-05] the decision player's base (``SearchConfig.base``): its own mechanics, never a hand-built strategy
BOT_BASE = "none"
BOT_BASE_PATH = Path(__file__).with_name("bot_base.json")


# =====================================================================================================
# the line
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class EcoWindow:
    """Eco policy and reserve from round ``from_round`` until the next window."""

    from_round: int = 0
    policy: EcoPolicy = field(default_factory=EcoPolicy)
    reserve: float = 0.0


@dataclass(frozen=True, slots=True)
class LineStep:
    """A ``BuildStep`` plus the line's extra triggers. ``min_cash``: a non-urgent step is bought only when the free
    cash reaches it (0 = as soon as affordable). ``book_slot``: for a ``place`` step, the index of the opening-book
    spot of its tower type on the player's side (None = the k-th place step of a type takes the k-th spot)."""

    kind: str
    tower: str = ""
    ref: str = ""
    path: int = 0
    position: tuple[float, float] | None = None
    min_round: int = 0
    by_round: int | None = None
    spot: str = "coverage"
    mode: str = ""
    timing: str = "any"
    max_attempts: int = 4
    min_cash: float = 0.0
    book_slot: int | None = None
    #: [pro-line-spots] the map side ``position`` was recorded on (``BuildStep.position_side``: used on that side
    #: only, until refused; ``book_slot`` is the fallback); omitted from the JSON while None
    position_side: str | None = field(default=None, metadata={"omit_none": True})

    def deadline(self) -> int:
        return self.min_round if self.by_round is None else self.by_round

    def build_step(self) -> BuildStep:
        return BuildStep(kind=self.kind, tower=self.tower, ref=self.ref, path=self.path, position=self.position,
                         min_round=self.min_round, by_round=self.by_round, spot=self.spot, mode=self.mode,
                         timing=self.timing, max_attempts=self.max_attempts, position_side=self.position_side)

    @classmethod
    def from_build_step(cls, s: BuildStep) -> "LineStep":
        return cls(**{f.name: getattr(s, f.name) for f in fields(BuildStep)})


@dataclass(frozen=True, slots=True)
class Line:
    """See the module docstring. ``base`` holds every ``ScriptConfig`` field the line does not restate (its
    ``build`` / ``eco`` / ``eco_reserve`` are ignored: :meth:`to_config` fills them from the line). ``map_name`` is
    the map the line was searched for ("" = any). ``meta`` is provenance (search scores, parent line), not
    behaviour."""

    name: str
    eco: tuple[EcoWindow, ...]
    build: tuple[LineStep, ...]
    base: ScriptConfig
    map_name: str = ""
    meta: Mapping[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        if not self.eco or self.eco[0].from_round != 0:
            raise ValueError("a line needs eco windows, the first one from round 0")
        rounds = [w.from_round for w in self.eco]
        if rounds != sorted(set(rounds)):
            raise ValueError(f"eco windows must start at strictly increasing rounds, got {rounds}")

    # ---- views ----
    @property
    def towers(self) -> tuple[str, ...]:
        return self.base.towers

    def window_index(self, rnd: int) -> int:
        i = 0
        for j, w in enumerate(self.eco):
            if w.from_round <= rnd:
                i = j
        return i

    def window(self, rnd: int) -> EcoWindow:
        return self.eco[self.window_index(rnd)]

    def to_config(self) -> ScriptConfig:
        """The ``ScriptConfig`` that plays this line with a plain ``ScriptedPlayer`` when the line has one eco
        window, no ``min_cash`` and no ``book_slot``; otherwise the base config of a :class:`LinePlayer` (eco of the
        first window; the player switches windows and honours the extra triggers)."""
        w = self.eco[0]
        cfg = replace(self.base, name=self.name or self.base.name, build=tuple(s.build_step() for s in self.build),
                      eco=w.policy, eco_reserve=w.reserve)
        return validate_config(cfg)

    def is_plain(self) -> bool:
        """Expressible as a plain ``ScriptConfig`` (see :meth:`to_config`)."""
        return len(self.eco) == 1 and all(s.min_cash <= 0 and s.book_slot is None for s in self.build)

    # ---- edits (all return new lines) ----
    def with_(self, **kw: Any) -> "Line":
        return replace(self, **kw)

    def without_rushes(self) -> "Line":
        """The eco/build line only (no scheduled rushes)."""
        return replace(self, base=replace(self.base, rushes=(), rush_schedule=()))

    def with_step(self, i: int, **kw: Any) -> "Line":
        b = list(self.build)
        b[i] = replace(b[i], **kw)
        return replace(self, build=tuple(b))

    def describe(self) -> str:
        eco = ", ".join(f"r{w.from_round}+:{'eco' if w.policy.enabled else 'off'}"
                        f"{f'>={w.policy.start_round}' if w.policy.start_round else ''}"
                        f"{f' keep ${w.reserve:.0f}' if w.reserve else ''}" for w in self.eco)
        steps = ", ".join(_step_label(s) for s in self.build[:4])
        return f"{self.name} [{self.map_name or 'any'}] eco: {eco}; first steps: {steps}"


def line_diff(a: Line, b: Line) -> list[str]:
    """What ``b`` changes against ``a`` (same build order): eco windows and every step whose triggers or slot
    differ, e.g. ``"step 12 upgrade chip1.0: r8-9 -> r7-8"``."""
    out: list[str] = []
    if a.eco != b.eco:
        out.append("eco: " + ", ".join(f"r{w.from_round}+{'' if w.policy.enabled else ' off'}"
                                       f"{f' start r{w.policy.start_round}' if w.policy.start_round else ''}"
                                       f"{f' keep ${w.reserve:.0f}' if w.reserve else ''}" for w in b.eco))
    for i, (x, y) in enumerate(zip(a.build, b.build)):
        if x != y:
            out.append(f"step {i} {_step_label(x)} -> {_step_label(y).split('@', 1)[1]}")
    return out


def _step_label(s: LineStep) -> str:
    what = f"{s.kind} {s.tower or s.ref}" + (f".{s.path}" if s.kind == "upgrade" else "")
    when = f"r{s.min_round}" + (f"-{s.by_round}" if s.by_round is not None and s.by_round != s.min_round else "")
    extra = (f" ${s.min_cash:.0f}" if s.min_cash else "") + (f" slot{s.book_slot}" if s.book_slot is not None else "")
    return f"{what}@{when}{extra}"


# =====================================================================================================
# converters
# =====================================================================================================

def line_from_config(cfg: ScriptConfig, *, name: str | None = None, map_name: str = "") -> Line:
    """The line of a scripted strategy: one eco window (the strategy's eco policy and ``eco_reserve``), its build
    order as line steps, the rest as ``base``. ``line_from_config(cfg).to_config() == cfg``."""
    return Line(name=name if name is not None else cfg.name, eco=(EcoWindow(0, cfg.eco, float(cfg.eco_reserve)),),
                build=tuple(LineStep.from_build_step(s) for s in cfg.build), base=replace(cfg, build=()),
                map_name=map_name)


def strategy_line(name: str = "meta", *, rushes: bool = True) -> Line:
    """``line_from_config(load_strategy(name))``; ``rushes=False`` drops the scheduled rushes. An OPPONENT script's
    line (``bloonsim/eval/opponents``: the headless opponents, the exploiters' screen, the offline tests); the
    decision player never reads one (:func:`bot_line`)."""
    line = line_from_config(load_strategy(name))
    return line if rushes else line.without_rushes()


def eco_greedy_line() -> Line:
    """The eco-greedy reference opponent: the meta line without its scheduled rushes (it never saves for a push,
    so its eco runs from round 2 to the end), its defence and reactions unchanged."""
    return replace(strategy_line("meta", rushes=False), name="eco_greedy")


def bot_config() -> ScriptConfig:
    """The decision player's own base config (:data:`BOT_BASE_PATH`, ``SearchConfig.base`` = :data:`BOT_BASE`):
    its mechanics (decision cadence, queue limit, default eco send choice, power reflexes, the alert, bananas) and
    the headless default loadout, with no build order and no scheduled rush. Never a hand-built strategy."""
    cfg = config_from_dict(json.loads(BOT_BASE_PATH.read_text(encoding="utf-8")))
    if cfg.build or cfg.all_rushes():
        raise ValueError(f"{BOT_BASE_PATH}: the bot's base carries no build order and no rush")
    return cfg


def bot_line(towers: Sequence[str] | None = None) -> Line:
    """No line prior (:func:`no_line` of :func:`bot_config`): the line of a map / loadout without a pro line, the
    template of a built pro line (``prolines.build_line`` / ``full_line``: its eco policy and base config) and the
    eco an opening plays (:func:`with_default_eco`). ``towers`` None: the base's default loadout."""
    own = line_from_config(bot_config())
    return no_line(own, own.towers if towers is None else towers)


# ---- JSON ----

def _plain(v: Any) -> Any:
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        # a field marked ``omit_none`` (``EcoPolicy.sends_per_round``) is left out while None: the JSON (and every
        # hash of it) of a config without it is unchanged
        return {f.name: _plain(getattr(v, f.name)) for f in fields(v)
                if not (f.metadata.get("omit_none") and getattr(v, f.name) is None)}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, Mapping):
        return {str(k): _plain(x) for k, x in v.items()}
    return v


def config_to_dict(cfg: ScriptConfig) -> dict[str, Any]:
    """Inverse of ``players.scripted.config_from_dict`` (``config_from_dict(config_to_dict(c)) == c``)."""
    return _plain(cfg)


def line_to_dict(line: Line) -> dict[str, Any]:
    base = config_to_dict(line.base)
    base.pop("build", None)  # restated by the line
    return {"name": line.name, "map_name": line.map_name,
            "eco": [{"from_round": w.from_round, "reserve": w.reserve, "policy": _plain(w.policy)} for w in line.eco],
            "build": [_plain(s) for s in line.build], "base": base, "meta": _plain(dict(line.meta))}


def _tup(v: Any) -> Any:
    return tuple(_tup(x) for x in v) if isinstance(v, list) else v


def line_from_dict(d: Mapping[str, Any]) -> Line:
    base_d = dict(d["base"])
    keep = {f.name for f in fields(BuildStep)}
    base_d["build"] = [{k: v for k, v in s.items() if k in keep} for s in d["build"]]  # validated with its steps
    base = replace(config_from_dict(base_d), build=())
    eco = tuple(EcoWindow(int(w["from_round"]), EcoPolicy(**{k: _tup(v) for k, v in w["policy"].items()}),
                          float(w.get("reserve", 0.0))) for w in d["eco"])
    build = tuple(LineStep(**{k: _tup(v) for k, v in s.items()}) for s in d["build"])
    line = Line(name=str(d.get("name", "")), eco=eco, build=build, base=base, map_name=str(d.get("map_name", "")),
                meta=dict(d.get("meta", {})))
    line.to_config()  # validates the build order
    return line


def save_line(line: Line, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(line_to_dict(line), indent=1) + "\n", encoding="utf-8")
    return p


def load_line(path: str | Path) -> Line:
    return line_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


#: [pro-openings] ``meta.pro.eco`` of a pro opening (``decision.prolines build``, 2026-11-01): the line carries no
#: eco of its own; its one window is a placeholder (the builder's base line's), and the player plays its own default
#: eco policy, the eco of :func:`bot_line` (``planner.Planner._loadout_line``: :func:`with_default_eco`)
OPENING_ECO = "default"


def is_opening(line: Line) -> bool:
    """A pro opening (``meta.pro.eco`` == :data:`OPENING_ECO`): its eco is the player's own default eco."""
    return (line.meta.get("pro") or {}).get("eco") == OPENING_ECO


def with_default_eco(line: Line, default: Line) -> Line:
    """``line`` with the eco windows of ``default`` (the player's own config as a line, :func:`bot_line`: one window
    from round 0, its eco policy and ``eco_reserve``)."""
    return replace(line, eco=tuple(default.eco))


def no_line(own: Line, towers: Sequence[str]) -> Line:
    """[live-no-meta] No line prior for a loadout without a pro line: ``own`` (the player's own config as a line:
    its eco windows / reactions) with no build step and no scheduled rush, ``towers`` its loadout; the planner /
    farm rules / scan decide every purchase. Never a hand-built strategy's build (owner 2026-11-05)."""
    base = replace(own.base, towers=tuple(towers), rushes=())
    return replace(own, name="no_line", build=(), base=base, meta={"no_line": True})


def plan_path(map_name: str, plans_dir: str | Path | None = None) -> Path:
    return (Path(plans_dir) if plans_dir is not None else PLANS_DIR) / f"{map_name}.json"


def stored_line(map_name: str, plans_dir: str | Path | None = None) -> Line | None:
    """The searched line for ``map_name`` (``decision/plans/<map>.json``), None when there is none."""
    p = plan_path(map_name, plans_dir)
    return load_line(p) if p.is_file() else None


# =====================================================================================================
# execution
# =====================================================================================================

class LineMixin:
    """Plays a :class:`Line` on top of a ``ScriptedPlayer`` (put it first in the bases). Without a line attached
    the player is exactly its ``ScriptConfig``. Reads only the Observation (and the static opening book)."""

    _line: Line | None = None
    _line_window: int = -1
    #: optional extra reserve from a checkpoint schedule: ``fn(obs) -> float | None`` (the planner wires it)
    line_reserve_fn: Any = None

    def set_line(self, line: Line | None) -> None:
        """Attach ``line`` (before ``reset``: the build order and step bookkeeping come from it)."""
        self._line = line
        self._line_window = -1
        if line is not None:
            self.cfg = line.to_config()  # type: ignore[attr-defined]

    def replace_line(self, line: Line) -> None:
        """Swap the line mid-match. The build order must keep its steps (same kinds/refs/paths in the same
        order): only triggers, eco windows and policies change, so the step bookkeeping stays valid."""
        old = self._line
        if old is not None:
            if not ensure_steps_match(old.build, line.build):
                raise ValueError("replace_line: the build order changed (steps must keep kind/ref/path/tower)")
        self._line = line
        self.cfg = line.to_config()  # type: ignore[attr-defined]  # cfg.eco is set from the window in _eco
        self._line_window = -1

    @property
    def line(self) -> Line | None:
        return self._line

    def reset(self, info: "MatchInfo") -> None:
        super().reset(info)  # type: ignore[misc]
        self._line_window = -1
        self._target_fired: set[int] = set()
        line = self._line
        if line is None or not any(s.book_slot is not None for s in line.build):
            return
        if not getattr(self.cfg, "opening_book", False) or getattr(self, "_knowledge_override", None) is not None:
            return
        from bloonsim.maps_ai.book import load_book, side_spots

        book = getattr(self, "_book", None)
        spots = side_spots(book if book is not None else load_book(), info.map_name, info.my_map_side)
        for s in line.build:
            if s.kind == "place" and s.book_slot is not None:
                pts = spots.get(s.tower, [])
                if 0 <= s.book_slot < len(pts):
                    self._book_spots[s.ref] = pts[s.book_slot]  # type: ignore[attr-defined]

    def _apply_window(self, obs: "Observation") -> None:
        line = self._line
        if line is None:
            return
        i = line.window_index(obs.round)
        extra = None
        if self.line_reserve_fn is not None:
            try:
                extra = self.line_reserve_fn(obs)
            except Exception:  # noqa: BLE001 - a broken schedule must not stop the line
                extra = None
        w = line.eco[i]
        self._eco_quota_window(w.from_round)  # type: ignore[attr-defined]  # a new window: the eco quota restarts
        reserve = max(w.reserve, float(extra)) if extra is not None else w.reserve
        cfg = self.cfg  # type: ignore[attr-defined]
        if i != self._line_window or cfg.eco_reserve != reserve or cfg.eco is not w.policy:
            self.cfg = replace(cfg, eco=w.policy, eco_reserve=reserve)  # type: ignore[attr-defined]
            self._line_window = i

    def _eco(self, obs: "Observation", budget: Any, out: list) -> None:
        self._apply_window(obs)
        super()._eco(obs, budget, out)  # type: ignore[misc]

    def _build(self, obs: "Observation", budget: Any, out: list) -> None:
        line = self._line
        if line is not None:
            i = self._next_step(obs)  # type: ignore[attr-defined]
            if i is not None and i < len(line.build):
                s = line.build[i]
                if (s.min_cash > 0 and obs.round < s.deadline() and budget.free < s.min_cash
                        and not self._alerted(obs)):  # type: ignore[attr-defined]
                    return
        super()._build(obs, budget, out)  # type: ignore[misc]

    # ---- target steps fire once (E10 match 11: the pro line's three target steps 5 / 6 / 7 on t3, Strong ->
    # Close -> Strong, the pro cycling the button, cost three SetTargeting inputs at t10903 / t10983 / t11286) ----
    def _target_superseded(self, i: int) -> bool:
        """A target step directly followed by another target step on the same ref (a run of target steps on one
        tower is the button cycled through: only the last mode of the run is set)."""
        build = self.cfg.build  # type: ignore[attr-defined]
        s = build[i]
        if s.kind != "target" or i + 1 >= len(build):
            return False
        n = build[i + 1]
        return n.kind == "target" and n.ref == s.ref

    def _step_is_done(self, i: int, obs: "Observation") -> bool:
        """``ScriptedPlayer._step_is_done`` with target steps that fire once: a target step is done (for good) when
        the tower's mode matches it, when a later target step of the same run supersedes it, or once its one
        SetTargeting has been issued and is no longer pending (landed or not); later targeting changes are the scan's
        (``scan.targeting_candidates``, ``targeting.auto``), never the line's again."""
        if super()._step_is_done(i, obs):  # type: ignore[misc]
            if self.cfg.build[i].kind == "target":  # type: ignore[attr-defined]
                self._step_done[i] = True  # type: ignore[attr-defined]
            return True
        if self.cfg.build[i].kind != "target":  # type: ignore[attr-defined]
            return False
        fired = getattr(self, "_target_fired", None)
        if fired is None:
            fired = self._target_fired = set()
        if any(p.step == i and p.kind == "target" for p in self._pending):  # type: ignore[attr-defined]
            fired.add(i)  # issued (past the enactor guard): it fires once
            return False
        if self._target_superseded(i) or i in fired:
            self._step_done[i] = True  # type: ignore[attr-defined]
            return True
        return False

    # ---- actuation for a decision layer (decision.player.SearchPlayer's spend decision): the line's own triggers,
    # no scripted reflex (no reactive-defence alert, no scheduled rush, no power reflex) ----
    def _line_open(self, obs: "Observation") -> tuple[int | None, bool, bool]:
        """The line's next build step and its budget-free triggers: ``(index, open, urgent)``. ``open``: the step
        may be bought on this decision as far as ``min_round``, ``timing`` and no pending purchase of it say
        (``min_cash`` and the price are checked against the live budget in :meth:`_line_step`); ``urgent``: from its
        deadline on (an unaffordable step then reserves its cost)."""
        i = self._next_step(obs)  # type: ignore[attr-defined]
        if i is None:
            return None, False, False
        s = self.cfg.build[i]  # type: ignore[attr-defined]
        urgent = obs.round >= s.deadline()
        if obs.round < s.min_round or any(p.step == i for p in self._pending):  # type: ignore[attr-defined]
            return i, False, urgent
        if s.timing == "between_rounds" and not self._between_rounds(obs):  # type: ignore[attr-defined]
            return i, False, urgent
        return i, True, urgent

    def _line_candidate(self, obs: "Observation") -> Any:
        """The line's next build step as a ``decision.actions.LineStepAction`` (None: no step open)."""
        from bloonsim.decision.actions import GateRef, LineStepAction

        i, open_, urgent = self._line_open(obs)
        if i is None:
            if self._tier4_on() and self._tier4_next(obs) is not None:  # [eco-first] the tier-4 continuation
                return LineStepAction(index=-1, step_kind="tier4", tower="", ref="tier4", urgent=False, open=True,
                                      gate=GateRef("line", "line:tier4", "prior"))
            return None
        s = self.cfg.build[i]  # type: ignore[attr-defined]
        line = self._line
        return LineStepAction(index=i, step_kind=s.kind, tower=s.tower, ref=s.ref, urgent=urgent, open=open_,
                              gate=GateRef("line", f"line:{line.name}" if line is not None else "line:base",
                                           "prior"))

    def _tier4_on(self) -> bool:
        b = getattr(self, "behaviour", None)
        return b is not None and bool(b.get("line.tier4_continuation", False))

    def _tier4_next(self, obs: "Observation") -> Any:
        """[eco-first] The line continuation (behaviour key ``line.tier4_continuation``): ``(tower_id, path, price)``
        of the next tier toward tier 4 of our main defence tower (:func:`tier4_target`), once our income is at least
        the tier-4 price / 3; None otherwise."""
        from bloonsim.decision.reactions import ECO_TOWERS

        k = getattr(self, "knowledge", None)
        if k is None:
            return None
        tg = tier4_target(obs.my_board.towers or (), k, tuple(ECO_TOWERS))
        if tg is None:
            return None
        tid, path, price, t4 = tg
        if float(obs.me.income or 0.0) < float(t4) / 3.0:
            return None
        return tid, path, price

    def _line_step(self, obs: "Observation", budget: Any, out: list) -> int | None:
        """Buy the line's next build step when its triggers allow it (``min_round``, ``timing``, ``min_cash`` before
        its deadline; from its deadline on it is urgent: an unaffordable step reserves its cost in ``budget``).
        Returns the step index considered (None: none open). The actuation of ``decision.actions.LineStepAction``."""
        i, open_, urgent = self._line_open(obs)
        if i is None and self._tier4_on():  # [eco-first] the line is done: the tier-4 continuation
            nx = self._tier4_next(obs)
            if nx is not None and budget.free >= float(nx[2]):
                from bloonsim.match.actions import UpgradeTower

                out.append(UpgradeTower(int(nx[0]), int(nx[1])))
                budget.spend(float(nx[2]))
            return None
        if i is None or not open_:
            return i
        line = self._line
        if line is not None and i < len(line.build):
            ls = line.build[i]
            if ls.min_cash > 0 and not urgent and budget.free < ls.min_cash:
                return i
        n = len(out)
        self._buy_step(obs, i, urgent, budget, out)  # type: ignore[attr-defined]
        if any(getattr(p, "kind", "") == "target" and getattr(p, "step", None) == i for p in out[n:]):
            fired = getattr(self, "_target_fired", None)
            if fired is None:
                fired = self._target_fired = set()
            fired.add(i)  # its one SetTargeting is out: the step fires once (_step_is_done)
        return i

    def _eco_candidate(self, obs: "Observation") -> Any:
        """The eco window's sends at this round as a ``decision.actions.EcoSendAction`` (the window applied, as
        :meth:`_line_eco` applies it; the ranked options of the policy as ``_eco_sends`` ranks them)."""
        from bloonsim.decision.actions import EcoSendAction, GateRef, eco_options
        from bloonsim.decision.behaviour import eco_sends_limit

        self._apply_window(obs)
        cfg = self.cfg  # type: ignore[attr-defined]
        pol = cfg.eco
        b = getattr(self, "behaviour", None)  # the decision player's behaviour (eco_choice hook); None = the policy
        open_, options = eco_options(obs, pol, self.knowledge, behaviour=b)  # type: ignore[attr-defined]
        limit = eco_sends_limit(pol, b)
        left = self._eco_quota_left(obs)  # type: ignore[attr-defined]  # [pro-eco-rate] the window's quota
        if left is not None:
            limit = min(limit, left)
            open_ = open_ and left > 0
        return EcoSendAction(bloonsets=options, choice=pol.choice, reserve=float(cfg.eco_reserve),
                             max_sends=limit, open=open_,
                             gate=GateRef("eco", f"window:{self._line_window}", "no_hold"))

    def _line_eco(self, obs: "Observation", budget: Any, out: list) -> None:
        """The eco window of the line at this round (its policy and reserve), then the eco sends it allows. The
        actuation of ``decision.actions.EcoSendAction``."""
        self._apply_window(obs)
        self._eco_sends(obs, budget, out)  # type: ignore[attr-defined]


def tier4_target(towers: Any, knowledge: Any, eco: tuple[str, ...] = ()) -> Any:
    """[eco-first] Our main defence tower (the dearest non-eco tower: its placement plus its upgrades so far) and the
    next tier of its best path toward tier 4 (the path with more tiers; a path past tier 2 only when the other is
    at most 2): ``(tower_id, path, next tier price, tier-4 price)``, None when every path is at 4 or unpriced."""
    best = None
    for t in towers:
        if getattr(t, "kind", "tower") != "tower" or t.type_name in eco:
            continue
        p = (int(t.p1), int(t.p2))
        spent = float(knowledge.place_cost(t.type_name) or 0.0)
        for path in (0, 1):
            for tier in range(p[path]):
                spent += float(knowledge.upgrade_cost(t.type_name, path, tier) or 0.0)
        if best is None or spent > best[0]:
            best = (spent, t, p)
    if best is None:
        return None
    _s, t, p = best
    for path in sorted((0, 1), key=lambda x: -p[x]):
        if p[path] >= 4 or (p[path] >= 2 and p[1 - path] > 2):
            continue
        price = knowledge.upgrade_cost(t.type_name, path, p[path])
        t4 = knowledge.upgrade_cost(t.type_name, path, 3)
        if price is None or t4 is None:
            continue
        return int(t.id), path, float(price), float(t4)
    return None


class LinePlayer(LineMixin, ScriptedPlayer):
    """A ``ScriptedPlayer`` playing a :class:`Line`."""

    name = "line"

    def __init__(self, line: Line, *, gd: "GameData | None" = None, name: str | None = None, **kw: Any) -> None:
        super().__init__(line.to_config(), gd=gd, name=name or f"line:{line.name}", **kw)
        self.set_line(line)
        self._init_state()


def line_player_factory(spec: Any, gd: "GameData") -> LinePlayer:
    """``match.pool.PlayerSpec`` factory: ``spec.strategy`` is a line JSON path, ``"plan:<map>"`` (the stored
    line) or a strategy name (its line)."""
    s = spec.strategy
    if s.startswith("plan:"):
        line = stored_line(s[5:])
        if line is None:
            raise FileNotFoundError(f"no stored line for map {s[5:]!r} in {PLANS_DIR}")
    elif s.endswith(".json"):
        line = load_line(s)
    else:
        line = strategy_line(s)
    return LinePlayer(line, gd=gd)


def ensure_steps_match(a: Sequence[LineStep], b: Sequence[LineStep]) -> bool:
    return [(s.kind, s.ref, s.path, s.tower) for s in a] == [(s.kind, s.ref, s.path, s.tower) for s in b]
