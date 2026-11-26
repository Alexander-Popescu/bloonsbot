"""The live loop's real code against a fake game, in real time, to the end of round 3 (a scenario's ``end``).

``live.loop.LiveLoop`` + ``LivePlayer`` (the plan bot) + ``enact.MemoryEnactor`` over ``actuate.ScreenActuator`` /
``screen.actuator.AsyncExecutor`` / ``actuate.MemoryActionPlanner`` (the screen calibration
``screen_calibration/calib_snowy_castle.json`` of the main checkout) + ``transaction.Runner``, all unchanged, as
``live.run`` builds them for ``live --armed``. Replaced at the two seams only:

* the state source: :class:`SimFeed` (the loop's feed: ``step`` / ``importer`` / ``player`` / ``done``) and
  :class:`SimImporter` (``ms`` / ``gd`` / ``ctx.config`` / ``fork`` / ``note_results``): every ``FRAME_TICKS`` ticks
  a clone of the headless simulator's state (one recorded snowy_castle survival seat as the opponent, the bot's
  engine results replaced by the ones the actuator noted, as the memory importer's are), delivered ``--age`` ticks
  after its tick was produced (``t_capture_start`` = when the game produced it);
* the input sink: :class:`FakeGame` as the executor's backend (``move`` / ``click`` / ``down`` / ``up`` / ``key``):
  each input is applied ``--delay`` ticks after it was posted to a small client model (shop armed, tower selected,
  its panel, the send panel, the toggles) that turns it back into a game action submitted to the simulator; faults:
  ``--lose N`` (every Nth click / key lost), ``--badspot`` (the first placement's click lands on a blocked spot),
  ``--nocash`` (the first purchase refused for cash: the client buys nothing), ``--panel-late S`` (a tower's panel
  opens S s after its select click; the planner's panel guard reads it), ``rush`` (his sends at set ticks of a
  round, each as soon as our queue has room, his cash topped up), ``end`` (the last round played, default 3).
  ``late`` / ``late280``: inputs 200 / 280 ticks late (an effect after the enactor's verification window).

The actuator is armed with a guard result made here (the backend is this in-process object: nothing reaches a game,
no ring, no process). No game is opened.

    tools/live_sim.py SCENARIO [SCENARIO ...]   (clean stale delay lost badspot nocash rush panel late)
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:  # ladder_lib, as tools/ladder.py
    sys.path.append(str(Path(__file__).resolve().parent))

TPS = 60.0
FRAME_TICKS = 2
END_ROUND = 3
SCENARIOS: dict[str, dict[str, Any]] = {
    "clean": {}, "stale": {"age": 30}, "delay": {"delay": 60}, "lost": {"lose": 5}, "badspot": {"badspot": True},
    "nocash": {"nocash": True}, "panel": {"panel_late": 0.8},
    "rush": {"rush": [(4, 0, "BlueGroup1", 30), (4, 900, "PinkSpaced1", 15, True)], "delay": 60, "end": 5},
    "late": {"delay": 200}, "late280": {"delay": 280}, "lost5": {"lose": 5, "end": 5},
    "lost8": {"lose": 5, "end": 8},
    # a kill from cash, then his lives raised past what the rest of the stream can take: the kill's call-off
    "killcall": {"rush": [(99, 0, "RedGroup1", 1)], "sets": [(8, 60, "our_cash", 20000.0), (8, 60, "his_lives", 40),
                                                             (8, 900, "his_lives", 150)], "end": 9},
    # killcall's kill, then his rush with our lives set to 10 as it fires: the kill is called off, the answer has the cash
    "killrush": {"rush": [(8, 300, "PinkSpaced1", 20000.0)], "sets": [(8, 60, "our_cash", 20000.0),
                                                                      (8, 60, "his_lives", 40)],
                 "lives_fire": 10, "end": 9},
    # a kill our cash (0 at round 8) cannot pay: its farm sales go out as its sends need them
    "killsell": {"rush": [(99, 0, "RedGroup1", 1)], "sets": [(8, 60, "our_cash", 0.0), (8, 60, "his_lives", 40)],
                 "end": 9},
    # his rush lands while a transaction of ours with only (eco) sends runs: the urgent answer behind sends only
    "ecorush": {"rush": [(4, 0, "PinkSpaced1", 3000.0, "sends")], "end": 8},
    # our lives at 60 at round 5's start and a rush there: the reaction sells a farm (``lowsell``: its input lost once)
    "low60": {"rush": [(5, 0, "PinkSpaced1", 6000.0)], "lives_at": (5, 60), "end": 6},
    "low60s": {"rush": [(5, 0, "PinkSpaced1", 6000.0)], "lives_at": (5, 60), "end": 6, "lose_sell": True},
    # lives 40, cash 0 and no power uses left at round 5's start and a rush there: a farm sale pays the answer (the
    # sale round, hush); ``sells``: its sale input lost once
    "sell": {"rush": [(5, 0, "PinkSpaced1", 12000.0)], "lives_at": (5, 40, 0.0), "powers_off": 5, "end": 6},
    "sells": {"rush": [(5, 0, "PinkSpaced1", 12000.0)], "lives_at": (5, 40, 0.0), "powers_off": 5, "end": 6,
              "lose_sell": True},
    "low": {"rush": [(5, 0, "PinkSpaced1", 3000.0)], "lives_at": (5, 80), "end": 6},
    "heavy": {"rush": [(4, 0, "BlueGroup1", 60), (4, 300, "PinkSpaced1", 60), (5, 0, "PinkSpaced1", 60)],
              "end": 5},
    # ``from``: rounds before it played headless (the plan bot, ladder_lib.game.drive_to_round), then live
    "ecorush4": {"from": 4, "rush": [(4, 0, "PinkSpaced1", 3000.0, "sends")], "end": 5},
    "ecorush4l": {"from": 4, "rush": [(4, 0, "PinkSpaced1", 6000.0, "sends", 2000.0)], "lives_at": (4, 12),
                  "end": 5},
    # ecorush4l with his queue of our sends filled as it fires: the eco transaction's later sends wait for room
    "ecorushq": {"from": 4, "rush": [(4, 0, "PinkSpaced1", 6000.0, "sends", 2000.0)], "lives_fire": 12,
                 "fill": "BlueGroup1", "end": 5},
    "ecorush4d": {"from": 4, "rush": [(4, 0, "PinkSpaced1", 3000.0, "sends")], "end": 5, "delay": 60},
    "badspot3": {"badspot": 3},  # the first 3 placements land on a blocked spot
    "loseup": {"lose_up": True},  # the first upgrade's input lost
    "cashup": {"cash_up": True},  # our cash set to 0 as the first upgrade's input lands (the game refuses it)
    "gap": {"gap": (2, 300, 2.0)},  # no frames for 2 s from 300 ticks into round 2
}
PANEL_CLASS = "CTowerUpgradeScreen_Tablet"


class SimImporter:
    """The importer as the loop, the planner and the actuator read it."""

    def __init__(self, ms: Any, gd: Any, me: int) -> None:
        self.ms, self.gd, self.me = ms, gd, me
        self.ctx = SimpleNamespace(config=ms.config, local_slot=me)
        self.net_seen = [None, None]
        self.noted: list[Any] = []

    def fork(self) -> Any:
        from bloonsim.match.snapshot import clone_state

        return clone_state(self.ms, drop_events=True)

    def note_results(self, results: Any) -> None:
        self.noted.extend(results)


class FakeGame:
    """The simulator on its own thread at 60 ticks/s of wall time, the client model, the input backend."""

    def __init__(self, gs: Any, cal: Any, planner: Any, f: dict[str, Any]) -> None:
        from bloonsim.match.snapshot import clone_state

        self.gs, self.r, self.gd, self.b, self.p = gs, gs.r, gs.gd, gs.b, gs.p
        self.cal, self.f = cal, f
        self.lock = threading.Lock()
        self.inputs: list[tuple[int, str, tuple]] = []  # (due tick, kind, args)
        self.frames: collections.deque = collections.deque(maxlen=200)  # (tick, t_capture, ms)
        self.log: list[dict[str, Any]] = []  # every game action the client made of our inputs
        self.by_seq: dict[int, dict[str, Any]] = {}
        self.notes: list[str] = []
        self.exc: list[str] = []
        self.n_inputs = self.n_lost = 0
        self.armed: tuple[str, Any] | None = None  # ("tower", name) | ("power", name)
        self.selected: int | None = None
        self.panel_at: float | None = None
        self.toggles = {"camo": False, "regrow": False}
        self.placed = 0
        self.cursor: tuple[float, float] | None = None
        self.rushes: list[str] = []
        self.rush_first: list[int | None] = []  # per rush: the tick his first send of it was submitted
        self.backlog: list[str] = []
        self._rush_done: list = []
        self._rnd, self._rnd_t = -1, 0
        self._lives_set = False
        self.runner: Any = None
        self.stop = False
        self.t0 = time.monotonic()
        self.tick0 = int(self.r.tick)
        self._clone = clone_state
        self.buttons: list[tuple[float, float, str]] = []
        for key in cal.layout.buttons:
            try:
                x, y = planner.button_pt(key)
            except Exception:  # noqa: BLE001 - a pending button: not on screen
                continue
            self.buttons.append((x, y, key))
        self.loadout = list(planner.loadout)
        self.powers = list(planner.powers)
        self.th = threading.Thread(target=self._run, name="FakeGame", daemon=True)

    # ---- the input backend (executor thread) ----
    def _post(self, kind: str, *args: Any) -> None:
        with self.lock:
            self.inputs.append((int(self.r.tick) + int(self.f.get("delay", 0)), kind, args))

    def move(self, x: float, y: float) -> None:
        self._post("move", x, y)

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._post("click", x, y)

    def down(self, x: float, y: float) -> None:
        self._post("down", x, y)

    def up(self, x: float, y: float) -> None:
        self._post("up", x, y)

    def key(self, name: str) -> None:
        self._post("key", name)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def screen_classes(self) -> tuple[str, ...]:
        """The planner's panel-guard source (``MemoryActionPlanner.screen_classes``)."""
        up = self.selected is not None and self.panel_at is not None and time.monotonic() >= self.panel_at
        return ("CGameScreen", PANEL_CLASS) if up else ("CGameScreen",)

    # ---- the client model (game thread) ----
    def _button(self, x: float, y: float) -> str | None:
        return next((k for bx, by, k in self.buttons if abs(bx - x) < 0.5 and abs(by - y) < 0.5), None)

    def _field(self, x: float, y: float) -> tuple[float, float] | None:
        g = self.cal.geometry
        hit = g.canon_to_side(*g.screen_to_canon(x, y))
        if hit is None or hit[0] != self.cal.my_map_side:
            return None
        return hit[1], hit[2]

    def _submit(self, a: Any, why: str = "") -> None:
        tk = int(self.r.tick)
        rec = {"in": tk, "r": int(self.r.round), "a": a, "ok": None, "why": why, "land": None}
        t = self.r.state.sides[self.b].towers.get(getattr(a, "tower_id", None))
        if type(a).__name__ == "SellTower" and t is not None:  # the sold tower's type and spot (the double-buy count)
            rec["at"] = (str(t.type_name), float(t.x), float(t.y))
        self.log.append(rec)
        if why:  # the client bought nothing
            return
        sa = self.r.submit(self.b, a, at_tick=tk)
        self.by_seq[int(sa.seq)] = rec

    def _blocked(self, tower: str, x: float, y: float) -> tuple[float, float]:
        from bloonsim.maps_ai.placement import legal

        sd = self.r.state.sides[self.b]
        best = None
        for dx in range(-40, 41, 2):
            for dy in range(-40, 41, 2):
                q = (x + dx, y + dy)
                if 0 <= q[0] <= 240 and 0 <= q[1] <= 320 and not legal(sd, self.gd, tower, *q):
                    d = math.hypot(dx, dy)
                    if best is None or d < best[0]:
                        best = (d, q)
        return (x, y) if best is None else best[1]

    def _place(self, tower: str, x: float, y: float) -> None:
        from bloonsim.match.actions import PlaceTower

        self.placed += 1
        if self.f.get("nocash") and self.placed == 1:
            self._submit(PlaceTower(tower, x, y), why="refused for cash by the client")
            return
        if self.f.get("badspot") and self.placed <= int(self.f["badspot"]):
            q = self._blocked(tower, x, y)
            self.notes.append(f"t{int(self.r.tick)} badspot: {tower} click {x:.1f},{y:.1f} lands at {q[0]:.1f},"
                              f"{q[1]:.1f}")
            x, y = q
        self._submit(PlaceTower(tower, x, y))

    def _select_at(self, xy: tuple[float, float]) -> None:
        tw = self.r.state.sides[self.b].towers
        near = min(((math.hypot(float(t.x) - xy[0], float(t.y) - xy[1]), int(i)) for i, t in tw.items()),
                   default=(math.inf, None))
        self.selected = near[1] if near[0] <= 10.0 else None
        if self.selected is None:
            self.notes.append(f"t{int(self.r.tick)} field click at {xy[0]:.1f},{xy[1]:.1f}: no tower there")
        self.panel_at = None if self.selected is None else time.monotonic() + float(self.f.get("panel_late", 0.0))

    def _panel_up(self) -> bool:
        return self.selected is not None and self.panel_at is not None and time.monotonic() >= self.panel_at

    def _press(self, key: str) -> None:
        from bloonsim.match.actions import SellTower, UpgradeTower

        if key.startswith("shop:"):
            i = int(key.split(":")[1])
            if i < len(self.loadout):
                self.armed, self.selected = ("tower", self.loadout[i]), None
        elif key.startswith("power:"):
            i = int(key.split(":")[1])
            if i < len(self.powers):
                self._power(self.powers[i])
        elif key.startswith("up:"):
            if self._panel_up() and self.f.get("lose_up") and not getattr(self, "_up_lost", False):
                self._up_lost, self.n_lost = True, self.n_lost + 1
                self.notes.append(f"t{int(self.r.tick)} upgrade input lost: {key}")
            elif self._panel_up():
                if self.f.get("cash_up") and not getattr(self, "_up_cash", False):
                    self._up_cash = True
                    self.notes.append(f"t{int(self.r.tick)} our cash {float(self.r.state.players[self.b].cash):.0f}"
                                      f" set to 0 as {key} lands")
                    self.r.state.players[self.b].cash = 0.0
                    self.r.invalidate()
                self._submit(UpgradeTower(int(self.selected), int(key.split(":")[1])))
            else:
                self.notes.append(f"t{int(self.r.tick)} {key} with no panel up: nothing")
        elif key == "sell":
            if self._panel_up():
                self._submit(SellTower(int(self.selected)))
                self.selected = None
        elif key.startswith("toggle:"):
            k = key.split(":")[1]
            self.toggles[k] = not self.toggles[k]

    def _power(self, power: str) -> None:
        from bloonsim.match.actions import ActivatePower

        pd = self.gd.powers[power]
        if pd.placement_mode in ("Tower", "TargetTower"):
            self.armed = ("power", power)
        else:
            self._submit(ActivatePower(power))

    def _apply(self, kind: str, args: tuple) -> None:
        from bloonsim.match.actions import ActivatePower, SendBloons

        if self.f.get("lose_sell") and not getattr(self, "_sell_lost", False) and (
                kind == "key" and args[0] == "backspace" or kind == "click" and self._button(*args) == "sell"):
            self._sell_lost, self.n_lost = True, self.n_lost + 1  # the first sale's input is lost
            self.notes.append(f"t{int(self.r.tick)} sale input lost: {kind} {args}")
            return
        if kind != "move":
            self.n_inputs += 1
            if self.f.get("lose") and self.n_inputs % int(self.f["lose"]) == 0:
                self.n_lost += 1
                self.notes.append(f"t{int(self.r.tick)} input lost: {kind} {args}")
                return
        if kind == "move":
            self.cursor = self._field(*args)
            return
        if kind == "key":
            name = args[0]
            hk = {",": "up:0", ".": "up:1", "backspace": "sell", "tab": "target"}
            if name in ("1", "2", "3", "4"):
                self._press(f"shop:{int(name) - 1}")
            elif name in ("5", "6", "7"):
                self._press(f"power:{int(name) - 5}")
            elif name in hk:
                self._press(hk[name])
            elif name == "escape":
                self.armed, self.selected, self.panel_at = None, None, None
            return
        x, y = args
        btn = self._button(x, y)
        if kind == "down":
            if btn is not None and btn.startswith("shop:"):
                self._press(btn)
            return
        if btn is not None and kind == "click":
            if btn.startswith("send:"):
                self._submit(SendBloons(btn.split(":", 1)[1], camo=self.toggles["camo"],
                                        regrow=self.toggles["regrow"]))
            elif btn != "send_panel":
                self._press(btn)
            return
        xy = self._field(x, y)
        if xy is None:
            return
        if self.armed is not None:
            what, name = self.armed
            self.armed = None
            if what == "tower":
                self._place(name, *xy)
            elif self.gd.powers[name].placement_mode == "Tower":
                self._submit(ActivatePower(name, x=xy[0], y=xy[1]))
            else:
                self._select_at(xy)
                if self.selected is not None:
                    self._submit(ActivatePower(name, target_tower_id=int(self.selected)))
                self.selected = None
            return
        if kind == "click":
            self._select_at(xy)

    def _rush(self) -> None:
        """His rushes (``f["rush"]``: (round, ticks after its start, bloonset, n)): from that tick each send goes as
        soon as our field's queue has room (cash given to his state for each)."""
        from bloonsim.match.actions import SendBloons

        tk, rnd = int(self.r.tick), int(self.r.round)
        if rnd != self._rnd:
            self._rnd, self._rnd_t = rnd, tk
        run = self.runner.active() if self.runner is not None else None
        # a 5th field "sends": not before a transaction of ours with only sends runs
        busy = {True: run is not None, "sends": run is not None and all(s.verify == "send_queued" for s in run.steps)}
        lv = self.f.get("lives_at")  # (round, lives[, cash]): our lives (and cash) set at that round's start
        if lv and rnd == lv[0] and not self._lives_set:
            self._lives_set = True
            self.r.state.players[self.b].lives = int(lv[1])
            if len(lv) > 2:
                self.r.state.players[self.b].cash = float(lv[2])
            self.r.invalidate()
            self.notes.append(f"t{tk} our lives set to {lv[1]}" + (f", cash to {lv[2]}" if len(lv) > 2 else ""))
        for w in self.f.get("sets", ()):  # (round, ticks after its start, "our_cash" / "his_lives", value)
            if w not in self._rush_done and rnd == w[0] and tk >= self._rnd_t + w[1]:
                self._rush_done.append(w)
                pl = self.r.state.players[self.b if w[2] == "our_cash" else self.p]
                setattr(pl, "cash" if w[2] == "our_cash" else "lives", type(getattr(pl, "cash" if w[2] == "our_cash"
                                                                                    else "lives"))(w[3]))
                self.r.invalidate()
                self.notes.append(f"t{tk} {w[2]} set to {w[3]}")
        po = self.f.get("powers_off")  # a round: from its start every power of ours has no uses left
        if po is not None and rnd >= po and not getattr(self, "_powers_off", False):
            self._powers_off = True
            for t in self.r.state.players[self.b].powers:
                t.uses = int(t.max_uses)
            self.r.invalidate()
            self.notes.append(f"t{tk} our powers: no uses left")
        for w in self.f["rush"]:  # a 5th field True: also not before a transaction of ours runs
            # "sends": the first send-only transaction of ours from round w[0] on
            if w not in self._rush_done and (rnd == w[0] or len(w) > 4 and w[4] == "sends" and rnd >= w[0]) \
                    and tk >= self._rnd_t + w[1] and (len(w) < 5 or busy[w[4]]):
                self._rush_done.append(w)
                s, n = w[2], int(w[3])
                if isinstance(w[3], float):  # a float: dollars, as many sends of the set as they buy now
                    o = self.r.observe(self.p, self.r.config.visibility[self.p], tk)
                    n = int(w[3] // next(float(x.cost) for x in o.send_menu if x.bloonset == s))
                self.backlog += [s] * n
                if len(w) > 5:  # a 6th field: cash given to us as it fires (an answer the cash covers)
                    self.r.state.players[self.b].cash += float(w[5])
                    self.r.invalidate()
                if self.f.get("lives_fire"):  # our lives set as it fires
                    self.r.state.players[self.b].lives = int(self.f["lives_fire"])
                    self.r.invalidate()
                if self.f.get("fill"):  # his queue of our sends filled to 5 as it fires (free sends of ours)
                    nq = len(self.r.state.sides[self.p].spawner.send_queue)
                    for _k in range(5 - nq):
                        self.r.state.players[self.b].cash += 1000.0
                        self.r.invalidate()
                        self.r.submit(self.b, SendBloons(self.f["fill"]), at_tick=tk)
                    self.notes.append(f"t{tk} his queue of our sends: {nq} + {5 - nq} {self.f['fill']} (free)")
                run = self.runner.active() if self.runner is not None else None
                self.rushes.append(f"t{tk} {s} x{n} (running: {None if run is None else run.id})")
                self.rush_first.append(None)  # the tick his first send of it goes out (below)
        if not self.backlog or tk % 10:
            return
        ms = self.r.state
        if len(ms.sides[self.b].spawner.send_queue) >= 5:
            return
        s = self.backlog.pop(0)
        if self.rush_first and self.rush_first[-1] is None:
            self.rush_first[-1] = tk
        if float(ms.players[self.p].cash) < 2000.0:
            ms.players[self.p].cash += 2000.0
            self.r.invalidate()
        self.r.submit(self.p, SendBloons(s), at_tick=tk)

    def _frame(self) -> None:
        gp = self.f.get("gap")  # (round, ticks after its start, s): no frame in that window
        if gp and int(self.r.round) == gp[0] and 0 <= int(self.r.tick) - self._rnd_t - gp[1] < gp[2] * TPS:
            if not getattr(self, "_gap_noted", False):
                self._gap_noted = True
                self.notes.append(f"t{int(self.r.tick)} frame gap: no frames for {gp[2]:g} s")
            return
        ms = self._clone(self.r.state)
        noted = list(self.imp.noted)
        ms.action_results = [x for x in ms.action_results if int(getattr(x, "player", -1)) != self.b] + noted
        tk = int(ms.tick)
        self.frames.append((tk, self.t0 + (tk - self.tick0) / TPS, ms))

    def _run(self) -> None:
        from bloonsim.match.actions import HoverCollect

        r, slots, p = self.r, self.gs.slots, self.p
        vis = r.config.visibility
        try:
            while not self.stop and not r.over:
                target = self.tick0 + int((time.monotonic() - self.t0) * TPS)
                if int(r.tick) >= target:
                    time.sleep(0.001)
                    continue
                while int(r.tick) < target and not self.stop:
                    t = int(r.tick)
                    with self.lock:
                        due = [x for x in self.inputs if x[0] <= t]
                        self.inputs = [x for x in self.inputs if x[0] > t]
                    for _d, kind, args in due:
                        self._apply(kind, args)
                    if int(r.round) != self._rnd:  # the round's start tick (rush, gap)
                        self._rnd, self._rnd_t = int(r.round), t
                    if self.f.get("rush"):
                        self._rush()
                    if self.cursor is not None and t % 6 == 0:  # the client's cursor pull (mouse input mode)
                        r.submit(self.b, HoverCollect(*self.cursor), at_tick=t)
                    if t >= slots[p].next_decision_tick:
                        o = r.observe(p, vis[p], slots[p].last_observed_tick)
                        slots[p].last_observed_tick = t
                        for a in slots[p].player.act(o) or ():
                            r.submit(p, a, at_tick=t)
                        slots[p].next_decision_tick = t + 1
                    r.step(1)
                    for seq, ok, why in r.poll_results():
                        rec = self.by_seq.get(int(seq))
                        if rec is not None:
                            rec["ok"], rec["why"], rec["land"] = bool(ok), why or "", int(r.tick)
                    if int(r.tick) % FRAME_TICKS == 0:
                        self._frame()
        except Exception as e:  # noqa: BLE001
            self.exc.append(f"game thread t{int(r.tick)}: {type(e).__name__}: {e}\n{traceback.format_exc()[-1200:]}")


class SimFeed:
    """The loop's feed: the newest frame whose tick was produced at least ``age`` ticks ago."""

    speed = 1.0
    channel = "sim"
    source_kind = "wall"
    freshness = None

    def __init__(self, game: FakeGame, imp: SimImporter, me: int, age: int) -> None:
        self.game, self.importer, self.player, self.age = game, imp, me, int(age)
        self.clock = time.monotonic
        self.done = False
        self.seq = 0
        self.last_tick = -1
        self.since_tick: int | None = None
        self.snap_log: collections.deque = collections.deque(maxlen=1200)

    def decision_kwargs(self) -> dict[str, Any]:
        return {"react_stamp_ticks": 12, "latency_s": 0.0}

    def note_results(self, results: Any) -> None:
        self.importer.note_results(results)

    def step(self, timeout: float = 5.0) -> Any:
        from bloonsim.live.feed import MemEstimate
        from bloonsim.live.memobs import memory_visibility
        from bloonsim.match.observation import build_observation, with_flight_paths
        from bloonsim.screen.live import StampedObservation

        deadline = time.monotonic() + timeout
        while True:
            now = time.monotonic()
            ok = [f for f in list(self.game.frames) if f[0] > self.last_tick and f[1] + self.age / TPS <= now]
            if ok:
                break
            if now > deadline or self.game.exc or self.game.r.over:
                self.done = True
                raise TimeoutError("no new frame")
            time.sleep(0.002)
        t_q = time.monotonic()
        for f in ok:
            self.snap_log.append((f[0], f[1], len(f[2].sides[1 - self.player].spawner.send_queue)))
        tick, t_src, ms = ok[-1]
        self.last_tick = tick
        self.importer.ms = ms
        since = self.since_tick if self.since_tick is not None else max(0, tick - 1)
        obs = with_flight_paths(build_observation(ms, self.importer.gd, self.player, memory_visibility(), since), ms)
        self.since_tick = obs.tick
        t_b = time.monotonic()
        est = MemEstimate(obs, None, None, {}, int((t_b - t_src) * TPS), source_kind="wall", channel="sim")
        self.seq += 1
        if int(obs.round) > int(self.game.f.get("end", END_ROUND)) or bool(obs.match_over):
            self.done = True
        return StampedObservation(self.seq, est, t_src, t_q, t_q, t_b, float(obs.time), t_q)


def play(fid: str, sc: str, shape: bool = False, net: str | None = None) -> dict[str, Any]:
    from bloonsim.decision_core import react as R
    from bloonsim.league import game as G
    from bloonsim.league.bots import close_bot
    from bloonsim.league.paths import main_checkout
    from bloonsim.live.actuate import GuardResult
    from bloonsim.live.enact import MemoryEnactor
    from bloonsim.live.loop import LiveLoop, make_search_player
    from bloonsim.live.run import build_actuator, load_calibration, planner_for
    from bloonsim.match.match import match_info

    from ladder_lib.game import _fixture, setup_game

    from bloonsim.decision_core import plan as PL

    f = SCENARIOS[sc]
    gs = setup_game(_fixture(fid), G.resolve_version("worktree"), "fast", "own", None)
    if f.get("from"):
        from ladder_lib.game import drive_to_round

        drive_to_round(gs.r, gs.slots, int(f["from"]), gs.b, [], [])
    close_bot(gs.bot)
    b, gd = gs.b, gs.gd
    ms0 = gs.r.state
    side, mp = str(ms0.sides[b].map_side), str(ms0.sides[b].map_name)
    cal = load_calibration(str(main_checkout() / "screen_calibration" / f"calib_{mp}.json"), map_name=mp, my_side=side)
    cal.my_map_side = side
    pf = PL.PLANS_DIR / f"{mp}.json"
    before = pf.read_text(encoding="utf-8") if pf.is_file() else None
    if shape:  # the plan of the run: plan_vs_pros.py's shape S1 of this map side (the file is put back after)
        from plan_vs_pros import shape as S1

        PL.save(mp, side, S1(mp, side, int(f.get("end", END_ROUND)), "measured", {}))
    imp = SimImporter(gs.r.state, gd, b)
    planner = planner_for(cal, gd, imp, b)
    game = FakeGame(gs, cal, planner, f)
    game.imp = imp
    planner.screen_classes = game.screen_classes
    game._frame()
    imp.ms = game.frames[-1][2]
    feed = SimFeed(game, imp, b, int(f.get("age", 0)))
    guard = GuardResult(True, "live_sim: the backend is an in-process fake game")
    act = build_actuator(feed, planner, game, dry_run=False, guard=guard, log_path=None, stop_file=None,
                         clock=time.monotonic, verify=True)
    enactor = MemoryEnactor(act)
    lp = make_search_player(gd, b, match_info(imp.ms, gd, b), echo=None, log_sink=_Answers(), net=net)
    pl, act0, hush_log = lp.player, lp.player.act, []

    def act_w(obs: Any, urgent: bool = False) -> Any:  # the tick and round of each change of the player's sale round
        h = pl.hush
        out = act0(obs, urgent)
        if pl.hush != h:
            hush_log.append(f"t{int(obs.tick)} r{int(obs.round)} hush {h} -> {pl.hush}")
        return out

    pl.act = act_w
    loop = LiveLoop(feed, lp, enactor, time.monotonic, realtime=True, screen_probe=False)
    game.runner = loop.tx_runner
    w0 = time.monotonic()
    game.th.start()
    exc = []
    try:
        loop.run(seconds=600.0)
    except Exception as e:  # noqa: BLE001
        exc.append(f"loop.run: {type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}")
    finally:
        game.stop = True
        game.th.join(timeout=5.0)
        enactor.close()
        loop.on_results(enactor.poll())
        if shape:
            if before is None:
                pf.unlink()
            else:
                pf.write_text(before, encoding="utf-8")
    wall = time.monotonic() - w0
    ms = game.r.state
    return {"sc": sc, "game": game, "loop": loop, "lp": lp, "act": act, "exc": exc + game.exc, "wall": wall,
            "hush_log": hush_log,
            "round": int(game.r.round), "tick": int(ms.tick), "lives": int(ms.players[b].lives),
            "cash": round(float(ms.players[b].cash)), "income": round(float(ms.players[b].income)),
            "economy": round(R.economy_of(ms, b, gd)), "towers": sorted(
                f"{t.type_name}#{i} {t.p1}-{t.p2} @{float(t.x):.0f},{float(t.y):.0f}"
                for i, t in ms.sides[b].towers.items())}


class _Answers:
    """The plan player's ``plan`` records whose acts hold a reaction answer (a weighing row "answer ...: taken");
    ``kills``: those with a kill taken or called off."""

    def __init__(self) -> None:
        self.recs: list[dict] = []
        self.kills: list[dict] = []

    def write(self, rec: dict) -> None:
        if rec.get("acts") and any("taken" in w for w in rec.get("weighing") or ()):
            self.recs.append(rec)
        if any("GUARANTEED KILL" in w or "called off" in w for w in rec.get("weighing") or ()):
            self.kills.append(rec)

    def close(self) -> None:
        pass


def show(res: dict[str, Any]) -> None:
    g, loop, lp = res["game"], res["loop"], res["lp"]
    t0, k0 = g.t0, g.tick0
    tk = lambda t: None if t is None else int(round(k0 + (t - t0) * TPS))  # noqa: E731
    rows = loop.log.rows
    print(f"== {res['sc']}: round {res['round']} t{res['tick']} lives {res['lives']} cash {res['cash']} income "
          f"{res['income']} economy {res['economy']} wall {res['wall']:.0f} s | towers {res['towers']}")
    print(f"   decisions {len(rows)} inputs {g.n_inputs} lost {g.n_lost} | loop errors {loop.errors[:3]} | warm-up "
          f"error {loop.warm_up_error}")
    print("   enactor results (decision tick -> submit / input / effect tick, as the loop saw them):")
    for r in loop.results:
        if type(r.action).__name__ == "CollectAt":
            continue
        print(f"     #{r.ticket.id} d{r.ticket.decision} t{r.ticket.tick} {r.action!r}: {r.status} "
              f"{r.reason[:90]!r} submit t{tk(r.t_submit)} input t{tk(r.t_input)} effect t{tk(r.t_effect)}")
    coll = [r for r in loop.results if type(r.action).__name__ == "CollectAt"]
    print(f"   collects: {len(coll)} ({collections.Counter(r.status for r in coll)})")
    print("   game actions the client made of the inputs:")
    for x in g.log:
        print(f"     input t{x['in']} r{x['r']} {x['a']!r}:{'accepted' if x['ok'] else 'refused' if x['ok'] is False else '-'}"
              f" {x['why']} land t{x['land']}")
    # double buys: two accepted placements of one type within 12 px with no accepted sale of that tower between them
    acc = [x for x in g.log if x["ok"]]
    near = lambda a, t, x, y: a.tower == t and math.hypot(a.x - x, a.y - y) <= 12.0  # noqa: E731
    pls = [(k, x["a"]) for k, x in enumerate(acc) if type(x["a"]).__name__ == "PlaceTower"]
    pl = [a for _k, a in pls]
    doubles = [f"{a!r} / {c!r}" for n, (i, a) in enumerate(pls) for j, c in pls[n + 1:] if near(a, c.tower, c.x, c.y)
               and not any("at" in s and near(a, *s["at"]) for s in acc[i + 1:j])]
    key = lambda a: (type(a).__name__, getattr(a, "tower", None), getattr(a, "tower_id", None),  # noqa: E731
                     getattr(a, "path", None), getattr(a, "bloonset", None))
    ours = [r for r in loop.results if type(r.action).__name__ != "CollectAt"]
    # a retry: an action submitted again after a result of the same (kind, target) that was not ok
    retries = [f"#{x.ticket.id} {x.status} t{x.ticket.tick} -> #{y.ticket.id} t{y.ticket.tick} "
               f"(+{y.ticket.tick - x.ticket.tick})" for i, x in enumerate(ours) if x.status != "ok"
               for y in [next((y for y in ours[i + 1:] if key(y.action) == key(x.action)), None)] if y is not None]
    tr = loop.tx_runner
    act_tx = tr.active() if tr is not None else None
    print(f"   double buys: {doubles or 'none'} | retries: {retries or 'none'}")
    issued = [r.action for r in ours if type(r.action).__name__ == "PlaceTower"]
    away = [f"{a.tower} {min(math.hypot(a.x - q.x, a.y - q.y) for q in issued if q.tower == a.tower):.1f}px"
            for a in pl if any(q.tower == a.tower for q in issued)]
    cnt = collections.Counter(r.status for r in ours)
    print(f"   orders {len(ours)} {dict(cnt)} | placements landed, px from the issued spot: {away} | placements "
          f"refused by the game: {sum(1 for x in g.log if type(x['a']).__name__ == 'PlaceTower' and x['ok'] is False)}")
    print(f"   transactions: started {loop.tx_started} held {loop.tx_held} unsent {len(tr.unsent)} partly "
          f"{len(tr.partial)} urgent-after-wait {len(tr.urgent_started)} | active at the end: "
          f"{None if act_tx is None else act_tx.id} | not_enacted {len(loop.not_enacted)}")
    for n in loop.result_notes:
        if not n.startswith(("tx: start", "tx: done")) and "CollectAt(" not in n:
            print(f"     note: {n[:200]}")
    th = [x["think_ms"] for x in rows]
    gaps = [b["tick"] - a["tick"] for a, b in zip(rows, rows[1:])]
    ages = [x["frame_age_ticks"] for x in rows]
    q = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))] if xs else None  # noqa: E731
    print(f"   think ms p50 {q(th, .5)} p95 {q(th, .95)} max {max(th, default=None)} | decision tick gap p50 "
          f"{q(gaps, .5)} max {max(gaps, default=None)} (period {loop.period_ticks}) | frame age ticks p50 "
          f"{q(ages, .5)} max {max(ages, default=None)} | loop frame ms max "
          f"{round(max(loop.frame_ms, default=0), 1)}")
    for n in g.notes[:20]:
        print(f"     game: {n}")
    for n in g.rushes:
        print(f"     rush: {n}")
    for n in list(lp.player.notes)[:20]:
        print(f"     player: {n[:200]}")
    # the reaction's answers (a decision record whose weighing took an answer that is not the economy step or a
    # called-off kill) and the enactor result of each action: the result of that action issued by that decision (the
    # ticket's decision seq at the answer's tick); none: never sent
    dtick = {x["seq"]: x["tick"] for x in rows}
    ans = [(rec["tick"], a) for rec in lp.player.log_sink.recs
           if any(w.startswith("answer taken: ") and "economy step" not in w and "called off" not in w
                  for w in rec["weighing"]) for a in rec["acts"]]
    got = [(t, a, next((r for r in ours if repr(r.action) == a and dtick.get(r.ticket.decision) == t), None))
           for t, a in ans]
    st = collections.Counter("no result" if r is None else r.status for _t, _a, r in got)
    inp = sorted(tk(r.t_input) - t for t, a, r in got if r is not None and r.t_input is not None)
    eff = sorted(tk(r.t_effect) - t for t, a, r in got if r is not None and r.t_effect is not None)
    slow = max(((tk(r.t_effect) - t, a) for t, a, r in got if r is not None and r.t_effect is not None),
               default=None)
    print(f"   answers {len(got)} {dict(st)} | decision -> first input {inp} | decision -> effect {eff} | slowest "
          f"{slow}")
    for k, t1 in enumerate(g.rush_first):  # his rush's first send -> our first defence order after it
        f = min(((t, r) for t, _a, r in got if t >= t1), default=None, key=lambda v: v[0]) if t1 is not None else None
        print(f"   rush {k} first send t{t1}: first defence order "
              + ("none" if f is None else f"decided +{f[0] - t1} ticks, input "
                 f"+{None if f[1] is None or f[1].t_input is None else tk(f[1].t_input) - t1}, effect "
                 f"+{None if f[1] is None or f[1].t_effect is None else tk(f[1].t_effect) - t1}"))
    snd = [r for r in ours if type(r.action).__name__ == "SendBloons"]
    print(f"   sends: issued {len(snd)} {dict(collections.Counter(r.status for r in snd))} | the game accepted "
          f"{sum(1 for x in g.log if type(x['a']).__name__ == 'SendBloons' and x['ok'])} | equal (ok = accepted): "
          f"{sum(r.status == 'ok' for r in snd) == sum(1 for x in g.log if type(x['a']).__name__ == 'SendBloons' and x['ok'])}")
    for r in ours:
        if type(r.action).__name__ in ("SellTower", "ActivatePower"):
            print(f"     {type(r.action).__name__} t{r.ticket.tick} {r.action!r}: {r.status} effect t{tk(r.t_effect)}")
    nr = lp.player.report().get("net")
    if nr:  # --net: the network's moves, the picks dropped, every order by kind and result (a power: its drop point)
        kinds = collections.Counter(
            f"{type(r.action).__name__}{'(x,y)' if getattr(r.action, 'x', None) is not None and type(r.action).__name__ == 'ActivatePower' else ''}"
            f"{' camo' * bool(getattr(r.action, 'camo', False))}{' regrow' * bool(getattr(r.action, 'regrow', False))}"
            f" {r.status}" for r in ours)
        print(f"   net: decisions {nr['decisions']} picks {nr['picks']} fallback {nr['fallback']!r} forward "
              f"{nr['forward_s']} s think max {nr['think_s_max']} s | chosen {nr['chosen']} | dropped {nr['vetoed']}")
        print(f"   net orders by kind and result: {dict(sorted(kinds.items()))}")
    print(f"   hush (the round of the last sale seen landed): {getattr(lp.player, 'hush', None)} | changes: "
          f"{res.get('hush_log')}")
    for k, rec in enumerate(lp.player.log_sink.recs):
        sale = any("SellTower" in a for a in rec["acts"])  # an answer with a sale: always, all its rows
        if 12 <= k < len(lp.player.log_sink.recs) - 6 and not sale:  # the first 12 and the last 6
            continue
        st = rec["state"]["me"]
        print(f"     answer t{rec['tick']} r{rec['round']} lives {st['lives']} cash {st['cash']:.0f}: acts {rec['acts']}")
        for w in rec["weighing"][:None if sale else 8]:
            print(f"       {w[:160]}")
    for rec in lp.player.log_sink.kills:
        st = rec["state"]["me"]
        print(f"     kill t{rec['tick']} r{rec['round']} lives {st['lives']} cash {st['cash']:.0f}: acts {rec['acts'][:4]}")
        for w in rec["weighing"]:
            if "GUARANTEED KILL" in w or "called off" in w:
                print(f"       {w[:120]} ...{w[w.find(', his rush'):] if ', his rush' in w else ''}")
    for e in res["exc"]:
        print(f"   EXCEPTION: {e}")


