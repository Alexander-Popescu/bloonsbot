"""The UNBEATABLE §2.1 windows as checks over the live logs (``bloonsim/live/budgets.py``, branch ``live-budgets``;
docs/live/G3_PLAN_2026-10-21.md §3.5, row contracts §4.3 / §4.4, ``budgets.json`` §4.5).

The planted logs are built here from the exact field names of the latency log (``loop.LATENCY_FIELDS`` plus the
§4.3 additions), the actuation rows (§4.4) and ``DecisionRecord`` dicts built here (the round-10 sell-and-upgrade
reaction, a fix bought on a rush event, a held fix). The base log passes every window; each planted overrun fails exactly its window. The last test runs
the loop in lockstep over the synthetic trace of ``test_loop.py`` (rebuilt here) and checks its logs end to end
(the report is produced; lockstep act times are not judged).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from bloonsim.decision.declog import DecisionRecord
from bloonsim.live import budgets as B

#: §4.3: the latency row fields ``live-async`` adds
ROW_ADDITIONS = ("think_mode", "round", "send_t_source", "thinks_launched", "thinks_finished", "pool")
#: §4.4: the actuation row
ACT_FIELDS = ("seq", "decision", "decision_id", "tick", "early", "kind", "action", "t_submit", "t_first_input",
              "t_last_input", "t_verified", "verify_tick", "verify_source_t", "ok", "reason", "attempts", "dry_run")
RHS = "ActivatePower(power='TrackPower_RedHotSpikes', x=120.0, y=200.0, target_tower_id=None)"
WINDOWS = ("root_wall", "tx_submit_to_input", "tx_burst_10", "frame_age_ring", "frame_age_file", "think_late", "event_think_late", "r4_reaction",
           "r8_13_reaction", "r8_13_sell_upgrade", "r18_fix", "r18_rhs", "r20_24_cash")


# ------------------------------------------------------------------------------------------------------------------
# fixtures: real decision records
# ------------------------------------------------------------------------------------------------------------------
def _record(tick: int, rnd: int, *, cash: float, pending: float, emitted=(), holds=()) -> dict:
    """A ``DecisionRecord`` dict with the fields the windows read (ids, state.me cash / pending_cost, choices)."""
    return DecisionRecord(ids={"decision_id": f"t{tick}", "tick": tick},
                          state={"tick": tick, "round": rnd, "me": {"cash": cash, "pending_cost": pending}},
                          choices={"emitted": [dict(c) for c in emitted], "holds": [dict(h) for h in holds]}).to_dict()


#: the round-10 sell-and-upgrade reaction (4 sells, 6 upgrades) of the retired B3 farms fixture (t11864): it sells
#: first, so its cash is unchecked
_FARMS = dict(cash=420.0, pending=0.0, emitted=[{"kind": "reaction", "key": "reaction:sell_upgrade", "cost": 900.0,
                                                 "actions": ["SellTower"] * 4 + ["UpgradeTower"] * 6, "gate": {}}])
#: a fix (new Bloonchipper, 600 $) bought with 650 $ (pending_cost after the act includes it)
_FIX = dict(cash=650.0, pending=600.0, emitted=[{"kind": "fix", "key": "fix:new:Bloonchi", "cost": 600.0,
                                                "actions": ["PlaceTower"], "gate": {}}])
#: the same fix held (bought later on purpose)
_HELD = dict(cash=300.0, pending=0.0, holds=[{"amount": 600.0, "until": 3300, "reason": "fix", "source": "new:Bloonchi",
                                              "gate": {}}])
#: an emitted UpgradeTower reaction
_REACT = dict(cash=800.0, pending=200.0, emitted=[{"kind": "reaction", "key": "reaction:upgrade", "cost": 200.0,
                                                   "actions": ["UpgradeTower"], "gate": {}}])
_KINDS = {"farms": _FARMS, "fix": _FIX, "held": _HELD, "react": _REACT}


def _rec(name: str, tick: int = 0, rnd: int = 0) -> dict:
    return copy.deepcopy(_record(tick, rnd, **_KINDS[name]))


# ------------------------------------------------------------------------------------------------------------------
# the planted logs
# ------------------------------------------------------------------------------------------------------------------
class Planted:
    """A latency / decision / actuation log set that passes every window (channel ring)."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.records: list[dict] = []
        self.acts: list[dict] = []
        t = 100.0
        # 40 periodic decisions in round 10: 10 ms acts, 20 ms frame age, one finished periodic think each (on time)
        for k in range(40):
            tick = 1000 + 6 * k
            self.row(tick, 10, t + k * 0.1, think_ms=10.0, frame_age_ms=20.0,
                     finished=[[f"threat@{tick - 30}", "threat", tick - 30, tick, tick, 0, 120.0, 1.0, 12, 900,
                                False, False]])
        # six event thinks applied 0-2 ticks late, one cancelled (not finished: never judged)
        for k in range(6):
            r = self.rows[k]
            r["thinks_finished"].append([f"event@{r['tick'] - 12}", "event", r["tick"] - 12, r["tick"] - k % 3,
                                         r["tick"], k % 3, 80.0, 0.5, 8, 700, False, False])
        self.rows[10]["thinks_finished"].append(["kill@1030", "kill", 1030, 1060, None, 0, None, None, 0, 0, False,
                                                 True])
        # round 4: a rush event with a two-power reaction, effect 250 ms after the send frame
        self.event(400, 4, send_t=200.0, issue_ms=40.0, actions=[("ActivatePower", "ActivatePower(power="
                   "'TowerPower_Boost', x=None, y=None, target_tower_id=None)", True, 0.25),
                                                                ("ActivatePower", RHS, True, 0.30)])
        # round 10: the fixture's sell-and-upgrade reaction (4 sells, 6 upgrades), first effect 0.3 s, last 1.2 s
        farms = _rec("farms", 2000, 10)
        self.records.append(farms)
        kinds = ["SellTower"] * 4 + ["UpgradeTower"] * 6
        self.event(2000, 10, send_t=300.0, issue_ms=50.0,
                   actions=[(k, f"{k}(tower_id={i})", True, 0.3 + 0.1 * i) for i, k in enumerate(kinds)])
        # round 18: Red Hot Spikes on an event, 0.6 s
        self.event(3000, 18, send_t=400.0, issue_ms=30.0, actions=[("ActivatePower", RHS, True, 0.6)])
        # round 18: an event at t3100 whose think finds a fix, bought at the think's apply tick (t3112, periodic),
        # verified 2.0 s after the send frame
        self.event(3100, 18, send_t=410.0, issue_ms=None, actions=[])
        fix = _rec("fix", 3112, 18)
        assert [c["kind"] for c in fix["choices"]["emitted"]] == ["fix"]
        fix["choices"]["emitted"][0]["gate"]["query_id"] = "event@t3100"
        fix["choices"]["holds"] = []
        self.records.append(fix)
        self.row(3112, 18, 410.0 + 12 / 60.0, think_ms=10.0, frame_age_ms=20.0, issue_delay_ms=5.0, early=0,
                 actions=[("PlaceTower", "PlaceTower(tower='Bloonchipper', x=1.0, y=2.0)", False, 2.0)],
                 send_origin=410.0)
        # round 22: a 600 $ purchase with 650 $ (the fixture's own cash: no violation)
        cash = _rec("fix", 4000, 22)
        self.records.append(cash)
        self.row(4000, 22, 500.0, think_ms=10.0, frame_age_ms=20.0)

    # ---- builders ----
    def row(self, tick: int, rnd: int, t_frame: float, *, think_ms: float, frame_age_ms: float, kind: str = "periodic",
            finished: list | None = None, early: int = 0, issue_delay_ms: float | None = None,
            actions: list | None = None, send_origin: float | None = None) -> dict:
        from bloonsim.live.loop import LATENCY_FIELDS

        seq = len(self.rows) + 1
        r = {k: None for k in LATENCY_FIELDS}
        r.update({k: None for k in ROW_ADDITIONS})
        r.update(seq=seq, decision_id=f"t{tick}", decision_logged=True, kind=kind, tick=tick, since=tick - 6,
                 frame_age_ms=frame_age_ms, frame_age_ticks=int(frame_age_ms * 60 / 1000), dispatch_ms=1.0,
                 queue_ms=0.5, think_ms=think_ms, deadline_ms=None, deadline_hit=False, overrun_ms=None,
                 preempted=False, actions=len(actions or ()), early=early, issue_delay_ms=issue_delay_ms,
                 thinks=[], rush_event=False, think_mode="deferred", round=rnd, thinks_launched=[],
                 thinks_finished=list(finished or []), pool={"base_sends": 0, "belief_pickles": 1})
        t_issue = t_frame + frame_age_ms / 1000.0 + (issue_delay_ms or 0.0) / 1000.0
        for i, (k, a, e, after) in enumerate(actions or ()):
            self.act(seq, tick, k, a, e, t_issue + 0.001 * i, (send_origin if send_origin is not None else t_issue)
                     + after)
        self.rows.append(r)
        return r

    def event(self, tick: int, rnd: int, *, send_t: float, issue_ms: float | None, actions: list) -> dict:
        """An event decision on the send frame (source time ``send_t``): the first action ``issue_ms`` after it,
        every action's verifying frame ``after`` seconds after the send frame."""
        r = self.row(tick, rnd, send_t, think_ms=10.0, frame_age_ms=20.0, kind="event",
                     early=sum(1 for a in actions if a[2]), issue_delay_ms=None if issue_ms is None else issue_ms - 20.0,
                     actions=actions, send_origin=send_t)
        r.update(rush_event=True, send_tick=tick, send_waves=[[tick - 2, "PinkGroup1"]], send_t_source=send_t,
                 send_to_decision_ms=30.0, send_to_action_ms=issue_ms, send_seen_to_decision_ms=25.0,
                 send_seen_to_action_ms=None if issue_ms is None else issue_ms - 5.0)
        return r

    def act(self, decision: int, tick: int, kind: str, action: str, early: bool, t_submit: float,
            t_verify: float | None, *, dry_run: bool = False, ok: bool | None = True) -> dict:
        a = {k: None for k in ACT_FIELDS}
        a.update(seq=len(self.acts) + 1, decision=decision, decision_id=f"t{tick}", tick=tick, early=early,
                 kind=kind, action=action, t_submit=t_submit, t_first_input=t_submit + 0.005,
                 t_last_input=t_submit + 0.04, t_verified=None if t_verify is None else t_verify + 0.002,
                 verify_tick=None if t_verify is None else tick + 9, verify_source_t=t_verify, ok=ok, reason="",
                 attempts=1, dry_run=dry_run)
        self.acts.append(a)
        return a

    # ---- accessors ----
    def by_tick(self, tick: int) -> dict:
        return next(r for r in self.rows if r["tick"] == tick)

    def acts_of(self, tick: int) -> list[dict]:
        seq = self.by_tick(tick)["seq"]
        return [a for a in self.acts if a["decision"] == seq]

    def logs(self, *, actuation: bool = True, records: bool = True) -> B.Logs:
        return B.Logs(latency=copy.deepcopy(self.rows),
                      decisions=[DecisionRecord.from_dict(copy.deepcopy(r)) for r in self.records] if records else [],
                      actuation=copy.deepcopy(self.acts) if actuation else [], has_actuation=actuation)

    def report(self, channel: str | None = "ring", **kw) -> B.BudgetReport:
        return B.check(B.metrics(self.logs(**kw)), B.load_budgets(), channel=channel)

    def write(self, d: Path, *, actuation: bool = True) -> tuple[Path, Path, Path]:
        lat, dec, act = d / "lat.jsonl", d / "dec.jsonl.gz", d / "act.jsonl"
        lat.write_text("".join(json.dumps(r) + "\n" for r in self.rows), encoding="utf-8")
        from bloonsim.decision.declog import JsonlWriter

        with JsonlWriter(dec) as w:
            w.write({"type": "header", "schema": 1, "match": {"map": "park"}})
            for r in self.records:
                w.write(r)
            w.write({"type": "summary"})
        if actuation:
            act.write_text("".join(json.dumps(a) + "\n" for a in self.acts), encoding="utf-8")
        return lat, dec, act


