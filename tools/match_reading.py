"""The reading of one real match (ROADMAP E10: "play a real match -> read the loss -> one fix -> play again"; every loss
replayed in the sim and classified perception / actuation / verdict / strategy).

    python tools/match_reading.py --session <dir> [--trace <file>] [--md out.md] [--json out.json] [--slot N]
        [--no-sim] [--sim-max-ticks N] [--no-trace]
    python tools/match_reading.py --trace <file> [...]          # a trace alone (Battles TV: no session logs)

A session whose trace is not found (the recorder left none) or ``--no-trace`` is read from its logs alone
(:func:`read_logs`): the round table, the sim's view and the opponent's board say "no trace"; the actions, the decision
rows at the rushes the bot saw and at the runs of lives drops of its decision rows, the loop latency and the class
(perception is not checkable; actuation and verdict from the logs) come out, the class marked "(from logs only)".

Input: the live runner's session folder (``bloonsim.live.run``: ``summary.json``, whose ``trace`` / ``session`` block
names the trace and the logs, ``lat.jsonl``, ``dec.jsonl.gz`` = the decision log of ``bloonsim/live/declog.py``,
``act.jsonl`` = the actuation rows of ``bloonsim/live/actuate.py ACTUATION_FIELDS``) and the recorder's ``.btrace`` of
the match (relative paths are looked up from the working directory, the session folder's parents and the repo roots).
Without a session the bot-side sections say "no session logs" and the reading follows the loser (else the side that
lost more lives; ``--slot`` picks one).

The reading (markdown, plain words), in order:

1. **Match**: map, mode, arena room, sides and loadouts, result for the reading side (win / loss / unknown), rounds,
   duration, the Battles TV replay id (the trace header's ``match.replay_id`` / ``match_id`` / ``battles_tv_id``, the
   session block's ``replay_id``, or the picker's ``<stem>.meta.json`` sidecar).
2. **Round by round** (one row per round, both players), from the D5 match record (``bloonsim.trace.dataset.extract``)
   and one extra pass over the frames: lives at the round's end, cash and income at its start, the board at its end
   (type and tiers ``path0-path1``), the sends each player made that round (receivers' queues: bloonset x count, camo
   ``+C`` / regrow ``+R``) and the lives lost that round with the bloons that leaked (a bloon that vanished within
   ``LEAK_MARGIN`` of the largest distance recorded on its route, within ``LEAK_PAIR_TICKS`` of a lives drop of its
   field; each drop takes the nearest such bloons until their RBE covers the lives it took).
3. **The bot's actions** (``act.jsonl``): per kind ok / failed / refused (game rule refusal, or the actuator refused:
   disarmed) / plan error, the reasons, the latency (frame to first input, first input to the verifying frame), every
   action that was not ok with its tick, round and reason.
4. **The moments that mattered**: every rush against the reading side (``dataset_tables.rush_events``) and every leak
   episode outside a rush (``trace.humanpos.find_events``), with the decision rows around it when the log is there
   (``MOMENT_LEAD_TICKS`` before to the end of its window): the threat thinks' answers (verdict, failing plan, fix),
   the forks' verdicts and the earliest break tick, the fix need (label, cost, needed by, state) and whether an
   action of it was verified before the first lost life, holds and the licences (gates) of what was emitted; the
   rushes the bot's rush detector never opened an event on; the sends the bot wanted but could not make (actuation
   plan errors on ``SendBloons``, the arena send panel still pending in the layout).
5. **The sim's view**: the trace's derived inputs replayed in the engine next to it (``trace.diff.run_diff`` with
   ``scan``, the trace context of ``dataset.open_context``; one process): the first divergence per slot, the first
   ``player.lives`` divergence per slot (the lives timeline; on a spectated trace lives are inputs, SetLives, so that
   check is trivially clean and is noted), and with a decision log ``bloonsim.live.predict.predict_diff``'s field /
   threat rows over the fatal moment (the bot's fork against what happened).
6. **Classification**: the first of enactment ([overhaul v2] a loss with an action the loop's enactor guard refused
   for want of a plan token, lat.jsonl ``guard_refused``, or a chosen plan an invariant refused), perception (a decision row's own lives / cash / board / round differ from the
   trace at that tick; no decision row matched to the trace: not checked), actuation (an action not ok in the fatal
   window, pickups and orders disarmed by the match's end left out, with those verified more than ``LATE_VERIFY_S``
   after their first input beside it; or a quarter of all actions failing), verdict (a threat / event think with forks in the fatal window that judged the position safe while the
   match lost at least ``VERDICT_MIN_LOST`` lives there, or a clean predict row that under-predicted the loss by that
   much), strategy (otherwise: what was bought, held, earned against the opponent), with the evidence lines and the one
   fix to make first. A match whose result is not a loss is still read (the moment that cost most lives).
7. **Verdicts vs reality** (:func:`verdicts`).
8. **Planner** ([overhaul v2], :func:`planner_view`): one row per decision record with a ``plan`` key (tick, round,
   cash, chosen label and kind, V, V_hold, H, forks, wall ms, refusals ``rule: label``, the guard's refusals of that
   decision), the strategy block per round (chosen kinds, refusals per rule, ``plan: fidelity:`` flags) and the
   loop's guard notes. A log from before the v2 planner reads "no planner record".
"""

from __future__ import annotations

import argparse
import bisect
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TPS = 60.0
#: a vanished bloon this close to the largest distance seen on its route leaked (``inputs.EMPTY_LEAK_MARGIN``)
LEAK_MARGIN = 15.0
#: a leak candidate counts when its field lost lives within this many ticks of its vanishing (a mirror's lives
#: arrive by network event, before or after its copy of the bloon leaves)
LEAK_PAIR_TICKS = 120
#: decision rows read before a moment's first tick
MOMENT_LEAD_TICKS = 1800
#: the fatal window starts this many ticks before the fatal moment
FATAL_LEAD_TICKS = 1800
#: a verified action later than this after its first input counts as late
LATE_VERIFY_S = 2.0
#: lives lost in the fatal window that make a "safe" verdict wrong
VERDICT_MIN_LOST = 5
#: cash tolerance of the perception check (the larger of the two)
CASH_TOL_ABS, CASH_TOL_FRAC = 25.0, 0.05
#: a rush event of the log counts for a rush of the trace when its first tick is inside the rush's spawn window
#: widened by this many ticks
RUSH_MATCH_PAD = 300
#: [overhaul v2] "enactment": the planner's choice never reached the enactor as chosen (the loop's enactor guard
#: refused an action without a plan token, or an invariant refused the chosen candidate); first in the chain
CLASSES = ("enactment", "perception", "actuation", "verdict", "strategy")
#: [overhaul v2] the planner's candidate kinds in the strategy block's order (``decision.plan.types.KINDS``)
PLAN_KINDS = ("economy", "eco_send", "tier", "new", "compound", "attack", "power", "cycle", "targeting", "ability",
              "hold")
#: the Planner section's decision table shows at most this many rows (a display cap; the JSON has every row)
PLAN_TABLE_ROWS = 400
DEFENSIVE_KINDS = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "ActivatePower", "UseAbility",
                   "SetAimPoint", "TowerCommand")


