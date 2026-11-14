"""The enactment contract (``bloonsim.live.enact``) and the loop's use of it.

* The protocol: ``submit`` returns at once while the enactor works slowly; ``poll`` returns each result once, in
  finishing order; ``close`` flushes (every outstanding ticket gets a result); unsupported kinds are refused with
  ``unsupported: <kind>`` by every implementation; every ``match.actions`` kind is classified.
* ``MemoryEnactor``: actuation rows -> statuses; an unsupported kind never reaches the actuator.
* ``RecordingEnactor``: act.jsonl rows in the actuation format.
* ``LiveLoop`` on a ``FakeEnactor``: sends that all fail do not delay the placements (submit -> first input under
  100 ms in the latency rows), a refused kind / target is held back for ``refuse_decisions`` decisions (not a game
  rule refusal), unsupported kinds show in the rows with their reason.
* The decision side imports no enactment module.
"""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live import enact as E
from bloonsim.match import actions as A

UNSUPPORTED_SAMPLES = (A.TowerCommand(1, "redeploy"), A.HoverCollect(10.0, 20.0), A.SetCursor(10.0, 20.0),
                       A.SandboxSpawn("Red"), A.SandboxStartRound(3), A.HostStartRound(3), A.HostRoundScheduled(3),
                       A.SetLives(100), A.SetCash(500.0), A.RemoveBloon("Red", 12.0))


def _wait(pred, timeout=5.0):
    t0 = time.monotonic()
    while not pred():
        if time.monotonic() - t0 > timeout:
            raise AssertionError("timed out")
        time.sleep(0.005)


# ------------------------------------------------------------------------------------------------------------------
# the protocol
# ------------------------------------------------------------------------------------------------------------------
def test_every_action_kind_is_classified():
    kinds = {t.__name__ for t in A.ACTION_TYPES}
    assert E.LIVE_KINDS | set(E.UNSUPPORTED) == kinds
    assert not E.LIVE_KINDS & set(E.UNSUPPORTED)
    assert {type(a).__name__ for a in UNSUPPORTED_SAMPLES} == set(E.UNSUPPORTED)
    for a in UNSUPPORTED_SAMPLES:
        assert E.unsupported_reason(a).startswith(f"unsupported: {type(a).__name__} (")
    assert E.unsupported_reason(A.PlaceTower("DartMonkey", 1.0, 2.0)) is None
    for name in ("submit", "observe", "poll", "pending", "cancel", "capabilities", "close"):
        assert name in E.Enactor.__dict__, name


def test_submit_returns_at_once_while_the_enactor_works():
    fake = E.FakeEnactor(input_s=0.05, work_s=0.15)
    acts = [A.PlaceTower("DartMonkey", 10.0 * i, 20.0) for i in range(5)]
    t0 = time.perf_counter()
    tickets = [fake.submit(a, tick=100 + i, obs=None, decision=i + 1) for i, a in enumerate(acts)]
    took = time.perf_counter() - t0
    assert took < 0.02, f"5 submits took {took * 1000:.1f} ms"
    assert fake.pending() == 5 and [t.id for t in tickets] == [1, 2, 3, 4, 5]
    assert fake.submitted == tickets
    got = []
    _wait(lambda: got.extend(fake.poll()) or len(got) == 5)
    assert [r.ticket.id for r in got] == [1, 2, 3, 4, 5], "results in finishing order (the worker's FIFO)"
    assert all(r.status == "ok" and r.t_input is not None and r.t_effect is not None for r in got)
    assert all(r.t_submit <= r.t_input <= r.t_effect for r in got)
    assert got[0].submit_to_input_ms >= 40.0
    assert fake.poll() == [] and fake.pending() == 0, "each result once"
    fake.close()