def traces(paths: list[str], budget_ms: float, net: str | None = None) -> None:
    """``--traces``: each recorded live trace through the live loop's replay mode (``loop.run_trace``, the trace's
    tick clock, lockstep, dry-run actuator; what ``tools/smoke.py`` starts) to its end: map, side, the plan file,
    ticks, thinks, forks, think s p95 / max, the longest decision gap, errors, the overlay's plan queue and weighing
    (the decision log's plan records) at the start, middle and end, every think over ``budget_ms`` with its record."""
    import contextlib
    import io

    from bloonsim.decision_core import plan as PL
    from bloonsim.decision_core.player import PlanPlayer
    from bloonsim.league.paths import main_checkout
    from bloonsim.live.declog import iter_log
    from bloonsim.live.loop import run_trace

    # the replay runs on the trace's tick clock (the loop's think_ms is 0 there): each think's wall time, here
    walls: list[tuple[int, float, list]] = []
    if net is None:
        cls, meth = PlanPlayer, "_think"
    else:  # --net: each decision of the network's player (its checks and picks)
        from bloonsim.decision_core.net_player import NetLivePlayer as cls

        meth = "_decide"
    think = getattr(cls, meth)

    def timed(self: Any, *a: Any, **k: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return think(self, *a, **k)
        finally:
            walls.append((int(self._last_think), time.perf_counter() - t0, list(self.weighing)))

    setattr(cls, meth, timed)
    for p in paths:
        d = main_checkout() / "game_data" / "league" / "live_sim" / Path(p).stem
        d.mkdir(parents=True, exist_ok=True)
        lat, dec = d / "lat.jsonl", d / "dec.jsonl"
        for f in (lat, dec):
            if f.is_file():
                f.write_text("")
        walls.clear()
        w0 = time.monotonic()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                out = run_trace(p, workers=0, fast=True, decision_log=str(dec), log_path=str(lat), net=net)
        except Exception as e:  # noqa: BLE001
            print(f"== {Path(p).name}: CRASH {type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}", flush=True)
            continue
        rows = [json.loads(x) for x in lat.read_text().splitlines() if x.strip()]
        recs = [r for r in iter_log(dec) if r.get("type") == "plan"]
        rep = out.get("player_report") or {}
        th = sorted(w for _t, w, _r in walls)
        gaps = [b["tick"] - a["tick"] for a, b in zip(rows, rows[1:])]
        print(f"== {Path(p).name} ({Path(p).stat().st_size / 1e6:.1f} MB): map {out.get('map')} player slot "
              f"{out.get('player')} plan file {(PL.PLANS_DIR / f'{out.get('map')}.json').is_file()} | ticks "
              f"{rows[0]['tick'] if rows else None}-{rows[-1]['tick'] if rows else None} thinks {rep.get('decisions')} "
              f"forks {rep.get('forks_run')} | think s p95 {th[int(.95 * (len(th) - 1))] if th else None:.3f} max "
              f"{th[-1] if th else 0:.3f} | longest gap {max(gaps, default=None)} ticks | errors "
              f"{list(out.get('first_errors') or [])[:3]} warm-up {out.get('warm_up_error')} | wall "
              f"{time.monotonic() - w0:.0f} s", flush=True)
        for name, r in (("start", recs[0] if recs else None), ("middle", recs[len(recs) // 2] if recs else None),
                        ("end", recs[-1] if recs else None)):
            if r is not None:
                print(f"   overlay {name} t{r['tick']}: plan {r.get('queue', [])[:3]} | weighing "
                      f"{[w[:90] for w in r.get('weighing', [])[:4]]}")
        over = [(t, w, rs) for t, w, rs in walls if w * 1000 > budget_ms]
        print(f"   thinks {len(walls)}, over {budget_ms:.0f} ms: {len(over)} ({100 * len(over) / max(1, len(walls)):.1f}%)"
              f"; think s total {sum(th):.2f}")
        if rep.get("net"):
            n = rep["net"]
            print(f"   net: decisions {n['decisions']} picks {n['picks']} fallback {n['fallback']!r} forward "
                  f"{n['forward_s']} s ({100 * n['forward_s'] / max(1e-9, sum(th)):.2f}% of the think time) | chosen "
                  f"{n['chosen']} | dropped {n['vetoed']}")
        for t, w, rs in over:
            print(f"   over: t{t} think {w * 1000:.0f} ms | forks {len(rs)}: "
                  f"{[str(x.get('what'))[:40] + ' ' + str(x.get('state'))[:14] for x in rs][:8]}")
        sys.stdout.flush()


def agree(weights: str, map_name: str, seed: int, rounds: int) -> None:
    """``--agree``: one arena game (``net_lib.play``) of two ``NetPlayer`` s on ``weights``; at each of their
    decisions a ``NetLivePlayer`` with both checks off picks on the same state with the same memory (his cash seen,
    the actions on their way, the all-in under way): the share of decisions whose moves and actions are the same."""
    import copy

    from bloonsim.decision_core import plan as PL
    from bloonsim.decision_core.net_player import NetLivePlayer
    from net_lib.env import NetPlayer
    from net_lib.play import play as net_play

    if weights == "random":  # a random-weights file with the current signature (greedy picks, as a trained file's)
        from ladder_lib.search import arena as _arena
        from net_lib.env import Env
        from net_lib.mlp import MLP, save

        env = Env(_arena()[0])
        weights = save(Path(__file__).resolve().parents[1] / "game_data" / "net_live" / "random.npz",
                       MLP.random(env.n_obs, len(env.moves), 7).w, env.sig)
        print(f"agree: random weights written to {weights}")
    orig, shadow, n, same, diffs = NetPlayer.decide, {}, [0], [0], []

    def decide(self: Any, st: Any, tick: int) -> Any:
        nl = shadow.get(id(self))
        if nl is None:
            nl = shadow[id(self)] = NetLivePlayer(self.gd, weights=weights, checks=False, echo=None)
            nl.index = self.index
            sd = st.sides[self.index]
            nl.steps = PL.load(str(sd.map_name), str(sd.map_side))
        e = self.env
        nl.env.hist, nl.env.flight, nl.env.rush = list(e.hist), list(e.flight), copy.deepcopy(e.rush)
        mine = nl._picks(st, self.index, tick, kill=False)
        k = len(self.log)
        out = orig(self, st, tick)
        theirs = [m for _t, _r, m, _c in self.log[k:]]
        acts = [repr(a) for _l, a in out if type(a).__name__ != "CollectAt"]
        ours = ([m for m, _a in mine], [repr(a) for _m, x in mine for a in x])
        n[0] += 1
        if ours == (theirs, acts):
            same[0] += 1
        elif len(diffs) < 10:
            diffs.append(f"t{tick} slot {self.index}: NetPlayer {theirs} {acts} | NetLivePlayer {ours[0]} {ours[1]}")
        return out

    NetPlayer.decide = decide
    try:
        spec = {"kind": "net", "name": "w", "weights": weights}
        res = net_play(spec, spec, map_name, seed, rounds)
    finally:
        NetPlayer.decide = orig
    picks = {k: v for p in shadow.values() for k, v in p.chosen.items()}
    print(f"agree: {map_name} seed {seed} to round {rounds}: winner {res['winner']} round {res['round']} | "
          f"{same[0]} of {n[0]} decisions with the same moves and actions ({100 * same[0] / max(1, n[0]):.1f}%); "
          f"NetLivePlayer's picks {sum(p.picks for p in shadow.values())} (placements moved off an illegal Env.spot: "
          f"{sum(p.moved for p in shadow.values())}): {picks}")
    for d in diffs:
        print(f"   differs: {d}")


def main(argv: list[str] | None = None) -> int:
    ap =argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scenarios", nargs="*", choices=list(SCENARIOS))
    ap.add_argument("--net", default=None, metavar="WEIGHTS",
                    help="the network's live player (decision_core.net_player) on this weights file ('random': random "
                         "moves) instead of the plan bot, in the scenarios and --traces")
    ap.add_argument("--agree", default=None, metavar="MAP", help="with --net WEIGHTS: the arena check (:func:`agree`) "
                                                                  "on this map; scenarios ignored")
    ap.add_argument("--seed", type=int, default=0, help="--agree: the game's seed")
    ap.add_argument("--rounds", type=int, default=20, help="--agree: the game ends at this round's end")
    ap.add_argument("--fid", default=None)
    ap.add_argument("--maps", nargs="*", default=None,
                    help="the first survival seat of each map, its plan plan_vs_pros.py's shape S1 ('all': every map "
                         "with a seat; maps without a calibration file are listed, not played)")
    ap.add_argument("--traces", nargs="*", default=None, help="recorded live traces through the replay mode (see "
                                                                       ":func:`traces`); scenarios ignored")
    ap.add_argument("--budget-ms", type=float, default=100.0, help="--traces: a think over this is listed")
    ap.add_argument("--log", default=None, help="the printout written to this file instead (one line printed)")
    a = ap.parse_args(argv)
    if a.log:
        import contextlib

        with open(a.log, "w", encoding="utf-8") as fh, contextlib.redirect_stdout(fh):
            _main(a)
        print(f"wrote {a.log}")
        return 0
    return _main(a)


def _main(a: Any) -> int:
    from ladder_lib.game import plans_id, plans_words, survival_fids

    print(f"live_sim: {plans_words(plans_id())}" + (f"; net {a.net}" if a.net else ""), flush=True)
    if a.agree:
        agree(a.net, a.agree, a.seed, a.rounds)
        return 0
    if a.traces is not None:
        traces(a.traces, a.budget_ms, a.net)
        return 0
    runs = [(a.fid or survival_fids(["snowy_castle"])[0], False)]
    if a.maps is not None:
        from bloonsim.league import pool as PO
        from bloonsim.league.paths import main_checkout
        from bloonsim.league.row import seat_of_fid

        smap = {s["seat"]: str(s["map"]) for s in PO.ladder_seats(PO.load_pool())}
        first: dict[str, str] = {}
        for x in survival_fids(None if a.maps in ([], ["all"]) else a.maps):
            first.setdefault(smap[seat_of_fid(x)], x)
        cal = main_checkout() / "screen_calibration"
        print("maps with a seat: " + " ".join(f"{m}{'' if (cal / f'calib_{m}.json').is_file() else '(no calibration)'}"
                                              for m in sorted(first)), flush=True)
        runs = [(x, True) for m, x in sorted(first.items()) if (cal / f"calib_{m}.json").is_file()]
    for fid, shape in runs:
        print(f"seat {fid}", flush=True)
        for sc in a.scenarios:
            try:
                show(play(fid, sc, shape, a.net))
            except Exception as e:  # noqa: BLE001
                print(f"== {sc}: CRASH {type(e).__name__}: {e}\n{traceback.format_exc()[-2000:]}")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