@pytest.fixture
def planted() -> Planted:
    return Planted()


# ------------------------------------------------------------------------------------------------------------------
# the budgets file
# ------------------------------------------------------------------------------------------------------------------
def test_budgets_file_holds_every_window_of_the_spec():
    b = B.load_budgets()
    assert tuple(b.ids) == WINDOWS
    expect = {"root_wall": (None, "all", "think_ms", 95, 1500),
              "tx_submit_to_input": (None, "actuation", "submit_to_input_ms", 95, 1000),
              "tx_burst_10": (None, "bursts:10", "burst_ms", 95, 2500), "frame_age_ring": (None, "all", "frame_age_ms", 95, 50),
              "frame_age_file": (None, "all", "frame_age_ms", 95, 1600),
              "think_late": (None, "periodic_thinks", "late_ticks", 95, 0),
              "event_think_late": (None, "event_thinks", "late_ticks", 95, 6),
              "r4_reaction": ((3, 5), "rush_with_reaction", "send_to_effect_ms", 95, 500),
              "r8_13_reaction": ((8, 13), "rush_with_reaction", "send_to_effect_ms", 95, 500),
              "r8_13_sell_upgrade": ((8, 13), "reaction_sell_upgrade", "send_to_verified_ms", 95, 1500),
              "r18_fix": ((17, 19), "event_fix", "send_to_verified_ms", 95, 3000),
              "r18_rhs": ((17, 19), "event_power:RedHotSpikes", "send_to_effect_ms", 95, 1000),
              "r20_24_cash": ((20, 24), "records", "cash_violations", None, 0)}
    for w in b.windows:
        assert (w.rounds, w.rows, w.metric, w.p, w.max) == expect[w.id], w.id
        assert w.source and w.min_n >= 1
    assert b.get("frame_age_ring").channel == "ring" and b.get("frame_age_file").channel == "file"
    assert b.click_to_verified_ms == 171.0