def test_close_flushes_every_outstanding_ticket():
    fake = E.FakeEnactor(work_s=0.2)
    tickets = [fake.submit(A.SendBloons("RedGroup1"), tick=5) for _ in range(4)]
    time.sleep(0.05)  # the first one is in work
    fake.close()
    res = fake.poll()
    assert sorted(r.ticket.id for r in res) == [t.id for t in tickets]
    assert res[-1].status in E.STATUSES
    by = {r.ticket.id: r for r in res}
    assert by[1].status == "ok"
    assert all(by[i].status == "dropped" and by[i].reason == "closed" and by[i].t_input is None for i in (2, 3, 4))
    assert fake.pending() == 0
    late = fake.submit(A.SendBloons("RedGroup1"), tick=6)
    assert [r.status for r in fake.poll()] == ["dropped"] and late.id == 5


def test_cancel_drops_a_queued_ticket():
    fake = E.FakeEnactor(work_s=0.2)
    a = fake.submit(A.SendBloons("RedGroup1"), tick=1)
    b = fake.submit(A.SendBloons("RedGroup1"), tick=1)
    time.sleep(0.02)
    assert not fake.cancel(a), "in work: too late"
    assert fake.cancel(b)
    got = []
    _wait(lambda: got.extend(fake.poll()) or len(got) == 2)
    assert {r.ticket.id: (r.status, r.reason) for r in got}[b.id] == ("dropped", "cancelled")
    fake.close()


@pytest.mark.parametrize("make", [lambda: E.FakeEnactor(threaded=False), lambda: E.DryRunEnactor()],
                         ids=["fake", "dry_run"])
def test_unsupported_kinds_are_refused_with_the_reason(make):
    en = make()
    for a in UNSUPPORTED_SAMPLES:
        en.submit(a, tick=1)
    res = en.poll()
    assert [r.status for r in res] == ["refused"] * len(UNSUPPORTED_SAMPLES)
    assert [r.reason.split(" (")[0] for r in res] == [f"unsupported: {type(a).__name__}" for a in UNSUPPORTED_SAMPLES]
    assert all(r.t_input is None for r in res)


# ------------------------------------------------------------------------------------------------------------------
# MemoryEnactor over a stand-in ScreenActuator (the real one: tests/live/test_run.py replay, test_actuate.py)
# ------------------------------------------------------------------------------------------------------------------
class _StandInActuator:
    """What ``MemoryEnactor`` uses of ``live.actuate.ScreenActuator``: ``rows``, ``_write``, ``submit`` (a ticket
    with ``seq``, or None after a submit-time row), ``observe`` (drains finished rows), ``idle``, ``close``,
    ``summary``, ``disarm``, ``planner.can_aim_mortar``."""

    def __init__(self, outcomes):
        self.rows = []
        self.outcomes = list(outcomes)  # per submit: None (refused at submit, row given) or a row (finished later)
        self.queue = []
        self.submits = []
        self.clock = time.monotonic
        self.disarmed = None
        self.dry_run = False
        self.planner = SimpleNamespace(can_aim_mortar=lambda: False)
        self._seq = 0

    def _write(self, row):
        self.rows.append(row)

    def submit(self, action, *, decision, tick, early):
        self.submits.append(action)
        kind, row = self.outcomes.pop(0)
        base = {"decision": decision, "tick": tick, "early": early, "kind": type(action).__name__,
                "action": repr(action), "t_submit": 1.0, "t_first_input": None, "t_verified": None, "ok": False,
                "reason": "", "plan_error": False, "rejected": None}
        if kind == "at_submit":
            self._write({**base, "seq": None, **row})
            return None
        self._seq += 1
        self.queue.append({**base, "seq": self._seq, **row})
        return SimpleNamespace(seq=self._seq)

    def observe(self, st):
        rows, self.queue = self.queue, []
        for r in rows:
            self._write(r)
        return []

    def idle(self):
        return not self.queue

    def close(self):
        self.disarmed = "closed"

    def summary(self):
        return {"rows": len(self.rows)}

    def disarm(self, why):
        self.disarmed = why


