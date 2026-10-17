"""Actions -> mouse / keyboard steps on the game window, executed with timing and verified by re-reading.  [IO]

``ActionPlanner.plan(action, estimate)`` turns one ``bloonsim.match.actions`` action into ``Step``s in screen
points (via the calibrated ``FrameGeometry`` and the resolved HUD layout). ``Executor`` runs the steps on an
``InputBackend`` (``backends.QuartzBackend`` live, ``DryRunBackend`` logs only), waits, re-reads the screen through
a ``read()`` callback and checks the step's verification; failures are retried a bounded number of times and
reported. Successful actions are booked into the estimator (``StateEstimator.note_action``).

Client behaviour that is not known for the real game (layout ``options``): ``use_hotkeys`` (Steam hotkeys
1-4 towers, 5-7 powers, "," / "." upgrades, Backspace sell, Tab targeting; research/strategy/mechanics_tips.md),
``place_mode`` ("click": click shop then field; "drag": press on the shop button, release on the field),
``deselect`` ("escape" | "click_empty" | "none"). Since 6.24 the desktop client refuses a placement at the same
moment as a send, so the executor serialises actions with a gap (``Timing.between_actions``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence

from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SellTower, SendBloons, SetAimPoint,
                                    SetTargeting, TowerCommand, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.screen.calibrate import Calibration

Point = tuple[float, float]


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
            for key, want in (("camo", action.camo), ("regrow", action.regrow)):
                have = toggles.get(key)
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
            steps += [Step("click", self.button_pt(f"send:{action.bloonset}"), note=f"send {action.bloonset}"),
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
