"""Actions -> mouse / keyboard steps on the game window, executed with timing and verified by re-reading.  [IO]

``ActionPlanner.plan(action, estimate)`` turns one ``bloonsim.match.actions`` action into ``Step``s in screen
points (via the calibrated ``FrameGeometry`` and the resolved HUD layout). ``Executor`` runs the steps on an
``InputBackend`` (``backends.QuartzBackend`` live, ``DryRunBackend`` logs only), waits, re-reads the screen through
a ``read()`` callback and checks the step's verification; failures are retried a bounded number of times and
reported. Successful actions are booked into the estimator (``StateEstimator.note_action``). ``Executor`` blocks
its caller until the action is verified: it is for offline and turn-based use (tests, ``SimGameWindow`` in game
time, the ``dryrun`` command).

Live, the estimator loop must never wait for the mouse: ``AsyncExecutor`` queues actions (``submit`` returns an
``ActionTicket`` at once), runs them on its own thread, and verifies them against the next frames the loop
publishes with ``observe(stamped_observation)`` -- it never captures, reads or books anything itself; finished
tickets come back from ``observe`` and the loop books them into the estimator on its own thread
(``bloonsim.screen.live.LiveLoop``). Each ticket carries click -> first frame showing the effect
("click-to-screen") and click -> verified Observation times.

Detached verification (``AsyncExecutor(async_verify=True)``; ``bloonsim.live.actuate.ScreenActuator`` turns it on
for the memory feed, whose predicates claim each event once, so two orders never verify on one effect): E10 match 2
held the queue ~2.0 s behind every failing verification (1.0 s timeout + publish slack on 1 Hz frames), 100 failed
sends pushed every later order 3-11 s back. The rules now:

* an order's input steps (its deselect / page-back included) go out at once; its *last* ``verify`` step is detached:
  it is checked on every frame ``observe`` publishes (capture at or after the last input before it, each frame once)
  for at most ``verify_bounds[kind]`` s (default sends 2 s, placements 3 s, else 2 s; capture time, plus
  ``publish_slack`` on the clock), and never holds the next order. Earlier ``verify`` steps (a precondition such as
  the screen's "upgrade panel open") still block, with their own timeout. A detached verification is never retried.
* physical conflicts are serialised explicitly: the worker finishes one order's input steps before the next order's
  first input (+ ``Timing.between_actions``: the 6.24 client refuses a placement at the same moment as a send), and an
  order that selects a tower (``conflict_key``: upgrade / sell / targeting / ability / withdraw / aim / a targeted
  power) waits until no detached verification on the same tower is pending (bounded by that verification's window).
* stale orders are dropped before planning with a ``"dropped: ..."`` reason: a decision older than ``max_age_s``
  (its frame's source time, ``submit(t_decision=...)``), or one superseded by a newer decision's order with the same
  ``order_key`` (kind + target) that was submitted while it waited.
* ``idle``: nothing queued or posting, and no open verification other than a send's or an aim's.
* ``close`` finishes every ticket: the ones the worker had not taken and the pending verifications get an
  ``"executor closed ..."`` result, so no order's row is lost (E10 match 2: 131 submitted, 130 rows).

Client behaviour that is not known for the real game (layout ``options``): ``use_hotkeys`` (Steam hotkeys
1-4 towers, 5-7 powers, "," / "." upgrades, Backspace sell, Tab targeting; research/strategy/mechanics_tips.md),
``place_mode`` ("click": click shop then field; "drag": press on the shop button, release on the field),
``deselect`` ("escape" | "click_empty" | "none"). Since 6.24 the desktop client refuses a placement at the same
moment as a send, so the executor serialises actions with a gap (``Timing.between_actions``).
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence

import numpy as np

from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SellTower, SendBloons, SetAimPoint,
                                    SetTargeting, TowerCommand, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.screen.calibrate import Calibration

Point = tuple[float, float]
log = logging.getLogger("bloonsim.screen.actuator")


@dataclass(frozen=True, slots=True)
class Step:
    kind: str  # move | click | down | up | key | wait | verify
    pt: Point | None = None
    key: str | None = None
    seconds: float = 0.0
    note: str = ""
    check: Callable[[Any], bool] | None = None  # verify: predicate on a fresh Estimate
    timeout: float = 0.0


@dataclass(frozen=True, slots=True)
class Timing:
    after_click: float = 0.08
    after_key: float = 0.06
    between_actions: float = 0.12
    verify_timeout: float = 0.8
    verify_poll: float = 0.05


class InputBackend(Protocol):
    def move(self, x: float, y: float) -> None: ...
    def click(self, x: float, y: float, button: str = "left") -> None: ...
    def down(self, x: float, y: float) -> None: ...
    def up(self, x: float, y: float) -> None: ...
    def key(self, name: str) -> None: ...
    def sleep(self, seconds: float) -> None: ...


@dataclass
class DryRunBackend:
    """Logs what would be sent; never touches the system."""

    log: list[str] = field(default_factory=list)
    echo: bool = False

    def _w(self, s: str) -> None:
        self.log.append(s)
        if self.echo:
            print(s)

    def move(self, x: float, y: float) -> None:
        self._w(f"move {x:.1f} {y:.1f}")

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._w(f"click {button} {x:.1f} {y:.1f}")

    def down(self, x: float, y: float) -> None:
        self._w(f"down {x:.1f} {y:.1f}")

    def up(self, x: float, y: float) -> None:
        self._w(f"up {x:.1f} {y:.1f}")

    def key(self, name: str) -> None:
        self._w(f"key {name}")

    def sleep(self, seconds: float) -> None:
        self._w(f"sleep {seconds:.3f}")


class PlanError(ValueError):
    pass


HOTKEYS = {"shop": ("1", "2", "3", "4"), "power": ("5", "6", "7"), "up:0": ",", "up:1": ".", "sell": "backspace",
           "target": "tab"}


@dataclass
class ActionPlanner:
    calib: Calibration
    gd: Any
    loadout: Sequence[str]
    powers: Sequence[str]
    timing: Timing = field(default_factory=Timing)

    @property
    def opt(self) -> dict:
        return dict(self.calib.layout.options)

    # ---- coordinates ----
    def field_pt(self, x: float, y: float, side: str | None = None) -> Point:
        return self.calib.geometry.side_to_screen(side or self.calib.my_map_side, x, y)

    def button_pt(self, key: str) -> Point:
        from bloonsim.screen.layout import is_pending

        if is_pending(self.calib.layout, key):
            raise PlanError(f"layout {self.calib.layout.name!r}: button {key!r} is pending (not measured yet)")
        c = self.calib.resolved.button_centre(key)
        if c is None:
            raise PlanError(f"layout {self.calib.layout.name!r} has no button {key!r}")
        return self.calib.geometry.canon_to_screen(*c)

    def _press(self, key: str, hotkey: str | None, note: str) -> list[Step]:
        if self.opt.get("use_hotkeys") and hotkey:
            return [Step("key", key=hotkey, note=note), Step("wait", seconds=self.timing.after_key)]
        return [Step("click", self.button_pt(key), note=note), Step("wait", seconds=self.timing.after_click)]

    def _deselect(self) -> list[Step]:
        mode = self.opt.get("deselect", "escape")
        if mode == "escape":
            return [Step("key", key="escape", note="deselect"), Step("wait", seconds=self.timing.after_key)]
        if mode == "click_empty":
            pt = self.opt.get("empty_point")
            if pt:
                return [Step("click", self.calib.geometry.canon_to_screen(*self.calib.resolved.to_canon(
                    (pt[0], pt[1], 0, 0))[:2]), note="deselect"), Step("wait", seconds=self.timing.after_click)]
        return []

    def place_selects(self) -> bool:
        """Whether a placed tower stays selected (layout option ``place_selects``; a ``tablet`` calibration saved
        before the option existed counts as True: arena match 2, ``layout.tablet_layout``)."""
        return bool(self.opt.get("place_selects", self.calib.layout.name == "tablet"))

    def _tower(self, est: Any, tower_id: int) -> Any:
        for tv in est.observation.my_board.towers or ():
            if tv.id == tower_id:
                return tv
        raise PlanError(f"no own tower {tower_id}")

    def _select(self, est: Any, tower_id: int) -> list[Step]:
        tv = self._tower(est, tower_id)
        steps = [Step("click", self.field_pt(tv.x, tv.y), note=f"select tower {tower_id}"),
                 Step("wait", seconds=self.timing.after_click)]
        if self.calib.layout.upgrade_closed_probe[0]:
            steps.append(Step("verify", note="upgrade panel open", timeout=self.timing.verify_timeout,
                              check=lambda e: e.hud is not None and e.hud.upgrade is not None and e.hud.upgrade.open))
        return steps

    def locked_toggles(self, obs: Any) -> dict[str, str]:
        """The send menu's camo / regrow toggles still locked on ``obs`` (key -> why): the observer's round below
        ``Rules.CamoUnlockRound`` / ``RegenUnlockRound`` (12 / 8: the toggles' badges on the arena panel; raw, no
        ``BloonUnlockRoundOffset``, as ``match.sends.modifier_unlock_rounds``), or regrow disabled by the rules.
        Empty when the rules or the round are unknown."""
        rules = getattr(self.gd, "rules", None)
        rnd = getattr(obs, "round", None)
        if rules is None or rnd is None:
            return {}
        out: dict[str, str] = {}
        for key, attr in (("camo", "camo_unlock_round"), ("regrow", "regen_unlock_round")):
            need = int(getattr(rules, attr, 0) or 0)
            if int(rnd) < need:
                out[key] = f"locked until round {need} (round {int(rnd)})"
        if getattr(rules, "disable_regen_bloons", False):
            out["regrow"] = "regrow sends disabled by the rules"
        return out

    # ---- plans ----
    def plan(self, action: Any, est: Any) -> list[Step]:
        obs = est.observation
        cash0 = obs.me.cash or 0.0
        if isinstance(action, PlaceTower):
            if action.tower not in self.loadout:
                raise PlanError(f"{action.tower} not in loadout")
            i = list(self.loadout).index(action.tower)
            cost = float(self.gd.towers[action.tower].base_cost) * float(self.gd.rules.price_modifier)
            field_pt = self.field_pt(action.x, action.y)
            if self.opt.get("place_mode") == "drag" and not self.opt.get("use_hotkeys"):
                src = self.button_pt(f"shop:{i}")
                steps = [Step("down", src, note=f"pick {action.tower}"), Step("wait", seconds=0.05),
                         Step("move", field_pt), Step("wait", seconds=0.05), Step("up", field_pt, note="drop")]
            else:
                steps = self._press(f"shop:{i}", HOTKEYS["shop"][i] if i < 4 else None, f"shop {action.tower}")
                steps += [Step("move", field_pt), Step("wait", seconds=0.04),
                          Step("click", field_pt, note=f"place at {action.x:.1f},{action.y:.1f}"),
                          Step("wait", seconds=self.timing.after_click)]
            if self.place_selects():  # the placed tower's panel would cover the send panel / shop (layout option)
                steps += self._deselect()
            steps.append(Step("verify", note=f"cash -{cost:.0f}", timeout=self.timing.verify_timeout,
                              check=lambda e, c0=cash0, c=cost: e.observation.me.cash is not None
                              and e.observation.me.cash <= c0 - 0.95 * c + 1e-6 + _income_slack(e)))
            return steps
        if isinstance(action, UpgradeTower):
            tv = self._tower(est, action.tower_id)
            td = self.gd.towers[tv.type_name]
            tier = (tv.p1, tv.p2)[action.path]
            if tier >= len(td.upgrade_prices[action.path]):
                raise PlanError("path maxed")
            cost = float(td.upgrade_prices[action.path][tier]) * float(self.gd.rules.price_modifier)
            want = (tv.p1 + (action.path == 0), tv.p2 + (action.path == 1))
            steps = self._select(est, action.tower_id)
            steps += self._press(f"up:{action.path}", HOTKEYS[f"up:{action.path}"], f"upgrade path {action.path + 1}")
            steps.append(Step("verify", note=f"tiers {want}", timeout=self.timing.verify_timeout,
                              check=lambda e, w=want, c0=cash0, c=cost: _tiers_are(e, w) or (
                                  e.observation.me.cash is not None
                                  and e.observation.me.cash <= c0 - 0.95 * c + _income_slack(e))))
            return steps + self._deselect()
        if isinstance(action, SellTower):
            steps = self._select(est, action.tower_id)
            steps += self._press("sell", HOTKEYS["sell"], "sell")
            sv = self._tower(est, action.tower_id).sell_value or 0
            steps.append(Step("verify", note=f"cash +{sv}", timeout=self.timing.verify_timeout,
                              check=lambda e, c0=cash0, s=sv: e.observation.me.cash is not None
                              and e.observation.me.cash >= c0 + 0.9 * s))
            return steps
        if isinstance(action, SetTargeting):
            tv = self._tower(est, action.tower_id)
            modes = self._cycle(tv.type_name)
            if action.mode not in modes:
                raise PlanError(f"{action.mode} not in {modes}")
            cur = tv.targeting if tv.targeting in modes else modes[0]
            n = (modes.index(action.mode) - modes.index(cur)) % len(modes)
            steps = self._select(est, action.tower_id)
            for _ in range(n):
                steps += self._press("target", HOTKEYS["target"], "cycle targeting")
            if self.calib.layout.texts.get("targeting") is not None and n:
                steps.append(Step("verify", note=f"targeting {action.mode}", timeout=self.timing.verify_timeout,
                                  check=lambda e, m=action.mode: e.hud is not None and e.hud.upgrade is not None
                                  and e.hud.upgrade.targeting == m))
            return steps + self._deselect()
        if isinstance(action, SendBloons):
            steps: list[Step] = []
            if not self.opt.get("send_panel_always_open"):
                steps += [Step("click", self.button_pt("send_panel"), note="open send menu"),
                          Step("wait", seconds=self.timing.after_click)]
            toggles = est.hud.toggles if est.hud is not None else {}
            locked = self.locked_toggles(obs)
            for key, want in (("camo", action.camo), ("regrow", action.regrow)):
                have = toggles.get(key)
                if key in locked:
                    # a locked toggle ignores the click, and the gate would flip the tracker for it: never clicked;
                    # a send that wants it on cannot be bought (the engine's MODIFIER_LOCKED)
                    if want:
                        raise PlanError(f"{action.bloonset} with {key}: the {key} toggle is {locked[key]}")
                    steps.append(Step("wait", seconds=0.0, note=f"{key} toggle not clicked: {locked[key]}"))
                    continue
                if have is None and not want:
                    continue
                if have is None or have != want:
                    steps += [Step("click", self.button_pt(f"toggle:{key}"), note=f"{key} {'on' if want else 'off'}"),
                              Step("wait", seconds=self.timing.after_click)]
            opt = next((o for o in obs.send_menu if o.bloonset == action.bloonset), None)
            cost = float(opt.cost) if opt is not None else 0.0
            if opt is not None and action.camo and opt.camo_cost:
                cost = float(opt.camo_cost)
            if opt is not None and action.regrow and opt.regrow_cost:
                cost = float(opt.regrow_cost) if not action.camo else cost * float(opt.regrow_cost) / max(opt.cost, 1)
            # a paged send menu (layout option ``send_pages``: bloonset -> right-chevron clicks from page 0): page
            # there, click the cell, page back before the verification (a failed check still leaves page 0)
            page = int((self.opt.get("send_pages") or {}).get(action.bloonset, 0))
            for _ in range(page):
                steps += [Step("click", self.button_pt("send_page_right"), note="send menu next page"),
                          Step("wait", seconds=self.timing.after_click)]
            steps += [Step("click", self.button_pt(f"send:{action.bloonset}"), note=f"send {action.bloonset}"),
                      Step("wait", seconds=self.timing.after_click)]
            for _ in range(page):
                steps += [Step("click", self.button_pt("send_page_left"), note="send menu previous page"),
                          Step("wait", seconds=self.timing.after_click)]
            if cost > 0:
                steps.append(Step("verify", note=f"cash -{cost:.0f}", timeout=self.timing.verify_timeout,
                                  check=lambda e, c0=cash0, c=cost: e.observation.me.cash is not None
                                  and e.observation.me.cash <= c0 - 0.9 * c + _income_slack(e)))
            return steps
        if isinstance(action, ActivatePower):
            if action.power not in self.powers:
                raise PlanError(f"{action.power} not in powers")
            i = list(self.powers).index(action.power)
            pd = self.gd.powers[action.power]
            pr = next((p for p in (est.hud.powers if est.hud is not None else ()) if p.index == i), None)
            if pr is not None and pr.enabled is False:
                raise PlanError(f"{action.power} is not ready (button greyed)")
            steps = self._press(f"power:{i}", HOTKEYS["power"][i] if i < 3 else None, f"power {action.power}")
            if pd.placement_mode == "Tower":
                if action.x is None or action.y is None:
                    raise PlanError("power needs a position")
                steps += [Step("click", self.field_pt(action.x, action.y), note="place power"),
                          Step("wait", seconds=self.timing.after_click)]
            elif pd.placement_mode == "TargetTower":
                if action.target_tower_id is None:
                    raise PlanError("power needs a target tower")
                tv = self._tower(est, action.target_tower_id)
                steps += [Step("click", self.field_pt(tv.x, tv.y), note="power target"),
                          Step("wait", seconds=self.timing.after_click)]
            if pr is not None and pr.cooldown_frac is not None:  # the button shows the fresh cooldown
                steps.append(Step("verify", note="power on cooldown", timeout=self.timing.verify_timeout,
                                  check=lambda e, k=i: any(p.index == k and ((p.cooldown_frac or 0.0) > 0.5)
                                                           for p in (e.hud.powers if e.hud is not None else ()))))
            return steps
        if isinstance(action, CollectAt):
            pt = self.field_pt(action.x, action.y)
            return [Step("move", pt), Step("click", pt, note="collect"), Step("wait", seconds=self.timing.after_click)]
        if isinstance(action, UseAbility):
            return self._select(est, action.tower_id) + self._press("ability", None, "ability") + self._deselect()
        if isinstance(action, WithdrawBank):
            return self._select(est, action.tower_id) + self._press("withdraw", None, "withdraw") + self._deselect()
        if isinstance(action, (SetAimPoint, TowerCommand)):
            raise PlanError(f"{type(action).__name__}: the client's input for it is UNKNOWN (not planned)")
        raise PlanError(f"unsupported action {action!r}")

    def _cycle(self, type_name: str) -> tuple[str, ...]:
        from bloonsim.ui.catalog import DEFAULT_CYCLE_MODES

        modes = list(DEFAULT_CYCLE_MODES)
        for m in self.gd.towers[type_name].available_target_modes or ():
            if m not in modes:
                modes.append(m)
        return tuple(modes)


def _income_slack(e: Any) -> float:
    """A payout may land between the action and the re-read."""
    inc = e.observation.me.income
    return float(inc) if inc else 0.0


def _tiers_are(e: Any, want: tuple[int, int]) -> bool:
    u = e.hud.upgrade if e.hud is not None else None
    return bool(u is not None and u.open and u.tiers == want)


@dataclass(frozen=True, slots=True)
class ExecResult:
    action: Any
    ok: bool
    reason: str = ""
    steps: tuple[Step, ...] = ()
    attempts: int = 1
    tower_id: int | None = None


@dataclass
class Executor:
    backend: InputBackend
    planner: ActionPlanner
    read: Callable[[], Any] | None = None  # returns a fresh Estimate (after a capture); None: no verification
    estimator: Any = None  # StateEstimator to book successful actions into
    retries: int = 1
    clock: Callable[[], float] = time.monotonic
    dry_run: bool = False
    history: list[ExecResult] = field(default_factory=list)
    _last_t: float = -1e9

    def execute(self, action: Any, est: Any) -> ExecResult:
        gap = self.planner.timing.between_actions - (self.clock() - self._last_t)
        if gap > 0:
            self.backend.sleep(gap)
        try:
            steps = self.planner.plan(action, est)
        except PlanError as exc:
            res = ExecResult(action, False, f"plan: {exc}")
            self.history.append(res)
            return res
        attempt = 0
        reason = ""
        while attempt <= self.retries:
            attempt += 1
            ok, reason, cur = self._run(steps, est)
            if ok:
                tid = None
                if self.estimator is not None:
                    tid = self.estimator.note_action(action, self.clock())
                res = ExecResult(action, True, "", tuple(steps), attempt, tid)
                self.history.append(res)
                self._last_t = self.clock()
                return res
            if not reason.startswith("verify") or self.dry_run:
                break
            est = cur if cur is not None else est
            if attempt <= self.retries:  # a failed selection etc.: start over from a clean state
                for s in self.planner._deselect():
                    self._do(s)
        res = ExecResult(action, False, reason, tuple(steps), attempt)
        self.history.append(res)
        self._last_t = self.clock()
        return res

    def _do(self, s: Step) -> None:
        b = self.backend
        if s.kind == "move":
            b.move(*s.pt)
        elif s.kind == "click":
            b.click(*s.pt)
        elif s.kind == "down":
            b.down(*s.pt)
        elif s.kind == "up":
            b.up(*s.pt)
        elif s.kind == "key":
            b.key(s.key)
        elif s.kind == "wait":
            b.sleep(s.seconds)

    def _run(self, steps: Sequence[Step], est: Any) -> tuple[bool, str, Any]:
        cur = est
        for s in steps:
            if s.kind != "verify":
                self._do(s)
                continue
            if self.dry_run or self.read is None:
                continue
            deadline = self.clock() + s.timeout
            ok = False
            while True:
                cur = self.read()
                if cur is not None and s.check is not None and s.check(cur):
                    ok = True
                    break
                if self.clock() >= deadline:
                    break
                self.backend.sleep(self.planner.timing.verify_poll)
            if not ok:
                return False, f"verify failed: {s.note}", cur
        return True, "", cur


# ---------------------------------------------------------------------------------------------------------------
# asynchronous actuation
# ---------------------------------------------------------------------------------------------------------------
#: detached verification windows (s of capture time after the input before the verify step), by action kind;
#: "*": every other kind
DEFAULT_VERIFY_BOUNDS: dict[str, float] = {"SendBloons": 2.0, "PlaceTower": 3.0, "*": 2.0}
#: the reason prefix of an order dropped before planning (stale / superseded)
DROPPED_PREFIX = "dropped: "
#: the reason prefix of an order finished by ``AsyncExecutor.close``
CLOSED_PREFIX = "executor closed"


def order_key(action: Any) -> tuple | None:
    """What a newer decision's order of the same kind supersedes (kind + target): a send's set and modifiers, a
    placement's tower type, an upgrade's tower and path, a power, a tower command's tower. None (never superseded):
    CollectAt and unknown actions."""
    kind = type(action).__name__
    if isinstance(action, SendBloons):
        return (kind, action.bloonset, bool(action.camo), bool(action.regrow))
    if isinstance(action, PlaceTower):
        return (kind, action.tower)
    if isinstance(action, UpgradeTower):
        return (kind, int(action.tower_id), int(action.path))
    if isinstance(action, ActivatePower):
        return (kind, action.power)
    if isinstance(action, UseAbility):
        return (kind, int(action.tower_id), action.slot)
    if isinstance(action, (SellTower, SetTargeting, SetAimPoint, WithdrawBank, TowerCommand)):
        return (kind, int(action.tower_id))
    return None


def conflict_key(action: Any) -> int | None:
    """The tower whose panel the order opens or whose state its plan reads (tier, targeting, sell value): two orders
    on one tower are serialised on the first one's verification. None: no tower."""
    if isinstance(action, (UpgradeTower, SellTower, SetTargeting, UseAbility, WithdrawBank, SetAimPoint, TowerCommand)):
        return int(action.tower_id)
    if isinstance(action, ActivatePower) and action.target_tower_id is not None:
        return int(action.target_tower_id)
    return None