def test_budgets_file_is_validated(tmp_path):
    bad = {"version": 1, "windows": [{"id": "x", "rows": "nope", "metric": "think_ms", "p": 95, "max": 1}]}
    p = tmp_path / "b.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="selector"):
        B.load_budgets(p)
    bad["windows"][0].update(rows="records")
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="cannot be judged"):
        B.load_budgets(p)
    p.write_text(json.dumps({"version": 2, "windows": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        B.load_budgets(p)


# ------------------------------------------------------------------------------------------------------------------
# the base log passes; each planted overrun fails exactly its window
# ------------------------------------------------------------------------------------------------------------------
def test_planted_rows_use_the_contract_fields(planted):
    from bloonsim.live.loop import LATENCY_FIELDS

    for r in planted.rows:
        assert set(r) == set(LATENCY_FIELDS) | set(ROW_ADDITIONS), set(r) ^ (set(LATENCY_FIELDS) | set(ROW_ADDITIONS))
    for a in planted.acts:
        assert tuple(a) == ACT_FIELDS
    for r in planted.rows:
        for e in r["thinks_finished"]:
            assert len(e) == len(B.THINK_FIELDS) == 12


def test_all_windows_pass_on_the_base_log(planted):
    rep = planted.report()
    assert rep.ok, rep.markdown()
    st = {w.id: w.status for w in rep.windows}
    tx = {k: st[k] for k in ("tx_submit_to_input", "tx_burst_10")}  # [W8] few planted actuation rows: ok or n/a
    assert set(tx.values()) <= {"ok", "n/a"}, rep.markdown()
    assert st == {**{w: "ok" for w in WINDOWS}, "frame_age_file": "n/a", **tx}, rep.markdown()
    # the values the windows judged
    assert rep.window("r4_reaction").n == 1 and rep.window("r4_reaction").value == pytest.approx(250.0)
    assert rep.window("r8_13_reaction").value == pytest.approx(300.0)
    assert rep.window("r8_13_sell_upgrade").value == pytest.approx(1200.0)
    assert rep.window("r18_rhs").value == pytest.approx(600.0)
    assert rep.window("r18_fix").n == 1 and rep.window("r18_fix").value == pytest.approx(2000.0)
    assert rep.window("r20_24_cash").n == 1 and rep.window("r20_24_cash").value == 0
    assert rep.window("think_late").n == 40 and rep.window("event_think_late").n == 6  # the cancelled one left out
    assert not any(w.modelled for w in rep.windows), "every effect time from a verified actuation row"
    assert rep.window("frame_age_file").note.startswith("file channel only")


def _overrun_root_wall(p: Planted) -> None:
    for r in p.rows[:4]:  # 4 of 46 rows (> 5 %)
        r["think_ms"] = 2000.0


def _overrun_frame_age_ring(p: Planted) -> None:
    for r in p.rows[:4]:
        r["frame_age_ms"] = 80.0


def _overrun_think_late(p: Planted) -> None:
    for r in p.rows[20:23]:
        r["thinks_finished"][0][5] = 3


def _overrun_event_think_late(p: Planted) -> None:
    p.rows[0]["thinks_finished"][1][5] = 9


def _overrun_r4(p: Planted) -> None:
    for a in p.acts_of(400):
        a["verify_source_t"] += 0.35  # 600 / 650 ms


def _overrun_r8_13(p: Planted) -> None:
    p.acts_of(2000)[0]["verify_source_t"] = 300.6  # the first action at 600 ms; the last stays at 1.2 s


def _overrun_sell_upgrade(p: Planted) -> None:
    p.acts_of(2000)[-1]["verify_source_t"] = 301.8  # the last upgrade at 1.8 s; the first stays at 0.3 s


def _overrun_fix(p: Planted) -> None:
    p.acts_of(3112)[0]["verify_source_t"] = 413.5


def _overrun_rhs(p: Planted) -> None:
    p.acts_of(3000)[0]["verify_source_t"] = 401.4


def _overrun_cash(p: Planted) -> None:
    p.records[-1]["state"]["me"]["cash"] = 500.0  # a 600 $ purchase with 500 $ in round 22


def _overrun_tx_submit(p: Planted) -> None:
    for k in range(25):  # 25 slow inputs of 39 actuation rows (> 5 %): submit -> first input 1.5 s
        a = p.act(1, 1000, "UpgradeTower", f"UpgradeTower(tower_id={k})", False, 100.0 + 0.01 * k, 101.0 + 0.01 * k)
        a["t_first_input"] = a["t_submit"] + 1.5


def _overrun_tx_burst(p: Planted) -> None:
    for k in range(10):  # a 10-send burst: first submit -> last verified 3.0 s
        p.act(2, 1006, "SendBloons", "SendBloons(bloonset='PinkGroup1')", False, 100.6 + 0.01 * k, 103.5)


OVERRUNS = {"root_wall": _overrun_root_wall, "tx_submit_to_input": _overrun_tx_submit,
            "tx_burst_10": _overrun_tx_burst, "frame_age_ring": _overrun_frame_age_ring,
            "think_late": _overrun_think_late, "event_think_late": _overrun_event_think_late,
            "r4_reaction": _overrun_r4, "r8_13_reaction": _overrun_r8_13, "r8_13_sell_upgrade": _overrun_sell_upgrade,
            "r18_fix": _overrun_fix, "r18_rhs": _overrun_rhs, "r20_24_cash": _overrun_cash}


@pytest.mark.parametrize("wid", sorted(OVERRUNS))
def test_a_planted_overrun_fails_exactly_its_window(planted, wid):
    OVERRUNS[wid](planted)
    rep = planted.report()
    assert rep.failed == [wid], rep.markdown()
    assert not rep.ok


def test_frame_age_file_window(planted):
    rep = planted.report(channel="file")
    assert rep.ok and rep.window("frame_age_file").status == "ok" and rep.window("frame_age_ring").status == "n/a"
    for r in planted.rows[:4]:
        r["frame_age_ms"] = 2000.0
    rep = planted.report(channel="file")
    assert rep.failed == ["frame_age_file"], rep.markdown()
    # the same ages on the ring: only the ring window fails
    assert planted.report(channel="ring").failed == ["frame_age_ring"]


def test_every_window_has_a_planted_overrun():
    assert set(OVERRUNS) | {"frame_age_file"} == set(WINDOWS)


def test_worst_decision_ids(planted):
    _overrun_root_wall(planted)
    planted.rows[2]["think_ms"] = 4000.0
    w = planted.report().window("root_wall")
    assert w.worst[0] == ("t1012", 4000.0) and len(w.worst) == 5
    assert {d for d, _ in w.worst[:4]} == {"t1000", "t1006", "t1012", "t1018"}
    _overrun_cash(planted)
    c = planted.report().window("r20_24_cash")
    assert c.worst == [("t4000", 1.0)] and c.value == 1


# ------------------------------------------------------------------------------------------------------------------
# min_n, modelled, older logs, unverified actions
# ------------------------------------------------------------------------------------------------------------------
def test_min_n_gives_n_a(planted):
    planted.rows = planted.rows[30:]  # 16 rows: below root_wall's min_n 20; only 10 periodic thinks left
    rep = planted.report()
    for wid in ("root_wall", "frame_age_ring", "think_late"):
        w = rep.window(wid)
        assert w.status == "n/a" and w.value is None and "min_n" in w.note, (wid, w)
    _overrun_root_wall(planted)
    assert planted.report().window("root_wall").status == "n/a"  # too few samples to judge, not a failure
    assert planted.report().ok


def test_missing_actuation_log_gives_modelled(planted):
    rep = planted.report(actuation=False)
    r4, r8, su = rep.window("r4_reaction"), rep.window("r8_13_reaction"), rep.window("r8_13_sell_upgrade")
    # round 4: no record and no actuation row: the row's send -> first action + 171 ms
    assert r4.modelled and r4.value == pytest.approx(40.0 + 171.0)
    # round 10: the fixture record's emitted reaction (4 sells + 6 upgrades), issued with the first action
    assert r8.modelled and r8.value == pytest.approx(50.0 + 171.0)
    assert su.modelled and su.n == 1 and su.value == pytest.approx(50.0 + 171.0)
    # the fix: send frame t3100 -> fix decision t3112 from the ticks + frame age + issue delay + 171 ms
    fx = rep.window("r18_fix")
    assert fx.modelled and fx.value == pytest.approx(200.0 + 20.0 + 5.0 + 171.0)
    # Red Hot Spikes: the record says nothing about a power on this row (no record joined): not selected
    assert rep.window("r18_rhs").status == "n/a"
    assert "(modelled)" in rep.markdown()


def test_record_power_without_actuation(planted):
    # record chosen after the latency re-record of the B3 fixtures (2026-10-22; was base t11808, farms t12128)
    rec = _rec("react", 3000, 18)  # an emitted UpgradeTower reaction
    rec["choices"]["emitted"][0]["actions"] = ["ActivatePower"]
    rec["status"]["armed"] = "TrackPower_RedHotSpikes"
    planted.records.append(rec)
    w = planted.report(actuation=False).window("r18_rhs")
    assert w.status == "ok" and w.modelled and w.value == pytest.approx(30.0 + 171.0)
    rec["status"]["armed"] = "TowerPower_Boost"
    rec["events"] = []
    assert planted.report(actuation=False).window("r18_rhs").status == "n/a"


def test_dry_run_actuation_rows_are_modelled(planted):
    for a in planted.acts:
        a.update(dry_run=True, t_verified=None, verify_source_t=None, verify_tick=None, ok=None)
    rep = planted.report()
    r4 = rep.window("r4_reaction")
    assert r4.modelled and r4.value == pytest.approx(40.0 + 171.0)
    su = rep.window("r8_13_sell_upgrade")  # the last of 10 submits (1 ms apart) + 171 ms
    assert su.modelled and su.value == pytest.approx(50.0 + 9.0 + 171.0)


def test_logs_before_the_g3_fields(planted):
    """Rows with only the main ``LATENCY_FIELDS`` (no ``round``, ``send_t_source``, ``thinks_finished``): the round
    comes from the record, the effect from ``send_to_action_ms`` + (verify - first submit), the late windows n/a."""
    for r in planted.rows:
        for k in ROW_ADDITIONS:
            r.pop(k)
    rep = planted.report()
    assert rep.window("think_late").status == "n/a" and rep.window("event_think_late").status == "n/a"
    # rows without a record have no round: the round windows see only the joined decisions
    assert rep.window("r4_reaction").status == "n/a"
    su = rep.window("r8_13_sell_upgrade")
    # send -> first issue 50 ms, then the last verify 1.2 s - (issue at 300.05 s) after the first submit
    assert su.status == "ok" and su.value == pytest.approx(50.0 + 1000.0 * (301.2 - 300.05))
    assert rep.window("r20_24_cash").status == "ok"
    assert rep.window("root_wall").status == "ok"


def test_unverified_armed_action_fails(planted):
    a = planted.acts_of(3000)[0]
    a.update(t_verified=None, verify_source_t=None, ok=False, reason="timeout")
    rep = planted.report()
    w = rep.window("r18_rhs")
    assert rep.failed == ["r18_rhs"] and w.unverified == 1 and w.to_json()["value"] == "inf"


def test_held_fix_is_not_an_event_fix(planted):
    held = _rec("held", 3106, 18)  # holds new:Bloonchi $600
    assert any(h["reason"] == "fix" and h["source"] == "new:Bloonchi" for h in held["choices"]["holds"])
    planted.records.insert(1, held)
    planted.row(3106, 18, 410.1, think_ms=10.0, frame_age_ms=20.0)
    planted.rows.sort(key=lambda r: r["tick"])
    for i, r in enumerate(planted.rows, 1):
        for a in planted.acts:
            if a["decision_id"] == r["decision_id"]:
                a["decision"] = i
        r["seq"] = i
    _overrun_fix(planted)
    w = planted.report().window("r18_fix")
    assert w.status == "n/a" and w.n == 0, w


def test_cash_violations_on_the_fixture_records():
    """The pending cost after the act includes the decision's own purchases: the reading of
    ``state.me.pending_cost`` the check relies on (the retired decision player's fixture logs are not judged: their
    ``wait:`` choices were never purchases)."""
    # the farms reaction sells first: its choices are unchecked, not violations
    d = DecisionRecord.from_dict(_rec("farms"))
    assert B._cash_violations(d) == (0, 1)
    # the literal reading (cost > cash - pending_cost) would flag a purchase that fits
    d = DecisionRecord.from_dict(_rec("fix"))
    me, em = d.state["me"], d.choices["emitted"]
    assert em[0]["cost"] > me["cash"] - me["pending_cost"] and B._cash_violations(d) == (0, 0)


def test_records_without_a_latency_row_are_judged(planted):
    extra = _rec("fix", 4100, 23)
    extra["state"]["me"]["cash"] = 100.0
    planted.records.append(extra)
    ms = B.metrics(planted.logs())
    assert sum(1 for m in ms if m.seq is None) == 1
    rep = B.check(ms, channel="ring")
    assert rep.failed == ["r20_24_cash"] and rep.window("r20_24_cash").worst == [("t4100", 1.0)]


# ------------------------------------------------------------------------------------------------------------------
# reading, the report, the CLI
# ------------------------------------------------------------------------------------------------------------------
def test_read_logs_and_check_logs(planted, tmp_path):
    lat, dec, act = planted.write(tmp_path)
    logs = B.read_logs(lat, dec, act)
    assert len(logs.latency) == len(planted.rows) and len(logs.decisions) == len(planted.records)
    assert len(logs.actuation) == len(planted.acts) and logs.header["match"]["map"] == "park"
    ms = B.metrics(logs)
    assert sum(1 for m in ms if m.record is not None) == len(planted.records)
    rep = B.check_logs(lat, dec, act, channel="ring")
    assert rep.ok and rep.map_name == "park" and rep.inputs["joined"] == len(planted.records)
    j = rep.to_json()
    assert json.loads(json.dumps(j)) == j and j["ok"] and [w["id"] for w in j["windows"]] == list(WINDOWS)
    md = rep.markdown()
    assert md.startswith("Live budgets (OK") and all(f"| {w} |" in md for w in WINDOWS)


def test_cli_exit_code(planted, tmp_path, capsys):
    lat, dec, act = planted.write(tmp_path)
    out = tmp_path / "rep.json"
    args = ["check", "--latency", str(lat), "--decisions", str(dec), "--actuation", str(act), "--channel", "ring",
            "--out", str(out)]
    assert B.main(args) == 0
    assert json.loads(out.read_text())["ok"] is True
    assert "| root_wall |" in capsys.readouterr().out
    _overrun_r4(planted)
    d2 = tmp_path / "bad"
    d2.mkdir()
    lat, dec, act = planted.write(d2)
    args = ["check", "--latency", str(lat), "--decisions", str(dec), "--actuation", str(act), "--channel", "ring",
            "--out", str(out)]
    assert B.main(args) == 1
    rep = json.loads(out.read_text())
    assert rep["ok"] is False and rep["failed"] == ["r4_reaction"]
    assert "FAIL: r4_reaction" in capsys.readouterr().out
    # the latency log alone is enough
    assert B.main(["check", "--latency", str(lat)]) in (0, 1)


# ------------------------------------------------------------------------------------------------------------------
# end to end: the loop's own logs on the synthetic trace (lockstep)
# ------------------------------------------------------------------------------------------------------------------
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
SMALL = dict(vuln_forks=6, vuln_plans=6, threat_offset_budget=1.0, kill_finder_forks=6, kill_finder_plans=32,
             vuln_fix_forks=4, threat_start_offsets="0", kill_finder_refine=2, react_stamp_ticks=11)
SENDS = {40: "GreenGroup1", 41: "GreenGroup1", 300: "YellowGroup1", 301: "YellowGroup1", 302: "YellowGroup1"}
TICKS = 540


def _synthetic_match(gd):
    """``test_loop.py``'s headless match (park, round 8, a Bloonchipper and an Apprentice on each side)."""
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    def board(side):
        spots = side_spots(load_book(), "park", side)
        (x, y), (wx, wy) = spots["Bloonchipper"][0], spots["MonkeyApprentice"][0]
        return (TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,)))

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=1500.0, income=300.0, lives=150, towers=board("left")),
                           PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=board("right"))))
    return Match.from_state(build_state(sc, gd), gd)


