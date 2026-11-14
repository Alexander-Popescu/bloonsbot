"""Did a live send that "failed verification" really go out? The recorded memory feed decides.

    python tools/probe_send_verify.py [SESSION_DIR ...] [--root game_data/live_sessions]
        [--cache game_data/league/smoke/send_verify] [--refresh] [--json OUT] [--list [--list-mismatch]] [--detail]
    python tools/probe_send_verify.py dump SESSION_DIR TICK0 TICK1     # per snapshot: cash, both queues, clicks

For every session under ``--root`` (or the ones named) with ``act.jsonl`` / ``lat.jsonl`` and a recorded trace
(``traces/validation/*.btrace``):

1. **The feed** (cached per session under ``--cache``): the trace's snapshots through the live importer
   (``live.importer.Importer``, the session's own ``LiveContext``, exactly as ``trace.position`` builds it), every
   snapshot. Kept per snapshot: engine tick, the frame's source time (``wall_ns``, CLOCK_UPTIME_RAW), our cash, both
   lives, our sent waves queued on his field; and every own-effect event the importer synthesised (``send_queued``
   by us on his field, ``tower_placed`` / ``tower_upgraded`` / ``tower_sold`` / ``targeting_changed`` /
   ``power_activated`` by us) with the snapshot it first showed in. The uptime -> loop clock offset is fitted from
   the act rows' (``t_frame_source``, ``tick``) pairs (0.0001 s in every session).
2. **The steps** (``act.jsonl`` rows that posted input): kind, target, the click time (``t_last_input``: when the
   in-process click call returned, after its 50 ms hold), the live verdict (``ok`` / the reason) and, for a verified
   one, the event it claimed (``effect.event_tick``).
3. **Ground truth** per step, independent of what the live check claimed: each own wave goes to the send step of its
   set whose click is nearest its snapshot's capture (+ 20 ms), from ``SEND_PRE_S`` before the click to ``ANCHOR_S``
   after; other own events to the step whose inputs span their snapshot. A step with no event: ``not sent`` unless
   our cash fell by its price at one snapshot step at its click with no own event there (``cannot tell``). Checked
   against the cash: the wave's snapshot shows our cash down by exactly the price.
4. **Timing**: the live rule (``screen.actuator.AsyncExecutor`` detached verification over ``live.actuate.MemCheck``)
   took the first unclaimed ``send_queued`` of the set with a tick at or after the plan's frame, in published frames
   captured up to ``verify_bounds["SendBloons"]`` (2.0 s) after the click (+ ``publish_slack``, 2.0 s on
   ``ring>file``). Against it: click -> capture of the snapshot first showing the wave.
5. **Replay of the corrected rule**: ``live.actuate.SendLedger`` (the live class) fed the session in time order
   (each send's cell click, its start estimated ``RULE_PRE_S`` before the recorded return; every snapshot with its
   source time, queue and waves); its verdict against the ground truth, and the transaction Runner
   (``live.transaction.Runner``) over those verdicts: which steps it counts as gone out and which it reports not run.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MAIN = Path("/Users/alex/Documents/Programming Projects/bloonsBot")
DEFAULT_ROOT = MAIN / "game_data" / "live_sessions"
DEFAULT_CACHE = MAIN / "game_data" / "league" / "smoke" / "send_verify"
TPS = 60.0
OWN_KINDS = ("send_queued", "tower_placed", "tower_upgraded", "tower_sold", "targeting_changed", "power_activated")
EVENT_OF = {"SendBloons": "send_queued", "PlaceTower": "tower_placed", "UpgradeTower": "tower_upgraded",
            "SellTower": "tower_sold", "SetTargeting": "targeting_changed", "ActivatePower": "power_activated"}
FEED_VERSION = 2
_KV = re.compile(r"(\w+)=('([^']*)'|[-\d.eE]+|True|False|None)")


# ------------------------------------------------------------------------------------------------------------------
# reading
# ------------------------------------------------------------------------------------------------------------------
def rows_of(path: Path) -> list[dict[str, Any]]:
    out = []
    if not path.is_file():
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def args_of(action: str) -> dict[str, Any]:
    d: dict[str, Any] = {}
    for k, raw, s in _KV.findall(action or ""):
        if raw.startswith("'"):
            d[k] = s
        elif raw in ("True", "False"):
            d[k] = raw == "True"
        elif raw == "None":
            d[k] = None
        else:
            d[k] = float(raw)
    return d


def trace_of(session: Path) -> Path | None:
    hits = sorted((session / "traces" / "validation").glob("*.btrace"))
    hits = [h for h in hits if h.stat().st_size > 1024]
    return hits[-1] if hits else None


# ------------------------------------------------------------------------------------------------------------------
# 1. the feed
# ------------------------------------------------------------------------------------------------------------------
def extract_feed(trace: Path) -> dict[str, Any]:
    """The importer over every snapshot of ``trace`` (module docstring, step 1)."""
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace.dataset import open_context

    t0 = time.perf_counter()
    tc = open_context(str(trace))
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    me = ctx.local_slot if ctx.local_slot in (0, 1) else 0
    opp = 1 - me
    ticks: list[int] = []
    wall: list[float | None] = []
    cash: list[float | None] = []
    lives_me: list[int | None] = []
    lives_opp: list[int | None] = []
    qlen: list[int | None] = []  # our sent waves queued on his field (his frame's queue-0 waves)
    events: list[dict[str, Any]] = []
    for snap in snapshots_of(tc.trace.frames()):
        n0 = len(imp.ms.events.events)
        imp.update(snap)
        fr = snap.frames.get(me)
        fo = snap.frames.get(opp)
        w = (fr.frame or {}).get("wall_ns") if fr is not None else None
        if w is None and fo is not None:
            w = (fo.frame or {}).get("wall_ns")
        i = len(ticks)
        ticks.append(int(imp.tick))
        wall.append(None if not w else float(w) / 1e9)
        cash.append(None if fr is None or fr.player is None else float(fr.player["cash"]))
        lives_me.append(None if fr is None or fr.player is None else int(fr.player["lives"]))
        lives_opp.append(None if fo is None or fo.player is None else int(fo.player["lives"]))
        qlen.append(None if fo is None else sum(1 for w in fo.waves if w["queue"] == 0))
        for e in imp.ms.events.events[n0:]:
            k = str(getattr(e.kind, "value", e.kind))
            if k not in OWN_KINDS or e.player != me:
                continue
            if k == "send_queued" and e.side != opp:
                continue
            d = {kk: v for kk, v in (e.data or {}).items() if isinstance(v, (int, float, str, bool)) or v is None}
            events.append({"kind": k, "tick": int(e.tick), "snap": i, "data": d})
    return {"trace": str(trace), "me": me, "offset": imp.offset, "ticks": ticks, "wall": wall, "cash": cash,
            "lives_me": lives_me, "lives_opp": lives_opp, "qlen": qlen, "events": events, "v": FEED_VERSION,
            "build_s": round(time.perf_counter() - t0, 1)}


def feed_of(session: Path, cache: Path, refresh: bool) -> dict[str, Any] | None:
    tr = trace_of(session)
    if tr is None:
        return None
    f = cache / f"{session.name}.json"
    if f.is_file() and not refresh:
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("trace") == str(tr) and d.get("v") == FEED_VERSION:
            return d
    d = extract_feed(tr)
    cache.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d), encoding="utf-8")
    return d


# ------------------------------------------------------------------------------------------------------------------
# the clock
# ------------------------------------------------------------------------------------------------------------------
class Clock:
    """Snapshot index <-> loop clock: ``wall + off`` (``off`` fitted from the act rows' decision frames)."""

    def __init__(self, feed: dict[str, Any], act: Sequence[dict[str, Any]]) -> None:
        self.ticks = feed["ticks"]
        self.wall = feed["wall"]
        self.by_tick = {t: i for i, t in enumerate(self.ticks)}
        diffs = []
        for r in act:
            t, src = r.get("tick"), r.get("t_frame_source")
            i = self.by_tick.get(int(t)) if t is not None else None
            if i is None or src is None or self.wall[i] is None:
                continue
            diffs.append(float(src) - float(self.wall[i]))
        diffs.sort()
        self.off = diffs[len(diffs) // 2] if diffs else None
        self.spread = (diffs[int(0.1 * len(diffs))], diffs[int(0.9 * len(diffs))]) if diffs else None
        self.t = [None if w is None or self.off is None else w + self.off for w in self.wall]

    def index_at(self, t: float) -> int | None:
        """The first snapshot captured at or after loop time ``t``."""
        lo, hi = 0, len(self.t)
        while lo < hi:
            mid = (lo + hi) // 2
            v = self.t[mid]
            if v is None or v < t:
                lo = mid + 1
            else:
                hi = mid
        return lo if lo < len(self.t) else None


# ------------------------------------------------------------------------------------------------------------------
# 2-3. steps and ground truth
# ------------------------------------------------------------------------------------------------------------------
def steps_of(act: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in act:
        k = str(r.get("kind"))
        if k not in EVENT_OF or r.get("t_first_input") is None:
            continue
        a = args_of(str(r.get("action", "")))
        click = r.get("t_last_input") if r.get("t_last_input") is not None else r.get("t_first_input")
        price = None
        for ev in r.get("evidence") or ():
            if isinstance(ev, dict) and ev.get("cost") is not None:
                price = float(ev["cost"])
        eff = r.get("effect") or {}
        if price is None and eff.get("price") is not None:
            price = float(eff["price"])
        out.append({"seq": r.get("seq"), "kind": k, "args": a, "click": float(click),
                    "first": float(r["t_first_input"]), "ok": bool(r.get("ok")),
                    "reason": str(r.get("reason") or ""), "event_tick": eff.get("event_tick"), "price": price,
                    "t_verified": r.get("t_verified"), "verify_source_t": r.get("verify_source_t"),
                    "decision": r.get("decision"), "tick": r.get("tick")})
    out.sort(key=lambda s: s["click"])
    return out


def matches(step: dict[str, Any], ev: dict[str, Any]) -> bool:
    k, a, d = step["kind"], step["args"], ev["data"]
    if ev["kind"] != EVENT_OF[k]:
        return False
    if k == "SendBloons":
        return d.get("bloonset") == a.get("bloonset")
    if k == "PlaceTower":
        return d.get("type") == a.get("tower") and d.get("x") is not None and \
            math.hypot(float(d["x"]) - float(a.get("x", 0)), float(d["y"]) - float(a.get("y", 0))) <= 12.0
    if k in ("UpgradeTower", "SellTower", "SetTargeting"):
        if int(d.get("tower_id", -1)) != int(a.get("tower_id", -2)):
            return False
        if k == "UpgradeTower":
            return int(d.get("path", -1)) == int(a.get("path", -2))
        if k == "SetTargeting":
            return d.get("mode") == a.get("mode")
        return True
    if k == "ActivatePower":
        return d.get("power") == a.get("power")
    return False


def ground_truth(steps: list[dict[str, Any]], feed: dict[str, Any], clock: Clock) -> dict[str, Any]:
    """Click-anchored, independent of what the live check claimed: every own event goes to the step of its kind /
    target whose inputs span its snapshot (first input - 1 snapshot .. last input + ``ANCHOR_S``), the closest
    preceding one; a step with no event: ``not sent`` unless our cash fell by its price at one snapshot step in
    its input span (+3 snapshots) with no other own event there (``cannot tell (paid, no wave seen)``)."""
    evs = feed["events"]
    taken: dict[int, int] = {}  # event index -> step index
    k_anchor = int(round(ANCHOR_S * TPS))
    for s in steps:
        s["ci"] = clock.index_at(s["click"])
        s["i0"] = clock.index_at(s["first"])
        s["click_tick"] = feed["ticks"][s["ci"]] if s["ci"] is not None else None
        s["truth"] = None
        s["ev"] = None
    ev_snaps = {e["snap"] for e in evs}
    for i, e in enumerate(evs):
        c = clock.t[e["snap"]]
        if c is None:
            continue
        if e["kind"] == "send_queued":
            # a send acts at the cell click's mouse-down, its call returns ~50 ms later (the hold): the wave shows
            # from ~60 ms before the recorded click on; the step whose click is nearest to the wave's capture + 20 ms
            cand = [(j, s) for j, s in enumerate(steps) if s["ev"] is None and s["ci"] is not None
                    and matches(s, e) and s["click"] - SEND_PRE_S <= c <= s["click"] + ANCHOR_S]
            if not cand:
                continue
            j, s = min(cand, key=lambda x: abs(c + 0.02 - x[1]["click"]))
        else:
            cand = [(j, s) for j, s in enumerate(steps) if s["ev"] is None and s["ci"] is not None and matches(s, e)
                    and s["i0"] - 1 <= e["snap"] <= s["ci"] + k_anchor]
            if not cand:
                continue
            before = [x for x in cand if x[1]["i0"] <= e["snap"]]
            j, s = max(before, key=lambda x: x[1]["i0"]) if before else min(cand, key=lambda x: x[1]["i0"])
        taken[i] = j
        s["ev"] = i
    for s in steps:
        if s["ci"] is None:
            s["truth"] = "cannot tell (click outside the trace)"
            continue
        if s["ev"] is not None:
            s["truth"] = "sent"
            e = evs[s["ev"]]
            s["ev_tick"] = e["tick"]
            ts = clock.t[e["snap"]]
            s["delay_s"] = None if ts is None else ts - s["click"]
            s["delay_ticks"] = int(feed["ticks"][e["snap"]]) - int(s["click_tick"])
            s["ev_data"] = e["data"]
            if s["kind"] == "SendBloons" and s["price"] and e["snap"] > 0:
                a, b = feed["cash"][e["snap"] - 1], feed["cash"][e["snap"]]
                s["cash_paid"] = a is not None and b is not None and abs((a - b) - float(s["price"])) <= 0.5
            continue
        s["truth"] = "not sent"
        s["qlen"] = feed["qlen"][max(0, s["i0"] - 1)] if feed.get("qlen") else None
        c = feed["cash"][s["i0"] - 1] if s["i0"] else None
        s["cash_at_click"] = c
        if s["kind"] == "SendBloons" and s["price"]:
            s["short"] = c is not None and c < float(s["price"])
            drop = cash_drop(feed, s["i0"], s["ci"], float(s["price"]), ev_snaps)
            s["cash_drop"] = drop
            if drop is not None:
                s["truth"] = "cannot tell (paid, no wave seen)"
    unexplained = [e for i, e in enumerate(evs) if i not in taken and e["kind"] == "send_queued"]
    return {"unexplained": unexplained}


#: an own event is a step's effect when it shows at most this long after the step's last input (s)
ANCHOR_S = 2.0
#: the recorded click time (``t_last_input``) is when the in-process click call returned: after its 50 ms hold and
#: the game's acknowledgement; the click acted at its mouse-down. The truth and the replay take the click's start as
#: this much earlier (the live gate notes the start itself)
SEND_PRE_S = 0.08
#: the replay's estimate of the click's start from the recorded return (the hold 50 ms + about one frame)
RULE_PRE_S = 0.06
#: the replay's feed batches (snapshots per published frame: the live loop saw about 1.2 frames a second)
RULE_BATCH = 48


def cash_drop(feed: dict[str, Any], i0: int, i1: int, price: float, ev_snaps: set[int]) -> int | None:
    """The snapshot index in ``i0 - 1 .. i1 + 3`` where our cash fell by ``price`` (+-0.5) at one step, with no own
    event in that snapshot (a purchase of ours that explains it), else None."""
    cash = feed["cash"]
    for i in range(max(1, i0 - 1), min(len(cash) - 1, i1 + 3) + 1):
        a, b = cash[i - 1], cash[i]
        if a is None or b is None or i in ev_snaps:
            continue
        if abs((a - b) - price) <= 0.5:
            return i
    return None


# ------------------------------------------------------------------------------------------------------------------
# 5. the corrected rule, replayed
# ------------------------------------------------------------------------------------------------------------------
def replay_rule(steps: list[dict[str, Any]], feed: dict[str, Any], clock: Clock) -> None:
    """The corrected live rule offline: ``live.actuate.SendLedger`` (the class the live actuator uses) fed the
    recorded session in time order: each send step's first and last input (``t_first_input`` / ``t_last_input``,
    as the input gate notes them) and every recorded snapshot (its source time, our sends queued on his field, our
    ``send_queued`` events it first shows). Each send step gets ``rule`` = "sent" / "not sent" / "open" and
    ``rule_queued`` (the queue its first input met)."""
    import collections
    from types import SimpleNamespace as NS

    from bloonsim.live.actuate import MemCheck, ScreenActuator, SendLedger

    sends = [s for s in steps if s["kind"] == "SendBloons" and s.get("ci") is not None]
    led = SendLedger(keep_s=1e12)  # every order kept to the end (the live one forgets after 2 minutes)
    me = int(feed["me"])
    by_snap: dict[int, list[Any]] = {}
    for e in feed["events"]:
        if e["kind"] == "send_queued":
            by_snap.setdefault(e["snap"], []).append(NS(kind="send_queued", tick=e["tick"], player=me, side=1 - me,
                                                        data=dict(e["data"])))
    qlen = feed.get("qlen") or [None] * len(feed["ticks"])
    # the live path: the feed imports the snapshots in batches (the loop saw ~1.2 frames a second on the file
    # channel), logs each one (``feed.snap_log``) and the actuator hands the batch's new events and the log to the
    # ledger (``ScreenActuator._feed_ledger``, called here on a stand-in actuator) when the batch arrives (its newest
    # capture + 50 ms); the input gate notes each cell click when its call returns (``t_last_input``), its start
    # ``RULE_PRE_S`` earlier (the live gate notes the start itself)
    fake = NS(feed=NS(snap_log=collections.deque(maxlen=1200), speed=1.0), send_ledger=led, _ledger_tick=None)
    timeline: list[tuple[float, int, Any]] = []
    for s in sends:
        timeline.append((s["click"], 0, (int(s["seq"]), str(s["args"].get("bloonset")), s["click"] - RULE_PRE_S,
                                         s["click"])))
    batch: list[int] = []
    for i, ti in enumerate(clock.t):
        if ti is None:
            continue
        batch.append(i)
        if len(batch) >= RULE_BATCH:
            timeline.append((ti + 0.05, 1, list(batch)))
            batch = []
    if batch:
        timeline.append((clock.t[batch[-1]] + 0.05, 1, list(batch)))
    timeline.sort(key=lambda x: (x[0], x[1]))
    for _t, kind, what in timeline:
        if kind == 0:
            led.input(*what)
            continue
        new = []
        for i in what:
            fake.feed.snap_log.append((int(feed["ticks"][i]), float(clock.t[i]), qlen[i]))
            new += by_snap.get(i, [])
        last = what[-1]
        stamped = NS(observation=NS(tick=int(feed["ticks"][last]), player=me), t_capture_start=float(clock.t[last]))
        ScreenActuator._feed_ledger(fake, stamped, new)
    est = NS(observation=NS(tick=int(feed["ticks"][-1])), events=None)
    for s in sends:
        chk = MemCheck("send", "replay", 0, ledger=led, key=int(s["seq"]))
        v = led.verdict(int(s["seq"]))
        s["rule"] = "sent" if chk(est) else ("open" if v is None else v[0])
        o = led.order(int(s["seq"]))
        s["rule_queued"] = None if o is None else o.queued
        s["rule_delay_s"] = None if v is None or v[0] != "sent" else v[2] - s["click"]


def queue_wait_replay(steps: list[dict[str, Any]], feed: dict[str, Any], clock: Clock) -> dict[str, Any]:
    """[send-queue] The Runner's wait for room over the recorded queue: per decision, its recorded send steps as
    one transaction (``transaction_of``, base = the decision tick), frames every 6 ticks from the decision tick
    whose ``opponent_board.incoming_sends`` holds the recorded queue of our sends on his field at that tick; the
    enactor lands every submitted send at once (its own wave is not added: the recorded queue already holds the
    recorded sends). Per step: submitted (at which tick, the recorded queue there) or not run, and the reason."""
    from types import SimpleNamespace as NS

    from bloonsim.live.enact import ActionResult, Ticket
    from bloonsim.live.transaction import (SEND_QUEUE_FULL_REASON, SEND_QUEUE_LIMIT, SEND_RESULT_GRACE_TICKS,
                                           Runner, transaction_of)
    from bloonsim.match.actions import SendBloons

    qlen = feed.get("qlen") or []
    ticks = feed["ticks"]
    idx = {t: i for i, t in enumerate(ticks)}

    def q_at(t: int) -> int | None:
        i = idx.get(int(t))
        if i is None:
            j = next((k for k in range(int(t), int(t) - 30, -1) if k in idx), None)
            i = None if j is None else idx[j]
        return None if i is None else qlen[i]

    class _E:
        def __init__(self) -> None:
            self.done: list[ActionResult] = []
            self.subs: list[tuple[Any, int, int | None]] = []
            self.n = 0
            self.tick = 0

        def submit(self, action, *, tick, obs=None, decision=0, early=False, gap_s=None):
            self.n += 1
            t = Ticket(id=self.n, action=action, tick=int(tick), t_submit=0.0, decision=int(decision))
            self.subs.append((action, int(tick), q_at(int(tick))))
            self.done.append(ActionResult(ticket=t, action=action, status="ok", reason="", t_submit=0.0,
                                          t_input=0.0))
            return t

        def poll(self):
            out, self.done = self.done, []
            return out

    sends = [s for s in steps if s["kind"] == "SendBloons" and s.get("ci") is not None and s.get("tick") is not None]
    by_dec: dict[Any, list[dict[str, Any]]] = {}
    for s in sends:
        by_dec.setdefault((s["decision"], s["tick"]), []).append(s)
    out: dict[str, Any] = {"full_clicks": 0, "full_clicks_failed_live": 0, "full_room": 0, "full_room_wait_ticks": [], "full_not_run": 0,
                           "full_other": 0, "submits": 0, "submits_into_full": 0, "steps_not_run_queue": 0}
    for n, ((dec, dtick), ss) in enumerate(sorted(by_dec.items(), key=lambda x: min(s["click"] for s in x[1]))):
        ss = sorted(ss, key=lambda s: s["click"])
        acts = [SendBloons(str(s["args"].get("bloonset")), bool(s["args"].get("camo")),
                           bool(s["args"].get("regrow"))) for s in ss]
        tx = transaction_of(acts, int(dtick), n + 1)
        e = _E()
        tnow = [0.0]
        r = Runner(e, lambda: tnow[0], window=2)
        end = int(dtick) + max(st.deadline_ticks for st in tx.steps) + SEND_RESULT_GRACE_TICKS + 12

        def frame(t: int) -> Any:
            q = q_at(t)
            return NS(tick=int(t), opponent_board=NS(incoming_sends=None if q is None else (None,) * int(q)))

        r.start(tx, frame(int(dtick)))
        t = int(dtick)
        while r.busy() and t <= end:
            t += 6
            tnow[0] = (t - int(dtick)) / 60.0
            r.on_frame(frame(t))
        res = {x.index: x for x in r.history()[tx.id]}
        sub_tick = {id(a): (tk, q) for a, tk, q in e.subs}
        out["submits"] += len(e.subs)
        out["submits_into_full"] += sum(1 for _a, _tk, q in e.subs if q is not None and q >= SEND_QUEUE_LIMIT)
        for i, s in enumerate(ss):
            x = res.get(i)
            nr = x is not None and not x.sent and SEND_QUEUE_FULL_REASON in x.reason
            out["steps_not_run_queue"] += int(nr)
            if not (s["truth"] == "not sent" and (s.get("qlen") or 0) >= SEND_QUEUE_LIMIT):
                continue
            out["full_clicks"] += 1
            out["full_clicks_failed_live"] += int(not s["ok"])
            if id(acts[i]) in sub_tick:
                out["full_room"] += 1
                out["full_room_wait_ticks"].append(sub_tick[id(acts[i])][0] - int(s["click_tick"]))
            elif nr:
                out["full_not_run"] += 1
            else:
                out["full_other"] += 1
    return out


def runner_check(steps: list[dict[str, Any]]) -> dict[str, int]:
    """The transaction Runner (``live.transaction.Runner``) over the replayed verdicts: one transaction per decision
    of the recorded send steps, an enactor that answers each step ``ok`` when the corrected rule verified it, else
    ``failed`` (verify failed). Counts the steps the Runner counts as gone out (``StepResult.sent``) and the ones it
    reports not run (``on_partial`` / ``on_unsent``), against the ground truth."""
    from types import SimpleNamespace as NS

    from bloonsim.live.enact import ActionResult, Ticket
    from bloonsim.live.transaction import Runner, transaction_of
    from bloonsim.match.actions import SendBloons

    class _E:
        def __init__(self) -> None:
            self.sub: list[Ticket] = []
            self.done: list[ActionResult] = []

        def submit(self, action, *, tick, obs=None, decision=0, early=False, gap_s=None):
            t = Ticket(id=len(self.sub) + 1, action=action, tick=int(tick), t_submit=0.0, decision=int(decision))
            self.sub.append(t)
            st = "ok" if verdict.get(id(action)) == "sent" else "failed"
            self.done.append(ActionResult(ticket=t, action=action, status=st, reason="" if st == "ok" else
                                          "verify failed: send_queued", t_submit=0.0, t_input=0.0))
            return t

        def poll(self):
            out, self.done = self.done, []
            return out

    sends = [s for s in steps if s["kind"] == "SendBloons" and s.get("rule") is not None]
    by_dec: dict[Any, list[dict[str, Any]]] = {}
    for s in sends:
        by_dec.setdefault(s["decision"], []).append(s)
    out = {"steps": 0, "counted_sent": 0, "counted_sent_truth_not": 0, "reported_not_run": 0,
           "reported_not_run_truth_sent": 0, "neither": 0}
    for n, (dec, ss) in enumerate(sorted(by_dec.items(), key=lambda x: min(s["click"] for s in x[1]))):
        clock = [1e6]
        e = _E()
        reported: list[int] = []
        r = Runner(e, lambda: clock[0], window=1,
                   on_partial=lambda tx, why, idx: reported.extend(idx),
                   on_unsent=lambda tx, why: reported.extend(range(len(tx.steps))))
        acts = [SendBloons(str(s["args"].get("bloonset")), bool(s["args"].get("camo")),
                           bool(s["args"].get("regrow"))) for s in ss]
        verdict = {id(a): s["rule"] for a, s in zip(acts, ss)}
        tx = transaction_of(acts, 100, n + 1)
        r.start(tx, NS(tick=100))
        for _ in range(4 * len(acts) + 4):  # the clock runs (every step's offset comes), the tick stays (no deadline)
            clock[0] += 1.0
            r.on_frame(NS(tick=100))
        res = {x.index: x for x in r.history()[tx.id]}
        for i, s in enumerate(ss):
            out["steps"] += 1
            sent = i in res and res[i].sent
            out["counted_sent"] += int(sent)
            out["counted_sent_truth_not"] += int(sent and s["truth"] != "sent")
            out["reported_not_run"] += int(i in reported)
            out["reported_not_run_truth_sent"] += int(i in reported and s["truth"] == "sent")
            out["neither"] += int(not sent and i not in reported)
    return out


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------
def q(xs: Iterable[float], p: float) -> float | None:
    v = sorted(float(x) for x in xs if x is not None)
    if not v:
        return None
    return v[min(len(v) - 1, max(0, int(math.ceil(p * len(v))) - 1))]


def dist(xs: Iterable[float]) -> str:
    v = [float(x) for x in xs if x is not None]
    if not v:
        return "n 0"
    return f"n {len(v)} p50 {q(v, .5):.2f} p90 {q(v, .9):.2f} max {max(v):.2f}"


def analyse(session: Path, cache: Path, refresh: bool, rule: bool) -> dict[str, Any] | None:
    act = rows_of(session / "act.jsonl")
    if not act or not (session / "lat.jsonl").is_file():
        return None
    feed = feed_of(session, cache, refresh)
    if feed is None:
        return {"session": session.name, "skipped": "no recorded trace"}
    clock = Clock(feed, act)
    if clock.off is None:
        return {"session": session.name, "skipped": "no act row on a recorded tick (clock unfitted)"}
    steps = steps_of(act)
    gt = ground_truth(steps, feed, clock)
    if rule:
        replay_rule(steps, feed, clock)
    out: dict[str, Any] = {"session": session.name, "clock_off": clock.off, "clock_spread": clock.spread,
                           "build_s": feed.get("build_s"), "kinds": {}, "unexplained_sends": len(gt["unexplained"]),
                           "unexplained": [(e["tick"], e["data"].get("bloonset")) for e in gt["unexplained"]][:20],
                           "steps": steps}
    for k in EVENT_OF:
        ss = [s for s in steps if s["kind"] == k]
        if not ss:
            continue
        fail = [s for s in ss if not s["ok"]]
        vf = [s for s in fail if s["reason"].startswith("verify failed")]
        row = {"steps": len(ss), "ok": len(ss) - len(fail), "failed": len(fail), "verify_failed": len(vf),
               "fail_reasons": sorted({s["reason"][:60] for s in fail}),
               "failed_sent": sum(1 for s in fail if s["truth"] == "sent"),
               "failed_not_sent": sum(1 for s in fail if s["truth"] == "not sent"),
               "failed_cannot_tell": sum(1 for s in fail if str(s["truth"]).startswith("cannot tell")),
               "vf_sent": sum(1 for s in vf if s["truth"] == "sent"),
               "vf_not_sent": sum(1 for s in vf if s["truth"] == "not sent"),
               "vf_cannot_tell": sum(1 for s in vf if str(s["truth"]).startswith("cannot tell")),
               "vf_not_sent_full": sum(1 for s in vf if s["truth"] == "not sent" and (s.get("qlen") or 0) >= 5),
               "other_failed": sorted(s["reason"][:50] for s in fail if s not in vf),
               "ok_no_event": sum(1 for s in ss if s["ok"] and s["truth"] != "sent"),
               "ok_claimed_other": sum(1 for s in ss if s["ok"] and s["truth"] == "sent" and s["kind"] == "SendBloons"
                                       and s["event_tick"] is not None
                                       and int(s["event_tick"]) != int(s.get("ev_tick", -1))),
               "not_sent_qlen": [s.get("qlen") for s in ss if s["truth"] == "not sent"],
               "not_sent_short": sum(1 for s in ss if s["truth"] == "not sent" and s.get("short")),
               "delay_ticks": [s.get("delay_ticks") for s in ss if s.get("delay_ticks") is not None],
               "delay_ok_s": [s.get("delay_s") for s in ss if s["ok"] and s.get("delay_s") is not None],
               "delay_failed_sent_s": [s.get("delay_s") for s in fail if s["truth"] == "sent"],
               "live_verify_s": [float(s["verify_source_t"]) - s["click"] for s in ss
                                 if s["ok"] and s.get("verify_source_t") is not None],
               "live_deliver_s": [float(s["t_verified"]) - float(s["verify_source_t"]) for s in ss
                                  if s["ok"] and s.get("t_verified") is not None
                                  and s.get("verify_source_t") is not None],
               "failed_detail": [{"seq": s["seq"], "set": s["args"].get("bloonset") or s["args"].get("tower")
                                  or s["args"].get("tower_id") or s["args"].get("power"),
                                  "click_tick": s["click_tick"], "truth": s["truth"],
                                  "delay_s": None if s.get("delay_s") is None else round(s["delay_s"], 3),
                                  "delay_ticks": s.get("delay_ticks"), "reason": s["reason"][:50],
                                  "cash_drop_at": s.get("cash_drop"), "qlen": s.get("qlen"),
                                  "short": s.get("short"),
                                  "rule": s.get("rule")} for s in fail + [s for s in ss if s["ok"]
                                                                          and s["truth"] != "sent"]]}
        sent_ev = [s for s in ss if s["truth"] == "sent" and "cash_paid" in s]
        row["cash_agrees"] = [sum(1 for s in sent_ev if s["cash_paid"]), len(sent_ev)]
        if rule and k == "SendBloons":
            rs = [s for s in ss if s.get("rule") is not None and not str(s["truth"]).startswith("cannot tell")]
            row["rule"] = {
                "steps": len(rs),
                "new_correct": sum(1 for s in rs if (s["rule"] == "sent") == (s["truth"] == "sent")),
                "new_sent_but_truth_not": sum(1 for s in rs if s["rule"] == "sent" and s["truth"] != "sent"),
                "new_not_but_truth_sent": sum(1 for s in rs if s["rule"] != "sent" and s["truth"] == "sent"),
                "new_open": sum(1 for s in rs if s["rule"] == "open"),
                "new_queue_full": sum(1 for s in rs if s["rule"] == "not sent" and (s.get("rule_queued") or 0) >= 5),
                "new_not_sent": sum(1 for s in rs if s["rule"] == "not sent"),
                "old_correct": sum(1 for s in rs if bool(s["ok"]) == (s["truth"] == "sent")),
                "old_ok_not_sent": sum(1 for s in rs if s["ok"] and s["truth"] != "sent"),
                "old_failed_sent": sum(1 for s in rs if not s["ok"] and s["truth"] == "sent"),
                "new_delay_s": [s["rule_delay_s"] for s in rs if s.get("rule_delay_s") is not None],
            }
            row["runner"] = runner_check(steps)
            row["queue_wait"] = queue_wait_replay(steps, feed, clock)
        out["kinds"][k] = row
    return out


def dump(session: Path, t0: int, t1: int, cache: Path) -> None:
    """Per snapshot of engine ticks ``t0..t1``: our cash (and its change), both slots' sent-wave queues (queue 0: id,
    bloon, count, camo / regen), the round record's ``n_sent``, the act rows clicked there and the own events."""
    from bloonsim.live.importer import _BLOON_BY_FLAG, LiveContext, snapshots_of
    from bloonsim.trace.dataset import open_context

    tr = trace_of(session)
    feed = feed_of(session, cache, False)
    act = rows_of(session / "act.jsonl")
    clock = Clock(feed, act)
    off = int(feed["offset"])
    me = int(feed["me"])
    clicks: dict[int, list[str]] = {}
    for s in steps_of(act):
        i = clock.index_at(s["click"])
        if i is not None:
            clicks.setdefault(feed["ticks"][i], []).append(
                f"click seq {s['seq']} {s['kind']} {s['args']} ok={s['ok']}")
    evs: dict[int, list[str]] = {}
    for e in feed["events"]:
        evs.setdefault(feed["ticks"][e["snap"]], []).append(f"event {e['kind']} t{e['tick']} {e['data']}")
    tc = open_context(str(tr))
    LiveContext.from_trace_context(tc)
    prev_cash = None
    for snap in snapshots_of(tc.trace.frames()):
        et = int(snap.tick) - off + 1
        if et < t0:
            continue
        if et > t1:
            break
        parts = [f"t{et}"]
        for s in (me, 1 - me):
            fr = snap.frames.get(s)
            if fr is None:
                continue
            if s == me and fr.player is not None:
                c = float(fr.player["cash"])
                parts.append(f"cash {c:.1f}" + ("" if prev_cash is None or abs(c - prev_cash) < 1e-6
                                                 else f" ({c - prev_cash:+.1f})"))
                prev_cash = c
            q0 = [w for w in fr.waves if w["queue"] == 0]
            ws = ",".join(f"{w['id']}:{_BLOON_BY_FLAG.get(int(w['bloon_type']), '?')}x{w['count']}"
                          f"{'c' if w['camo'] else ''}{'r' if w['regen'] else ''}" for w in q0)
            parts.append(f"slot{s} q[{ws}]" + (f" n_sent {fr.round.get('n_sent')}" if fr.round else ""))
        for x in clicks.get(et, []) + evs.get(et, []):
            parts.append(x)
        print(" | ".join(parts))


def live_replay(session: Path, max_ticks: int, out_dir: Path) -> int:
    """The live loop's own replay mode (``python -m bloonsim.live.run replay``: ``LiveLoop`` + ``MemoryEnactor`` +
    the dry-run ``ScreenActuator`` with its input gate, the ``ReplayFeed``'s snapshot log, the ``SendLedger``, the
    transaction ``Runner``; lockstep ``--fast``, the synthetic layout) on the session's trace, then what its
    actuation rows and summary show of the send path."""
    from bloonsim.live import actuate as A
    from bloonsim.live import run as R
    from bloonsim.live import transaction as T

    tr = trace_of(session)
    out_dir.mkdir(parents=True, exist_ok=True)
    act_log, summ = out_dir / f"{session.name}_act.jsonl", out_dir / f"{session.name}_summary.json"
    # observation only: the ledger and Runner instances the run builds are kept to read afterwards
    seen: dict[str, list[Any]] = {"ledger": [], "runner": []}
    l_init, r_init = A.SendLedger.__init__, T.Runner.__init__

    def l_hook(self: Any, *a: Any, **k: Any) -> None:
        l_init(self, *a, **{**k, "keep_s": 1e12})  # every order kept to the end, to be read afterwards
        seen["ledger"].append(self)

    def r_hook(self: Any, *a: Any, **k: Any) -> None:
        r_init(self, *a, **k)
        seen["runner"].append(self)

    A.SendLedger.__init__, T.Runner.__init__ = l_hook, r_hook  # type: ignore[method-assign]
    try:
        rc = R.main(["replay", str(tr), "--calib", "synthetic", "--fast", "--workers", "0", "--max-ticks",
                     str(int(max_ticks)), "--actuation-log", str(act_log), "--summary", str(summ)],
                    out=lambda s: None)
    finally:
        A.SendLedger.__init__, T.Runner.__init__ = l_init, r_init  # type: ignore[method-assign]
    for led in seen["ledger"]:
        vs: dict[str, int] = {}
        qs: dict[Any, int] = {}
        keys = list(led._orders)
        for k in keys:
            v = led.verdict(k)
            name = "open" if v is None else v[0]
            vs[name] = vs.get(name, 0) + 1
            if name == "not sent":
                qs[v[1]] = qs.get(v[1], 0) + 1
        print(f"  ledger: orders noted by the gate {len(keys)}; verdicts now {vs}; not-sent queue {qs}; snapshots "
              f"{len(led._queue)} (newest {led.newest:.2f}); waves no order took {led.unexplained}")
    for run in seen["runner"]:
        waits = [n for n in run.notes if "tx: wait" in n]
        full = [n for n in run.notes if "send queue full:" in n]
        print(f"  runner: submitted {run.submitted}; queue waits {len(waits)} {waits[:2]}; not run 'send queue full'"
              f" {len(full)}; unsent {len(run.unsent)}; partly {len(run.partial)}")
    rows = rows_of(act_log)
    sends = [r for r in rows if r.get("kind") == "SendBloons"]
    verdicts: dict[str, int] = {}
    for r in sends:
        verdicts[str(r.get("send_verdict"))] = verdicts.get(str(r.get("send_verdict")), 0) + 1
    errors = sorted({str(r.get("reason"))[:80] for r in rows if str(r.get("reason") or "").startswith("error")})
    reasons: dict[str, int] = {}
    for r in sends:
        k = str(r.get("reason") or "ok")[:60]
        reasons[k] = reasons.get(k, 0) + 1
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.is_file() else {}
    loop = s.get("loop") or {}
    notes = [n for n in ((loop.get("enact") or {}).get("first_notes") or []) if "wait" in n or "send queue" in n]
    print(f"live replay {session.name}: rc {rc}; ticks {loop.get('ticks')}; loop errors {loop.get('errors')}; "
          f"actuation rows {len(rows)}, sends {len(sends)}, send_verdict {verdicts}; send reasons {reasons}; "
          f"error rows {errors}; transactions {loop.get('transactions')}; queue-wait notes {notes[:3]}")
    return rc


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "live":
        return live_replay(Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 6000,
                           DEFAULT_CACHE / "live_replay")
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "dump":
        _, _, sess, t0, t1 = sys.argv[:5]
        dump(Path(sess), int(t0), int(t1), DEFAULT_CACHE)
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sessions", nargs="*", help="session directories (default: every one under --root)")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    ap.add_argument("--refresh", action="store_true", help="re-import the traces (ignore the cache)")
    ap.add_argument("--no-rule", action="store_true", help="skip the replay of the corrected rule")
    ap.add_argument("--json", default=None, help="also write the per-session results here")
    ap.add_argument("--list", action="store_true", help="list every send step")
    ap.add_argument("--list-mismatch", action="store_true", help="with --list: only the steps a verdict gets wrong")
    ap.add_argument("--detail", action="store_true", help="every kind's timing and every failed / false row")
    a = ap.parse_args(argv)
    rule = not a.no_rule
    root = Path(a.root)
    sessions = [Path(s) for s in a.sessions] or sorted(p for p in root.iterdir() if p.is_dir())
    results = []
    pool: dict[str, list[Any]] = {}
    print("session | send steps | live verify failed: really sent / not sent / cannot tell | live verified but not "
          "sent | not sent: queue full | new rule correct (old) | new: sent-but-not / not-but-sent / open | "
          "other kinds failed (sent / not)")
    for s in sessions:
        r = analyse(s, Path(a.cache), a.refresh, rule)
        if r is None:
            continue
        results.append(r)
        if r.get("skipped"):
            print(f"{r['session']} | skipped: {r['skipped']}")
            continue
        sb = r["kinds"].get("SendBloons")
        others = [(k, row) for k, row in r["kinds"].items() if k != "SendBloons" and row["failed"]]
        oth = "; ".join(f"{k} {row['failed']} ({row['failed_sent']} / {row['failed_not_sent']}) "
                        f"{'/'.join(row['fail_reasons'])[:40]}" for k, row in others) or "-"
        if sb is None:
            print(f"{r['session']} | 0 | - | - | - | - | - | {oth}")
            continue
        ru = sb.get("rule") or {}
        nq = sum(1 for x in sb["not_sent_qlen"] if x is not None and x >= 5)
        print(f"{r['session']} | {sb['steps']} | {sb['verify_failed']}: {sb['vf_sent']} / {sb['vf_not_sent']}"
              f" ({sb['vf_not_sent_full']} queue full) / {sb['vf_cannot_tell']} | {sb['ok_no_event']} | "
              f"{nq} of {len(sb['not_sent_qlen'])} | "
              f"{ru.get('new_correct')}/{ru.get('steps')} ({ru.get('old_correct')}) | "
              f"{ru.get('new_sent_but_truth_not')} / {ru.get('new_not_but_truth_sent')} / {ru.get('new_open')} | {oth}")
        for key in ("steps", "verify_failed", "failed_sent", "failed_not_sent", "failed_cannot_tell", "ok_no_event",
                    "ok_claimed_other", "vf_sent", "vf_not_sent", "vf_cannot_tell", "vf_not_sent_full"):
            pool.setdefault(key, []).append(sb[key])
        pool.setdefault("other_failed", []).extend(sb["other_failed"])
        pool.setdefault("delay_ticks", []).extend(sb["delay_ticks"])
        pool.setdefault("delay_s", []).extend(sb["delay_ok_s"] + sb["delay_failed_sent_s"])
        pool.setdefault("live_verify_s", []).extend(sb["live_verify_s"])
        pool.setdefault("live_deliver_s", []).extend(sb["live_deliver_s"])
        pool.setdefault("not_sent_qlen", []).extend(sb["not_sent_qlen"])
        pool.setdefault("not_sent_short", []).append(sb["not_sent_short"])
        pool.setdefault("cash", []).append(sb["cash_agrees"])
        for key in ("steps", "new_correct", "old_correct", "new_sent_but_truth_not", "new_not_but_truth_sent",
                    "new_open", "new_not_sent", "new_queue_full", "old_ok_not_sent", "old_failed_sent"):
            if key in ru:
                pool.setdefault("rule_" + key, []).append(ru[key])
        pool.setdefault("new_delay_s", []).extend(ru.get("new_delay_s") or [])
        for key, v in (sb.get("runner") or {}).items():
            pool.setdefault("runner_" + key, []).append(v)
        for key, v in (sb.get("queue_wait") or {}).items():
            if isinstance(v, list):
                pool.setdefault("qw_" + key, []).extend(v)
            else:
                pool.setdefault("qw_" + key, []).append(v)
        for k, row in r["kinds"].items():
            if k != "SendBloons":
                pool.setdefault(f"{k}_steps", []).append(row["steps"])
                pool.setdefault(f"{k}_verify_failed", []).append(row["verify_failed"])
                pool.setdefault(f"{k}_delay_ticks", []).extend(row["delay_ticks"])
        if a.list:
            for s in r.get("steps", ()):
                if s["kind"] != "SendBloons" or (a.list_mismatch and (s.get("rule") == "sent") == (s["truth"] == "sent")
                                                 and bool(s["ok"]) == (s["truth"] == "sent")):
                    continue
                print(f"      seq {s['seq']} {s['args'].get('bloonset')} click t{s['click_tick']} (first input "
                      f"{s['first'] - s['click']:+.3f} s) ok={s['ok']} claimed t{s['event_tick']} truth {s['truth']} "
                      f"own event t{s.get('ev_tick')} delay {s.get('delay_ticks')} ticks; rule {s.get('rule')} "
                      f"queued {s.get('rule_queued')}")
        if not a.detail:
            continue
        for k, row in r["kinds"].items():
            print(f"  {k}: steps {row['steps']} ok {row['ok']} failed {row['failed']} (verify failed "
                  f"{row['verify_failed']}): of the failed really sent {row['failed_sent']}, not sent "
                  f"{row['failed_not_sent']}, cannot tell {row['failed_cannot_tell']}; of the verified: no own "
                  f"event {row['ok_no_event']}, claimed another step's event {row['ok_claimed_other']}")
            if row["failed"]:
                print(f"    reasons: {row['fail_reasons']}")
            if row["not_sent_qlen"]:
                print(f"    not sent: our waves queued on his field at the click {row['not_sent_qlen']}; cash short "
                      f"{row['not_sent_short']}")
            print(f"    click -> snapshot showing the own event (ticks): {dist(row['delay_ticks'])}")
            print(f"    click -> capture of the event frame (s), verified rows: {dist(row['delay_ok_s'])}")
            if row["delay_failed_sent_s"]:
                print(f"    click -> capture of the event frame (s), failed but sent: "
                      f"{dist(row['delay_failed_sent_s'])}")
            print(f"    live: click -> verifying frame capture {dist(row['live_verify_s'])}; capture -> verified "
                  f"{dist(row['live_deliver_s'])}")
            for d in row["failed_detail"]:
                print(f"      seq {d['seq']} {d['set']} click t{d['click_tick']}: {d['truth']}; delay "
                      f"{d['delay_s']} s ({d['delay_ticks']} ticks); queued {d['qlen']} short {d['short']}; cash "
                      f"drop at {d['cash_drop_at']}; rule {d['rule']}; {d['reason'] or 'verified live'}")
            if "rule" in row:
                print(f"    corrected rule: { {k: v for k, v in row['rule'].items() if k != 'new_delay_s'} }")
    tot = {k: (sum(v) if k not in ("delay_ticks", "delay_s", "live_verify_s", "live_deliver_s", "not_sent_qlen",
                                   "cash", "new_delay_s", "other_failed", "qw_full_room_wait_ticks")
                       and not k.endswith("_delay_ticks") else v)
           for k, v in pool.items()}
    if tot:
        print("\n== all sessions, SendBloons")
        print(f"  steps {tot['steps']}; live verify failed {tot['verify_failed']}: really sent {tot['vf_sent']}, "
              f"not sent {tot['vf_not_sent']} ({tot['vf_not_sent_full']} with our queue on his field full), cannot "
              f"tell {tot['vf_cannot_tell']}; live verified but not sent {tot['ok_no_event']}; live verified on "
              f"another step's wave {tot['ok_claimed_other']}; other failures {len(tot['other_failed'])}: "
              f"{sorted(set(x[:40] for x in tot['other_failed']))[:6]}")
        qs = [x for x in tot["not_sent_qlen"] if x is not None]
        print(f"  not sent (all): {len(tot['not_sent_qlen'])}; our queue on his field at the click: "
              f"{ {v: qs.count(v) for v in sorted(set(qs))} }; cash short {tot['not_sent_short']}")
        cash = tot["cash"]
        print(f"  ground truth check: the wave's snapshot shows our cash down by the price in "
              f"{sum(c[0] for c in cash)} of {sum(c[1] for c in cash)} sent steps")
        ds = sorted(tot["delay_s"])
        print(f"  click -> first snapshot showing the wave (ticks): {dist(tot['delay_ticks'])}; (s, capture): "
              f"{dist(ds)}; min {ds[0]:.3f} p1 {q(ds, .01):.3f} p5 {q(ds, .05):.3f} p99 {q(ds, .99):.3f}; over 0.1 s: "
              f"{sum(1 for x in ds if x > 0.1)}")
        print(f"  live rule: window 2.0 s capture from the click (+ publish slack); live verified at click -> capture "
              f"{dist(tot['live_verify_s'])}; capture -> verified {dist(tot['live_deliver_s'])}")
        if "rule_steps" in tot:
            print(f"  replay, steps with a ground truth {tot['rule_steps']}: new rule correct {tot['rule_new_correct']}"
                  f", old live verdict correct {tot['rule_old_correct']}; new: verified but not sent "
                  f"{tot['rule_new_sent_but_truth_not']}, not verified but sent {tot['rule_new_not_but_truth_sent']}, "
                  f"open {tot['rule_new_open']}; new not sent {tot['rule_new_not_sent']} (queue full "
                  f"{tot['rule_new_queue_full']}); old: verified but not sent {tot['rule_old_ok_not_sent']}, failed "
                  f"but sent {tot['rule_old_failed_sent']}; new verdict click -> wave capture "
                  f"{dist(tot['new_delay_s'])}")
        if "runner_steps" in tot:
            print(f"  Runner over the replayed verdicts: steps {tot['runner_steps']}, counted as gone out "
                  f"{tot['runner_counted_sent']} (of them not sent in truth: {tot['runner_counted_sent_truth_not']}), "
                  f"reported not run {tot['runner_reported_not_run']} (of them sent in truth: "
                  f"{tot['runner_reported_not_run_truth_sent']}), neither {tot['runner_neither']}")
        if "qw_submits" in tot:
            print(f"  queue wait (Runner over the recorded queue): sends clicked {tot['qw_submits']}, into a full "
                  f"queue {tot['qw_submits_into_full']}; reported not run '{'send queue full'}' "
                  f"{tot['qw_steps_not_run_queue']}; of the {tot['qw_full_clicks']} recorded clicks into a full "
                  f"queue ({tot['qw_full_clicks_failed_live']} failed live): found room within deadline + grace {tot['qw_full_room']} (submit tick - recorded click "
                  f"tick {dist(tot['qw_full_room_wait_ticks'])}), not run {tot['qw_full_not_run']}, other "
                  f"{tot['qw_full_other']}")
        for k in ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "ActivatePower"):
            if f"{k}_steps" in tot:
                print(f"  {k}: steps {tot[k + '_steps']}, verify failed {tot[k + '_verify_failed']}; last input -> "
                      f"snapshot showing it (ticks) {dist(tot[k + '_delay_ticks'])}")
    if a.json:
        for r in results:
            r.pop("steps", None)
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