@dataclass(eq=False)
class ActionTicket:
    action: Any
    seq: int
    t_submit: float
    t_start: float | None = None
    t_input: float | None = None  # the last input event before the (last) verification that passed
    t_last_input: float | None = None  # the most recent input event of this action
    t_effect_capture: float | None = None  # capture start of the frame that passed the (last) verification
    t_verified: float | None = None  # when that frame's Observation was ready
    result: ExecResult | None = None
    verify_frames: int = 0
    done: threading.Event = field(default_factory=threading.Event)
    #: the issuing decision (a number that grows with every decision) and its frame's source time (``max_age_s``)
    decision: int | None = None
    t_decision: float | None = None
    #: ``order_key(action)`` (None: never superseded)
    key: tuple | None = None
    #: when the worker released the queue (its input steps done) and when the result was known
    t_inputs_done: float | None = None
    t_done: float | None = None

    @property
    def ok(self) -> bool:
        return self.result is not None and self.result.ok

    @property
    def click_to_screen_s(self) -> float | None:
        if self.t_input is None or self.t_effect_capture is None:
            return None
        return self.t_effect_capture - self.t_input

    @property
    def click_to_verified_s(self) -> float | None:
        if self.t_input is None or self.t_verified is None:
            return None
        return self.t_verified - self.t_input

    def wait(self, timeout: float | None = None) -> bool:
        return self.done.wait(timeout)