def test_status_of_row():
    assert E.status_of_row({"ok": True, "reason": ""}) == ("ok", "")
    assert E.status_of_row({"ok": False, "reason": "verify failed: tower_placed"})[0] == "failed"
    assert E.status_of_row({"ok": False, "reason": "error: boom"})[0] == "failed"
    assert E.status_of_row({"ok": False, "reason": "camo=True regrow=False, wanted ..."})[0] == "failed"
    assert E.status_of_row({"ok": False, "reason": "pending: layout 'arena': button 'send_panel' is pending"})[0] \
        == "refused"
    assert E.status_of_row({"ok": False, "reason": "refused by the game rule: power_not_ready: x",
                            "rejected": "power_not_ready"})[0] == "refused"
    assert E.status_of_row({"ok": False, "reason": "plan: no own tower 4", "plan_error": True})[0] == "refused"
    assert E.status_of_row({"ok": False, "kind": "TowerCommand", "plan_error": True,
                            "reason": "plan: TowerCommand: the client's input for it is UNKNOWN (not planned)"}) \
        [1].startswith("unsupported: TowerCommand")
    for why in ("disarmed: stop file", "no observation to plan from", "executor closed", "queue full",
                "executor closed (unfinished at close)", "dropped: stale 3.2 s"):
        assert E.status_of_row({"ok": False, "reason": why})[0] == "dropped", why
    assert E.status_of_row({"ok": False, "reason": "dropped: superseded", "dropped": True})[0] == "dropped"
    assert E.status_of_row({"ok": False, "reason": "refused: send RedGroup1: verification failed 2 times"})[0] \
        == "refused"


def test_memory_enactor_turns_rows_into_results():
    act = _StandInActuator([
        ("later", {"ok": True, "t_first_input": 1.02, "t_verified": 1.3}),
        ("later", {"reason": "verify failed: send_queued RedGroup1", "t_first_input": 1.05}),
        ("at_submit", {"reason": "pending: layout 'arena': button 'ability' is pending"}),
        ("at_submit", {"reason": "disarmed: rate cap"}),
    ])
    en = E.as_enactor(act)
    assert isinstance(en, E.MemoryEnactor) is False, "a stand-in without executor: wrapped as an old actuator"
    en = E.MemoryEnactor(act)
    acts = [A.PlaceTower("DartMonkey", 1.0, 2.0), A.SendBloons("RedGroup1"), A.UseAbility(3), A.SellTower(3)]
    tickets = [en.submit(a, tick=50, decision=7) for a in acts]
    tc = en.submit(A.TowerCommand(3, "redeploy"), tick=50, decision=7)
    assert len(act.submits) == 4, "the unsupported kind never reaches the actuator"
    assert act.rows[-1]["reason"].startswith("unsupported: TowerCommand") and act.rows[-1]["seq"] is None
    first = {r.ticket.id: r for r in en.poll()}
    assert {first[t.id].status for t in tickets[2:]} == {"refused", "dropped"} and first[tc.id].status == "refused"
    assert en.pending() == 2
    en.observe(object())
    later = {r.ticket.id: r for r in en.poll()}
    assert later[tickets[0].id].status == "ok" and later[tickets[0].id].t_effect == 1.3
    assert later[tickets[1].id].status == "failed" and later[tickets[1].id].t_input == 1.05
    assert later[tickets[1].id].detail["reason"].startswith("verify failed")
    assert en.pending() == 0 and E.AIM_MORTAR not in en.capabilities()
    assert en.summary()["unsupported"] == {"TowerCommand": 1}
    en.close()
    assert act.disarmed == "closed"


# ------------------------------------------------------------------------------------------------------------------
# act.jsonl
# ------------------------------------------------------------------------------------------------------------------
def test_recording_enactor_writes_actuation_rows(tmp_path):
    from bloonsim.live.actuate import ACTUATION_FIELDS, read_actuation

    path = tmp_path / "act.jsonl"
    inner = E.FakeEnactor({"SendBloons": ("failed", "verify failed: send_queued")}, threaded=False)
    rec = E.RecordingEnactor(inner, path, session="s1")
    rec.submit(A.PlaceTower("DartMonkey", 1.0, 2.0), tick=30, decision=2)
    rec.submit(A.SendBloons("RedGroup1"), tick=30, decision=2, early=True)
    rec.submit(A.SetCash(5.0), tick=31, decision=3)
    assert [r.status for r in rec.poll()] == ["ok", "failed", "refused"]
    rec.close()
    rows = read_actuation(path)
    assert len(rows) == 3 and rows == json.loads(json.dumps(rec.rows))
    for r in rows:
        assert set(ACTUATION_FIELDS) <= set(r) and r["session"] == "s1"
    assert [r["ok"] for r in rows] == [True, False, False] and rows[1]["early"] is True
    assert rows[2]["reason"].startswith("unsupported: SetCash") and rows[2]["t_first_input"] is None
    assert rows[0]["decision_id"] == "t30" and rows[0]["status"] == "ok"


