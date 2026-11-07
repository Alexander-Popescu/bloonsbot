"""State estimator: screen readings + the simulator's knowledge -> a ``bloonsim`` Observation.  [IO]

Per frame (``StateEstimator.update``):

1. **Canonicalise** the frame (calibrated ``FrameGeometry``) and crop both fields.
2. **Read** the HUD numbers (every frame), HUD widgets (every ``widgets_every`` frames), bloons on both fields
   (every frame), towers (tracker: cheap presence check every frame, identification of new persistent blobs).
3. **Predict and correct.** Every number has a prediction from the simulator's rules and our own actions, and a
   reading; a reading replaces the prediction when it is confident and consistent (or repeated), otherwise the
   prediction is used and the disagreement is counted (``Estimate.flags``):
   * cash: ``+ income`` every ``GiveCashTimer`` s (the payout phase is learnt from observed jumps) ``- spends``;
   * lives / round: monotone (lives only fall, round only rises);
   * bloons: tracked along their routes with ``engine.bloons.bloon_speed`` (stable ids, smoothed distances);
   * towers: own towers from our own actions (ids, upgrade order, targeting), opponent towers from the tracker;
   * powers: uses / cooldowns from our own activations (``PowerDef.max_cooldown``) and the button reading;
   * send menu: prices / unlocks from ``match.sends.quote`` on a shadow ``MatchState`` at the read round.
4. **Hidden state** (``OpponentEconomy``): interval bounds on the opponent's cash and income from the start rules,
   the payout clock, the towers / upgrades we see them buy, and the sends we see arrive (``screen.sends``: waves of
   bloons entering our track beyond the natural schedule, also listed in ``Observation.own_field_sends``).

The result is ``Estimate``: the Observation the bot consumes (same type as the simulator's) plus confidences,
flags and the opponent bounds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from bloonsim.match.actions import (ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower)
from bloonsim.match.observation import (BloonView, BoardView, Observation, PlayerView, PowerView, SendOption,
                                        SendView, TowerView)
from bloonsim.screen.calibrate import Calibration, to_canon
from bloonsim.screen.readers.field import (BloonDetection, FieldReader, SideModel, default_bloon_model,
                                           field_crop_canon, field_crop_unit)
from bloonsim.screen.readers.hud import HudRead, HudReader
from bloonsim.screen.readers.towers import TowerReader, default_tower_model, tower_body_mask

TICKS_PER_S = 60.0


# --------------------------------------------------------------------------------------------------
# Small filters
# --------------------------------------------------------------------------------------------------

@dataclass
class NumberFilter:
    """Fuses a predicted value with noisy OCR readings."""

    value: float | None = None
    min_score: float = 0.7
    monotone: int = 0  # +1: never decreases, -1: never increases, 0: free
    max_jump: float | None = None  # larger jumps need ``confirm`` identical readings in a row
    confirm: int = 2
    _pending: float | None = None
    _pending_n: int = 0
    rejected: int = 0

    def predict(self, v: float | None) -> None:
        if v is not None:
            self.value = v

    def read(self, v: float | None, score: float) -> bool:
        """Returns True when the reading was accepted."""
        if v is None or score < self.min_score:
            return False
        cur = self.value
        ok = cur is None
        if not ok:
            if self.monotone > 0 and v < cur:
                ok = False
            elif self.monotone < 0 and v > cur:
                ok = False
            else:
                ok = self.max_jump is None or abs(v - cur) <= self.max_jump
        if ok:
            self.value = float(v)
            self._pending, self._pending_n = None, 0
            return True
        if self._pending == v:
            self._pending_n += 1
        else:
            self._pending, self._pending_n = float(v), 1
        if self._pending_n >= self.confirm:
            self.value = float(v)
            self._pending, self._pending_n = None, 0
            return True
        self.rejected += 1
        return False


@dataclass
class TrackedBloon:
    id: int
    type_name: str
    camo: bool
    regrow: bool
    route: int
    distance: float
    x: float
    y: float
    last_t: float
    misses: int = 0
    hits: int = 1


@dataclass
class BloonTracker:
    """Stable ids for bloons on one side: association by type and predicted route distance."""

    speed: Any  # callable (type_name) -> units per second
    gate: float = 10.0  # units beyond the predicted motion
    max_misses: int = 3
    tracks: list[TrackedBloon] = field(default_factory=list)
    _next: int = 1

    def update(self, dets: Sequence[BloonDetection], t: float) -> list[TrackedBloon]:
        from scipy.optimize import linear_sum_assignment

        dt = 0.0
        if self.tracks:
            dt = max(0.0, t - max(tr.last_t for tr in self.tracks))
        pred = [(tr, tr.distance + self.speed(tr.type_name) * max(0.0, t - tr.last_t)) for tr in self.tracks]
        n, m = len(pred), len(dets)
        assigned_d: set[int] = set()
        if n and m:
            cost = np.full((n, m), 1e6)
            for i, (tr, dp) in enumerate(pred):
                g = self.gate + 0.5 * self.speed(tr.type_name) * max(dt, 0.05)
                for j, d in enumerate(dets):
                    if d.type_name != tr.type_name:
                        continue
                    if tr.route in d.routes:
                        e = abs(d.routes[tr.route][0] - dp)
                    else:
                        e = math.hypot(d.x - tr.x, d.y - tr.y)
                    if e <= g:
                        cost[i, j] = e
            ri, ci = linear_sum_assignment(cost)
            for i, j in zip(ri, ci):
                if cost[i, j] >= 1e6:
                    continue
                tr, d = pred[i][0], dets[j]
                tr.distance = d.routes.get(tr.route, (d.distance,))[0]
                tr.x, tr.y, tr.camo, tr.regrow = d.x, d.y, d.camo, d.regrow
                tr.last_t, tr.misses, tr.hits = t, 0, tr.hits + 1
                assigned_d.add(j)
        for tr, dp in pred:
            if tr.last_t != t:
                tr.misses += 1
                tr.distance = dp  # coast (occluded / underground)
        self.tracks = [tr for tr in self.tracks if tr.misses <= self.max_misses]
        for j, d in enumerate(dets):
            if j in assigned_d:
                continue
            self.tracks.append(TrackedBloon(self._next, d.type_name, d.camo, d.regrow, d.route, d.distance, d.x, d.y,
                                            t))
            self._next += 1
        return [tr for tr in self.tracks if tr.misses == 0]


@dataclass
class OpponentEconomy:
    """Interval bounds on the opponent's cash and income (nothing of it is displayed)."""

    cash_lo: float
    cash_hi: float
    income_lo: float
    income_hi: float
    period: float
    start_t: float
    payouts: int = 0
    farm_bonus_hi: float = 0.0  # max banana income per payout from their visible farms (upper bound only)
    log: list[tuple[float, str, float]] = field(default_factory=list)

    def advance(self, t: float) -> None:
        due = int(max(0.0, t - self.start_t) // self.period)
        while self.payouts < due:
            self.payouts += 1
            self.cash_lo += self.income_lo
            self.cash_hi += self.income_hi + self.farm_bonus_hi

    def spend(self, t: float, amount: float, what: str) -> None:
        """A purchase we saw: both bounds drop (they could afford it, so the lower bound is at least 0)."""
        self.advance(t)
        self.cash_lo = max(0.0, self.cash_lo - amount)
        self.cash_hi = max(self.cash_lo, self.cash_hi - amount)
        self.log.append((t, what, -amount))

    def eco(self, delta: float, min_income: float = 0.0) -> None:
        self.income_lo = max(min_income, self.income_lo + delta)
        self.income_hi = max(min_income, self.income_hi + delta)

    def refund(self, t: float, amount: float, what: str) -> None:
        self.advance(t)
        self.cash_lo += amount
        self.cash_hi += amount
        self.log.append((t, what, amount))

    @property
    def cash_bounds(self) -> tuple[float, float]:
        return self.cash_lo, self.cash_hi

    @property
    def income_bounds(self) -> tuple[float, float]:
        return self.income_lo, self.income_hi


@dataclass
class OwnTower:
    id: int
    type_name: str
    x: float
    y: float
    upgrades: list[int] = field(default_factory=list)
    targeting: str | None = None
    spent: float = 0.0
    verified: bool = False

    @property
    def p1(self) -> int:
        return self.upgrades.count(0)

    @property
    def p2(self) -> int:
        return self.upgrades.count(1)


@dataclass
class OppTower:
    id: int
    type_name: str
    x: float
    y: float
    combos: tuple[tuple[int, int], ...]
    p1: int = 0
    p2: int = 0
    scene: str = ""
    hits: int = 1
    misses: int = 0
    confirmed: bool = False
    first_t: float = 0.0
    last_check_t: float = 0.0


@dataclass(frozen=True, slots=True)
class Estimate:
    observation: Observation
    t: float
    opponent_cash_bounds: tuple[float, float]
    opponent_income_bounds: tuple[float, float]
    confidence: dict[str, float]
    flags: dict[str, Any]
    hud: HudRead | None = None
    detections: dict[str, list[BloonDetection]] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)