@dataclass(eq=False)
class _PendingVerify:
    """A detached verification: ``step`` of ``ticket`` checked on frames captured in [``after``, ``deadline``]."""

    ticket: ActionTicket
    step: Step
    steps: tuple[Step, ...]
    after: float
    deadline: float
    conflict: int | None = None
    seen: int = -1


class AsyncExecutor:
    """Runs actions on a worker thread; verification by frames the estimator loop publishes (``observe``).

    ``observe`` takes a ``bloonsim.screen.live.StampedObservation`` (anything with ``seq``, ``estimate``,
    ``t_capture_start``, ``t_built`` on the executor's clock). ``sleep`` is real time (``time.sleep``) for a live
    or real-time simulated game. Nothing here blocks the caller: ``submit`` enqueues, ``observe`` swaps a reference
    and drains finished tickets. ``history`` grows by one ticket per action.

    ``async_verify`` / ``verify_bounds`` / ``max_age_s`` / ``supersede``: the detached verification, the stale and
    superseded drops (module docstring); off by default (the screen estimator's cash predicates could two orders
    verify on one payout), on for the memory feed (``live.actuate.ScreenActuator``)."""

    def __init__(self, backend: InputBackend, planner: ActionPlanner, *, retries: int = 1,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 verify: bool = True, max_queue: int = 64, start: bool = True, publish_slack: float = 1.0,
                 async_verify: bool = False, verify_bounds: dict[str, float] | None = None,
                 max_age_s: float | None = None, supersede: bool = True) -> None:
        self.backend = backend
        self.publish_slack = publish_slack
        self.planner = planner
        self.retries = retries
        self.clock = clock
        self.sleep = sleep
        self.verify = verify
        self.async_verify = bool(async_verify)
        self.verify_bounds: dict[str, float] = dict(DEFAULT_VERIFY_BOUNDS if verify_bounds is None else verify_bounds)
        self.max_age_s = max_age_s
        self.supersede = bool(supersede)
        self._q: queue.Queue = queue.Queue(maxsize=max_queue)
        self._cv = threading.Condition()
        self._latest: Any | None = None
        self._finished: list[ActionTicket] = []
        self._fin_lock = threading.Lock()
        #: the detached verifications (submit order) and their lock / wake-up
        self._verifying: list[_PendingVerify] = []
        self._vcv = threading.Condition()
        #: order_key -> the newest decision that submitted an order with that key
        self._newest: dict[tuple, int] = {}
        self._seq = 0
        self._last_t = -1e9
        self._stop = False
        self.history: list[ActionTicket] = []
        self.busy_s = 0.0
        #: orders dropped before planning, by reason kind ("stale", "superseded")
        self.dropped: dict[str, int] = {}
        #: s the worker waited on a same-tower verification (conflict_key)
        self.conflict_wait_s = 0.0
        self._thread = threading.Thread(target=self._worker, name="AsyncExecutor", daemon=True)
        if start:
            self._thread.start()

    # ---- estimator-loop side (non-blocking) ----
    def new_ticket(self, action: Any, *, decision: int | None = None, t_decision: float | None = None) -> ActionTicket:
        """A numbered ticket for ``action`` (the newest decision of its ``order_key`` noted; ``submit`` queues it,
        ``ScreenActuator``'s lockstep replay runs it at once)."""
        self._seq += 1
        t = ActionTicket(action, self._seq, self.clock(), decision=decision, t_decision=t_decision,
                         key=order_key(action) if self.supersede else None)
        if decision is not None and t.key is not None:
            with self._vcv:
                prev = self._newest.get(t.key)
                if prev is None or int(decision) > prev:
                    self._newest[t.key] = int(decision)
        return t

    def submit(self, action: Any, *, decision: int | None = None, t_decision: float | None = None) -> ActionTicket:
        t = self.new_ticket(action, decision=decision, t_decision=t_decision)
        try:
            self._q.put_nowait(t)
        except queue.Full:
            self._finish(t, ExecResult(action, False, "queue full"))
        return t

    def observe(self, s: Any) -> list[ActionTicket]:
        """Publish the newest stamped observation (the detached verifications are checked on it); returns the
        tickets finished since the last call."""
        with self._cv:
            self._latest = s
            self._cv.notify_all()
        with self._vcv:
            if self._verifying:
                self._verifying = [p for p in self._verifying if not self._check_pending(p, s)]
                self._expire_locked(self.clock())
                self._vcv.notify_all()
        with self._fin_lock:
            out, self._finished = self._finished, []
        return out

    @property
    def pending(self) -> int:
        return self._q.unfinished_tasks

    @property
    def verifying(self) -> int:
        """Detached verifications still open."""
        with self._vcv:
            return len(self._verifying)

    #: kinds whose open detached verification does not make the executor busy (``idle``)
    IDLE_IGNORES: tuple[str, ...] = ("SendBloons", "SetAimPoint")

    def idle(self) -> bool:
        """No order queued or posting input, and no detached verification open except a send's or an aim's: a
        placement / upgrade / sell / targeting stays busy until verified as before (``live.run``'s probe waits for
        its last action's verification on ``idle``), the frequent sends and aims never hold ``LiveLoop``'s aims."""
        if self._q.unfinished_tasks:
            return False
        with self._vcv:
            return not any(type(p.ticket.action).__name__ not in self.IDLE_IGNORES for p in self._verifying)

    def close(self, timeout: float = 2.0) -> None:
        """Stop the worker; every ticket not finished yet (still queued, or its verification pending) is finished
        with an ``"executor closed ..."`` result, so each one reaches ``observe`` (its row is never lost)."""
        self._stop = True
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        with self._cv:
            self._cv.notify_all()
        with self._vcv:
            self._vcv.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout)
        while True:  # what the worker did not take
            try:
                t = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                if t is not None and t.result is None:
                    self._finish(t, ExecResult(t.action, False, f"{CLOSED_PREFIX} (still queued)"))
            finally:
                self._q.task_done()
        with self._vcv:
            for p in self._verifying:
                self._finish(p.ticket, ExecResult(p.ticket.action, False, f"{CLOSED_PREFIX} before the verification "
                                                  f"({p.step.note})", tuple(p.steps), 1))
            self._verifying = []

    # ---- worker ----
    def _finish(self, t: ActionTicket, res: ExecResult) -> None:
        if t.done.is_set():
            return
        t.result = res
        t.t_done = self.clock()
        with self._fin_lock:
            self._finished.append(t)
        self.history.append(t)
        t.done.set()

    def _wait_frame(self, after: float, deadline: float) -> Any | None:
        """The newest published observation whose capture started at or after ``after`` (None at the deadline)."""
        with self._cv:
            while not self._stop:
                s = self._latest
                if s is not None and s.t_capture_start >= after:
                    return s
                rest = deadline - self.clock()
                if rest <= 0:
                    return None
                self._cv.wait(min(rest, 0.05))
        return None

    def _worker(self) -> None:
        while True:
            t = self._q.get()
            try:
                if t is None or self._stop:
                    if t is not None:
                        self._finish(t, ExecResult(t.action, False, f"{CLOSED_PREFIX} (still queued)"))
                    return  # the rest of the queue is finished by ``close``
                c0 = time.perf_counter()
                self._run_ticket(t)
                self.busy_s += time.perf_counter() - c0
            except Exception as exc:  # never kill the worker: report and go on
                log.exception("action %r failed", t.action if t is not None else None)
                if t is not None and t.result is None:
                    self._finish(t, ExecResult(t.action, False, f"error: {exc!r}"))
            finally:
                self._q.task_done()

    def drop_reason(self, t: ActionTicket) -> str | None:
        """Why ``t`` is not worth planning any more (None: it is): its decision is older than ``max_age_s``, or a
        newer decision submitted an order with the same ``order_key``."""
        if self.max_age_s is not None and t.t_decision is not None:
            age = self.clock() - float(t.t_decision)
            if age > self.max_age_s:
                return f"stale: decision {t.decision} is {age:.2f} s old (> {self.max_age_s:g} s)"
        if t.key is not None and t.decision is not None:
            with self._vcv:
                newest = self._newest.get(t.key)
            if newest is not None and newest > int(t.decision):
                return f"superseded by decision {newest} ({' '.join(str(k) for k in t.key)})"
        return None

    def _drop(self, t: ActionTicket, why: str) -> None:
        kind = why.split(":", 1)[0].split(" ", 1)[0]
        self.dropped[kind] = self.dropped.get(kind, 0) + 1
        self._finish(t, ExecResult(t.action, False, DROPPED_PREFIX + why))

    def _wait_conflict(self, t: ActionTicket) -> None:
        """Hold ``t`` while a detached verification on the same tower (``conflict_key``) is open; bounded: every
        verification ends at its window (``_expire_locked``)."""
        ck = conflict_key(t.action)
        if ck is None:
            return
        c0 = self.clock()
        with self._vcv:
            while not self._stop:
                self._expire_locked(self.clock())
                if not any(p.conflict == ck for p in self._verifying):
                    break
                self._vcv.wait(0.05)
        self.conflict_wait_s += max(0.0, self.clock() - c0)

    def _bound(self, action: Any, s: Step) -> float:
        b = self.verify_bounds
        v = b.get(type(action).__name__, b.get("*"))
        return float(s.timeout if v is None else v)

    def _run_ticket(self, t: ActionTicket) -> None:
        gap = self.planner.timing.between_actions - (self.clock() - self._last_t)
        if gap > 0:
            self.sleep(gap)
        if self.async_verify:
            self._wait_conflict(t)
        why = self.drop_reason(t)
        if why is not None:
            self._drop(t, why)
            return
        t.t_start = self.clock()
        cur = self._wait_frame(-math.inf, self.clock() + 2.0)  # plan from the newest estimate
        if cur is None:
            self._finish(t, ExecResult(t.action, False, "no observation to plan from"))
            return
        try:
            steps = self.planner.plan(t.action, cur.estimate)
        except PlanError as exc:
            self._finish(t, ExecResult(t.action, False, f"plan: {exc}"))
            return
        if self.async_verify and self.verify:
            self._run_detached(t, steps)
            return
        attempt = 0
        reason = ""
        while attempt <= self.retries:
            attempt += 1
            ok, reason = self._run(steps, t)
            if ok:
                self._last_t = self.clock()
                self._finish(t, ExecResult(t.action, True, "", tuple(steps), attempt))
                return
            if not reason.startswith("verify"):
                break
            if attempt <= self.retries:
                for s in self.planner._deselect():
                    self._do(s, t)
        self._last_t = self.clock()
        self._finish(t, ExecResult(t.action, False, reason, tuple(steps), attempt))

    def _do(self, s: Step, t: ActionTicket) -> None:
        b = self.backend
        if s.kind == "wait":
            self.sleep(s.seconds)
            return
        if s.kind == "move":
            b.move(*s.pt)
        elif s.kind == "click":
            b.click(*s.pt)
        elif s.kind == "down":
            b.down(*s.pt)
        elif s.kind == "up":
            b.up(*s.pt)
        elif s.kind == "key":
            b.key(s.key)
        else:
            return
        if s.kind != "move":
            t.t_last_input = self.clock()

    def _run(self, steps: Sequence[Step], t: ActionTicket) -> tuple[bool, str]:
        for s in steps:
            if s.kind != "verify":
                self._do(s, t)
                continue
            if not self.verify:
                continue
            ok, reason = self._verify_blocking(s, t)
            if not ok:
                return False, reason
        return True, ""

    def _verify_blocking(self, s: Step, t: ActionTicket) -> tuple[bool, str]:
        t_click = t.t_last_input if t.t_last_input is not None else self.clock()
        after = t_click
        # the timeout bounds when the frame was *captured*; its Observation may arrive up to
        # ``publish_slack`` later (perception latency must not fail a verification)
        deadline = after + s.timeout
        seen = -1
        while True:
            cur = self._wait_frame(after, deadline + self.publish_slack)
            if cur is None or cur.t_capture_start > deadline:
                return False, f"verify failed: {s.note}"
            if cur.seq != seen:
                seen = cur.seq
                t.verify_frames += 1
                if s.check is None or s.check(cur.estimate):
                    t.t_input = t_click
                    t.t_effect_capture = cur.t_capture_start
                    t.t_verified = cur.t_built
                    return True, ""
            after = cur.t_capture_start + 1e-9  # wait for a newer frame

    # ---- detached verification ----
    def _run_detached(self, t: ActionTicket, steps: Sequence[Step]) -> None:
        """Post every input step of ``t`` now; earlier ``verify`` steps block (preconditions), the last one is
        detached (checked by ``observe`` within its window) and the worker goes on to the next order."""
        last = max((i for i, s in enumerate(steps) if s.kind == "verify"), default=-1)
        pend: _PendingVerify | None = None
        for i, s in enumerate(steps):
            if s.kind != "verify":
                self._do(s, t)
                continue
            if i == last:
                t_click = t.t_last_input if t.t_last_input is not None else self.clock()
                pend = _PendingVerify(t, s, tuple(steps), t_click, t_click + self._bound(t.action, s),
                                      conflict_key(t.action))
                continue
            ok, reason = self._verify_blocking(s, t)
            if not ok:
                self._inputs_done(t)
                self._finish(t, ExecResult(t.action, False, reason, tuple(steps), 1))
                return
        self._inputs_done(t)
        if pend is None:
            self._finish(t, ExecResult(t.action, True, "", tuple(steps), 1))
            return
        with self._vcv:
            s = self._latest
            if s is None or not self._check_pending(pend, s):  # a frame published since the click may show it
                self._verifying.append(pend)
            self._vcv.notify_all()

    def _inputs_done(self, t: ActionTicket) -> None:
        t.t_inputs_done = self._last_t = self.clock()

    def _check_pending(self, p: "_PendingVerify", s: Any) -> bool:
        """Check ``p`` on the published frame ``s`` (under ``_vcv``); True when ``p`` is finished."""
        t = p.ticket
        if s.t_capture_start < p.after:
            return False
        if s.t_capture_start > p.deadline:
            self._finish(t, ExecResult(t.action, False, f"verify failed: {p.step.note}", p.steps, 1))
            return True
        if s.seq == p.seen:
            return False
        p.seen = s.seq
        t.verify_frames += 1
        try:
            ok = p.step.check is None or bool(p.step.check(s.estimate))
        except Exception as exc:  # noqa: BLE001 - a broken predicate fails its order, never the loop
            log.exception("verification of %r failed", t.action)
            self._finish(t, ExecResult(t.action, False, f"error: {exc!r}", p.steps, 1))
            return True
        if not ok:
            return False
        t.t_input = p.after
        t.t_effect_capture = s.t_capture_start
        t.t_verified = s.t_built
        self._finish(t, ExecResult(t.action, True, "", p.steps, 1))
        return True

    def _expire_locked(self, now: float) -> None:
        """Fail the detached verifications whose window (+ ``publish_slack``) has passed on the clock without a
        frame captured inside it showing the effect (under ``_vcv``)."""
        keep = []
        for p in self._verifying:
            if now > p.deadline + self.publish_slack:
                self._finish(p.ticket, ExecResult(p.ticket.action, False, f"verify failed: {p.step.note}", p.steps, 1))
            else:
                keep.append(p)
        self._verifying = keep

    # ---- reporting ----
    def latency_summary(self) -> dict[str, Any]:
        done = [t for t in self.history if t.ok]

        def stats(xs: list[float]) -> dict[str, float] | None:
            if not xs:
                return None
            v = np.array(xs) * 1000
            return {"n": len(xs), "mean_ms": round(float(v.mean()), 1), "p50_ms": round(float(np.percentile(v, 50)), 1),
                    "p95_ms": round(float(np.percentile(v, 95)), 1), "max_ms": round(float(v.max()), 1)}

        return {"actions": len(self.history), "ok": len(done),
                "click_to_screen": stats([t.click_to_screen_s for t in done if t.click_to_screen_s is not None]),
                "click_to_verified": stats([t.click_to_verified_s for t in done if t.click_to_verified_s is not None]),
                "submit_to_done": stats([t.t_verified - t.t_submit for t in done if t.t_verified is not None])}