# ------------------------------------------------------------------------------------------------------------------
# the loop on a FakeEnactor
# ------------------------------------------------------------------------------------------------------------------
from tests.live.test_loop import _feed, export  # noqa: E402,F401 - the synthetic park trace (module fixture)


def _stamped(req, actions):
    """``actions`` stamped with a plan token of decision ``req.seq`` (the planner's; the loop's enactor guard)."""
    from bloonsim.search import root as inv

    acts = list(actions)
    inv.stamp(acts, inv.make_token(int(req.seq), "scripted", acts))
    return acts


class _Scripted:
    """A decision side that issues ``actions(req)`` every decision (no thinks)."""

    def __init__(self, actions):
        self.actions = actions
        self.reqs = []

    def decide(self, req):
        self.reqs.append(req)
        return list(self.actions(req)), {}


def _loop(gd, export, player, enactor, *, fast, **kw):
    from bloonsim.live.loop import LiveLoop

    feed, clock = _feed(gd, export, fast=fast, speed=2.0)
    if isinstance(enactor, E.FakeEnactor):
        enactor.clock = clock
    kw.setdefault("period_ticks", 6)  # the scripted side's cadence (the loop's default is the root's 60)
    return LiveLoop(feed, player, enactor, clock, realtime=not fast, warm_up=False, screen_probe=False, **kw)


@pytest.mark.needs_game_data
def test_failing_sends_do_not_delay_the_placements(gd, export):
    """Every send fails (the enactor's verification never sees it); the placements of the same decisions still go
    out at once: submit -> first input under the contract's 100 ms in every latency row that carries them."""
    fake = E.FakeEnactor({"SendBloons": ("failed", "verify failed: send_queued GreenGroup1")})
    player = _Scripted(lambda req: _stamped(req, [A.SendBloons("GreenGroup1"),
                                                  A.PlaceTower("Bloonchipper", 60.0, 100.0)]))
    loop = _loop(gd, export, player, fake, fast=False)
    summ = loop.run(max_ticks=120)
    fake.close()
    rows = loop.log.rows
    assert len(rows) >= 10 and all(r["actions"] == 2 and r["held"] == 0 for r in rows), "failed sends are not held"
    places = [e for r in rows for e in r["enact"] if e[1] == "PlaceTower"]
    sends = [e for r in rows for e in r["enact"] if e[1] == "SendBloons"]
    assert len(places) >= len(rows) - 2 and all(e[2] == "ok" for e in places)
    assert all(e[3] is not None and e[3] < E.SUBMIT_TO_INPUT_MS for e in places), places
    assert sends and all(e[2] == "failed" and e[5].startswith("verify failed") for e in sends)
    en = summ["enact"]
    assert en["failed"] == len([r for r in loop.results if r.status == "failed"]) >= len(sends)
    assert en["submit_to_input_ms"]["max"] < E.SUBMIT_TO_INPUT_MS
    assert en["by_kind"]["PlaceTower"]["ok"] >= len(places)
    assert any("failed" in n and "SendBloons" in n for n in en["first_notes"])
    assert all(r["issue_delay_ms"] is not None and r["issue_delay_ms"] < 50.0 for r in rows)