def _lsr() -> Any:
    """``tools/live_session_report.py`` (the session folder reader)."""
    spec = importlib.util.spec_from_file_location("_match_reading_lsr", Path(__file__).with_name("live_session_report.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# ------------------------------------------------------------------------------------------------------------------
# small helpers
# ------------------------------------------------------------------------------------------------------------------
def clock(tick: Any) -> str:
    """Trace tick -> m:ss from the trace's tick 0."""
    if tick is None:
        return "-"
    s = int(round(float(tick) / TPS))
    return f"{s // 60}:{s % 60:02d}"


def money(v: Any) -> str:
    return "-" if v is None else f"${float(v):,.0f}"


def qs(xs: Sequence[float]) -> dict[str, Any]:
    """n, p50, p90, max (nearest rank)."""
    s = sorted(float(x) for x in xs if x is not None)
    if not s:
        return {"n": 0, "p50": None, "p90": None, "max": None}

    def q(p: float) -> float:
        return s[min(len(s) - 1, max(0, int(-(-p * len(s) // 1)) - 1))]

    return {"n": len(s), "p50": round(q(0.5), 1), "p90": round(q(0.9), 1), "max": round(s[-1], 1)}


def _is_dec(r: dict[str, Any]) -> bool:
    """Whether a dec.jsonl record is a decision row (legacy ``decision`` or ``plan/1`` ``plan``)."""
    return r.get("type") in ("decision", "plan")


def _dec_tick(r: dict[str, Any]) -> int | None:
    """Engine tick of a decision or plan row."""
    t = (r.get("ids") or {}).get("tick") if r.get("type") == "decision" else r.get("tick")
    return None if t is None else int(t)


def resolve(p: Any, *bases: Path) -> Path | None:
    """``p`` as given, else under each base and each base's parents, else under the repo roots."""
    if not p:
        return None
    q = Path(str(p))
    if q.is_file():
        return q
    seen: list[Path] = []
    for b in bases:
        b = Path(b).resolve()
        seen += [b, *b.parents]
    from bloonsim.trace.dataset import repo_roots

    seen += repo_roots(Path(__file__))
    for d in seen:
        for cand in (d / q, d / q.name, d / "traces" / "validation" / q.name, d / "traces" / q.name):
            if cand.is_file():
                return cand
    return None


def round_at(rec: dict[str, Any], slot: int, tick: int) -> int:
    from bloonsim.trace.dataset import round_of

    starts = {int(r["round"]): int(r["start"][slot]) for r in rec["rounds"] if r["start"][slot] is not None}
    return int(round_of(starts, int(tick))[0]) if starts else 0


def lives_at(lives: Sequence[Sequence[int]], tick: int) -> int | None:
    ticks = [int(t) for t, _ in lives]
    i = bisect.bisect_right(ticks, int(tick)) - 1
    return int(lives[i][1]) if i >= 0 else (int(lives[0][1]) if lives else None)


def send_label(s: dict[str, Any]) -> str:
    return f"{s.get('bloonset')}" + ("+C" if s.get("camo") else "") + ("+R" if s.get("regen") else "")


def tables_note(sess: dict[str, Any] | None) -> str | None:
    """One line when the session's decision log is the table core's (``tables/1`` rows, ``decision_core.record``):
    this reading reads ``search/1`` decision rows only, so its decision-row parts are empty (``tools/tables_log.py``
    summarises that log)."""
    dec = (sess or {}).get("decision") or ()
    n = sum(1 for r in dec if isinstance(r, dict) and r.get("type") == "tables")
    if not n:
        return None
    return (f"* The decision log holds {n} `tables/1` rows (the table core): this reading reads `search/1` decision "
            "rows only, so its decision-row parts are empty; `tools/tables_log.py` summarises that log.")


def counts_text(c: Counter, sep: str = ", ") -> str:
    return sep.join(f"{k} x{n}" if n > 1 else str(k) for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


# ------------------------------------------------------------------------------------------------------------------
# inputs
# ------------------------------------------------------------------------------------------------------------------
def load_session(session: str | Path) -> dict[str, Any]:
    """The session folder's summary block, slot, logs and the trace it names (``trace`` None when not found)."""
    sdir = Path(session)
    lsr = _lsr()
    sessions = lsr.load_sessions(sdir)
    if not sessions:
        raise FileNotFoundError(f"{sdir}: no session summary or logs")
    s = sessions[-1]
    summ = s.get("summary") or {}
    block = s.get("block") or {}
    trace_name = summ.get("trace") or block.get("trace")
    from bloonsim.live.declog import read_log

    dec_path = s["paths"].get("decision")
    dec = read_log(dec_path) if dec_path else list(s.get("decision") or [])
    return {"dir": str(sdir), "id": s.get("id"), "block": block, "summary": summ, "slot": block.get("slot"),
            "trace_name": trace_name, "trace": resolve(trace_name, sdir), "latency": s.get("latency") or [],
            "decision": dec, "actuation": s.get("actuation") or [], "paths": s.get("paths") or {},
            "armed": summ.get("armed"), "dry_run": (summ.get("actuator") or {}).get("dry_run")}


def replay_id(tr: Any, block: dict[str, Any] | None, trace_path: Path) -> str | None:
    if block and block.get("replay_id"):
        return str(block["replay_id"])
    h = tr.header or {}
    for x in (h.get("match") if isinstance(h.get("match"), dict) else {}, h):
        for k in ("replay_id", "match_id", "battles_tv_id"):
            if x.get(k):
                return str(x[k])
    from bloonsim.trace.dataset import sidecar_path

    sc = sidecar_path(trace_path)
    if sc.is_file():
        try:
            d = json.loads(sc.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        for k in ("replay_id", "replay", "match_id", "id"):
            if isinstance(d, dict) and d.get(k):
                return str(d[k])
    return None


# ------------------------------------------------------------------------------------------------------------------
# one pass over the frames: boards per round, leaked bloons, the truth at the decision ticks
# ------------------------------------------------------------------------------------------------------------------
class FieldScan:
    """Per slot: the board at the end of each round (``"Type a-b"``), leak candidates (bloons that vanished within
    :data:`LEAK_MARGIN` of the largest distance recorded on their route so far; filtered with the final route maxima),
    and lives / cash / towers / round at the frame ticks in ``want``."""

    def __init__(self, tr: Any, want: set[int] = frozenset()) -> None:
        from bloonsim.trace.view import Names

        self.nm = Names.of_trace(tr)
        self.want = set(want)
        self.prev: list[dict[int, tuple[str, float, int]]] = [{}, {}]
        self.route_max: dict[tuple[int, int], float] = {}
        self.cands: list[tuple[int, int, str, float, int]] = []
        self.board: list[dict[int, list[str]]] = [{}, {}]
        self._last: list[tuple[int, list[dict[str, Any]]] | None] = [None, None]
        self.truth: dict[tuple[int, int], dict[str, Any]] = {}
        self._labels: dict[tuple[int, int], str] = {}

    def _towers(self, towers: list[dict[str, Any]]) -> list[str]:
        return [f"{self.nm.tower(t['type'])} {int(t['ul0'])}-{int(t['ul1'])}" for t in towers if not t["removed"]]

    def feed(self, fr: Any) -> None:
        from bloonsim.trace.view import bloon_name, status_names

        s = fr.slot
        if s not in (0, 1):
            return
        cur: dict[int, tuple[str, float, int]] = {}
        for b in fr.bloons:
            if b["removed"]:
                continue
            key = (s, int(b["path_index"]))
            d = float(b["distance"])
            if d > self.route_max.get(key, -1.0):
                self.route_max[key] = d
            lk = (int(b["type"]), int(b["status_mask"]))
            lab = self._labels.get(lk)
            if lab is None:
                st = status_names(lk[1])
                lab = self._labels[lk] = (bloon_name(lk[0]) + ("+C" if "Camo" in st else "")
                                          + ("+R" if "Regen" in st else ""))
            cur[b["id"]] = (lab, d, key[1])
        for bid, (lab, d, p) in self.prev[s].items():
            if bid not in cur and d >= self.route_max.get((s, p), 0.0) - LEAK_MARGIN:
                self.cands.append((s, int(fr.tick), lab, d, p))
        self.prev[s] = cur
        rnd = int(fr.round["round"]) if fr.round is not None else 0
        last = self._last[s]
        if last is not None and last[0] != rnd:
            self.board[s][last[0]] = self._towers(last[1])
        self._last[s] = (rnd, fr.towers)
        if fr.tick in self.want and fr.player is not None:
            self.truth[(s, int(fr.tick))] = {"lives": int(fr.player["lives"]), "cash": float(fr.player["cash"]),
                                             "towers": sum(1 for t in fr.towers if not t["removed"]), "round": rnd,
                                             "aircraft": len(fr.aircraft or ())}

    def finish(self) -> None:
        for s in (0, 1):
            last = self._last[s]
            if last is not None:
                self.board[s][last[0]] = self._towers(last[1])

    def leaks(self, rec: dict[str, Any], gd: Any = None) -> list[dict[str, Any]]:
        """Leaked bloons: candidates still within the margin of their route's final maximum, paired with the lives
        drops of their field within :data:`LEAK_PAIR_TICKS` either way (a mirror's lives event can arrive before
        its copy of the bloon reaches the exit: Battles TV mine trace, round 19). Each drop takes the candidates
        nearest to it in time until their RBE (``gd``; 1 per bloon without it) covers the lives it took, so a mirror's
        bloons popped near the exit do not count."""
        out = []
        for s in (0, 1):
            lv = rec["lives"][str(s)]
            drops = [(int(t), int(v0) - int(v)) for (t, v), (_t0, v0) in zip(lv[1:], lv) if v < v0]
            dead = next((int(t) for t, v in lv if int(v) <= 0), None)  # leaks after the death cost nothing
            cands = [c for c in self.cands if c[0] == s and c[3] >= self.route_max.get((s, c[4]), 0.0) - LEAK_MARGIN
                     and (dead is None or c[1] <= dead)]
            ticks = [c[1] for c in cands]
            used: set[int] = set()
            for td, lost in drops:
                lo, hi = bisect.bisect_left(ticks, td - LEAK_PAIR_TICKS), bisect.bisect_right(ticks, td + LEAK_PAIR_TICKS)
                left = lost
                for i in sorted(range(lo, hi), key=lambda i: (abs(ticks[i] - td), i)):
                    if left <= 0:
                        break
                    if i in used:
                        continue
                    used.add(i)
                    left -= _rbe(gd, cands[i][2])
            for i in sorted(used):
                _s, t, lab, _d, _p = cands[i]
                out.append({"slot": s, "tick": t, "bloon": lab, "round": round_at(rec, s, t)})
        return out


def _rbe(gd: Any, label: str) -> int:
    """The lives a leaked bloon takes (its RBE; 1 when unknown)."""
    d = getattr(gd, "bloons", {}).get(label.split("+", 1)[0]) if gd is not None else None
    try:
        return max(1, int(d.rbe)) if d is not None else 1
    except (TypeError, ValueError, AttributeError):
        return 1


# ------------------------------------------------------------------------------------------------------------------
# the reading
# ------------------------------------------------------------------------------------------------------------------
def _log_tick_frames(tick: int, offset: int) -> tuple[int, int]:
    """The trace frames a log (engine) tick may mean: ``state.tick == frame - offset + 1`` (``trace.diff``), and the
    frame before (``live.predict``'s convention); the perception check accepts either."""
    f = int(tick) + int(offset) - 1
    return f - 1, f


_GD: list[Any] = []


def economy_of(towers: list[str] | None, income: Any, rnd: int) -> float | None:
    """[econ] One side's economy per round (``economy.ledger.economy_rate``: income x the round's payouts + the
    farms' bananas from the tier data) from the reading's board strings ("<type> <p0>-<p1>"); None when unknown."""
    if income is None:
        return None
    try:
        from types import SimpleNamespace as NS

        from bloonsim.economy.ledger import economy_rate

        if not _GD:
            from bloonsim.data.gamedata import load_game_data

            _GD.append(load_game_data())
        board = []
        for s in towers or ():
            name, tiers = str(s).rsplit(" ", 1)
            a, b = tiers.split("-")
            board.append(NS(type_name=name.replace(" ", ""), p1=int(a), p2=int(b), kind="tower"))
        return economy_rate(board, float(income), _GD[0], int(rnd))
    except Exception:  # noqa: BLE001 - reporting only
        return None


def rounds_table(rec: dict[str, Any], scan: FieldScan, leaks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    rs = sorted({int(r["round"]) for r in rec["rounds"]} | {0})
    last = int(rec["ticks"][1])
    for r in rs:
        if r == 0:
            continue
        row: dict[str, Any] = {"round": r, "start": None, "p": [{}, {}]}
        for s in (0, 1):
            st = (rec["round_state"].get(str(s)) or {}).get(str(r))
            starts = {int(x["round"]): x["start"][s] for x in rec["rounds"]}
            t0 = starts.get(r)
            t1 = starts.get(r + 1)
            if row["start"] is None and t0 is not None:
                row["start"] = int(t0)
            lv = rec["lives"][str(s)]
            end = (int(t1) - 1) if t1 is not None else last
            before = lives_at(lv, int(t0) - 1) if t0 is not None else None
            after = lives_at(lv, end) if t0 is not None else None
            lost = sum(max(0, int(v0) - int(v)) for (t, v), (_t, v0) in zip(lv[1:], lv)
                       if t0 is not None and int(t0) <= int(t) <= end)
            sends = Counter(send_label(x) for x in rec["sends"] if int(x["p"]) == s and int(x["r"]) == r)
            by = Counter(x["bloon"] for x in leaks if x["slot"] == s and x["round"] == r)
            row["p"][s] = {"lives": after, "lives_before": before, "lost": lost if t0 is not None else None,
                           "cash": st.get("cash") if st else None, "income": st.get("income") if st else None,
                           "towers": scan.board[s].get(r), "sends": sends, "leaked": by,
                           "sends_cost": sum(float(x.get("cost") or 0.0) for x in rec["sends"]
                                             if int(x["p"]) == s and int(x["r"]) == r)}
            row["p"][s]["economy"] = economy_of(row["p"][s]["towers"], row["p"][s]["income"], r)
        rows.append(row)
    return rows


def pending_button(r: dict[str, Any]) -> bool:
    """The planner refused the action because the layout's button is still pending (not measured yet: the arena
    send panel, E10 match 1)."""
    reason = str(r.get("reason") or "")
    return reason.startswith("pending:") or " is pending" in reason


def act_status(r: dict[str, Any]) -> str:
    if r.get("ok"):
        return "ok"
    if r.get("plan_error") or pending_button(r):
        return "plan error"
    reason = str(r.get("reason") or "")
    if r.get("rejected") or r.get("seq") is None or reason.startswith("disarmed") or "Disarmed(" in reason:
        return "refused"
    return "failed"


def actions_section(act: list[dict[str, Any]], rec: dict[str, Any], slot: int) -> dict[str, Any]:
    kinds: dict[str, Counter] = {}
    reasons: dict[str, Counter] = {}
    for r in act:
        k = str(r.get("kind"))
        st = act_status(r)
        kinds.setdefault(k, Counter())[st] += 1
        if st != "ok":
            reasons.setdefault(k, Counter())[f"{st}: {str(r.get('reason') or '')[:90]}"] += 1
    ver = [1000.0 * (float(r["verify_source_t"]) - float(r["t_first_input"])) for r in act
           if r.get("verify_source_t") is not None and r.get("t_first_input") is not None]
    f2i = [float(r["frame_to_input_ms"]) for r in act if r.get("frame_to_input_ms") is not None]
    f2v = [float(r["frame_to_verified_ms"]) for r in act if r.get("frame_to_verified_ms") is not None]
    bad = [{"tick": r.get("tick"), "round": round_at(rec, slot, int(r["tick"])) if r.get("tick") is not None else None,
            "kind": r.get("kind"), "action": str(r.get("action"))[:110], "status": act_status(r),
            "reason": str(r.get("reason") or "")} for r in act if act_status(r) != "ok"]
    bad.sort(key=lambda x: (x["tick"] is None, x["tick"] or 0))
    pending_sends = [r for r in act if r.get("kind") == "SendBloons" and act_status(r) == "plan error"]
    return {"rows": len(act), "kinds": {k: dict(v) for k, v in sorted(kinds.items())},
            "reasons": {k: dict(v) for k, v in sorted(reasons.items())}, "click_to_verified_ms": qs(ver),
            "frame_to_input_ms": qs(f2i), "frame_to_verified_ms": qs(f2v), "not_ok": bad,
            "dry_run": any(r.get("dry_run") for r in act), "sends_not_made": len(pending_sends),
            "sends_not_made_reasons": dict(Counter(str(r.get("reason") or "")[:90] for r in pending_sends))}


_BREAK = re.compile(r"break:(?P<plan>\S+?):(?P<verdict>[a-z_]+) \((?P<n>\d+) failing\) -> (?P<rest>.*)")


#: [overhaul v2] a ``plan: ...`` line of a decision record's orders (``t<tick> [r<round> ]plan: <body>``)
_PLAN_LINE = re.compile(r"^(?:t(?P<t>\d+) (?:r(?P<r>\d+) )?)?plan: (?P<body>.*)$")


def plan_line(o: Any) -> dict[str, Any] | None:
    """A ``plan:`` order line -> {tick, round, body, kind} (kind: ``fidelity`` / ``chose`` / ``cand`` /
    ``refusal`` (an ``inv.<x>:`` line) / ``head`` / ``other``); None for any other line."""
    m = _PLAN_LINE.match(str(o))
    if not m:
        return None
    body = m.group("body")
    kind = ("fidelity" if body.startswith("fidelity:") else "chose" if body.startswith("chose ")
            else "cand" if body.startswith("cand ") else "refusal" if body.startswith("inv.")
            else "head" if " candidates, " in body else "other")
    return {"tick": int(m.group("t")) if m.group("t") else None, "round": int(m.group("r")) if m.group("r") else None,
            "body": body, "kind": kind}


def think_line(t: dict[str, Any]) -> dict[str, Any]:
    ans = str(t.get("answer") or "")
    if (t.get("role") or t.get("kind")) == "plan":  # [overhaul v2] the planner's think
        return {"tick": t.get("tick"), "role": "plan", "forks": int(t.get("forks") or 0), "answer": ans[:200],
                "verdict": "plan", "chosen": t.get("chosen") or t.get("verdict")}
    if (t.get("role") or t.get("kind")) == "econ":  # the economy planner (ECONOMY_PLANNER §4)
        return {"tick": t.get("tick"), "role": "econ", "forks": int(t.get("forks") or 0), "answer": ans[:200],
                "verdict": "econ", "best": str(t.get("verdict") or "").removeprefix("best:"),
                "margin_eco": t.get("margin_eco"), "margin_hold": t.get("margin_hold"),
                "economy_us": t.get("economy_us"), "economy_them": t.get("economy_them")}
    m = _BREAK.search(ans)
    out = {"tick": t.get("tick"), "role": t.get("role") or t.get("kind"), "forks": int(t.get("forks") or 0),
           "answer": ans[:200], "verdict": "safe" if "; safe" in ans else ("unresolved" if "unresolved" in ans
                                                                             else ("break" if m else "other"))}
    if m:
        out.update(plan=m.group("plan"), plan_verdict=m.group("verdict"), failing=int(m.group("n")),
                   fix=m.group("rest").split(" [")[0])
    return out


def moments(rec: dict[str, Any], slot: int) -> list[dict[str, Any]]:
    """Rush and leak events against ``slot`` (``humanpos.find_events``), in trace ticks."""
    from bloonsim.trace.humanpos import find_events

    off = int(rec.get("tick_offset", 0) or 0)
    out = []
    for e in find_events(rec):
        if int(e["defender"]) != slot:
            continue
        o = e["outcome"]
        w0, w1 = o["window"][0] + off, o["window"][1] + off
        out.append({"event": e["event"], "id": e["id"], "round": e["round"], "tick": int(e["tick"]) + off,
                    "window": [w0, w1], "cost": e.get("cost"), "composition": e.get("composition"),
                    "family": e.get("family"), "lives_before": o["lives_before"], "lives_lost": o["lives_lost"],
                    "died": bool(o["died"]), "leak_tick": None if o["leak_tick"] is None else o["leak_tick"] + off,
                    "death_tick": None if o["death_tick"] is None else o["death_tick"] + off,
                    "reaction": e.get("reaction") or {}, "income_before": e.get("income_before"),
                    "cash_before": e.get("cash_before")})
    return out


def fatal_moment(ms: list[dict[str, Any]]) -> dict[str, Any] | None:
    dead = [m for m in ms if m["died"]]
    if dead:
        return dead[0]
    lost = [m for m in ms if (m["lives_lost"] or 0) > 0]
    return max(lost, key=lambda m: (m["lives_lost"], -m["tick"])) if lost else None


def decision_view(m: dict[str, Any], dec: list[dict[str, Any]], act: list[dict[str, Any]], offset: int
                  ) -> dict[str, Any]:
    """The decision rows over a moment (engine ticks of the log mapped to trace frames)."""
    lo, hi = m["tick"] - MOMENT_LEAD_TICKS, m["window"][1]

    def frame(t: Any) -> int:
        return int(t) + offset - 1

    rows = [r for r in dec if _is_dec(r) and _dec_tick(r) is not None and lo <= frame(_dec_tick(r)) <= hi]
    forks = [r for r in dec if r.get("type") == "fork" and (r.get("ids") or {}).get("role") in
             ("threat", "event", "survive") and lo <= frame((r.get("context") or {}).get("tick", -10 ** 9)) <= hi]
    thinks = [think_line(t) for r in rows for t in (r.get("thinks") or []) if (t.get("role") or t.get("kind"))
              in ("threat", "event", "survive", "plan") and not t.get("cancelled")]
    # [overhaul v2] the planner's choices / refusals / fidelity flags in the window (the records' plan: lines)
    plans = [p["body"] for r in rows for p in (plan_line(o) for o in (r.get("orders") or ()))
             if p is not None and p["kind"] in ("chose", "refusal", "fidelity")]
    needs: dict[str, dict[str, Any]] = {}
    holds: Counter = Counter()
    emitted: Counter = Counter()
    gates: Counter = Counter()
    for r in rows:
        n = (r.get("status") or {}).get("need")
        if n:
            needs.setdefault(n["label"], {**n, "first": frame(r["ids"]["tick"])})["state"] = n.get("state")
        ch = r.get("choices") or {}
        for h in ch.get("holds") or []:
            holds[f"{h.get('reason')} {money(h.get('amount'))}"] += 1
        for e in ch.get("emitted") or []:
            emitted[f"{e.get('kind')}:{e.get('key')}"] += 1
            g = e.get("gate") or {}
            if g:
                gates[f"{g.get('kind')} {g.get('verdict')}"] += 1
    verdicts = Counter(str((f.get("answer") or {}).get("verdict")) for f in forks)
    breaks = [frame(f["answer"]["leak_tick"]) for f in forks if (f.get("answer") or {}).get("leak_tick") is not None]
    leak = m.get("leak_tick")
    acts = [a for a in act if a.get("tick") is not None and lo <= frame(a["tick"]) <= hi]
    defensive = [a for a in acts if a.get("kind") in DEFENSIVE_KINDS]
    in_time = [a for a in defensive if a.get("ok") and a.get("verify_tick") is not None
               and (leak is None or frame(a["verify_tick"]) < leak)]
    return {"decisions": len(rows), "thinks": thinks, "forks": len(forks), "fork_verdicts": dict(verdicts),
            "break_tick": min(breaks) if breaks else None, "needs": list(needs.values()), "holds": dict(holds),
            "emitted": dict(emitted), "gates": dict(gates), "plan_lines": plans,
            "actions": len(acts), "defensive": len(defensive),
            "defensive_ok_before_leak": len(in_time),
            "defensive_not_ok": [a for a in defensive if act_status(a) != "ok"]}


def rush_events_seen(dec: list[dict[str, Any]]) -> list[int]:
    summ = next((r for r in dec if r.get("type") == "summary"), None) or {}
    evs = list(summ.get("rush_events") or ())
    if not evs:
        evs = [e for r in dec if r.get("type") == "decision" for e in (r.get("events") or ())]
    return sorted({int(e["first_tick"]) for e in evs if e.get("first_tick") is not None})


def perception_check(dec: list[dict[str, Any]], scan: FieldScan, slot: int, offset: int) -> dict[str, Any]:
    """Decision rows whose own state differs from the trace at both candidate frames."""
    bad = []
    n = 0
    for r in dec:
        if not _is_dec(r):
            continue
        st = r.get("state") or {}
        me = st.get("me") or {}
        t = _dec_tick(r)
        if t is None:
            continue
        truths = [scan.truth.get((slot, f)) for f in _log_tick_frames(int(t), offset)]
        truths = [x for x in truths if x is not None]
        if not truths:
            continue
        n += 1
        diffs = []
        checks = (("lives", me.get("lives"), lambda a, b: int(a) == int(b)),
                  ("cash", me.get("cash"), lambda a, b: abs(float(a) - float(b)) <= max(CASH_TOL_ABS,
                                                                                        CASH_TOL_FRAC * abs(float(b)))),
                  # the logged board is the Observation's my_board, which lists the aircraft (AcePlane) as towers;
                  # the trace lists them apart (frame.aircraft): e10_match9b 11 logged = 8 towers + 3 planes
                  ("towers", len(me["board"]) if isinstance(me.get("board"), list) else None,
                   lambda a, b: int(a) in (int(b), int(b) + int(truths[-1].get("aircraft", 0)))),
                  ("round", st.get("round"), lambda a, b: int(a) == int(b)))
        for name, v, same in checks:
            if v is None:
                continue
            if not any(same(v, x[name]) for x in truths):
                diffs.append(f"{name} logged {v}, trace {truths[-1][name]}")
        if diffs:
            bad.append({"tick": int(t), "frame": int(t) + offset - 1, "diffs": diffs})
    return {"rows": n, "mismatch": bad}


def sim_view(ctx: Any, inputs_json: dict[str, Any], slot: int, max_ticks: int | None) -> dict[str, Any]:
    """The derived inputs replayed next to the trace (``run_diff`` with ``scan``): first divergence and first lives
    divergence per slot."""
    from bloonsim.trace import diff as D
    from bloonsim.trace import inputs as I
    from bloonsim.trace.view import Names

    tr = ctx.trace
    acts = I.from_json(inputs_json)[0]
    ign = list(ctx.ignore)
    if ctx.spectator:  # a mirror's cash is a lagging network copy (dataset.VALIDATE_IGNORE)
        ign += [p for p in ("player.cash", "player.income") if p not in ign]
    from bloonsim.trace.dataset import replay_config

    rep = D.run_diff(tr.frames(), lambda: Names.of_trace(tr), ctx.gd, replay_config(ctx), acts,
                     tower_ref=I.REF_ORDINAL, offset=ctx.offset, tol=1e-5, ignore=ign, max_ticks=max_ticks, xform=None,
                     sim_xform=D.rect_inverse_xform(tr.match) if ctx.xform else None, scan=True)
    first: dict[int, dict[str, Any]] = {}
    lives: dict[int, dict[str, Any]] = {}
    for e in rep.scan.values():
        d = e.first
        row = {"tick": e.tick, "field": d.path, "real": d.real, "sim": d.sim, "label": d.label, "count": e.count}
        if e.slot not in first or e.tick < first[e.slot]["tick"]:
            first[e.slot] = row
        if d.generic == "player.lives" and (e.slot not in lives or e.tick < lives[e.slot]["tick"]):
            lives[e.slot] = row
    ended = next((n for n in rep.notes if n.startswith("sim ended")), None)
    return {"frames": rep.frames_compared, "last_tick": rep.last_tick, "first": first, "lives": lives,
            "ended": ended, "rejected": list(rep.rejected[:10]), "rejected_n": len(rep.rejected),
            "unimplemented": list(rep.unimplemented), "spectator": bool(ctx.spectator), "ignore": ign,
            "our_slot": slot}


def fork_agreement(trace: Path, dec_path: str | None, slot: int, fatal: dict[str, Any] | None, gd: Any
                   ) -> dict[str, Any] | None:
    """``predict_diff`` rows (field / threat) whose window overlaps the fatal moment."""
    if not dec_path or fatal is None:
        return None
    from bloonsim.live.predict import predict_diff

    rep = predict_diff(trace, dec_path, player=slot, gd=gd)
    lo, hi = fatal["tick"] - FATAL_LEAD_TICKS, fatal["window"][1]
    rows = [r for r in rep.rows if r.kind in ("field", "threat") and r.window is not None
            and r.window[0] <= hi and r.window[1] >= lo]
    return {"summary": {k: rep.summary()[k] for k in ("field", "threat")}, "coverage": rep.coverage,
            "rows": [{"key": r.key(), "kind": r.kind, "plan": r.plan, "window": list(r.window),
                      "predicted": r.predicted, "recorded": r.recorded, "error": r.error, "clean": r.clean,
                      "flags": list(r.flags)} for r in rows]}


# ------------------------------------------------------------------------------------------------------------------
# [overhaul v2] the planner (the decision records' "plan" key and plan: lines; the loop's guard in lat.jsonl)
# ------------------------------------------------------------------------------------------------------------------
_REFUSAL = re.compile(r"^(?P<rule>inv\.[a-z])\b:?\s*(?:refused )?(?:power )?(?P<label>\S+)?")


def plan_kind(chosen: Any) -> str:
    """The candidate kind of a chosen plan (its ``kind`` when logged, else from the label's prefix:
    ``decision.plan.types.Candidate.label``)."""
    if isinstance(chosen, dict):
        if chosen.get("kind"):
            return str(chosen["kind"])
        chosen = chosen.get("label")
    lab = str(chosen or "")
    if not lab:
        return "none"
    for pre, kind in (("hold", "hold"), ("farm:", "economy"), ("bank:", "economy"), ("eco:", "eco_send"),
                      ("up:", "tier"), ("new:", "new"), ("sell:", "compound"), ("send:", "attack"),
                      ("power:", "power"), ("tgt:", "targeting"), ("cycle", "cycle"), ("ability", "ability"),
                      ("abil:", "ability")):
        if lab.startswith(pre):
            return kind
    return "other"


def _chosen_label(chosen: Any) -> str:
    if isinstance(chosen, dict):
        return str(chosen.get("label") or "")
    return "" if chosen is None else str(chosen)


def plan_refusal(x: Any) -> tuple[str, str]:
    """(rule, label) of one logged refusal: a ``Refusal``-like dict, or its log line (``inv.a: refused <label> ...``)."""
    if isinstance(x, dict):
        rule, label = str(x.get("rule") or ""), str(x.get("label") or "")
        if rule and label:
            return rule, label
        x = x.get("line") or rule
    m = _REFUSAL.match(str(x))
    if not m:
        return "?", str(x)[:40]
    return m.group("rule"), (m.group("label") or "").removesuffix(":")


def planner_view(R: dict[str, Any]) -> dict[str, Any] | None:
    """The planner's decisions of the session (one row per decision record with a ``plan`` key: tick, round, cash,
    the chosen label and kind, V / V_hold, H, forks, wall ms, cache hits, refusals by rule, the loop's guard
    refusals of that decision from lat.jsonl), the strategy block per round (chosen kinds, refusals per rule,
    fidelity flags) and the guard's refusals. None without session logs; ``rows`` empty on a pre-v2 log."""
    sess = R.get("session")
    if sess is None:
        return None
    dec = [r for r in sess.get("decision") or () if r.get("type") == "decision"]
    lat = list(sess.get("latency") or ())
    guard_of: dict[str, dict[str, Any]] = {}
    guard_rows = []
    for g in lat:
        n = int(g.get("guard_refused") or 0)
        notes = [str(x) for x in (g.get("guard") or ())]
        if n or notes:
            row = {"tick": g.get("tick"), "decision_id": g.get("decision_id"), "refused": n, "notes": notes}
            guard_rows.append(row)
            if g.get("decision_id") is not None:
                guard_of[str(g["decision_id"])] = row
    rows: list[dict[str, Any]] = []
    rounds: dict[int, dict[str, Any]] = {}
    for r in dec:
        ids = r.get("ids") or {}
        st = r.get("state") or {}
        rnd = st.get("round")
        rnd = int(rnd) if rnd is not None else None
        fid = [p["body"] for p in (plan_line(o) for o in (r.get("orders") or ())) if p and p["kind"] == "fidelity"]
        P = r.get("plan")
        if not isinstance(P, dict) and not fid:
            continue
        blk = rounds.setdefault(rnd if rnd is not None else -1, {"kinds": Counter(), "refusals": Counter(),
                                                                  "fidelity": []})
        blk["fidelity"] += fid
        if not isinstance(P, dict):
            continue
        did = str(ids.get("decision_id") or f"t{ids.get('tick')}")
        chosen = P.get("chosen")
        label = _chosen_label(chosen)
        refs = [plan_refusal(x) for x in (P.get("refusals") or ())]
        kind = plan_kind(chosen)
        blk["kinds"][kind] += 1
        for rule, _lab in refs:
            blk["refusals"][rule] += 1
        g = guard_of.get(did) or {}
        rows.append({"tick": ids.get("tick"), "decision_id": did, "round": rnd, "cash": (st.get("me") or {}).get("cash"),
                     "chosen": label, "kind": kind, "V": P.get("V"), "V_hold": P.get("V_hold"),
                     "horizon": P.get("horizon"), "forks": P.get("forks"), "wall_ms": P.get("wall_ms"),
                     "cache_hits": P.get("cache_hits"), "refusals": refs,
                     "chosen_refused": bool(label) and any(lab == label for _r, lab in refs),
                     "guard_refused": int(g.get("refused") or 0), "fidelity": fid})
    by_round = [{"round": k, "kinds": dict(v["kinds"]), "refusals": dict(v["refusals"]), "fidelity": v["fidelity"]}
                for k, v in sorted(rounds.items())]
    return {"rows": rows, "rounds": by_round, "guard": guard_rows,
            "guard_refused": sum(x["refused"] for x in guard_rows),
            "refusals": dict(sum((Counter(dict(b["refusals"])) for b in by_round), Counter())),
            "chosen_refused": [x for x in rows if x["chosen_refused"]]}


def classify(R: dict[str, Any]) -> dict[str, Any]:
    """The class of the reading side's worst moment (module docstring, section 6)."""
    slot, opp = R["slot"], 1 - R["slot"]
    fatal = R["fatal"]
    has_logs = R["session"] is not None
    logs_only = bool(R.get("logs_only"))
    ev: dict[str, list[str]] = {c: [] for c in CLASSES}
    checked: dict[str, str] = {}
    if fatal is None:
        return {"class": None, "evidence": ev, "checked": {"all": "no life lost: nothing to classify"},
                "fix": None, "fatal": None, "logs_only": logs_only}
    lo, hi = fatal["tick"] - FATAL_LEAD_TICKS, fatal["window"][1]
    off = int(R["record"].get("tick_offset", 0) or 0)
    if logs_only:
        checked["perception"] = ("no trace: the decision rows' own state is not checked against the game, and a rush "
                                 "the bot never opened an event on is unknown")
    elif has_logs:
        pc = R["perception"]
        win = [b for b in pc["mismatch"] if lo <= b["frame"] <= hi]
        for b in win[:4]:
            ev["perception"].append(f"t{b['frame']} ({clock(b['frame'])}): " + "; ".join(b["diffs"]))
        if not win and len(pc["mismatch"]) >= max(3, 0.1 * max(1, pc["rows"])):
            for b in pc["mismatch"][:3]:
                ev["perception"].append(f"t{b['frame']} ({clock(b['frame'])}): " + "; ".join(b["diffs"]))
            ev["perception"].append(f"{len(pc['mismatch'])} of {pc['rows']} decision rows read a state the trace "
                                    "does not have")
        checked["perception"] = ((f"{len(pc['mismatch'])} of {pc['rows']} decision rows differ from the trace "
                                  "(lives / cash / board / round)" if pc["rows"] else
                                  "not checked: no decision row matched the trace")
                                 + f"; {len(R['missed_rushes'])} rush(es) without an event")
    if has_logs:
        # a pickup and an order disarmed by the match's end are no actuation evidence
        act = [a for a in R["session"]["actuation"] if a.get("kind") != "CollectAt"
               and not str(a.get("reason") or "").startswith("disarmed: match ended")]
        dry = R["actions"]["dry_run"]
        win_act = sorted((a for a in act if a.get("tick") is not None and lo <= int(a["tick"]) + off - 1 <= hi),
                         key=lambda a: int(a["tick"]))
        bad_lines: dict[str, list[int]] = {}
        late: list[str] = []  # evidence only beside a not-ok row
        for a in win_act:
            st = act_status(a)
            if a.get("kind") == "SendBloons" and st == "plan error":
                continue  # a send the layout cannot make yet: section 4 counts them
            if st != "ok" and not dry:
                bad_lines.setdefault(f"{a.get('kind')} {st}: {str(a.get('reason'))[:100]}", []).append(int(a["tick"]))
            elif (a.get("verify_source_t") is not None and a.get("t_first_input") is not None
                  and float(a["verify_source_t"]) - float(a["t_first_input"]) > LATE_VERIFY_S):
                late.append(f"t{a['tick']} {a.get('kind')} verified "
                            f"{float(a['verify_source_t']) - float(a['t_first_input']):.1f} s after its first input "
                            "(late)")
        ours = [int(x["tick"]) for x in R["record"]["actions"] if int(x["p"]) == slot and x["type"] == "PlaceTower"]
        for line, ts in sorted(bad_lines.items(), key=lambda kv: kv[1][0]):  # one line per (kind, reason)
            landed = ""
            if line.startswith("PlaceTower") and logs_only:
                landed = "; no trace: whether a placement reached the game anyway is not known"
            elif line.startswith("PlaceTower"):  # did the placement reach the game anyway (only the verify failed)?
                hit = sum(1 for t in ts if any(t + off - 1 <= p <= t + off - 1 + 600 for p in ours))
                landed = (f"; the trace shows a placement of ours within 10 s after {hit} of them" if hit else
                          "; the trace shows no placement of ours within 10 s after any (the click never landed)")
            ev["actuation"].append(f"t{ts[0]} {line}" + (f" ({len(ts)} times, t{ts[0]}-t{ts[-1]})" if len(ts) > 1
                                                         else "") + landed)
        if bad_lines:
            ev["actuation"] += late
        planned = [a for a in win_act if act_status(a) == "ok"]
        if dry and planned:
            ev["actuation"].append(f"dry run: {len(planned)} action(s) planned in the fatal window "
                                   f"({counts_text(Counter(str(a.get('kind')) for a in planned))}), none reached the "
                                   "game")
        defn = [a for a in act if a.get("kind") in DEFENSIVE_KINDS]
        nd = [a for a in defn if act_status(a) != "ok"]
        if not dry and len(defn) >= 4 and len(nd) >= 0.25 * len(defn) and not ev["actuation"]:
            ev["actuation"].append(f"{len(nd)} of {len(defn)} defensive actions over the match were not ok "
                                   f"({counts_text(Counter(act_status(a) for a in nd))})")
        checked["actuation"] = (f"{len(win_act)} action(s) in the fatal window, "
                                f"{sum(1 for a in win_act if act_status(a) != 'ok')} not ok"
                                + ("; dry run: no input reached the game" if dry else ""))
        dv = fatal.get("decisions") or {}
        lost = int(fatal["lives_lost"] or 0)
        safe = [t for t in dv.get("thinks", []) if t["verdict"] == "safe" and t["forks"] > 0]
        if lost >= VERDICT_MIN_LOST and safe:
            for t in safe[:3]:
                ev["verdict"].append(f"t{t['tick']} {t['role']} think ({t['forks']} forks) answered "
                                     f"\"{t['answer'][:90]}\" and the match lost {lost} lives in the window")
        fa = R.get("fork_agreement") or {}
        for r in fa.get("rows") or []:
            if r["clean"] and r["error"] is not None and r["error"] <= -VERDICT_MIN_LOST:
                ev["verdict"].append(f"{r['key']}: the fork predicted {r['predicted']} lives lost, the match lost "
                                     f"{r['recorded']}")
        n_safe0 = sum(1 for t in dv.get("thinks", []) if t["verdict"] == "safe" and t["forks"] == 0)
        checked["verdict"] = (f"{len(dv.get('thinks', []))} threat think(s) in the fatal window "
                              f"({len(safe)} judged safe with forks, {n_safe0} answered safe without a fork)"
                              + ("; no trace: the bot's forks are not compared with what happened" if logs_only
                                 else ""))
    else:
        for c in ("perception", "actuation", "verdict"):
            checked[c] = "no session logs: not readable from a trace"
    # [overhaul v2] enactment: on a loss, the loop's guard refused actions or an invariant refused the chosen plan
    PV = R.get("planner") if has_logs else None
    if PV is not None:
        gr, cr = PV.get("guard") or [], PV.get("chosen_refused") or []
        if R.get("result") == "loss":
            if PV.get("guard_refused"):
                ev["enactment"].append(f"the enactor guard refused {PV['guard_refused']} action(s) without a plan "
                                       f"token over {len(gr)} decision(s)"
                                       + (f": {gr[0]['notes'][0]}" if gr and gr[0]["notes"] else ""))
            for x in cr[:3]:
                rules = ", ".join(sorted({rule for rule, lab in x["refusals"] if lab == x["chosen"]}))
                ev["enactment"].append(f"t{x['tick']} r{x['round']}: the chosen plan {x['chosen']} was refused by "
                                       f"{rules}")
        checked["enactment"] = (f"{PV.get('guard_refused', 0)} guard refusal(s) in lat.jsonl, {len(cr)} chosen plan(s) "
                                f"refused by an invariant, {len(PV.get('rows') or ())} planner record(s)")
    # strategy: what was bought, held and earned (always filled: it is the evidence of a strategy pick)
    rec = R["record"]
    r = fatal["round"]
    if logs_only:  # the first decision row of the fatal round: both sides as the bot read them
        row = next((d for d in R["session"]["decision"] if d.get("type") == "decision"
                    and (d.get("state") or {}).get("round") == r), None) or {}
        st = row.get("state") or {}
        rs_me, rs_op = ({"income": x.get("income"), "cash": x.get("cash"), "board_spent": None,
                         "towers": len(x["board"]) if isinstance(x.get("board"), list) else "-"}
                        for x in (st.get("me") or {}, st.get("them") or {}))
        mine = [a for a in R["session"]["actuation"] if a.get("ok") and a.get("kind") in ("PlaceTower", "UpgradeTower")]
        ev["strategy"].append(f"round {r}, first decision row (t{(row.get('ids') or {}).get('tick', '-')}): income "
                              f"{rs_me['income'] if rs_me['income'] is not None else '-'} vs the opponent's "
                              f"{rs_op['income'] if rs_op['income'] is not None else '-'}, cash "
                              f"{money(rs_me['cash'])} vs {money(rs_op['cash'])}, {rs_me['towers']} vs "
                              f"{rs_op['towers']} towers (the decision log's view)")
        ev["strategy"].append(f"buys verified over the match (placements + upgrades, act.jsonl): {len(mine)}; the "
                              "opponent's buys need the trace")
    else:
        rs_me = (rec["round_state"].get(str(slot)) or {}).get(str(r)) or {}
        rs_op = (rec["round_state"].get(str(opp)) or {}).get(str(r)) or {}
        mine = [a for a in rec["actions"] if int(a["p"]) == slot and a["type"] in ("PlaceTower", "UpgradeTower")]
        theirs = [a for a in rec["actions"] if int(a["p"]) == opp and a["type"] in ("PlaceTower", "UpgradeTower")]
        ev["strategy"].append(f"round {r} start: income {rs_me.get('income', '-')} vs the opponent's "
                              f"{rs_op.get('income', '-')}, cash {money(rs_me.get('cash'))} vs "
                              f"{money(rs_op.get('cash'))}, board spent {money(rs_me.get('board_spent'))} vs "
                              f"{money(rs_op.get('board_spent'))} ({rs_me.get('towers', '-')} vs "
                              f"{rs_op.get('towers', '-')} towers)")
        ev["strategy"].append(f"buys over the match (placements + upgrades): {len(mine)} vs the opponent's "
                              f"{len(theirs)}")
    if fatal["event"] == "rush":
        rx = fatal.get("reaction") or {}
        ev["strategy"].append(f"the {fatal['id']} ({counts_text(Counter(fatal['composition'] or {}))}, "
                              f"{money(fatal['cost'])}) got {rx.get('responses', 0)} defensive response(s)"
                              + (f", the first {rx['delay'] / TPS:.1f} s after its first spawn"
                                 if rx.get("delay") is not None else ""))
    foreign: list[str] = []
    if has_logs:
        dec = [d for d in R["session"]["decision"] if _is_dec(d)]
        idle = sum(1 for d in dec if not ((d.get("choices") or {}).get("emitted") or d.get("acts")))
        loadout = set(rec["players"][slot]["towers"]) if not logs_only else set()
        steps = Counter(c["key"] for d in dec for c in (d.get("candidates") or []) if c.get("kind") == "line_step"
                        and (c.get("cost") is None or not c.get("open")))
        if not logs_only:  # the loadout played is in the trace only
            foreign = sorted({k.split(":place:", 1)[1] for k in steps if ":place:" in k} - loadout)
        if dec:
            ev["strategy"].append(f"{idle} of {len(dec)} decision rows emitted nothing")
        if steps:
            ev["strategy"].append("plan (line) steps offered but never bought (cost unknown or not open): "
                                  + counts_text(Counter(dict(steps.most_common(4)))))
        if foreign:
            ev["strategy"].append(f"the line places {', '.join(foreign)}, not in the loadout played "
                                  f"({', '.join(sorted(loadout))})")
        for n in (fatal.get("decisions") or {}).get("needs", [])[:2]:
            ev["strategy"].append(f"fix need {n['label']} {money(n.get('cost'))} needed by t{n.get('needed_by')}: "
                                  f"{n.get('state')}")
    pick = next((c for c in ("enactment", "perception", "actuation", "verdict") if ev[c]), "strategy")
    nums = {"income": (rs_me.get("income"), rs_op.get("income")),
            "board": (rs_me.get("board_spent"), rs_op.get("board_spent")), "no_buys": not mine,
            "foreign": foreign}
    return {"class": pick, "evidence": ev, "checked": checked, "fix": first_fix(pick, ev, R, nums),
            "fatal": fatal["id"], "numbers": nums, "logs_only": logs_only}


def _ratio(pair: tuple[Any, Any]) -> float | None:
    a, b = pair
    try:
        return float(a) / float(b) if a is not None and b is not None and float(b) > 0 else None
    except (TypeError, ValueError):
        return None


def first_fix(pick: str, ev: dict[str, list[str]], R: dict[str, Any], nums: dict[str, Any]) -> str:
    if pick == "enactment":
        return ("make the enacted actions the planner's own: every guarded action of a decision stamped with its "
                "plan token (Decision.first_step), and no chosen candidate an invariant refuses (the Planner section "
                "names the decisions)")
    if pick == "perception":
        return ("fix the memory read named first above (the Observation field the decision row logged against the "
                "trace frame); replay the session's trace through `bloonsim.live.run replay` to pin it")
    if pick == "actuation":
        if ev["actuation"] and ev["actuation"][0].startswith("dry run"):
            return "none to the bot: a dry run sends no input (arm the next run to read a real result)"
        lead = ev["actuation"][0].split(" ", 1)[1] if ev["actuation"] else "the failing action"
        return (f"{lead.split(' (')[0].split('; ')[0]}: find why (the calibration point, the click gesture or the verify predicate) "
                "and re-run the dry chain `bloonsim.live.run replay <trace> --calib <calib>` until it has no failure")
    if pick == "verdict":
        return ("rebuild the position before the fatal moment from the trace (the D9 human-position builder, "
                "bloonsim/trace/humanpos.py) and re-run the threat finder on it to see why it judged the position "
                "held (the opponent model, the horizon or the reaction set)")
    f = R["fatal"]
    if nums.get("no_buys") and nums.get("foreign"):
        return ("give the behaviour an opening that fits the loadout played (the line's steps name towers the "
                "loadout does not have, so nothing was bought)")
    inc, brd = _ratio(nums["income"]), _ratio(nums["board"])
    if inc is not None and brd is not None and inc >= 1.2 and brd <= 0.6:
        return (f"more defence, less eco before round {f['round']}: income {inc:.1f}x the opponent's but board "
                f"{brd:.1f}x theirs when the {f['id']} came")
    if inc is not None and inc <= 0.8:
        return (f"the eco: income {inc:.1f}x the opponent's at round {f['round']} (the eco schedule against the pro "
                "income curve of docs/decision/ECO_INCOME_TARGET_2026-11-01.md)")
    if f["event"] == "rush":
        return (f"the defence against {f.get('family') or 'that'} rushes in round {f['round']}: the board at that "
                "round (compare with the pro round tables before changing the line)")
    return "the board at the fatal round (what was placed and when), against the pro openings of that map"


# ------------------------------------------------------------------------------------------------------------------
# the logs alone (no trace: the recorder left none, or --no-trace)
# ------------------------------------------------------------------------------------------------------------------
def log_lives(dec: list[dict[str, Any]], who: str) -> list[list[int]]:
    """``[[tick, lives]]`` of ``state.<who>`` over the decision rows (engine ticks, one row about every second)."""
    out = []
    for r in dec:
        if not _is_dec(r):
            continue
        t = _dec_tick(r)
        v = (((r.get("state") or {}).get(who)) or {}).get("lives")
        if t is not None and v is not None:
            out.append([int(t), int(v)])
    out.sort()
    return out


def log_round_starts(dec: list[dict[str, Any]], lat: list[dict[str, Any]]) -> dict[int, int]:
    """Round -> the first tick a decision or latency row saw it."""
    seen = [(int(_dec_tick(r)), int((r.get("state") or {}).get("round")))
            for r in dec if _is_dec(r) and _dec_tick(r) is not None
            and (r.get("state") or {}).get("round") is not None]
    seen += [(int(r["tick"]), int(r["round"])) for r in lat if r.get("tick") is not None and r.get("round") is not None]
    starts: dict[int, int] = {}
    for t, rnd in sorted(seen):
        starts.setdefault(rnd, t)
    return starts


def log_moments(dec: list[dict[str, Any]], act: list[dict[str, Any]], lives: list[list[int]], rec: dict[str, Any],
                slot: int) -> list[dict[str, Any]]:
    """The moments as far as the logs tell (log ticks): the rushes the bot's detector opened an event on (window up to
    ``RUSH_WINDOW_TICKS`` after the last wave seen; the response = the bot's first spending action) and the runs of
    lives drops of the decision rows outside them (``humanpos.leak_episodes``). A rush the bot never saw and the
    bloons that leaked are not in the logs."""
    from bloonsim.trace.dataset_tables import RUSH_WINDOW_TICKS
    from bloonsim.trace.humanpos import LEAK_GAP_TICKS, LEAK_LEAD_TICKS, leak_episodes, outcome

    lsr = _lsr()
    spends = sorted(lsr.action_tick(r) for r in lsr.sent(act) if r.get("tick") is not None and lsr._spend(r))
    out: list[dict[str, Any]] = []
    wins = []
    for k, c in enumerate(lsr.rushes(dec)):
        t0, w1 = int(c["first_tick"]), int(c["last_wave_tick"]) + RUSH_WINDOW_TICKS
        o = outcome(lives, t0 - 1, w1, 0)
        resp = [t for t in spends if t0 <= t <= w1]
        out.append({"event": "rush", "id": f"rush{k:02d}", "round": round_at(rec, slot, t0), "tick": t0,
                    "window": o["window"], "cost": c["cost"], "composition": dict(Counter(c["waves"])),
                    "family": None, "lives_before": o["lives_before"], "lives_lost": o["lives_lost"],
                    "died": bool(o["died"]), "leak_tick": o["leak_tick"], "death_tick": o["death_tick"],
                    "reaction": {"delay": (resp[0] - t0) if resp else None, "responses": len(resp)},
                    "income_before": None, "cash_before": None})
        wins.append((t0, w1))
    first = lives[0][0] if lives else 0
    n = 0
    for f0, f1, _lost in leak_episodes(lives, LEAK_GAP_TICKS):
        if any(lo <= f0 <= hi for lo, hi in wins):
            continue
        frame = max(first, f0 - LEAK_LEAD_TICKS - 1)
        o = outcome(lives, frame, f1, 0)
        out.append({"event": "leak", "id": f"leak{n:02d}", "round": round_at(rec, slot, frame + 1), "tick": frame + 1,
                    "window": o["window"], "cost": None, "composition": None, "family": None,
                    "lives_before": o["lives_before"], "lives_lost": o["lives_lost"], "died": bool(o["died"]),
                    "leak_tick": o["leak_tick"], "death_tick": o["death_tick"], "reaction": {},
                    "income_before": None, "cash_before": None})
        n += 1
    out.sort(key=lambda m: (m["tick"], m["id"]))
    return out


def loop_latency(lat: list[dict[str, Any]]) -> dict[str, Any]:
    """The decision loop's latency rows (``lat.jsonl``): frame age, think, dispatch, issue delay; deadline hits."""
    return {"rows": len(lat), **{k: qs([r.get(k) for r in lat if r.get(k) is not None])
                                 for k in ("frame_age_ms", "think_ms", "dispatch_ms", "issue_delay_ms")},
            "deadline_hits": sum(1 for r in lat if r.get("deadline_hit"))}


def read_logs(sess: dict[str, Any], *, missing: str | None = None) -> dict[str, Any]:
    """The reading of a session folder without a trace (module docstring; the sections that need the trace say so)."""
    dec, act, lat = sess["decision"], sess["actuation"], sess["latency"]
    hdr = next((r for r in dec if r.get("type") == "header"), None) or {}
    hm = hdr.get("match") or {}
    slot = sess.get("slot")
    slot = int(slot) if slot is not None else (int(hm["side"]) if hm.get("side") is not None else 0)
    me, them = log_lives(dec, "me"), log_lives(dec, "them")
    starts = log_round_starts(dec, lat)
    fin = [None, None]
    fin[slot], fin[1 - slot] = (me[-1][1] if me else None), (them[-1][1] if them else None)
    winner = (1 - slot) if (me and me[-1][1] <= 0) else (slot if (them and them[-1][1] <= 0) else None)
    ticks = sorted(int(r["tick"]) for r in lat if r.get("tick") is not None) or [t for t, _ in me] or [0]
    rec = {"kind": "session logs", "map": hm.get("map"), "match_id": hm.get("match_id"), "tick_offset": 1,
           "rounds": [{"round": r, "start": [t, t]} for r, t in sorted(starts.items())], "actions": [],
           "lives": {str(slot): me, str(1 - slot): them}, "ticks": [ticks[0], ticks[-1]],
           "result": {"final_lives": fin, "winner": winner, "ended": sess["summary"].get("ended"),
                      "final_round": max(starts) if starts else None}}
    ms = log_moments(dec, act, me, rec, slot)
    for m in ms:
        m["decisions"] = decision_view(m, dec, act, 1)
    R: dict[str, Any] = {"trace": None, "trace_missing": missing, "logs_only": True, "record": rec, "slot": slot,
                         "session": sess, "moments": ms, "fatal": fatal_moment(ms), "leaks": [], "rounds": [],
                         "replay_id": (sess.get("block") or {}).get("replay_id"), "mirrors": [], "sim": None,
                         "fork_agreement": None, "player": hm.get("player") or hdr.get("player"),
                         "actions": actions_section(act, rec, slot), "perception": None,
                         "rush_events_seen": len(rush_events_seen(dec)), "missed_rushes": [],
                         "latency": loop_latency(lat)}
    R["result"] = ("win" if winner == slot else "loss") if winner is not None else "unknown"
    R["planner"] = planner_view(R)
    R["classification"] = classify(R)
    R["verdicts"] = verdicts(R)
    return R


def read_match(trace: str | Path | None = None, session: str | Path | None = None, *, slot: int | None = None,
               sim: bool = True, sim_max_ticks: int | None = None, no_trace: bool = False) -> dict[str, Any]:
    """The reading (module docstring). With a session and no trace (none given, the one the summary names not found,
    or ``no_trace``) the reading comes from the session logs alone (:func:`read_logs`)."""
    from bloonsim.trace import dataset as DS

    sess = load_session(session) if session is not None else None
    if no_trace and sess is None:
        raise FileNotFoundError("no_trace needs a session folder")
    tpath = None if no_trace else (Path(trace) if trace is not None else (sess["trace"] if sess is not None else None))
    if tpath is None or not Path(tpath).is_file():
        if sess is None:
            raise FileNotFoundError(f"no trace: {trace}")
        return read_logs(sess, missing=None if no_trace else str(trace or sess.get("trace_name") or ""))
    tpath = Path(tpath)
    ctx = DS.open_context(tpath)
    rec, inputs_json = DS.extract(tpath, ctx)
    off = int(rec.get("tick_offset", 0) or 0)
    res = rec["result"]
    if slot is None and sess is not None and sess.get("slot") is not None:
        slot = int(sess["slot"])
    if slot is None:
        fl = res["final_lives"]
        slot = (1 - int(res["winner"])) if res["winner"] is not None else (
            1 - int(res["leader"]) if res.get("leader") is not None else 0)
        if fl[0] is None or fl[1] is None:
            slot = 0
    want: set[int] = set()
    dec = sess["decision"] if sess is not None else []
    for r in dec:
        t = _dec_tick(r) if _is_dec(r) else None
        if t is not None:
            want.update(_log_tick_frames(int(t), off))
    scan = FieldScan(ctx.trace, want)
    for fr in ctx.trace.frames():
        scan.feed(fr)
    scan.finish()
    leaks = scan.leaks(rec, ctx.gd)
    ms = moments(rec, slot)
    act = sess["actuation"] if sess is not None else []
    if sess is not None:
        for m in ms:
            m["decisions"] = decision_view(m, dec, act, off)
    fatal = fatal_moment(ms)
    R: dict[str, Any] = {"trace": str(tpath), "record": rec, "slot": slot, "session": sess, "moments": ms,
                         "fatal": fatal, "leaks": leaks, "rounds": rounds_table(rec, scan, leaks),
                         "replay_id": replay_id(ctx.trace, sess["block"] if sess else None, tpath)}
    R["result"] = ("win" if res["winner"] == slot else "loss") if res["winner"] is not None else "unknown"
    R["mirrors"] = [0, 1] if ctx.spectator else ([1 - int(ctx.local_slot)] if ctx.local_slot is not None else [])
    if sess is not None:
        R["actions"] = actions_section(act, rec, slot)
        R["perception"] = perception_check(dec, scan, slot, off)
        seen = rush_events_seen(dec)
        R["rush_events_seen"] = len(seen)
        R["missed_rushes"] = [m for m in ms if m["event"] == "rush" and not any(
            m["tick"] - RUSH_MATCH_PAD <= f + off - 1 <= m["window"][1] + RUSH_MATCH_PAD for f in seen)]
    R["sim"] = sim_view(ctx, inputs_json, slot, sim_max_ticks) if sim else None
    R["fork_agreement"] = (fork_agreement(tpath, sess["paths"].get("decision"), slot, fatal, ctx.gd)
                           if sess is not None and any(r.get("type") == "fork" for r in dec) else None)
    R["planner"] = planner_view(R)
    R["classification"] = classify(R)
    R["verdicts"] = verdicts(R)
    return R


# ------------------------------------------------------------------------------------------------------------------
# 7. verdicts vs reality (the overhaul plan's section 6 measures; log + trace arithmetic, nothing re-simulated)
# ------------------------------------------------------------------------------------------------------------------
#: a kill order is a true kill when his recorded lives lost reach this share of the finder's predicted lives taken
KILL_TRUE_FRAC = 0.5
#: a kill order's recorded window: its first landed send to its last landed send plus this many ticks (travel)
KILL_WINDOW_TAIL = 1800
#: the scan's ``max_loss`` when the header does not log one (``player._scan_param("max_loss", 10)``)
SCAN_MAX_LOSS = 10
_KILL_ORDER = re.compile(r"^t(?P<t>\d+) r(?P<r>\d+) kill (?P<label>\S+\|\S*) \$(?P<cost>\d+)")
_KILL_ISSUED = re.compile(r"^t(?P<t>\d+) r\d+ kill issued (?P<label>\S+?): ")
_KILL_START = re.compile(r"^t(?P<t>\d+): (?:race )?kill started: ")
_SCAN_FORECAST = re.compile(r"^t(?P<t>\d+) r(?P<r>\d+) scan: .*?the board loses (?P<lost>\d+) of (?P<of>\d+) lives"
                            r"(?P<dead> \(dead at t\d+\))? \[forecast t(?P<f>\d+), (?P<n>\d+) ticks\] -> (?P<then>.*)$")
_BLOONSET = re.compile(r"bloonset='(?P<b>[^']+)'")
_DEFEND = re.compile(r"defend (?P<label>\S+) \$(?P<cost>\d+)")


def plan_sets(label: str) -> dict[str, int]:
    """``20xBlackSpaced1+4xWhiteSpaced1|human|boost:first`` -> {BlackSpaced1: 20, WhiteSpaced1: 4} (``+c`` / ``+r``
    modifiers dropped: the act row names the bloonset)."""
    out: dict[str, int] = {}
    for part in label.split("|")[0].split("+"):
        m = re.match(r"(\d+)x ?(\S+)", part.strip())
        if m:
            out[m.group(2)] = out.get(m.group(2), 0) + int(m.group(1))
    return out


def plan_kills(dec: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The kills of the plan player's records (``type`` "plan", ``decision_core/player.py``): each "kill started"
    note with the last GUARANTEED KILL row of a think before it (its sends, price, the predicted lives: its damage up
    to his lives), its
    ``end`` the think that called it off or found it succeeded, the next start, or none (the log's end)."""
    out: list[dict[str, Any]] = []
    row = cur = None
    for r in dec:
        if r.get("type") != "plan":
            continue
        for x in (r.get("rows") or ()) if r.get("think") in (None, r.get("tick")) else ():
            what = str(x.get("what") or "")
            if x.get("state") == "GUARANTEED KILL":
                row = x
            elif cur is not None and x.get("state") == "taken" and ("called off" in what or "has succeeded" in what):
                cur["end"], cur = int(r["tick"]), None
        for n in r.get("notes") or ():
            m = _KILL_START.match(str(n))
            if m and row is not None:
                if cur is not None:
                    cur["end"] = int(m.group("t"))
                cur = {"tick": int(m.group("t")), "round": int(r.get("round") or 0), "label": str(row.get("what")),
                       "cost": int(row.get("cost") or 0), "predicted": min(int(row.get("damage") or 0),
                                                                           int(row.get("lives") or 0)), "think": None,
                       "plan_s": None, "end": 10 ** 9}
                out.append(cur)
    return out


def _act_why(a: dict[str, Any]) -> str | None:
    return next((g["why"] for g in a.get("gaps") or () if g.get("why")), None)


def _drop_kind(a: dict[str, Any]) -> str | None:
    reason = str(a.get("reason") or "")
    if reason.startswith("burst cancelled") or "burst cancelled" in reason[:40]:
        return "burst cancelled"
    if a.get("dropped") or reason.startswith("dropped"):
        for k in ("superseded", "stale", "burst cancelled"):
            if k in reason:
                return k
        return "dropped"
    return None


def _his_inputs(rec: dict[str, Any], side: int, lo: int, hi: int) -> list[str] | None:
    """His recorded placements / upgrades / sells / powers in frames ``lo..hi`` (the D5 record's derived inputs, the
    same frames ``kill_truth.defender_inputs`` diffs); None without a trace."""
    if rec.get("kind") == "session logs":
        return None
    out = []
    for a in rec.get("actions") or ():
        if int(a.get("p", -1)) != side or str(a.get("type")) not in DEFENSIVE_KINDS or a.get("tick") is None:
            continue
        if lo <= int(a["tick"]) <= hi:
            extra = ", ".join(f"{k} {a[k]}" for k in ("tower", "tower_type", "tower_id", "path", "power", "upgrade")
                              if a.get(k) is not None)
            out.append(f"t{a['tick']} {a['type']}" + (f" ({extra})" if extra else ""))
    return out


def verdicts(R: dict[str, Any]) -> dict[str, Any] | None:
    """Section 7: the kill orders, the scan forecasts and the eco sends of the logs against the recorded lives (the
    trace's lives series, or the decision rows' in logs-only mode). None without session logs."""
    sess = R.get("session")
    if sess is None:
        return None
    dec, act = sess["decision"], sess["actuation"]
    rec, slot = R["record"], int(R["slot"])
    off = int(rec.get("tick_offset", 0) or 0)

    def frame(t: Any) -> int:
        return int(t) + off - 1

    mine, his = rec["lives"].get(str(slot)) or [], rec["lives"].get(str(1 - slot)) or []

    def lost(series: Sequence[Sequence[int]], lo: int, hi: int) -> int | None:
        a, b = lives_at(series, lo - 1), lives_at(series, hi)
        return None if a is None or b is None else max(0, a - b)

    rows = [r for r in dec if r.get("type") == "decision" and (r.get("ids") or {}).get("tick") is not None]
    hdr = next((r for r in dec if r.get("type") == "header"), None) or {}
    comp = hdr.get("compute") or {}
    max_loss = int(comp.get("scan_max_loss") or comp.get("max_loss") or SCAN_MAX_LOSS)
    plans_of: dict[str, set[str]] = {}
    eco_of: dict[str, set[str]] = {}
    for r in rows:
        did = str(r["ids"].get("decision_id") or f"t{r['ids']['tick']}")
        for e in (r.get("choices") or {}).get("emitted") or ():
            key = str(e.get("key") or "")
            if e.get("kind") == "send_plan" and key.startswith("send:"):
                plans_of.setdefault(did, set()).add(key[5:])
            elif e.get("kind") == "eco_send" and key.startswith("eco:"):
                eco_of.setdefault(did, set()).add(key[4:])

    def bloonset(a: dict[str, Any]) -> str | None:
        m = _BLOONSET.search(str(a.get("action") or ""))
        return m.group("b") if m else None

    # -- 1. kill orders
    orders: list[dict[str, Any]] = []
    issued_at: dict[str, int] = {}
    for r in rows:
        for o in r.get("orders") or ():
            m = _KILL_ORDER.match(o)
            if m and not any(orr["label"] == m.group("label") and orr["tick"] == int(m.group("t")) for orr in orders):
                ks = r.get("kill_scan") or {}
                kd = ks.get("order") or {}
                sched = kd.get("schedule") or []
                orders.append({"tick": int(m.group("t")), "round": int(m.group("r")), "label": m.group("label"),
                               "cost": int(m.group("cost")),
                               "predicted": ks.get("lives_taken") if ks.get("best") == m.group("label") or
                               kd.get("label") == m.group("label") else None, "think": ks.get("think"),
                               "plan_s": round((int(sched[-1][0]) - int(sched[0][0])) / TPS, 2) if sched else None})
            m = _KILL_ISSUED.match(o)
            if m:
                issued_at.setdefault(m.group("label"), int(m.group("t")))
    old = len(orders)
    orders += plan_kills(dec)  # the plan player's records: its sends are those of the kill's bloonsets in its window
    for k, o in enumerate(orders):
        nxt = next((x["tick"] for x in orders[k + 1:old] if x["label"] != o["label"]), None)
        end = o.pop("end") if k >= old else issued_at.get(o["label"], nxt if nxt is not None else 10 ** 9)
        sets = plan_sets(o["label"])
        sends = [a for a in act if a.get("kind") == "SendBloons" and a.get("tick") is not None
                 and o["tick"] <= int(a["tick"]) <= end and bloonset(a) in sets
                 and (k >= old or o["label"] in plans_of.get(str(a.get("decision_id")), ()))]
        landed = [a for a in sends if a.get("ok")]
        drops = Counter(d for d in (_drop_kind(a) for a in sends) if d)
        refused = sum(1 for a in sends if not a.get("ok") and not _drop_kind(a))
        wall = [float(a["t_first_input"]) for a in landed if a.get("t_first_input") is not None]
        vt = [int(a.get("verify_tick") or a["tick"]) for a in landed]
        lo = frame(min(vt)) if vt else frame(o["tick"])
        hi = (frame(max(vt)) if vt else frame(o["tick"])) + KILL_WINDOW_TAIL
        got = lost(his, lo, hi)
        pred = o["predicted"]
        if landed and pred and got is not None and got >= KILL_TRUE_FRAC * float(pred):
            verdict = "true kill"
        elif drops.get("burst cancelled"):
            verdict = "cancelled"
        elif landed:
            verdict = "false kill"
        else:
            verdict = "unsent"
        o.update(sends=len(sends), planned=sum(sets.values()), landed=len(landed), refused=refused,
                 dropped=dict(drops), first_to_last_s=round(max(wall) - min(wall), 2) if len(wall) > 1 else
                 (0.0 if wall else None), window=[lo, hi], recorded=got, verdict=verdict,
                 his_inputs=_his_inputs(rec, 1 - slot, lo, hi) if verdict == "false kill" else None)
    # -- 2. scan forecasts (one row per forecast tick; the order lines repeat it while it stands)
    fc: dict[int, dict[str, Any]] = {}
    for r in rows:
        for o in r.get("orders") or ():
            m = _SCAN_FORECAST.match(o)
            if not m:
                continue
            f = int(m.group("f"))
            x = fc.get(f)
            dm = _DEFEND.search(m.group("then"))
            if x is None:
                x = fc[f] = {"tick": int(m.group("t")), "round": int(m.group("r")), "forecast_tick": f,
                             "forecast": int(m.group("lost")), "of": int(m.group("of")),
                             "dead": bool(m.group("dead")), "horizon": int(m.group("n")), "fix": None, "fix_cost": None}
            if dm and x["fix"] is None:
                x["fix"], x["fix_cost"] = dm.group("label"), int(dm.group("cost"))
    fixes = sorted(((int(a.get("verify_tick") or a["tick"]), a) for a in act if a.get("ok") and a.get("tick") is not None
                    and _act_why(a) == "fix:scan"), key=lambda ta: ta[0])  # equal ticks: never compare the dicts
    forecasts = []
    for f, x in sorted(fc.items()):
        failing = x["dead"] or x["forecast"] > max_loss
        lo, hi = frame(f), frame(f + x["horizon"])
        got = lost(mine, lo, hi)
        bought = next((t for t, a in fixes if f <= int(a["tick"]) <= f + x["horizon"]), None) if x["fix"] else None
        if got is None:
            v = "unknown"
        elif failing:
            v = "true forecast" if got > 0 else ("averted (fix bought)" if bought is not None else "false alarm")
        else:
            v = "true forecast" if got <= max_loss else "miss"
        forecasts.append({**x, "failing": failing, "window": [lo, hi], "recorded": got, "bought": bought is not None,
                          "bought_tick": bought, "verdict": v})
    # -- 3. eco sends while the latest forecast was failing
    fticks = [(x["tick"], x) for x in forecasts]
    eco_rows = []
    for a in act:
        if a.get("kind") != "SendBloons" or not a.get("ok") or a.get("tick") is None:
            continue
        if bloonset(a) not in eco_of.get(str(a.get("decision_id")), ()):
            continue
        t = int(a["tick"])
        i = bisect.bisect_right([ft for ft, _ in fticks], t) - 1
        if i < 0 or not fticks[i][1]["failing"]:
            continue
        x = fticks[i][1]
        price = float((a.get("effect") or {}).get("price") or 0.0)
        eco_rows.append({"tick": t, "round": round_at(rec, slot, frame(t)), "bloonset": bloonset(a), "spent": price,
                         "forecast": x["forecast"], "forecast_tick": x["forecast_tick"], "dead": x["dead"]})
    # -- summary: the plan's section 6 measures
    farms: dict[Any, int] = {}
    farm_sales = 0
    r10 = None
    for a in sorted((a for a in act if a.get("ok") and a.get("tick") is not None), key=lambda a: int(a["tick"])):
        eff = a.get("effect") or {}
        tid = eff.get("tower_id")
        if a.get("kind") == "PlaceTower" and "BananaFarm" in str(a.get("action")):
            farms[tid] = 0
        elif a.get("kind") == "UpgradeTower" and tid in farms and round_at(rec, slot, frame(a["tick"])) <= 10:
            farms[tid] = max(farms[tid], int(eff.get("tier") or 0))
        elif a.get("kind") == "SellTower" and (tid in farms or "BananaFarm" in str(a.get("action"))):
            farm_sales += 1
    r10 = sum(1 for v in farms.values() if v >= 2)
    cov = [r for r in rows if "coverage" in json.dumps(r.get("choices") or {}) + json.dumps(r.get("status") or {})]
    kb = ((sess.get("summary") or {}).get("actuator") or {}).get("kill_burst")
    kill_drops = Counter()
    for o in orders:
        for k, n in o["dropped"].items():
            kill_drops[k] += n
    vc = Counter(o["verdict"] for o in orders)
    fvc = Counter(x["verdict"] for x in forecasts)
    over = [o for o in orders if o["first_to_last_s"] is not None and o["plan_s"] is not None]
    summary = {"kill_orders": len(orders), "true_kill": vc["true kill"], "false_kill": vc["false kill"],
               "unsent": vc["unsent"], "cancelled": vc["cancelled"],
               "kill_sends_dropped_superseded_stale": kill_drops["superseded"] + kill_drops["stale"],
               "kill_sends_dropped": dict(kill_drops), "executor_kill_burst": kb,
               "max_first_to_last_s": max((o["first_to_last_s"] for o in over), default=None),
               "max_over_plan_s": max((round(o["first_to_last_s"] - o["plan_s"], 2) for o in over), default=None),
               "forecasts": len(forecasts), "true_forecast": fvc["true forecast"], "false_alarm": fvc["false alarm"],
               "averted": fvc["averted (fix bought)"], "miss": fvc["miss"],
               "eco_in_danger": round(sum(e["spent"] for e in eco_rows), 2), "eco_in_danger_n": len(eco_rows),
               "farms_t2_by_r10": r10, "farms": len(farms), "farm_sales": farm_sales,
               "ace_coverage": f"{len(cov)} decision rows" if cov else "not logged"}
    return {"max_loss": max_loss, "kills": orders, "forecasts": forecasts, "eco": eco_rows, "summary": summary,
            "lives_source": "decision rows (logs only)" if rec.get("kind") == "session logs" else "trace"}


# ------------------------------------------------------------------------------------------------------------------
# markdown
# ------------------------------------------------------------------------------------------------------------------
def _md_verdicts(R: dict[str, Any], L: list[str]) -> None:
    V = R.get("verdicts")
    L += ["## 7. Verdicts vs reality", ""]
    if V is None:
        L += ["No session logs: the bot's verdicts are not known.", ""]
        return
    L.append(f"Recorded lives from the {V['lives_source']}; the scan's max_loss {V['max_loss']}; a kill is true when "
             f"his recorded lives lost reach {int(100 * KILL_TRUE_FRAC)} % of the predicted (window: first to last "
             f"landed send + {KILL_WINDOW_TAIL} ticks).")
    L += ["", "### Kill orders", ""]
    if not V["kills"]:
        L += ["No kill order.", ""]
    else:
        L += ["| tick | round | plan | cost | predicted | sends landed / planned | refused | dropped | first-to-last s "
              "(plan s) | recorded lost | verdict |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for o in V["kills"]:
            L.append(f"| t{o['tick']} | {o['round']} | {_cell(o['label'])} | {money(o['cost'])} | {o['predicted']} | "
                     f"{o['landed']} / {o['planned']} | {o['refused']} | {_cell(counts_text(Counter(o['dropped'])))} | "
                     f"{o['first_to_last_s']} ({o['plan_s']}) | {o['recorded']} | **{o['verdict']}** |")
        L.append("")
        for o in V["kills"]:
            if o["verdict"] == "false kill":
                hi = o["his_inputs"]
                L.append(f"* False kill t{o['tick']} {o['label']}: his recorded inputs in frames {o['window'][0]}-"
                         f"{o['window'][1]}: " + ("no trace" if hi is None else ("; ".join(hi[:12]) or "none")
                                                  + (f" (+{len(hi) - 12} more)" if len(hi) > 12 else "")) + ".")
        L.append("")
    L += ["### Scan forecasts", ""]
    if not V["forecasts"]:
        L += ["No scan forecast.", ""]
    else:
        L += ["| tick | round | forecast lost (of) | fix | cost | bought | tick bought | recorded lost | verdict |",
              "|---|---|---|---|---|---|---|---|---|"]
        for x in V["forecasts"]:
            L.append(f"| t{x['tick']} | {x['round']} | {x['forecast']} ({x['of']}{', dead' if x['dead'] else ''}) | "
                     f"{_cell(x['fix'])} | {money(x['fix_cost']) if x['fix_cost'] is not None else ''} | "
                     f"{'y' if x['bought'] else 'n'} | {'t' + str(x['bought_tick']) if x['bought_tick'] else ''} | "
                     f"{x['recorded']} | {x['verdict']} |")
        L.append("")
    L += ["### Eco during danger", ""]
    if not V["eco"]:
        L += ["No eco send while the latest forecast was failing.", ""]
    else:
        L += ["| tick | round | send | $ | forecast lost |", "|---|---|---|---|---|"]
        for e in V["eco"]:
            L.append(f"| t{e['tick']} | {e['round']} | {e['bloonset']} | {money(e['spent'])} | {e['forecast']}"
                     f"{' (dead)' if e['dead'] else ''} |")
        L.append(f"| total | | {len(V['eco'])} sends | {money(V['summary']['eco_in_danger'])} | |")
        L.append("")
    S = V["summary"]
    L += ["### Measures (plan section 6)", ""]
    L.append(f"* Kill orders: {S['kill_orders']} (true {S['true_kill']}, false {S['false_kill']}, unsent "
             f"{S['unsent']}, cancelled {S['cancelled']}).")
    L.append(f"* Kill sends dropped by the actuator as superseded or stale: {S['kill_sends_dropped_superseded_stale']}"
             f" (target 0; all drops: {counts_text(Counter(S['kill_sends_dropped'])) or 'none'}; executor kill_burst: "
             f"{S['executor_kill_burst'] if S['executor_kill_burst'] is not None else 'not logged'}).")
    L.append(f"* First-to-last send of an order: max {S['max_first_to_last_s']} s, max over plan "
             f"{S['max_over_plan_s']} s (target <= plan + 3 s).")
    L.append(f"* Scan forecasts: {S['forecasts']} (true {S['true_forecast']}, false alarm {S['false_alarm']}, averted "
             f"by a bought fix {S['averted']}, miss {S['miss']}).")
    L.append(f"* Eco dollars spent while the survival scan forecast > max_loss: {money(S['eco_in_danger'])} "
             f"({S['eco_in_danger_n']} sends; target $0).")
    L.append(f"* Farms: {S['farms_t2_by_r10']} at tier >= 2 by round 10 (of {S['farms']} placed; target >= 2); farm "
             f"sales: {S['farm_sales']}.")
    L.append(f"* Ace (any aircraft) spot coverage: {S['ace_coverage']}.")
    L.append("")


def _num(v: Any, nd: int = 3) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return _cell(v)


def _md_planner(R: dict[str, Any], L: list[str]) -> None:
    """[overhaul v2] The planner's decisions (the records' ``plan`` key), the strategy block per round and the
    loop's enactor guard (lat.jsonl ``guard_refused`` / ``guard``)."""
    P = R.get("planner")
    L += ["## Planner", ""]
    if P is None:
        L += ["No session logs: the planner's decisions are not known.", ""]
        return
    if not P["rows"] and not P["guard"] and not any(b["fidelity"] for b in P["rounds"]):
        L += ["No planner record and no guard refusal (a log from before the v2 planner).", ""]
        return
    rows = P["rows"]
    L.append(f"{len(rows)} planner decision(s); refusals by rule: {counts_text(Counter(P['refusals'])) or 'none'}; "
             f"the enactor guard refused {P['guard_refused']} action(s); chosen plans an invariant refused: "
             f"{len(P['chosen_refused'])}.")
    L.append("")
    if rows:
        L += ["| tick | round | cash | chosen | kind | V | V hold | H | forks | wall ms | refusals (rule: label) | "
              "guard refused |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for x in rows[:PLAN_TABLE_ROWS]:
            refs = "; ".join(f"{rule}: {lab}" for rule, lab in x["refusals"])
            L.append(f"| t{x['tick']} | {x['round'] if x['round'] is not None else '-'} | {money(x['cash'])} | "
                     f"{_cell(x['chosen']) or '-'}{' (refused)' if x['chosen_refused'] else ''} | {x['kind']} | "
                     f"{_num(x['V'])} | {_num(x['V_hold'])} | "
                     f"{'t' + str(x['horizon']) if x['horizon'] is not None else '-'} | "
                     f"{x['forks'] if x['forks'] is not None else '-'} | {_num(x['wall_ms'], 0)} | {_cell(refs)} | "
                     f"{x['guard_refused'] or ''} |")
        if len(rows) > PLAN_TABLE_ROWS:
            L.append(f"| (+{len(rows) - PLAN_TABLE_ROWS} more: the JSON has every row) | | | | | | | | | | | |")
        L.append("")
    L += ["### Strategy by round", ""]
    order = {k: i for i, k in enumerate(PLAN_KINDS)}
    for b in P["rounds"]:
        kinds = sorted(b["kinds"].items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))
        L.append(f"* Round {b['round'] if b['round'] >= 0 else '?'}: chosen "
                 + (", ".join(f"{k} {n}" for k, n in kinds) or "none")
                 + f"; refusals {counts_text(Counter(b['refusals'])) or 'none'}"
                 + (f"; fidelity: {'; '.join(_cell(f) for f in b['fidelity'][:3])}"
                    + (f" (+{len(b['fidelity']) - 3} more)" if len(b["fidelity"]) > 3 else "")
                    if b["fidelity"] else "") + ".")
    L.append("")
    L += ["### Enactor guard", ""]
    if not P["guard"]:
        L += ["No action refused by the guard.", ""]
    else:
        for g in P["guard"]:
            L.append(f"* t{g['tick']} {g['decision_id']}: {g['refused']} refused"
                     + (f" ({'; '.join(_cell(n) for n in g['notes'])})" if g["notes"] else ""))
        L.append("")


def _cell(x: Any) -> str:
    return "" if x is None else str(x).replace("|", "\\|")


def markdown(R: dict[str, Any]) -> str:
    if R.get("logs_only"):
        return markdown_logs(R)
    rec = R["record"]
    slot, opp = R["slot"], 1 - R["slot"]
    sess = R["session"]
    us = "us" if sess is not None else f"slot {slot}"
    them = "opponent" if sess is not None else f"slot {opp}"
    who_us = "us" if sess is not None else "the reading side"
    who_them = "the opponent" if sess is not None else "the other side"
    pl = rec["players"]
    L = [f"# Match reading: {Path(R['trace']).stem}", ""]
    # 1. match
    # the trace's room, else the arena the live runner entered (summary.json ``arena.arena``)
    room = (rec.get("room") or {}).get("name") or (((sess or {}).get("summary") or {}).get("arena") or {}).get("arena")
    t0, t1 = rec["ticks"]
    L += ["## 1. Match", ""]
    L.append(f"* Map **{rec['map']}**, mode {rec['mode']} ({rec['ruleset']}), arena room "
             f"{room or 'not recorded'}, kind {rec['kind']}.")
    for s, who in ((slot, who_us), (opp, who_them)):
        p = pl[s]
        nm = f" `{p['name']}`" if p.get("name") else ""
        L.append(f"* {who[0].upper() + who[1:]}: slot {s}{nm}, {p['side']} side: {', '.join(p['towers'])}; powers "
                 f"{', '.join(p['powers']) or '-'}.")
    res = rec["result"]
    L.append(f"* Result for {us}: **{R['result']}** (final lives {res['final_lives'][slot]} vs "
             f"{res['final_lives'][opp]}, ended by {res['ended']}); rounds reached {res['final_round']}; duration "
             f"{clock(int(t1) - int(t0))} ({int(t1) - int(t0)} ticks).")
    L.append(f"* Battles TV replay id: {R['replay_id'] or 'none in the trace'}.")
    if sess is not None:
        b = sess["block"]
        L.append(f"* Session `{sess['id']}` ({b.get('cmd')}), {'armed' if sess.get('armed') else 'not armed'}"
                 f"{', dry run' if sess.get('dry_run') else ''}, stop: {b.get('stop')}; logs: "
                 + ", ".join(f"{k} `{Path(v).name}`" for k, v in sess["paths"].items() if v) + ".")
        if tables_note(sess):
            L.append(tables_note(sess))
    else:
        L.append("* No session logs: the bot-side sections (3, 4 decisions, 6 perception / actuation / verdict) are "
                 f"empty; the reading follows slot {slot} (" + ("the loser" if res["winner"] is not None else
                                                                "the side that ended with fewer lives") + ").")
    L.append("")
    # 2. rounds
    L += ["## 2. Round by round", "",
          f"Lives at the round's end, cash and income at its start, the board at its end (type path0-path1), the sends "
          f"made that round, lives lost that round and the bloons that leaked ({us} / {them}).", "",
          f"| round | start | lives {us} | lives {them} | cash {us} | cash {them} | income {us} | income {them} | "
          f"economy {us} | economy {them} | "
          f"board {us} | board {them} | sends {them} | sends {us} | lost {us} (leaked) | lost {them} (leaked) |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in R["rounds"]:
        a, b = r["p"][slot], r["p"][opp]

        def board(x: dict[str, Any]) -> str:
            return counts_text(Counter(x["towers"] or []), "; ") if x.get("towers") else "-"

        def lost(x: dict[str, Any]) -> str:
            if not x.get("lost"):
                return "0" if x.get("lost") == 0 else "-"
            return f"{x['lost']}" + (f" ({counts_text(x['leaked'])})" if x["leaked"] else "")

        def sends(x: dict[str, Any]) -> str:
            return (counts_text(x["sends"]) + f" ({money(x['sends_cost'])})") if x["sends"] else "-"

        L.append("| " + " | ".join("-" if c is None else _cell(c) for c in (
            r["round"], clock(r["start"]), a.get("lives"), b.get("lives"), money(a.get("cash")), money(b.get("cash")),
            a.get("income"), b.get("income"), money(a.get("economy")), money(b.get("economy")), board(a), board(b),
            sends(b), sends(a), lost(a), lost(b))) + " |")
    L.append("")
    if R.get("mirrors"):
        L += [f"Slot(s) {', '.join(str(s) for s in R['mirrors'])} are mirrors in this trace (network copies): their "
              "cash is a lagging copy and their leaked bloons are approximate or missing (the copies are removed by "
              "network sync before the exit, the lives arrive by event).", ""]
    # 3. actions
    L += ["## 3. The bot's actions", ""]
    if sess is None:
        L += ["No session logs.", ""]
    else:
        _md_actions(R, L)
    # 4. moments
    L += ["## 4. The moments that mattered", ""]
    ms = R["moments"]
    if not ms:
        L += [f"No rush against {us} and no leak episode.", ""]
    else:
        _md_moments_table(R, L)
        if sess is None:
            L += ["No session logs: the bot's decisions are not read.", ""]
        else:
            _md_moment_decisions(R, L)
            L.append(f"* Rush events the bot opened: {R['rush_events_seen']}; rushes against {us} without one: "
                     f"{len(R['missed_rushes'])}"
                     + (" (" + ", ".join(f"{m['id']} t{m['tick']}" for m in R["missed_rushes"]) + ")"
                        if R["missed_rushes"] else "") + ".")
            _md_sends_not_made(R, L)
    # 5. sim
    L += ["## 5. The sim's view", ""]
    S = R["sim"]
    if S is None:
        L.append("* The engine replay was not run (--no-sim).")
    else:
        L.append(f"* Replayed {S['frames']} frames (up to trace tick {S['last_tick']}) with the trace's derived "
                 f"inputs; not compared: {', '.join(S['ignore']) or 'nothing'}."
                 + (f" {S['ended']}." if S["ended"] else ""))
        for s, who in ((slot, who_us), (opp, who_them)):
            f = S["first"].get(s)
            lv = S["lives"].get(s)
            L.append(f"* Slot {s} ({who}): " + (f"first divergence t{f['tick']} ({clock(f['tick'])}) {f['field']} "
                                                f"real {f['real']!r} sim {f['sim']!r}" if f else "no divergence")
                     + "; lives timeline: " + (f"diverges at t{lv['tick']} ({clock(lv['tick'])}): real {lv['real']} "
                                               f"sim {lv['sim']}" if lv else "reproduced")
                     + (" (spectated: lives are inputs, SetLives)" if S["spectator"] else "") + ".")
        if S["rejected_n"]:
            L.append(f"* The sim rejected {S['rejected_n']} derived action(s): "
                     + "; ".join(_cell(x) for x in S["rejected"][:3]))
    fa = R.get("fork_agreement")
    if sess is None:
        L.append("* The bot's fork at the fatal moment: no session logs.")
    elif fa is None:
        L.append("* The bot's fork at the fatal moment: the decision log has no fork.")
    elif fa["rows"]:
        for r in fa["rows"][:6]:
            L.append(f"* The bot's fork {r['key']} ({_cell(r['plan'])}): predicted {r['predicted']} lives lost, "
                     f"recorded {r['recorded']}" + ("" if r["clean"] else f" (flagged {', '.join(r['flags'])})"))
    else:
        L.append("* No field / threat fork of the log covers the fatal moment "
                 f"(threat coverage {fa['coverage'].get('matched', 0)} of {fa['coverage'].get('rushes', 0)}).")
    L.append("")
    _md_classification(R, L)
    _md_verdicts(R, L)
    _md_planner(R, L)
    return "\n".join(L) + "\n"


def _md_actions(R: dict[str, Any], L: list[str]) -> None:
    """Section 3's body (the actuation log)."""
    A = R["actions"]
    if A["dry_run"]:
        L += ["Dry run: no input reached the game ('ok' = planned and run on the dry backend, not verified).", ""]
    L += [f"{A['rows']} actuation rows.", "", "| kind | ok | failed | refused | plan error | reasons |",
          "|---|---|---|---|---|---|"]
    for k, c in A["kinds"].items():
        L.append(f"| {k} | {c.get('ok', 0)} | {c.get('failed', 0)} | {c.get('refused', 0)} | "
                 f"{c.get('plan error', 0)} | {_cell('; '.join(f'{x} ({n})' for x, n in (A['reasons'].get(k) or {}).items()))} |")
    if not A["kinds"]:
        L.append("| (none) | | | | | |")
    L.append("")
    for key, label in (("frame_to_input_ms", "frame to first input"),
                       ("click_to_verified_ms", "first input to the verifying frame"),
                       ("frame_to_verified_ms", "frame to the verifying frame")):
        q = A[key]
        L.append(f"* Latency, {label}: n {q['n']}" + (f", p50 {q['p50']} ms, p90 {q['p90']} ms, max {q['max']} ms"
                                                      if q["n"] else "") + ".")
    L.append("")
    if A["not_ok"]:
        L += ["Every action that was not ok:", "", "| tick | round | kind | status | reason | action |",
              "|---|---|---|---|---|---|"]
        for x in A["not_ok"]:
            L.append(f"| {x['tick']} | {x['round']} | {x['kind']} | {x['status']} | {_cell(x['reason'][:100])} | "
                     f"{_cell(x['action'])} |")
        L.append("")


def _md_moments_table(R: dict[str, Any], L: list[str]) -> None:
    L += [f"| moment | round | first tick | what | cost | lives before | lost | died | first defensive response |",
          "|---|---|---|---|---|---|---|---|---|"]
    for m in R["moments"]:
        what = counts_text(Counter(m["composition"] or {})) if m["event"] == "rush" else "leak episode"
        rx = m.get("reaction") or {}
        resp = (f"{rx['delay'] / TPS:.1f} s ({rx.get('responses')} responses)" if rx.get("delay") is not None
                else ("none" if m["event"] == "rush" else "-"))
        L.append(f"| {m['id']}{' (fatal)' if R['fatal'] is m else ''} | {m['round']} | {m['tick']} "
                 f"({clock(m['tick'])}) | {_cell(what)} | {money(m['cost'])} | {m['lives_before']} | "
                 f"{m['lives_lost']} | {'yes' if m['died'] else ''} | {resp} |")
    L.append("")


def _md_moment_decisions(R: dict[str, Any], L: list[str]) -> None:
    """The decision rows over the moments that cost lives (and the fatal one)."""
    shown = sorted([m for m in R["moments"] if (m["lives_lost"] or 0) > 0 or m is R["fatal"]],
                   key=lambda m: -(m["lives_lost"] or 0))[:5]
    for m in sorted(shown, key=lambda m: m["tick"]):
        d = m["decisions"]
        L.append(f"**{m['id']}** (round {m['round']}, {clock(m['tick'])}, lost {m['lives_lost']}"
                 f"{', died' if m['died'] else ''}): {d['decisions']} decision rows from "
                 f"{MOMENT_LEAD_TICKS / TPS:.0f} s before to the end of its window.")
        L.append("")
        if d["thinks"]:
            for t in d["thinks"][:6]:
                L.append(f"* t{t['tick']} {t['role']} think, {t['forks']} forks: {_cell(t['answer'])}")
        else:
            L.append("* no threat think finished in the window")
        L.append(f"* forks: {d['forks']}" + (f", verdicts {d['fork_verdicts']}" if d["forks"] else "")
                 + (f", earliest break tick {d['break_tick']}" if d["break_tick"] is not None else "")
                 + (f" (the match's first lost life: {m['leak_tick']})" if m["leak_tick"] is not None else ""))
        for n in d["needs"]:
            L.append(f"* fix need {n['label']} {money(n.get('cost'))}, needed by t{n.get('needed_by')}, "
                     f"state {n.get('state')}, source {n.get('source')}")
        L.append(f"* defensive actions in the window: {d['defensive']} ({d['defensive_ok_before_leak']} "
                 "verified before the first lost life)"
                 + (f"; not ok: {len(d['defensive_not_ok'])}" if d["defensive_not_ok"] else ""))
        if d["holds"]:
            L.append(f"* holds: {counts_text(Counter(d['holds']))}")
        if d["emitted"]:
            L.append(f"* emitted: {counts_text(Counter(d['emitted']))}; licences: "
                     f"{counts_text(Counter(d['gates'])) or '-'}")
        for p in (d.get("plan_lines") or [])[:6]:
            L.append(f"* plan: {_cell(p[:160])}")
        L.append("")


def _md_sends_not_made(R: dict[str, Any], L: list[str]) -> None:
    A = R["actions"]
    L.append(f"* Sends the bot wanted but could not make (SendBloons plan errors, the arena send panel "
             f"still pending in the layout): {A['sends_not_made']}"
             + (f" ({'; '.join(f'{k} x{n}' for k, n in A['sends_not_made_reasons'].items())})"
                if A["sends_not_made"] else "") + ".")
    L.append("")


def markdown_logs(R: dict[str, Any]) -> str:
    """The reading of :func:`read_logs` (no trace): the trace's sections say so in one line each."""
    sess = R["session"]
    rec, res = R["record"], R["record"]["result"]
    slot, opp = R["slot"], 1 - R["slot"]
    b = sess["block"]
    L = [f"# Match reading: session {sess['id']} (logs only)", ""]
    L += ["## 1. Match", ""]
    L.append(f"* Map **{rec['map'] or 'not logged'}**, match `{rec.get('match_id') or '-'}`, we are slot {slot} "
             f"(player {R.get('player') or '-'}).")
    L.append("* No trace: " + (f"`{R['trace_missing']}` was not found" if R.get("trace_missing") else
                               "the reading was asked without one")
             + "; this reading comes from the session logs alone (summary.json, act.jsonl, lat.jsonl, dec.jsonl.gz).")
    t0, t1 = rec["ticks"]
    L.append(f"* Result for us: **{R['result']}** (final lives {res['final_lives'][slot]} vs "
             f"{res['final_lives'][opp]} in the last decision row, ended: {res['ended'] or '-'}); rounds reached "
             f"{res['final_round']}; logged ticks {t0}-{t1} ({clock(int(t1) - int(t0))}).")
    L.append(f"* Session `{sess['id']}` ({b.get('cmd')}), {'armed' if sess.get('armed') else 'not armed'}"
             f"{', dry run' if sess.get('dry_run') else ''}, stop: {b.get('stop')}; logs: "
             + ", ".join(f"{k} `{Path(v).name}`" for k, v in sess["paths"].items() if v) + ".")
    if tables_note(sess):
        L.append(tables_note(sess))
    L.append("* The opponent's board and loadout: no trace.")
    L.append("")
    L += ["## 2. Round by round", "", "No trace: the round-by-round table of both players needs the recorder's trace.",
          ""]
    L += ["## 3. The bot's actions", ""]
    _md_actions(R, L)
    q = R["latency"]
    L.append(f"* Decision loop ({q['rows']} lat.jsonl rows; deadline hits {q['deadline_hits']}): "
             + "; ".join(f"{label} " + (f"p50 {q[k]['p50']} ms, p90 {q[k]['p90']} ms, max {q[k]['max']} ms"
                                         if q[k]["n"] else "n 0")
                         for k, label in (("frame_age_ms", "frame age"), ("think_ms", "think"),
                                          ("dispatch_ms", "dispatch"), ("issue_delay_ms", "issue delay"))) + ".")
    L.append("")
    L += ["## 4. The moments that mattered", "",
          "From the logs: the rushes the bot opened an event on and the runs of lives drops of the decision rows "
          "(lives are read about once a second; the bloons that leaked and a rush the bot never saw need the trace).",
          ""]
    if not R["moments"]:
        L += ["No rush event and no lives drop in the decision log.", ""]
    else:
        _md_moments_table(R, L)
        _md_moment_decisions(R, L)
    L.append(f"* Rush events the bot opened: {R['rush_events_seen']}; rushes it never saw: no trace.")
    _md_sends_not_made(R, L)
    L += ["## 5. The sim's view", "", "No trace: the engine replay and the bot's forks against what happened need the "
          "trace.", ""]
    _md_classification(R, L)
    _md_verdicts(R, L)
    _md_planner(R, L)
    return "\n".join(L) + "\n"


def _md_classification(R: dict[str, Any], L: list[str]) -> None:
    C = R["classification"]
    L += ["## 6. Classification", ""]
    if C["class"] is None:
        L += ["Nothing to classify: no life lost.", ""]
    else:
        f = R["fatal"]
        L.append(f"The fatal moment: **{f['id']}** (round {f['round']}, {clock(f['tick'])}, lost {f['lives_lost']}"
                 f"{', died' if f['died'] else ''}). Class: **{C['class']}**"
                 + (" (from logs only)" if C.get("logs_only") else "") + ".")
        L.append("")
        for line in C["evidence"][C["class"]]:
            L.append(f"* {line}")
        L.append("")
        L.append("The checks, in chain order (enactment, perception, actuation, verdict, strategy: the earliest with "
                 "evidence is the class):")
        L.append("")
        for c in ("enactment", "perception", "actuation", "verdict"):
            if c in C["checked"]:
                mark = " (evidence found)" if C["evidence"][c] else ""
                L.append(f"* {c}: {C['checked'][c]}{mark}")
        if C["class"] != "strategy":
            L.append("* strategy: " + "; ".join(C["evidence"]["strategy"][:2]))
        L.append("")
        L.append(f"**First fix:** {C['fix']}.")
        L.append("")


def to_json(R: dict[str, Any]) -> dict[str, Any]:
    """The reading without the bulky inputs (record series / actions, session rows)."""
    out = {k: v for k, v in R.items() if k not in ("record", "session")}
    rec = R["record"]
    out["record"] = {k: rec.get(k) for k in ("match_id", "kind", "map", "mode", "ruleset", "sides", "players", "room",
                                             "result", "ticks", "tick_offset")}
    s = R["session"]
    out["session"] = None if s is None else {k: s.get(k) for k in ("dir", "id", "slot", "trace_name", "paths", "armed",
                                                                   "dry_run")}
    return json.loads(json.dumps(out, default=lambda o: dict(o) if isinstance(o, Counter) else str(o)))


def main(argv: Sequence[str] | None = None, out: Any = print) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--session", default=None, help="the live runner's session folder (summary.json + logs)")
    ap.add_argument("--trace", default=None, help="the match's .btrace (default: the one the summary names)")
    ap.add_argument("--slot", type=int, default=None, help="the reading side (default: the session's slot / the loser)")
    ap.add_argument("--md", default=None, help="also write the markdown here")
    ap.add_argument("--json", default=None, help="also write the reading as JSON here")
    ap.add_argument("--no-sim", action="store_true", help="skip the engine replay (section 5)")
    ap.add_argument("--sim-max-ticks", type=int, default=None, help="replay at most this many ticks")
    ap.add_argument("--no-trace", action="store_true",
                    help="read the session logs alone even when the summary's trace exists")
    a = ap.parse_args(argv)
    if a.session is None and a.trace is None:
        ap.error("give --session and / or --trace")
    try:
        R = read_match(a.trace, a.session, slot=a.slot, sim=not a.no_sim, sim_max_ticks=a.sim_max_ticks,
                       no_trace=a.no_trace)
    except FileNotFoundError as e:
        out(f"match_reading: {e}")
        return 2
    text = markdown(R)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(text, encoding="utf-8")
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(to_json(R), indent=1), encoding="utf-8")
    out(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