@pytest.mark.needs_game_data
def test_end_to_end_on_the_synthetic_loop_logs(gd, tmp_path, capsys):
    from bloonsim.decision.declog import FileSink
    from bloonsim.live.feed import ReplayFeed
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.loop import DryRunActuator, LiveLoop, TickClock, make_search_player
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import match_info
    from bloonsim.screen.live import FreshnessLog
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.view import Names
    from bloonsim.trace.writer import TraceWriter

    m = _synthetic_match(gd)
    trace = tmp_path / "synthetic.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    with TraceWriter(trace, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                    "source": "bloonsim"}}, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        for k in range(TICKS):
            if k in SENDS:
                m.submit(1, [SendBloons(SENDS[k])], at_tick=m.state.tick)
            m.step()
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    ctx = LiveContext(gd=gd, config=m.state.config, names=Names(ex.tower_names, ex.power_names, 0, 1), local_slot=0,
                      offset=0, rects=None, path_index_is_route=True)
    clock = TickClock()
    feed = ReplayFeed(snapshots_of(Trace.open(trace).frames()), Importer(ctx), 0, clock=clock,
                      freshness=FreshnessLog(every=0))
    lat, dec = tmp_path / "lat.jsonl", tmp_path / "dec.jsonl.gz"
    sink = FileSink(dec)
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), workers=0, clock=clock, overrides=SMALL,
                            log_sink=sink, match_id="synthetic", seed=7)
    try:
        loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, realtime=False, log_path=str(lat))
        summary = loop.run()
    finally:
        lp.forks.close()
        lp.player.log.close()
    assert summary["errors"] == 0 and summary["event"] >= 1, summary

    out = tmp_path / "budgets.json"
    code = B.main(["check", "--latency", str(lat), "--decisions", str(dec), "--channel", "ring", "--out", str(out)])
    assert code in (0, 1)  # lockstep act times are not judged
    rep = json.loads(out.read_text())
    assert [w["id"] for w in rep["windows"]] == list(WINDOWS)
    assert rep["inputs"]["latency_rows"] == summary["decisions"] and rep["inputs"]["joined"] >= 1
    assert rep["inputs"]["unjoined_records"] == 0 and rep["map"] == "park"
    by = {w["id"]: w for w in rep["windows"]}
    assert by["root_wall"]["n"] == summary["decisions"]
    # round 8, no actuation log: whatever reaction windows apply are modelled
    for wid in ("r8_13_reaction", "r8_13_sell_upgrade"):
        assert by[wid]["n"] == 0 or by[wid]["modelled"], by[wid]
    assert "| root_wall |" in capsys.readouterr().out