@pytest.mark.needs_game_data
def test_a_refused_target_is_held_back_for_n_decisions(gd, export):
    """``refused`` (here: a pending layout button) holds that (kind, target) back for ``refuse_decisions``
    decisions, then it is tried again; a game-rule refusal (``detail["rejected"]``) is never held (the player sees it
    in ``action_results``); an unsupported kind is refused with its reason and held back like any refusal."""
    script = {"UseAbility": ("refused", "pending: layout 'arena': button 'ability' is pending"),
              "ActivatePower": ("refused", "refused by the game rule: power_not_ready: x",
                                {"rejected": "power_not_ready"})}
    fake = E.FakeEnactor(script, threaded=False)
    player = _Scripted(lambda req: _stamped(req, [A.UseAbility(5), A.UseAbility(6),
                                                  A.ActivatePower("TrackPower_MonkeyGlue"),
                                                  A.TowerCommand(5, "redeploy")]))
    loop = _loop(gd, export, player, fake, fast=True, refuse_decisions=3)
    loop.run(max_ticks=90)
    n = len(loop.log.rows)
    assert n >= 12
    sub = [t.action for t in fake.submitted]
    ab5 = [a for a in sub if a == A.UseAbility(5)]
    assert 2 <= len(ab5) <= n // 3 + 1, (len(ab5), n)
    assert len([a for a in sub if a == A.UseAbility(6)]) == len(ab5), "per target"
    assert len([a for a in sub if isinstance(a, A.ActivatePower)]) == n, "a game-rule refusal is not held"
    tc = [e for r in loop.log.rows for e in r["enact"] if e[1] == "TowerCommand"]
    assert tc and all(e[2] == "refused" and e[5].startswith("unsupported: TowerCommand") for e in tc)
    assert len([a for a in sub if isinstance(a, A.TowerCommand)]) == len(ab5), "held like any refusal"
    held = 3 * (n - len(ab5))  # both abilities and the command, on the same decisions
    assert sum(r["held"] for r in loop.log.rows) == held and loop.summary()["enact"]["held"] == held


def test_the_loop_wraps_older_actuators_and_reads_capabilities():
    from bloonsim.live.loop import LiveLoop

    old = SimpleNamespace(sent=[], idle=lambda: True)
    old.submit = lambda a, **kw: old.sent.append((a, kw))
    loop = LiveLoop(SimpleNamespace(clock=time.monotonic), SimpleNamespace(), old, realtime=False, warm_up=False)
    assert isinstance(loop.enactor, E.ActuatorEnactor) and loop.actuator is loop.enactor
    assert E.AIM_MORTAR in loop.enactor.capabilities(), "no planner: the old default (aim the Mortars)"
    old.planner = SimpleNamespace(can_aim_mortar=lambda: False)
    assert E.AIM_MORTAR not in loop.enactor.capabilities()
    assert isinstance(LiveLoop(SimpleNamespace(clock=time.monotonic), SimpleNamespace(), None, realtime=False,
                               warm_up=False).enactor, E.DryRunEnactor)


# ------------------------------------------------------------------------------------------------------------------
# the separation
# ------------------------------------------------------------------------------------------------------------------
ENACTMENT_MODULES = ("bloonsim.live.actuate", "bloonsim.screen.actuator", "bloonsim.screen.layout",
                     "bloonsim.screen.backends", "bloonsim.btv.inproc", "bloonsim.live.practice")


def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
    return out


def test_the_decision_side_imports_no_enactment_module():
    root = Path(E.__file__).resolve().parents[1]
    files = [root / "live" / "loop.py", root / "live" / "state.py", root / "live" / "declog.py",
             root / "opponent" / "instant.py", root / "maps_ai" / "placement.py", root / "search" / "moves.py"] + \
        [f for d in ("opponent", "fork", "economy", "rush", "behaviour", "lab", "loadout")
         for f in sorted((root / d).rglob("*.py"))]  # where bloonsim/decision/ went (2026-11-07)
    bad = {str(f.relative_to(root)): sorted(m for m in _imports(f) if m.startswith(ENACTMENT_MODULES))
           for f in files}
    assert not {k: v for k, v in bad.items() if v}
    # the contract module itself loads no enactment module at import time
    top = {m for m in _imports(Path(E.__file__)) if m.startswith(ENACTMENT_MODULES)}
    assert top == {"bloonsim.live.practice"}, "only default_screen_probe's lazy import"