# --------------------------------------------------------------------------------------------------
# Estimator
# --------------------------------------------------------------------------------------------------

class StateEstimator:
    def __init__(self, gd: Any, calib: Calibration, loadout: Sequence[str], *, powers: Sequence[str] | None = None,
                 start_t: float = 0.0, opponent_loadout: Sequence[str] | None = None,
                 field_occluders: Sequence[tuple[float, float, float, float]] = (), widgets_every: int = 3,
                 towers_every: int = 4, parallel: bool | str = True, identify_budget: int = 2,
                 detector: str = "pursuit", send_inference: bool = True) -> None:
        """``parallel``: True = threads, ``"process"`` = two worker processes for the fields (fastest; slower
        start-up), False = everything in the calling thread. ``detector``: the bloon detector
        (``FieldReader.method``: "pursuit" default, "ncc" the earlier one). ``send_inference``: fill
        ``Observation.own_field_sends`` from the bloons entering our track (``screen.sends``)."""
        from bloonsim.engine.bloons import bloon_speed
        from bloonsim.screen.art import default_art

        self.gd = gd
        self.calib = calib
        self.loadout = tuple(loadout)
        r = gd.rules
        self.powers = tuple(powers) if powers is not None else tuple(r.forced_powers)
        self.start_t = start_t
        self.opp_types = tuple(opponent_loadout) if opponent_loadout else None
        self.widgets_every = widgets_every
        self.towers_every = towers_every
        self.identify_budget = identify_budget  # tower identifications per frame (each ~30-150 ms)
        art = default_art()
        self.sides = {s: SideModel.build(gd, art, calib.map_name, s, occluder_rects=field_occluders)
                      for s in ("left", "right")}
        bm = default_bloon_model()
        self.field_readers = {s: FieldReader(self.sides[s], bm, method=detector) for s in self.sides}
        self.tower_reader = TowerReader(default_tower_model())
        self.hud = HudReader(calib.resolved)
        self._round = 0
        self._speed_cache: dict[tuple[str, int], float] = {}

        def speed(t: str) -> float:
            key = (t, self._round)
            v = self._speed_cache.get(key)
            if v is None:
                try:
                    v = float(bloon_speed(gd, t, max(1, self._round)))
                except Exception:  # noqa: BLE001 - unknown type
                    v = 60.0
                self._speed_cache[key] = v
            return v

        self.trackers = {s: BloonTracker(speed) for s in self.sides}
        self.cash = NumberFilter(r.initial_cash, max_jump=None)
        self.lives = NumberFilter(float(r.start_lives), monotone=-1, max_jump=60, confirm=2)
        # unset until the first confident reading (the bot may attach mid-match); later jumps need confirmation
        self.round = NumberFilter(None, monotone=+1, max_jump=2, confirm=2, min_score=0.75)
        self.income = NumberFilter(r.initial_income, max_jump=400, confirm=2)
        self.period = float(r.give_cash_timer)
        self.payout_phase: float | None = None  # wall time of a seen payout
        self.own: dict[int, OwnTower] = {}
        self.opp: dict[int, OppTower] = {}
        self._next_id = 1
        self._next_opp = 1000
        self.my_sends: list[tuple[SendBloons, float]] = []
        self.power_uses = {p: 0 for p in self.powers}
        self.power_last: dict[str, float] = {}
        self.econ = OpponentEconomy(r.initial_cash, r.initial_cash, r.initial_income, r.initial_income, self.period,
                                    start_t)
        self._cur_t = start_t
        self.sends = None
        if send_inference:
            from bloonsim.screen.sends import SendInference

            self.sends = SendInference(gd, self.sides[calib.my_map_side], calib.map_name, calib.my_map_side,
                                       on_emit=self._book_send)
        self.frame_i = 0
        self.flags: dict[str, Any] = {"side_mismatch": False, "cash_disagreements": 0}
        self._last_hud: HudRead | None = None
        self._shadow = None
        self._menu_cache: dict[int, tuple[SendOption, ...]] = {}
        self._last_cash_read: tuple[float, float] | None = None
        self._persist = {s: np.zeros((320, 240), np.int16) for s in self.sides}
        self._pool = None
        self._procs = None
        self._tower_pool = None
        self._tower_job = None
        if parallel:
            from concurrent.futures import ThreadPoolExecutor

            if parallel == "process":  # two detection processes (the readers are GIL-bound)
                from bloonsim.screen import workers

                self._procs = workers.make_pool(calib.map_name, field_occluders, detector=detector)
            else:
                self._pool = ThreadPoolExecutor(max_workers=2)
            self._tower_pool = ThreadPoolExecutor(max_workers=1)

    # ---- own actions (from the actuator) ----
    def note_action(self, action: Any, t: float, accepted: bool = True) -> int | None:
        """Book an action the actuator performed (after verification). Returns the new tower id for placements."""
        if not accepted:
            return None
        gd = self.gd
        pm = float(gd.rules.price_modifier)
        if isinstance(action, PlaceTower):
            tid = self._next_id
            self._next_id += 1
            td = gd.towers[action.tower]
            self.own[tid] = OwnTower(tid, action.tower, float(action.x), float(action.y),
                                     targeting=td.targeting_mode or "First", spent=float(td.base_cost) * pm)
            if self.cash.value is not None:
                self.cash.predict(self.cash.value - float(td.base_cost) * pm)
            return tid
        if isinstance(action, UpgradeTower) and action.tower_id in self.own:
            ot = self.own[action.tower_id]
            tier = (ot.p1, ot.p2)[action.path]
            price = float(gd.towers[ot.type_name].upgrade_prices[action.path][tier]) * pm
            ot.upgrades.append(action.path)
            ot.spent += price
            if self.cash.value is not None:
                self.cash.predict(self.cash.value - price)
        elif isinstance(action, SellTower) and action.tower_id in self.own:
            ot = self.own.pop(action.tower_id)
            if self.cash.value is not None:
                self.cash.predict(self.cash.value + int(ot.spent * float(gd.rules.sell_price_modifier)))
        elif isinstance(action, SetTargeting) and action.tower_id in self.own:
            self.own[action.tower_id].targeting = action.mode
        elif isinstance(action, SendBloons):
            self.my_sends.append((action, t))
            d = gd.send(action.bloonset)
            if self.cash.value is not None:
                self.cash.predict(self.cash.value - float(d.cost))
            if self.income.value is not None:
                self.income.predict(self.income.value + float(d.income_change))
        elif isinstance(action, ActivatePower) and action.power in self.power_uses:
            self.power_uses[action.power] += 1
            self.power_last[action.power] = t
        return None

    # ---- opponent sends seen on our track (screen.sends) ----
    def _book_send(self, wave: Any) -> None:
        """An inferred opponent send: its plain price comes off the opponent's cash bounds and its eco is added to
        their income bounds (``OpponentEconomy.spend`` / ``eco``). Plain price: camo / regrow cost more, so the
        lower bound of what they paid (the upper cash bound stays an upper bound)."""
        opt = next((o for o in self._send_menu(max(int(self.round.value or 0), 0)) if o.bloonset == wave.bloonset),
                   None)
        if opt is None:
            return
        self.econ.spend(self._cur_t, float(opt.cost), f"send {wave.bloonset}")
        self.econ.eco(float(opt.income_change))

    # ---- shadow sim (static queries) ----
    def _send_menu(self, rnd: int) -> tuple[SendOption, ...]:
        hit = self._menu_cache.get(rnd)
        if hit is not None:
            return hit
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import new_state
        from bloonsim.match.sends import quote

        gd = self.gd
        if self._shadow is None:
            mine = self.calib.my_map_side
            other = self.calib.opponent_map_side
            cfg = MatchConfig(map_name=self.calib.map_name, loadouts=(Loadout(self.loadout), Loadout(self.loadout)),
                              map_sides=(mine, other))
            self._shadow = new_state(cfg, gd)
        ms = self._shadow
        ms.round.current = rnd
        for s in ms.sides:
            s.round.round = rnd
        menu = []
        for d in gd.sends:
            q = quote(ms, gd, 0, d.name, False, False)
            qc = quote(ms, gd, 0, d.name, True, False)
            qr = quote(ms, gd, 0, d.name, False, True)
            menu.append(SendOption(d.name, q.cost, qc.cost if qc.modifiers_allowed else None,
                                   qr.cost if qr.modifiers_allowed else None, q.income_change, q.unlocked))
        out = tuple(menu)
        self._menu_cache[rnd] = out
        return out

    # ---- per frame ----
    def update(self, frame: np.ndarray, t: float, *, full: bool = False) -> Estimate:
        """One frame. ``full=True`` also re-reads the HUD widgets now (the actuator's verification reads)."""
        import time as _time

        tm: dict[str, float] = {}
        t0 = _time.perf_counter()
        geo = self.calib.geometry
        canon = to_canon(frame, geo)
        tm["canon"] = (_time.perf_counter() - t0) * 1000
        self.frame_i += 1
        conf: dict[str, float] = {}

        # 1. fields: bloon detection on both sides runs in worker threads while this thread reads the HUD
        t2 = _time.perf_counter()
        crops = {s: field_crop_canon(canon, geo.field_origin[s]) for s in self.sides}
        units = {s: field_crop_unit(crops[s]) for s in self.sides}
        allow_regrow = self._round >= 6  # (round of the previous frame)
        own_side = self.calib.my_map_side
        opp_side = self.calib.opponent_map_side

        def detect(side: str) -> tuple[list[BloonDetection], float]:
            c0 = _time.thread_time()
            towers = list(self.own.values()) if side == own_side else list(self.opp.values())
            excl = tower_body_mask(towers, frac=0.75) if towers else None
            avoid = tower_body_mask(towers, frac=1.2) if towers else np.zeros((320, 240), bool)
            avoid |= self._persist[side] >= 3  # static foreground not yet named (new towers)
            out = self.field_readers[side].detect_bloons(units[side], crops[side], exclude=excl,
                                                         allow_regrow=allow_regrow, avoid=avoid)
            return out, (_time.thread_time() - c0) * 1000

        futs = None
        if self._procs is not None:
            from bloonsim.screen import workers

            futs = {}
            for s in self.sides:
                towers = list(self.own.values()) if s == own_side else list(self.opp.values())
                excl = tower_body_mask(towers, frac=0.75) if towers else None
                avoid = tower_body_mask(towers, frac=1.2) if towers else np.zeros((320, 240), bool)
                avoid |= self._persist[s] >= 3
                futs[s] = self._procs.submit(workers.detect_timed, s, units[s], crops[s], excl, avoid, allow_regrow)
        elif self._pool is not None:
            futs = {s: self._pool.submit(detect, s) for s in self.sides}

        # 2. HUD numbers
        t1 = _time.perf_counter()
        nums = self.hud.numbers(canon)
        self._predict_cash(t)
        if "cash" in nums:
            n = nums["cash"]
            before = self.cash.value
            if self.cash.read(n.value, n.score):
                conf["cash"] = n.score
                self._learn_payout(before, self.cash.value, t)
            else:
                self.flags["cash_disagreements"] = self.flags.get("cash_disagreements", 0) + 1
        for key, filt in (("lives", self.lives), ("round", self.round), ("income", self.income)):
            if key in nums and filt.read(nums[key].value, nums[key].score):
                conf[key] = nums[key].score
        self._round = int(self.round.value or 0)
        widgets = self._last_hud
        if full or self.frame_i % self.widgets_every == 1 or widgets is None:
            widgets = HudRead(nums, self.hud.upgrade_panel(canon), self.hud.powers(canon, len(self.powers)),
                              self.hud.send_cells(canon, [d.name for d in self.gd.sends]), self.hud.toggles(canon))
            self._last_hud = widgets
        tm["hud"] = (_time.perf_counter() - t1) * 1000

        if futs is not None:
            res = {s: f.result() for s, f in futs.items()}
        else:
            res = {s: detect(s) for s in self.sides}
        dets = {s: r[0] for s, r in res.items()}
        # CPU of the slower side's detection (the critical path when the sides run in parallel)
        tm["detect_cpu"] = max((r[1] for r in res.values()), default=0.0)
        tracked = {s: self.trackers[s].update(dets[s], t) for s in self.sides}
        tm["bloons"] = (_time.perf_counter() - t2) * 1000
        own_sends: tuple = ()
        if self.sends is not None:  # the opponent's waves entering our track -> own_field_sends
            t4 = _time.perf_counter()
            self._cur_t = t
            self.econ.advance(t)
            tick = int(round((t - self.start_t) * TICKS_PER_S))
            rnd_read = int(self.round.value) if self.round.value is not None else None
            own_sends = self.sends.update(tick, rnd_read, self.trackers[own_side].tracks,
                                          self.trackers[own_side].speed)
            tm["sends"] = (_time.perf_counter() - t4) * 1000

        # 3. opponent towers (presence every frame, identification every ``towers_every`` frames)
        t3 = _time.perf_counter()
        self._update_opp_towers(units[opp_side], crops[opp_side], dets[opp_side], t)
        tm["towers"] = (_time.perf_counter() - t3) * 1000
        self.econ.advance(t)

        obs = self._observation(t, tracked, widgets, own_sends)
        return Estimate(obs, t, self.econ.cash_bounds, self.econ.income_bounds, conf, dict(self.flags), widgets,
                        dets, tm)

    # ---- cash prediction ----
    def _predict_cash(self, t: float) -> None:
        if self.payout_phase is None or self.cash.value is None:
            return
        last = getattr(self, "_pred_t", t)
        k0 = math.floor((last - self.payout_phase) / self.period)
        k1 = math.floor((t - self.payout_phase) / self.period)
        if k1 > k0 and self.income.value is not None:
            self.cash.predict(self.cash.value + (k1 - k0) * self.income.value)
        self._pred_t = t

    def _learn_payout(self, before: float | None, after: float | None, t: float) -> None:
        if before is None or after is None or self.income.value is None:
            return
        if abs((after - before) - self.income.value) < 0.5 and self.income.value > 0:
            self.payout_phase = t
            self._pred_t = t

    def next_income_in(self, t: float) -> float:
        if self.payout_phase is None:
            return max(0.0, self.period - ((t - self.start_t) % self.period))
        return max(0.0, self.period - ((t - self.payout_phase) % self.period))

    # ---- opponent towers ----
    def _update_opp_towers(self, crop_u: np.ndarray, canon_field: np.ndarray, dets: list[BloonDetection],
                           t: float) -> None:
        side = self.calib.opponent_map_side
        fr = self.field_readers[side]
        fg = fr.residual(crop_u)
        bloon_px = np.zeros_like(fg)
        for d in dets:
            x0, y0 = int(d.x) - 11, int(d.y) - 14
            bloon_px[max(0, y0):y0 + 28, max(0, x0):x0 + 22] = True
        static = fg & ~bloon_px & ~self.sides[side].path_mask
        if self.sides[side].extra_occluders is not None:
            static &= ~self.sides[side].extra_occluders
        # presence of known towers
        explained = np.zeros_like(fg)
        for ot in list(self.opp.values()):
            body = tower_body_mask([ot], frac=0.6)
            cover = float(static[body].mean()) if body.any() else 0.0
            if cover > 0.35:
                ot.misses = 0
            else:
                ot.misses += 1
                if ot.misses > 12:  # sold
                    del self.opp[ot.id]
                    continue
            explained |= tower_body_mask([ot], frac=1.1)
        p = self._persist[side]
        p[:] = np.where(static & ~explained, np.minimum(p + 1, 1000), 0)
        fut = self._tower_job
        if fut is not None:  # identification runs in the background; merge finished results
            if not fut.done():
                return
            self._tower_job = None
            self._merge_opp_towers(fut.result(), t)
        if self.frame_i % self.towers_every != 0:
            return
        persistent = p >= 3
        if persistent.sum() < 0.35 * self.tower_reader.model.min_area_u:
            return
        args = (crop_u.copy(), persistent | (static & explained), canon_field.copy())
        kw = dict(exclude=explained.copy(), types=self.opp_types, min_score=0.5, budget=self.identify_budget)
        if self._tower_pool is not None:
            self._tower_job = self._tower_pool.submit(self.tower_reader.detect, *args, **kw)
        else:
            self._merge_opp_towers(self.tower_reader.detect(*args, **kw), t)

    def _merge_opp_towers(self, found: list, t: float) -> None:
        for d in found:
            near = [o for o in self.opp.values() if (o.x - d.x) ** 2 + (o.y - d.y) ** 2 < 100]
            if near:
                continue
            p1, p2 = min(d.combos, key=lambda c: (c[0] + c[1], c))
            ot = OppTower(self._next_opp, d.type_name, d.x, d.y, d.combos, p1, p2, d.scene, first_t=t)
            self._next_opp += 1
            self.opp[ot.id] = ot
            td = self.gd.towers.get(d.type_name) if hasattr(self.gd.towers, "get") else None
            if td is not None:
                pm = float(self.gd.rules.price_modifier)
                cost = float(td.base_cost) * pm
                for path, tier in ((0, p1), (1, p2)):
                    cost += sum(float(v) for v in td.upgrade_prices[path][:tier]) * pm
                self.econ.spend(t, cost, f"tower {d.type_name} {p1}{p2}")
        # majority vote for the opponent's loadout once a few towers are known
        if self.opp_types is None and len(self.opp) >= 4:
            from collections import Counter

            c = Counter(o.type_name for o in self.opp.values())
            self.opp_types = tuple(t for t, _ in c.most_common(3))

    # ---- observation ----
    def _observation(self, t: float, tracked: dict[str, list[TrackedBloon]], hud: HudRead | None,
                     own_sends: tuple = ()) -> Observation:
        gd = self.gd
        tick = int(round((t - self.start_t) * TICKS_PER_S))
        rnd = int(self.round.value or 0)
        own_side, opp_side = self.calib.my_map_side, self.calib.opponent_map_side
        lk = {s: self.sides[s].lookup for s in self.sides}

        def bloons(side: str) -> tuple[BloonView, ...]:
            out = []
            lengths = dict(zip(lk[side].starts, lk[side].lengths))
            for tr in tracked[side]:
                out.append(BloonView(tr.id, tr.type_name, tr.camo, tr.regrow, tr.x, tr.y, tr.route, tr.distance,
                                     lengths.get(tr.route, 0.0), None))
            return tuple(out)

        own_towers = []
        for ot in self.own.values():
            sv = int(ot.spent * float(gd.rules.sell_price_modifier))
            own_towers.append(TowerView(ot.id, ot.type_name, ot.x, ot.y, ot.p1, ot.p2, "tower", ot.targeting, (), sv))
        opp_towers = tuple(TowerView(o.id, o.type_name, o.x, o.y, o.p1, o.p2, "tower", None, None, None)
                           for o in self.opp.values())
        powers = []
        for p in self.powers:
            pd = gd.powers.get(p) if hasattr(gd.powers, "get") else None
            cd = float(pd.max_cooldown) if pd is not None else 30.0
            last = self.power_last.get(p)
            if last is None:  # boosts start half charged (ES: usable at 15 s)
                ready = max(0.0, cd * 0.5 - (t - self.start_t))
            else:
                ready = max(0.0, cd - (t - last))
            uses_left = max(0, (pd.count if pd is not None and pd.count > 0 else 3) - self.power_uses[p])
            powers.append(PowerView(p, uses_left, ready))
        if hud is not None and hud.powers:
            # uses: our own bookkeeping (the small "xN" label is a cross-check only); cooldown: the longer of the
            # bookkeeping and the button's overlay (catches a use the bookkeeping missed)
            for pr in hud.powers:
                if pr.index < len(powers):
                    pv = powers[pr.index]
                    if pr.uses_left is not None and pr.uses_left != pv.uses_left:
                        self.flags["power_uses_mismatch"] = self.flags.get("power_uses_mismatch", 0) + 1
                    if pr.cooldown_frac:
                        pd = gd.powers.get(pv.power) if hasattr(gd.powers, "get") else None
                        cd = float(pd.max_cooldown) if pd is not None else 30.0
                        powers[pr.index] = PowerView(pv.power, pv.uses_left, max(pv.ready_in, pr.cooldown_frac * cd))
        my_sends = tuple(SendView(a.bloonset, a.camo, a.regrow, int(round((ts - self.start_t) * TICKS_PER_S)))
                         for a, ts in self.my_sends if t - ts < 30.0)
        phase = "PRE_GAME" if rnd == 0 else ("ROUND" if tracked[own_side] else "BETWEEN")
        me = PlayerView(0, self.cash.value, self.income.value, int(self.lives.value) if self.lives.value is not None
                        else None, tuple(powers), self.loadout)
        opponent = PlayerView(1, None, None, None, None, self.opp_types)
        return Observation(
            player=0, tick=tick, time=t - self.start_t, round=rnd, round_phase=phase, next_round_in=None,
            next_income_in=self.next_income_in(t), me=me, opponent=opponent,
            my_board=BoardView(0, own_side, tuple(own_towers), bloons(own_side), None, None),
            opponent_board=BoardView(1, opp_side, opp_towers, bloons(opp_side), None, my_sends),
            send_menu=self._send_menu(rnd), events=(), action_results=(), match_over=False, winner=None,
            own_field_sends=tuple(own_sends))

    def close(self) -> None:
        for name in ("_pool", "_tower_pool", "_procs"):
            pool = getattr(self, name)
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
                setattr(self, name, None)
        self._tower_job = None
