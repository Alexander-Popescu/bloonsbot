"""Human positions as a test set (ROADMAP D9; AlphaGo methods scoping §2f, §3 stage 6, §4 "D9
builder" (doc removed 2026-11-06); DESIGN "Human positions (D9)"): positions just before every human rush and every human leak of a recorded
real match, the recorded outcome, the kill / vulnerability finders' verdicts on the same position, and how often they
agree. Human data is a test set here, never policy training data (§2f).

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py run      # traces -> fixture, forks, report
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py report   # the report from the stored files

**Builder** (:func:`build_trace`). One D5 extraction of the trace (:func:`bloonsim.trace.dataset.extract`: the match
record and the derived inputs), then:

* *rush positions*: every D5 rush event (:func:`bloonsim.trace.dataset_tables.rush_events`); the position is the
  state just before the rush's first send (the send's stamp tick ``S``: the state after every tick before ``S``, as
  :func:`bloonsim.decision.positions.replay_to_tick` defines a position); the plan is the rush's sends as recorded
  (the sender's ``SendBloons`` of the cluster at their stamps, with the receiver's queue head / end ticks) plus a
  Bloon Boost the sender fired inside it;
* *leak positions*: every leak episode (lives drops of one field less than :data:`LEAK_GAP_TICKS` apart) that does not
  start inside a rush's lives window against that field; the position is :data:`LEAK_LEAD_TICKS` before the first
  lost life; the plan is the attacker's sends from there to the episode's last drop (none: the no-rush baseline);
* the recorded outcome (lives before, after, lost, died, leak and death ticks, the lives timeline) over the D5 window
  (a rush: its first send to ``RUSH_WINDOW_TICKS`` after its last spawn; a leak: its episode) and the defender's
  recorded reaction (D5: the defensive actions after the first rush spawn, the delay to the first one).

**Re-sync rule** (ALPHAGO §4). The positions are replayed from the trace's derived actions, alongside the trace, with
the diff's comparison (:func:`replay_snapshots`, the loop of :func:`bloonsim.trace.diff.run_diff` with the D5
validation's ignores) and the state cloned at every position tick. The first divergence of the sim from the trace at
or before the position's last frame disqualifies the position as *not reproducible*, recorded with its cause (trace
frame, slot, field, real / sim values); a divergence after the position but inside its outcome window is recorded
(``diverged_in_window``) and makes a disagreement's cause "unreproducible". A reproducible position whose state the
native engine cannot fork (``fast.bridge.check_supported``) is recorded with that reason (``native``) and not labelled.

**Ticks.** Every tick in a position's ``human`` group is an engine tick: the stamp of an action (it applies in that
tick's step) and the tick of a lives change (the step it happened in), as the finders' ``leak_tick`` / ``death_tick``
count; trace frame ``f`` <-> engine tick ``f - tick_offset`` (``source.offset``). ``PositionRecord.tick`` is the
state's tick ``S`` (``ms.tick == S``; its last frame is ``S - 1 + offset``). The fork base is the replayed state with
the configuration of a participant (``spectator`` / ``local_slot`` / ``sandbox`` cleared: the native engine runs
neither a spectator nor a client match; the live loop's ``fork_config`` does the same).

**Labeller** (:func:`label_positions`). For every reproducible position the batch forker
(:func:`bloonsim.match.forks.run_forks`) runs the kill finder's lattice unit on the recorded plan from the attacker's
side (:class:`HumanKillSpec`: baseline, no reaction, the joint robustness sets, the first reaction alone) and the
vulnerability finder's unit from the defender's side (:class:`HumanVulnSpec`: baseline, no reaction, the joint
monotone set, the first catalogue reaction alone): the records are ``declog.ForkRecord`` with ``ids.role = "batch"``,
the same schema and verdict semantics as play, and equal to a direct ``find_kill`` / ``find_vulnerabilities`` call on
the same (plan, reaction set) (``tests/decision/test_d9_humanpos.py``). ``forks.py`` has no hook for a given plan list,
so the two unit classes here replace its lattice step by the recorded plan (:func:`_human_units`, installed only for
the call); everything else (jobs, phases, the frozen-defender cap, the records) is the batch forker's own code.

**Judgement** (:func:`judge`), per position and finder, ``agree`` / ``disagree`` / ``unjudged``:

* ``kill`` (the attacker's question "does this rush kill"): the finder predicts *lethal* when the no-reaction fork
  kills and every joint robustness set still kills (``find_kill``'s robust kill), *survives* when the no-reaction
  fork holds or the kill is fragile; unresolved / error forks are unjudged. Recorded: the defender died in the window.
* ``vuln`` (the defender's question "would my reaction hold it"): *held* when any reaction set's fork held
  (``find_vulnerabilities``' ``held_by``), else the joint (or no-reaction) fork's ``broken`` / ``dead``; recorded:
  ``dead`` when the defender died, ``broken`` when it lost more than the fork's tolerance + allowance, else ``held``;
  agreement is held vs not held.
* ``leak`` (leak positions only): the no-reaction (or baseline) fork loses a life, as the defender did.

A disagreement's cause class (first that applies; the others that apply are listed in its ``also``):
``unreproducible`` (the sim diverged inside the outcome window),
``plan`` (the fork could not play the recorded plan: a send refused, a sender power the plan cannot express, other
attacker sends in the window), ``horizon`` (the lives recorded inside the deciding fork's own window agree with the
finder: the difference comes after the fork ended, or the fork was cut by the frozen-defender cap), ``reaction`` (the
defender's recorded response differs from the finder's reaction sets: it acted when the fork did not, or the fork's
reactions are not what the human did), ``belief`` (reserved: the labels are on the exact replayed state, both fields
are exact in a spectator trace, so a belief-vs-truth cause cannot occur until positions are labelled on the belief),
``other``.

**Report** (:func:`agreement_report`, :func:`report_markdown`): per trace the positions found, reproducible or not
with causes; per finder agree / disagree / unjudged; every disagreement with its cause; the recorded human reaction
delays (first defensive action after a rush's first spawn) as a distribution, the B8 opponent reaction-delay model
input (``killfinder.defender_delay`` reads the same quantity from ``OpponentPriors``).

**Files.** The test set (``tests/decision/fixtures/d9_human_positions.jsonl``): a ``header`` line (schema, builder
version, parameters, the traces with size and sha256, the rebuild command), then one ``position`` line per position: a
:class:`~bloonsim.decision.declog.PositionRecord` (``kind = "human"``) plus its ``human`` group (event, sides, sends,
outcome, reaction, reproducibility). ``read_positions`` of :mod:`bloonsim.decision.positions` reads the lines as
position records. The traces are git-ignored: the file stores positions + outcomes only; rebuilding the states needs the
traces (``docs/ground_truth/RUNBOOK.md`` §10; :data:`DEFAULT_TRACES`).
"""

from __future__ import annotations

import bisect
import contextlib
import dataclasses
import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

from bloonsim.match.forks import KillSpec, VulnSpec

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.declog import PositionRecord
    from bloonsim.decision.rushes import RushPlan
    from bloonsim.match.state import MatchState
    from bloonsim.trace.dataset import TraceContext
    from bloonsim.trace.inputs import TimedAction

SCHEMA = "bloonsim-human-positions"
SCHEMA_VERSION = 1
#: bump when the builder changes what a position contains (the header records it)
BUILDER_VERSION = 1
REPORT_SCHEMA = "bloonsim-d9-agreement"
KIND = "human"
#: lives drops of one field closer than this are one leak episode
LEAK_GAP_TICKS = 600
#: a leak position is this many ticks before the episode's first lost life
LEAK_LEAD_TICKS = 300
#: the configuration fields cleared on a fork base (a participant's match; the native engine refuses the others).
#: [d9-aims] ``hand_aim`` "auto": the replay runs "off" (:data:`REPLAY_CONFIG`, the real game's aims only); the fork
#: plays the bot's aim stand-in for towers nobody aimed, while a tower a recorded ``SetAimPoint`` aimed carries
#: ``flags["hand_aimed"]`` from the replay and keeps its recorded aim
FORK_CONFIG: dict[str, Any] = {"spectator": False, "local_slot": None, "sandbox": False, "hand_aim": "auto"}
#: [d9-aims] the configuration fields set on the replay alongside the trace (``trace.dataset.replay``'s rule)
REPLAY_CONFIG: dict[str, Any] = {"hand_aim": "off"}
#: the replay's ignores on top of the trace context's (D5 validation: a mirror's cash is a lagging network copy)
REPLAY_IGNORE: tuple[str, ...] = ("player.cash", "player.income")
#: the human traces of the recorder registry (``tests/trace_real/_traces.py``), relative to the traces root
DEFAULT_TRACES: dict[str, str] = {
    "tv_mine_arena": "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
    "tv_park_arena": "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
    "tv_swamp_speed_bananza": "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace",
    "private_wattle_P1": "validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace",
}
FIXTURE = "tests/decision/fixtures/d9_human_positions.jsonl"
FORKS_FIXTURE = "tests/decision/fixtures/d9_human_forks.jsonl.gz"
REPORT_JSON = "docs/decision/results/d9_agreement.json"
REPORT_MD = "docs/decision/results/d9_agreement.md"
REBUILD = ('python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py run  (the traces under '
           'game_data/traces, docs/ground_truth/RUNBOOK.md §10)')
FINDERS = ("kill", "vuln", "leak")
CAUSES = ("unreproducible", "plan", "horizon", "reaction", "belief", "other")
#: the defensive human actions a reaction is made of (D5 ``DEFENSIVE_TYPES``) -> the finders' reaction kinds
_HUMAN_KIND = {"PlaceTower": "buy", "UpgradeTower": "buy", "SellTower": "sell", "SetTargeting": "target",
               "UseAbility": "ability", "TowerCommand": "ability", "ActivatePower": "power"}


# ------------------------------------------------------------------------------------------------------------------
# specs: the batch forker's specs with the recorded plan in place of the lattice
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HumanKillSpec(KillSpec):
    """The kill lattice unit with the position's recorded plan as its only plan (the attacker's side). Defaults: the
    no-rush baseline, the no-reaction fork, every joint robustness set and the first reaction alone, for the plan
    whatever the no-reaction verdict (``sets_when="always"``: the reaction analysis needs the joint fork of a held
    plan too); the defender model is ``find_kill``'s direct default (``killfinder.REACTIONS``, delay 0)."""

    sets: tuple[str, ...] = ("none", "joint", "single")
    sets_when: str = "always"


@dataclass(frozen=True)
class HumanVulnSpec(VulnSpec):
    """The vulnerability lattice unit with the recorded plan (the defender's side): baseline, no reaction, the joint
    monotone set and the first catalogue reaction alone; tolerance 10 % of the defender's lives (``VulnSpec``)."""

    sets: tuple[str, ...] = ("none", "joint", "single")
    sets_when: str = "always"


def default_specs() -> list[Any]:
    return [HumanKillSpec(), HumanVulnSpec()]


# ------------------------------------------------------------------------------------------------------------------
# events: rushes and leaks of a match record (pure functions of the D5 record)
# ------------------------------------------------------------------------------------------------------------------

def _lives_at(lives: Sequence[Sequence[int]], frame: int) -> int | None:
    ticks = [int(t) for t, _ in lives]
    i = bisect.bisect_right(ticks, int(frame)) - 1
    return int(lives[i][1]) if i >= 0 else (int(lives[0][1]) if lives else None)


def outcome(lives: Sequence[Sequence[int]], f0: int, f1: int, offset: int) -> dict[str, Any]:
    """The recorded outcome on one field between trace frames ``f0`` (the position's last frame) and ``f1``: lives
    before / after (the minimum) / lost, died, the engine ticks of the first lost life and of the death, the lives
    timeline (engine tick, lives) of the changes, and the class ``lethal`` / ``leaked`` / ``held``."""
    before = _lives_at(lives, f0)
    drops = [(int(t), int(v)) for t, v in lives if f0 < int(t) <= f1]
    after = min([before] + [v for _, v in drops]) if before is not None else None
    leak = next((t - offset for t, v in drops if before is not None and v < before), None)
    death = next((t - offset for t, v in drops if v <= 0), None)
    lost = (before - after) if before is not None and after is not None else None
    died = after is not None and after <= 0
    cls = "lethal" if died else ("held" if lost == 0 else "leaked")
    return {"class": cls, "lives_before": before, "lives_after": after, "lives_lost": lost, "died": died,
            "leak_tick": leak, "death_tick": death, "window": [int(f0) + 1 - offset, int(f1) - offset],
            "lives": [[t - offset, v] for t, v in drops]}


def leak_episodes(lives: Sequence[Sequence[int]], gap: int = LEAK_GAP_TICKS) -> list[tuple[int, int, int]]:
    """``(first drop frame, last drop frame, lives lost)`` of every run of lives drops less than ``gap`` frames apart
    (a rise, e.g. a mirror's correction, ends nothing and is not a drop)."""
    out: list[list[int]] = []
    prev = None
    for t, v in lives:
        t, v = int(t), int(v)
        if prev is not None and v < prev:
            if out and t - out[-1][1] < gap:
                out[-1][1] = t
                out[-1][2] += prev - v
            else:
                out.append([t, t, prev - v])
        prev = v
    return [tuple(e) for e in out]  # type: ignore[misc]


def _boost_power() -> str:
    from bloonsim.analysis._core import BLOON_BOOST

    return BLOON_BOOST


def _send_rows(rec: dict[str, Any], sender: int, f_lo: int, f_hi: int, offset: int) -> list[dict[str, Any]]:
    """The sender's derived ``SendBloons`` with trace ticks in ``[f_lo, f_hi]``, each with its wave's head / end (the
    receiver's queue, matched in order by tick and variant), all in engine ticks."""
    acts = [a for a in rec["actions"] if a["type"] == "SendBloons" and int(a["p"]) == sender
            and f_lo <= int(a["tick"]) <= f_hi]
    queue: dict[tuple, list[dict[str, Any]]] = {}
    for s in rec["sends"]:
        if int(s["p"]) == sender and f_lo <= int(s["tick"]) <= f_hi:
            queue.setdefault((int(s["tick"]), s["bloonset"], bool(s["camo"]), bool(s["regen"])), []).append(s)
    out = []
    for a in acts:
        k = (int(a["tick"]), a.get("bloonset"), bool(a.get("camo")), bool(a.get("regen")))
        w = queue.get(k, [])
        s = w.pop(0) if w else None
        out.append({"tick": int(a["tick"]) - offset, "bloonset": a.get("bloonset"), "camo": bool(a.get("camo")),
                    "regrow": bool(a.get("regen")), "cost": a.get("cost"), "eco": a.get("eco"),
                    "head": (int(s["head"]) - offset) if s is not None and s.get("head") is not None else None,
                    "end": (int(s["end"]) + 1 - offset) if s is not None and s.get("end") is not None else None,
                    "queued": s is not None})
    return out


def _sender_powers(rec: dict[str, Any], sender: int, f_lo: int, f_hi: int, offset: int) -> tuple[dict | None, list]:
    """(the Bloon Boost the plan plays, the other offensive powers it cannot) fired by the sender in the window."""
    boost, other = None, []
    for a in rec["actions"]:
        if a["type"] != "ActivatePower" or int(a["p"]) != sender or not (f_lo <= int(a["tick"]) <= f_hi):
            continue
        if a.get("category") not in ("Bloon", "Sabotage"):
            continue
        e = {"tick": int(a["tick"]) - offset, "power": a.get("power"), "category": a.get("category"),
             "tracker_only": bool(a.get("tracker_only"))}
        if a.get("power") == _boost_power() and boost is None and not e["tracker_only"]:
            boost = e
        else:
            other.append(e)
    return boost, other


def find_events(rec: dict[str, Any], *, lead: int = LEAK_LEAD_TICKS, gap: int = LEAK_GAP_TICKS) -> list[dict[str, Any]]:
    """Every rush and leak event of a D5 match record with its position tick, plan sends, outcome and reaction (the
    ``human`` group of a position, without the reproducibility fields; module docstring)."""
    from bloonsim.trace import dataset_tables as DT

    off = int(rec.get("tick_offset", 0) or 0)
    first, last = int(rec["ticks"][0]), int(rec["ticks"][1])
    out: list[dict[str, Any]] = []
    rushes = DT.rush_events(rec)
    for k, e in enumerate(rushes):
        a, d = int(e["sender"]), int(e["defender"])
        t0 = int(e["tick"])
        t1 = t0 + int(e["span"])
        sends = _send_rows(rec, a, t0, t1, off)
        boost, other = _sender_powers(rec, a, t0, int(e["spawn_end"]), off)
        w1 = int(e["window_end"])
        extra = [s for s in rec["sends"] if int(s["p"]) == a and t1 < int(s["tick"]) <= w1]
        out.append({
            "event": "rush", "id": f"rush{k:02d}", "attacker": a, "defender": d, "round": int(e["round"]),
            "dt": int(e["dt"]), "tick": t0 - off, "frame": t0 - 1, "sends": sends, "boost": boost,
            "powers_not_played": other, "extra_sends": len(extra),
            "cost": float(e["cost"]), "family": e["family"], "composition": e["composition"],
            "boosted": bool(e["boosted"]), "income_before": e.get("income_before"),
            "cash_before": e.get("cash_before"),
            "outcome": outcome(rec["lives"][str(d)], t0 - 1, w1, off),
            "reaction": {"first_spawn": int(e["first_spawn"]) - off, "delay": e["reaction_delay"],
                         "power_delay": e["power_delay"], "responses": int(e["responses"]),
                         "response": list(e["response"])},
            "d5": {"lives_before": e["lives_before"], "lives_after": e["lives_after"], "lives_lost": e["lives_lost"],
                   "held": e["held"], "died": e["died"], "window_end": w1 - off},
        })
    wins = {p: [(int(e["tick"]), int(e["window_end"])) for e in rushes if int(e["defender"]) == p] for p in (0, 1)}
    n = 0
    for d in (0, 1):
        a = 1 - d
        for f_first, f_last, lost in leak_episodes(rec["lives"][str(d)], gap):
            if any(lo <= f_first <= hi for lo, hi in wins[d]):
                continue
            frame = max(first, f_first - int(lead) - 1)
            sends = _send_rows(rec, a, frame + 1, f_last, off)
            boost, other = _sender_powers(rec, a, frame + 1, f_last, off)
            out.append({
                "event": "leak", "id": f"leak{n:02d}", "attacker": a, "defender": d,
                "round": _round_at(rec, d, frame), "dt": None, "tick": frame + 1 - off, "frame": frame,
                "sends": sends, "boost": boost, "powers_not_played": other, "extra_sends": 0,
                "cost": float(sum(float(s["cost"] or 0.0) for s in sends)), "family": None, "composition": None,
                "boosted": boost is not None, "income_before": None, "cash_before": None,
                "outcome": outcome(rec["lives"][str(d)], frame, min(last, f_last), off),
                "reaction": {"first_spawn": None, "delay": None, "power_delay": None, "responses": 0, "response": []},
                "d5": None,
            })
            n += 1
    out.sort(key=lambda e: (e["tick"], e["defender"], e["id"]))
    return out


def _round_at(rec: dict[str, Any], slot: int, frame: int) -> int:
    from bloonsim.trace.dataset import round_of

    starts = {int(r["round"]): int(r["start"][slot]) for r in rec["rounds"] if r["start"][slot] is not None}
    return int(round_of(starts, int(frame))[0])


# ------------------------------------------------------------------------------------------------------------------
# the replay: the diff's loop with a state clone at every position tick
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class ReplayResult:
    """States at the wanted ticks (``ms.tick == t``, before that tick's actions), the first divergence (trace frame,
    slot, the first differences) and how far the comparison went."""

    states: dict[int, "MatchState"] = field(default_factory=dict)
    diverged: bool = False
    frame: int | None = None
    slot: int | None = None
    differences: list[str] = field(default_factory=list)
    first: dict[str, Any] | None = None
    frames_compared: int = 0
    last_frame: int | None = None
    rejected: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def divergence(self) -> dict[str, Any] | None:
        if not self.diverged:
            return None
        return {"frame": self.frame, "slot": self.slot, **(self.first or {}), "differences": self.differences[:6],
                "rejected_before": self.rejected[:6]}


def replay_snapshots(ctx: "TraceContext", actions: Sequence["TimedAction"], ticks: Iterable[int], *,
                     until_frame: int | None = None, tol: float = 1e-5,
                     ignore: Sequence[str] = REPLAY_IGNORE) -> ReplayResult:
    """Run ``actions`` through the simulator alongside the trace exactly as :func:`bloonsim.trace.dataset.replay`
    (``trace.diff.run_diff``: same match, overrides, RNG sync, comparison and ignores) and clone the state at every
    tick of ``ticks`` (before that tick's actions are submitted). Stops at the first divergence or after
    ``until_frame``."""
    from bloonsim.engine.phases import Phase
    from bloonsim.match.snapshot import clone_state
    from bloonsim.trace import diff as D
    from bloonsim.trace import inputs as I
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    from bloonsim.trace.view import Names, canonical, compare

    tr = ctx.trace
    gd = ctx.gd
    offset = int(ctx.offset)
    ig = list(ctx.ignore) + [p for p in ignore if p not in ctx.ignore]
    slot_ignore = {s: D.ignore_for_slot(ig, s) for s in (0, 1)}
    sim_xform = D.rect_inverse_xform(tr.match) if ctx.xform else None
    match, _rr = D._new_match(dataclasses.replace(ctx.config, **REPLAY_CONFIG), gd, I.REF_ORDINAL,
                              [a for a in actions if a.late],
                              [a for a in actions if a.rng_after])
    ms = match.state
    ex = SimExporter(gd, dead=match.phase_overrides[Phase.CLEAN_TARGETS])
    queue = sorted((a for a in actions if not a.late), key=lambda a: a.tick)
    want = sorted(set(int(t) for t in ticks))
    out = ReplayResult()
    qi = wi = 0
    seen: list[set[int]] = [set(), set()]

    def snap() -> None:
        nonlocal wi
        while wi < len(want) and want[wi] <= ms.tick:
            if want[wi] == ms.tick:
                out.states[ms.tick] = clone_state(ms, drop_events=True)
            wi += 1

    def submit_due() -> None:
        nonlocal qi
        while qi < len(queue) and queue[qi].tick <= ms.tick:
            ta = queue[qi]
            if ta.tracker_only:
                D.use_power_tracker(ms, ta)
            else:
                match.submit(ta.player, [ta.action], at_tick=ms.tick)
            qi += 1

    for t, by_slot in D.group_ticks(tr.frames()):
        target = t - offset + 1
        if target < 1:
            continue
        if until_frame is not None and t > until_frame:
            break
        while ms.tick < target and ms.result is None:
            snap()
            submit_due()
            match.step()
        if ms.tick != target:
            out.notes.append(f"sim ended at tick {ms.tick} (result {ms.result}) before trace frame {t}")
            break
        nm = Names.of_trace(tr)  # per frame, as run_diff (type names may arrive with later records)
        for s, fr in by_slot.items():  # the diff's RNG sync: a tower's RNG from the game when it first appears
            real_towers = [tw for tw in fr.towers if not tw["removed"]]
            for i, st in enumerate(D.listed_sim_towers(ms.sides[s])):
                if st.id in seen[s]:
                    continue
                seen[s].add(st.id)
                if i < len(real_towers) and nm.tower(real_towers[i]["type"]) == st.type_name:
                    st.rng_state = int(real_towers[i]["rng"])
        sims = {fr.slot: fr for fr in sim_frames(ex, ms, tuple(sorted(by_slot)))}
        simnames = Names(ex.tower_names, ex.power_names, 0, 1)
        out.last_frame = t
        for s in sorted(by_slot):
            out.frames_compared += 1
            if s not in slot_ignore:
                slot_ignore[s] = D.ignore_for_slot(ig, s)
            diffs = list(compare(canonical(by_slot[s], nm, None), canonical(sims[s], simnames, sim_xform), tol=tol,
                                 ignore=slot_ignore[s]))
            if diffs:
                out.diverged, out.frame, out.slot = True, t, s
                out.differences = [str(x) for x in diffs[:12]]
                f0 = diffs[0]
                out.first = {"path": f0.path, "label": f0.label, "real": _jsonable(f0.real), "sim": _jsonable(f0.sim)}
                break
        if out.diverged:
            break
    if not out.diverged and ms.result is None:
        snap()  # positions at the tick right after the last compared frame
    for res in ms.action_results:
        if not res.accepted:
            out.rejected.append(f"tick {res.tick} player {res.player} {type(res.action).__name__}: "
                                f"{res.reason.value if res.reason else '?'}")
    return out


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    return repr(v)


def compact_config(config: Any) -> dict[str, Any]:
    """The fork configuration as a position's ``config`` group: map, sides, loadouts, seed, mode and ruleset always,
    every other ``MatchConfig`` field (and every sub-field of ``unknowns`` / ``visibility``) only where it differs
    from the default (the state is rebuilt from the trace, not from this; the full form repeated per position was
    60 % of the file)."""
    from bloonsim.decision.positions import config_dict

    full = config_dict(config)
    base = config_dict(type(config)(map_name=config.map_name, loadouts=config.loadouts))

    def diff(a: Any, b: Any) -> Any:
        if isinstance(a, dict) and isinstance(b, dict):
            return {k: diff(v, b.get(k)) for k, v in a.items() if v != b.get(k)}
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            return [diff(x, y) for x, y in zip(a, b)]
        return a

    keep = ("map_name", "map_sides", "loadouts", "seed", "mode", "ruleset")
    return {k: (diff(v, base.get(k)) if k in ("unknowns", "visibility") else v) for k, v in full.items()
            if k in keep or v != base.get(k)}


def fork_state(ms: "MatchState") -> "MatchState":
    """The fork base of a replayed state: a clone with the participant's configuration (:data:`FORK_CONFIG`)."""
    from bloonsim.match.snapshot import clone_state

    fs = clone_state(ms, drop_events=True)
    fs.config = dataclasses.replace(fs.config, **FORK_CONFIG)
    return fs


def native_reason(ms: "MatchState", gd: "GameData") -> str | None:
    """Why the native engine cannot fork ``ms`` (None: it can)."""
    from bloonsim.fast.bridge import check_supported

    try:
        r = check_supported(ms, gd)
    except Exception as e:  # noqa: BLE001 - the check itself failing is a reason too
        return f"{type(e).__name__}: {e}"
    return None if r is None else str(r)


# ------------------------------------------------------------------------------------------------------------------
# the recorded plan
# ------------------------------------------------------------------------------------------------------------------

def recorded_plan(human: dict[str, Any], ms: "MatchState", gd: "GameData") -> "RushPlan | None":
    """The recorded sends as a :class:`~bloonsim.decision.rushes.RushPlan` relative to ``ms`` (the attacker's
    sends at their stamps, the waves' recorded head / end ticks, the recorded Bloon Boost; priced by the engine quote
    of the attacker's catalogue at the position). None without sends."""
    from bloonsim.analysis._core import SendOrder
    from bloonsim.analysis.sends import catalogue
    from bloonsim.decision.reactions import send_rbe
    from bloonsim.decision.rushes import RushPlan

    rows = list(human.get("sends") or ())
    if not rows:
        return None
    a = int(human["attacker"])
    cat = {v.key: v for v in catalogue(ms, a, gd, include_locked=True)}
    sends, ticks, starts, pops = [], [], [], []
    cost = eco = 0.0
    rbe = 0
    comp: list[list[Any]] = []
    for r in rows:
        so = SendOrder(str(r["bloonset"]), camo=bool(r["camo"]), regrow=bool(r["regrow"]))
        sends.append(so)
        ticks.append(int(r["tick"]))
        if r.get("head") is not None:
            starts.append(int(r["head"]))
        if r.get("end") is not None:
            pops.append(int(r["end"]))
        key = so.bloonset + ("+c" if so.camo else "") + ("+r" if so.regrow else "")
        v = cat.get(key)
        cost += float(v.cost) if v is not None else float(r.get("cost") or 0.0)
        eco += float(v.eco) if v is not None else float(r.get("eco") or 0.0)
        rbe += int(v.rbe) if v is not None else int(send_rbe(gd, so.bloonset))
        if comp and comp[-1][0] == key:
            comp[-1][1] += 1
        else:
            comp.append([key, 1])
    b = human.get("boost")
    boost_tick = int(b["tick"]) if b else None
    first_spawn = min(starts) if starts else ticks[0]
    return RushPlan(sends=tuple(sends), purchase_ticks=tuple(ticks), wave_starts=tuple(starts),
                    wave_pops=tuple(pops), first_spawn_tick=int(first_spawn), boost_tick=boost_tick,
                    composition=tuple((k, n) for k, n in comp), spacing="recorded",
                    boost="recorded" if boost_tick is not None else "none", fraction=1.0, level=0,
                    cost=round(cost, 2), eco=round(eco, 4), rbe=int(rbe), prior=0.0, tick0=int(ms.tick),
                    family=("recorded",))


# ------------------------------------------------------------------------------------------------------------------
# the builder
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class TraceBuild:
    """One trace: its positions (file lines), the fork bases and recorded plans of the labelled ones by position id,
    the D5 record, the replay summary and the game data the forks need."""

    key: str
    path: Path
    lines: list[dict[str, Any]]
    states: dict[str, "MatchState"]
    plans: dict[str, "RushPlan | None"]
    rec: dict[str, Any]
    replay: dict[str, Any]
    gd: "GameData"
    info: dict[str, Any] = field(default_factory=dict)

    def positions(self) -> list["PositionRecord"]:
        from bloonsim.decision.declog import PositionRecord

        return [PositionRecord.from_dict(x) for x in self.lines]


def trace_info(path: Path, rel: str | None = None) -> dict[str, Any]:
    from bloonsim.trace.dataset import sha256_file

    return {"trace": rel or path.name, "name": path.name, "size": path.stat().st_size, "sha256": sha256_file(path)}


def build_trace(path: str | Path, key: str | None = None, *, rel: str | None = None, replay: bool = True,
                lead: int = LEAK_LEAD_TICKS, gap: int = LEAK_GAP_TICKS, ctx: "TraceContext | None" = None,
                sha: bool = True, actions: Sequence["TimedAction"] | None = None) -> TraceBuild:
    """The positions of one trace (module docstring "Builder", "Re-sync rule"). ``replay=False``: events and outcomes
    only (no simulator run; every position's ``reproducible`` is None). ``actions``: replay these instead of the
    trace's derived inputs (a perturbed replay; the events still come from the trace)."""
    from bloonsim.decision.positions import config_dict, position_id
    from bloonsim.decision.declog import PositionRecord
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I

    path = Path(path)
    ctx = ctx or DS.open_context(path)
    rec, inputs_json = DS.extract(path, ctx)
    if actions is None:
        actions, _ = I.from_json(inputs_json)
    events = find_events(rec, lead=lead, gap=gap)
    key = key or path.stem
    info = trace_info(path, rel) if sha else {"trace": rel or path.name, "name": path.name}
    off = int(ctx.offset)
    rr: ReplayResult | None = None
    if replay and events:
        until = max(max(int(e["outcome"]["window"][1]) + off for e in events), max(int(e["frame"]) for e in events))
        rr = replay_snapshots(ctx, actions, [int(e["tick"]) for e in events], until_frame=until)
    cfg = compact_config(dataclasses.replace(ctx.config, **FORK_CONFIG))
    lines, states, plans = [], {}, {}
    for e in events:
        h = dict(e)
        S = int(e["tick"])
        if rr is None:
            h.update(reproducible=None, divergence=None, diverged_in_window=None, native=None)
        else:
            div = rr.divergence()
            ok = (not rr.diverged or int(rr.frame) > int(e["frame"])) and S in rr.states
            h["reproducible"] = bool(ok)
            h["divergence"] = div if (rr.diverged and not ok) else None
            if not ok and not rr.diverged:
                h["divergence"] = {"frame": None, "note": "; ".join(rr.notes) or "state not reached"}
            w_end = int(e["outcome"]["window"][1]) + off
            h["diverged_in_window"] = bool(ok and rr.diverged and int(rr.frame) <= w_end)
            h["window_divergence"] = div if h["diverged_in_window"] else None
            h["native"] = None
        pos = PositionRecord(kind=KIND, map=str(rec["map"]), side=int(e["defender"]),
                             # (keys in sorted order: the id joins the values in dict order and the files sort keys)
                             params={"match": rec["match_id"], "position": e["id"]}, config=cfg,
                             source={"trace": info["trace"], "trace_sha256": info.get("sha256"), "key": key,
                                     "tag": rec["match_id"], "frame": int(e["frame"]), "offset": off,
                                     "mode": rec["mode"], "ruleset": rec["ruleset"], "kind": rec["kind"]},
                             tick=S)
        pid = position_id(pos)
        if rr is not None and h["reproducible"]:
            fs = fork_state(rr.states[S])
            why = native_reason(fs, ctx.gd)
            h["native"] = why
            if why is None:
                states[pid] = fs
                plans[pid] = recorded_plan(h, fs, ctx.gd)
        lines.append({**pos.to_dict(), "human": h})
    summary = {"positions": len(lines), "rushes": sum(1 for e in events if e["event"] == "rush"),
               "leaks": sum(1 for e in events if e["event"] == "leak")}
    if rr is not None:
        summary.update(diverged=rr.diverged, divergence=rr.divergence(), frames_compared=rr.frames_compared,
                       last_frame=rr.last_frame, notes=rr.notes)
    return TraceBuild(key=key, path=path, lines=lines, states=states, plans=plans, rec=rec, replay=summary,
                      gd=ctx.gd, info={**info, "match_id": rec["match_id"], "map": rec["map"], "mode": rec["mode"],
                                       "ruleset": rec["ruleset"], "kind": rec["kind"], "offset": off,
                                       "ticks": rec["ticks"], "result": rec["result"]})


# ------------------------------------------------------------------------------------------------------------------
# the labeller: run_forks with the recorded plan
# ------------------------------------------------------------------------------------------------------------------

def _unit_classes() -> tuple[type, type]:
    from bloonsim.match import forks as FK

    class _HumanKillUnit(FK._KillUnit):
        """``forks._KillUnit`` from the attacker's side (``pos.side`` is the defender) with the recorded plan in
        place of the lattice; ``start`` is the parent's with ``self.plans = [plan]``."""

        def __init__(self, pos: Any, ms: Any, spec: Any, level: Any, gd: Any, executor: Any, behaviour: Any,
                     plan: Any) -> None:
            super().__init__(pos, ms, spec, level, gd, executor, behaviour)
            self.me = 1 - int(pos.side)
            self.recorded = plan

        def start(self) -> list[Any]:
            from bloonsim.decision import killfinder
            from bloonsim.decision.killfinder import KillFinder

            ms, me, spec = self.ms, self.me, self.spec
            self.cash = float(ms.players[me].cash) if self.level == FK.LEVEL_CASH else float(self.level)
            reactions = killfinder.REACTIONS if spec.reactions is None else tuple(spec.reactions)
            dforks = killfinder.DEFENDER_FORKS if spec.defender_forks is None else int(spec.defender_forks)
            kf = KillFinder(ms, 1 - me, self.gd, sim_s=float(spec.sim_s), reactions=reactions,
                            attacker_cash=self.cash, executor=self.executor, reaction_delay=int(spec.reaction_delay),
                            places=bool(spec.places), defender_forks=dforks)
            self.forker = kf
            self.plans = [self.recorded] if self.recorded is not None else []
            new: list[Any] = []
            if spec.baseline:
                hz = max((kf.horizon_end(p) for p in self.plans), default=kf.horizon_end(None))
                bjob = kf.kill_job(None, end_tick=max(hz, kf.horizon_end(None)))
                self.baseline = FK._Item(None, "baseline", "baseline", bjob)
                new.append(self.baseline)
            new.extend(FK._Item(p, "none", "none", kf.kill_job(p)) for p in self.plans)
            self.phase = "none"
            return self._queue(new)

    class _HumanVulnUnit(FK._VulnUnit):
        """``forks._VulnUnit`` with the recorded plan in place of ``opponent_plans``; without a plan the baseline
        alone (a leak position the attacker sent nothing into); ``start`` is the parent's otherwise."""

        def __init__(self, pos: Any, ms: Any, spec: Any, level: Any, gd: Any, executor: Any, behaviour: Any,
                     plan: Any) -> None:
            super().__init__(pos, ms, spec, level, gd, executor, behaviour)
            self.recorded = plan

        def start(self) -> list[Any]:
            from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, reaction_catalogue
            from bloonsim.decision.vulnfinder import (VulnForker, _Triggers, eco_stream, plain_prices,
                                                      reaction_sets)

            ms, me, spec, gd = self.ms, self.me, self.spec, self.gd
            self.cash = float(ms.players[1 - me].cash) if self.level == FK.LEVEL_CASH else float(self.level)
            pol = ReactionPolicy(gd, me, spec.reaction_config if spec.reaction_config is not None
                                 else ReactionConfig())
            self.policy = pol
            tol = int(spec.tolerance) if spec.tolerance is not None else int(int(ms.players[me].lives)
                                                                             * float(spec.tolerance_frac))
            vf = VulnForker(ms, me, gd, sim_s=float(spec.sim_s), attacker_cash=self.cash, tolerance=tol,
                            period=int(spec.period), stamp_delay=int(spec.stamp_delay), executor=self.executor)
            vf.set_eco_stream(eco_stream(pol, ms, me, gd))
            self.forker = vf
            self.plans = [self.recorded] if self.recorded is not None else []
            cat_all = reaction_catalogue(vf._ms, gd, me, pol.cfg)
            self.catalogue = [r for r in cat_all if not r.reserved]
            vf.lethal_check = len(self.catalogue) < len(cat_all)
            _, self.joint, _ = reaction_sets(self.catalogue, int(spec.max_pairs),
                                             power_last=float(pol.cfg.power_scarcity) > 0.0)
            rbe_gate = max(float(pol.cfg.min_rbe), float(spec.gate_frac) * min((p.rbe for p in self.plans),
                                                                                default=0))
            trig = _Triggers(gd, None, kind=str(spec.trigger), rbe=rbe_gate)
            if spec.trigger == "class":
                base = {pol.bloon_of(w[2]) for w in pol.window if len(w) > 2 and w[2]}
                base |= {pol.bloon_of(n) for _, n in vf._pre if n}
                trig.base = frozenset(b for b in base if b)
            if pol.cfg.power_gate:
                trig.gate_powers(plain_prices(ms, 1 - me, gd), float(pol.cfg.power_min_price),
                                 float(pol.cfg.power_price_frac), min((p.cost for p in self.plans), default=0.0))
            self.trig = trig
            self.at = int(ms.tick)
            self.leaks = None
            if spec.baseline:
                hz = max((vf.horizon_end(p) for p in self.plans), default=vf.horizon_end(None))
                bjob = vf.vuln_job(None, pol.fork_copy((), self.at, trig.for_plan(None)), set_key="baseline",
                                   end_tick=hz, allowance=0)
                self.baseline = FK._Item(None, "baseline", "baseline", bjob)
                self.phase = "baseline"
                return self._queue([self.baseline])
            return self._after_baseline()

    return _HumanKillUnit, _HumanVulnUnit


@contextlib.contextmanager
def _human_units(plans: dict[str, Any]) -> Iterator[None]:
    """``forks._units`` yielding the human units for :class:`HumanKillSpec` / :class:`HumanVulnSpec` (the plan of
    each position from ``plans`` by position id) and the batch forker's own units for any other spec; restored on
    exit."""
    from bloonsim.decision.positions import position_id
    from bloonsim.match import forks as FK

    kill_cls, vuln_cls = _unit_classes()
    orig = FK._units

    def units(pairs: Any, specs: Any, gd: Any, executor: Any, behaviour: Any) -> Iterator[Any]:
        for pos, ms in pairs:
            if ms is None:
                continue
            for spec in specs:
                for level in spec.levels:
                    if isinstance(spec, HumanKillSpec):
                        yield kill_cls(pos, ms, spec, level, gd, executor, behaviour, plans.get(position_id(pos)))
                    elif isinstance(spec, HumanVulnSpec):
                        yield vuln_cls(pos, ms, spec, level, gd, executor, behaviour, plans.get(position_id(pos)))
                    else:
                        cls = FK._KillUnit if spec.kind == "kill" else FK._VulnUnit
                        yield cls(pos, ms, spec, level, gd, executor, behaviour)

    FK._units = units
    try:
        yield
    finally:
        FK._units = orig


def label_positions(build: TraceBuild, specs: Sequence[Any] | None = None, *, workers: int = 0,
                    executor: Any = None, sink: Any = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Label every forkable position of ``build`` with ``specs`` (default :func:`default_specs`) on the batch forker,
    one ``run_forks`` call per position (a failing position is recorded, the others go on). Returns (fork record
    dicts in position order, ``[{position_id, error}]``). ``sink``: also receives every record (header / forks /
    summary per position)."""
    from bloonsim.decision.declog import MemorySink
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.positions import position_id
    from bloonsim.match.forks import run_forks

    specs = list(specs) if specs is not None else default_specs()
    own = executor is None
    ex = executor if executor is not None else (InProcessExecutor(strict=True) if int(workers) <= 0
                                                 else ForkPool(build.gd, int(workers)))
    recs: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        for pos in build.positions():
            pid = position_id(pos)
            ms = build.states.get(pid)
            if ms is None:
                continue
            mem = MemorySink()
            try:
                with _human_units(build.plans):
                    run_forks([pos], specs, workers=int(workers), states=[(pos, ms)], gd=build.gd, sink=mem,
                              executor=ex)
            except Exception as e:  # noqa: BLE001 - one position's failure is a result, not the run's end
                errors.append({"position_id": pid, "error": f"{type(e).__name__}: {e}"})
                continue
            for r in mem.records:
                if sink is not None:
                    sink.write(r)
                if r.get("type") == "fork":
                    recs.append(r)
    finally:
        if own:
            ex.close()
    return recs, errors


# ------------------------------------------------------------------------------------------------------------------
# judgement
# ------------------------------------------------------------------------------------------------------------------

def _lost_until(h: dict[str, Any], end_tick: int | None) -> int | None:
    """Recorded lives lost from the position until engine tick ``end_tick`` (exclusive; None = the whole window)."""
    o = h["outcome"]
    before = o["lives_before"]
    if before is None:
        return None
    vals = [int(v) for t, v in o["lives"] if end_tick is None or int(t) < int(end_tick)]
    return before - min([before] + vals)


def _human_kinds(h: dict[str, Any]) -> list[str]:
    out = []
    for r in h["reaction"]["response"]:
        k = _HUMAN_KIND.get(r.get("type"), r.get("type"))
        out.append(f"{k}:{r.get('power') or r.get('upgrade') or r.get('tower_type') or r.get('mode') or ''}")
    return out


def _by_set(forks: Sequence[dict[str, Any]], kind: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for r in forks:
        if r.get("kind") == kind:
            out.setdefault(str(r["question"].get("set_name")), []).append(r)
    return out


def _brief(r: dict[str, Any] | None) -> dict[str, Any] | None:
    if r is None:
        return None
    a, q = r["answer"], r["question"]
    out = {"set": q.get("reaction_set"), "verdict": a.get("verdict"), "end_tick": a.get("end_tick"),
           "leak_tick": a.get("leak_tick"), "death_tick": a.get("death_tick"), "rejected": a.get("rejected") or []}
    if r.get("kind") == "kill":
        out["lives_taken"] = a.get("lives_taken")
        if a.get("raw_verdict") != a.get("verdict"):
            out["raw_verdict"] = a.get("raw_verdict")
    else:
        out["lives_lost"] = a.get("lives_lost")
        out["tolerance"] = q.get("tolerance")
        out["allowance"] = q.get("allowance")
        out["reactions"] = [x[1] for x in (a.get("reactions") or [])][:6]
    return out


def judge_kill(h: dict[str, Any], forks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The kill finder's verdict on the recorded plan vs the recorded outcome (module docstring "Judgement")."""
    sets = _by_set(forks, "kill")
    base = (sets.get("baseline") or [None])[0]
    none = (sets.get("none") or [None])[0]
    joint = sets.get("joint") or []
    single = (sets.get("single") or [None])[0]
    rec_lethal = bool(h["outcome"]["died"])
    out: dict[str, Any] = {"recorded": "lethal" if rec_lethal else "survives", "baseline": _brief(base),
                           "none": _brief(none), "joint": [_brief(j) for j in joint], "single": _brief(single)}
    deciding = none
    if none is None:  # no plan (a leak the attacker sent nothing into): the no-rush baseline
        deciding = base
        v = base["answer"]["verdict"] if base else None
        pred = None if v is None or v in ("error",) else ("lethal" if v == "kill" else "survives")
        if v == "unresolved":
            pred = None
    else:
        v = none["answer"]["verdict"]
        if v == "kill":
            fail = next((j for j in joint if j["answer"]["verdict"] != "kill"), None)
            pred = "lethal" if fail is None else "survives"
            out["robust"] = fail is None
            if fail is not None:
                deciding = fail
        elif v == "held":
            pred = "survives"
        else:
            pred = None
    out["predicted"] = pred
    out["deciding"] = _brief(deciding)
    out["status"] = "unjudged" if pred is None else ("agree" if (pred == "lethal") == rec_lethal else "disagree")
    if pred is None:
        out["why_unjudged"] = f"deciding fork {v}" if deciding is not None else "no fork"
    if out["status"] == "disagree":
        end = deciding["answer"].get("end_tick") if deciding else None
        lost_w = _lost_until(h, end)
        before = h["outcome"]["lives_before"]
        rec_w_lethal = lost_w is not None and before is not None and lost_w >= before
        out["cause"], out["cause_detail"], out["also"] = _cause(h, deciding, (pred == "lethal") == rec_w_lethal,
                                                                reacted=bool(joint) or pred == "lethal")
    return out


def _vuln_class(lost: int | None, died: bool, tol: int) -> str | None:
    if lost is None:
        return None
    return "dead" if died else ("broken" if lost > tol else "held")


def judge_vuln(h: dict[str, Any], forks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The vulnerability finder's verdict on the recorded plan vs the recorded outcome (module docstring)."""
    sets = _by_set(forks, "vuln")
    base = (sets.get("baseline") or [None])[0]
    none = (sets.get("none") or [None])[0]
    joint = (sets.get("joint") or [None])[0]
    single = (sets.get("single") or [None])[0]
    tried = [r for r in (none, joint, single) if r is not None]
    out: dict[str, Any] = {"baseline": _brief(base), "none": _brief(none), "joint": _brief(joint),
                           "single": _brief(single)}
    if tried:
        held = next((r for r in tried if r["answer"]["verdict"] == "held"), None)
        deciding = held or joint or none
        v = deciding["answer"]["verdict"]
        pred = v if v in ("held", "broken", "dead") else None
        out["held_by"] = held["question"].get("reaction_set") if held is not None else None
    else:
        deciding = base
        v = base["answer"]["verdict"] if base else None
        pred = v if v in ("held", "broken", "dead") else None
    out["predicted"] = pred
    out["deciding"] = _brief(deciding)
    tol = 0
    if deciding is not None:
        tol = int(deciding["question"].get("tolerance") or 0) + int(deciding["question"].get("allowance") or 0)
    o = h["outcome"]
    rec = _vuln_class(o["lives_lost"], bool(o["died"]), tol)
    out["recorded"] = rec
    out["tolerance"] = tol
    if pred is None or rec is None:
        out["status"] = "unjudged"
        out["why_unjudged"] = f"deciding fork {v}" if deciding is not None else "no fork"
        return out
    out["status"] = "agree" if (pred == "held") == (rec == "held") else "disagree"
    out["exact"] = pred == rec
    if out["status"] == "disagree":
        end = deciding["answer"].get("end_tick") if deciding else None
        lost_w = _lost_until(h, end)
        died_w = o["death_tick"] is not None and end is not None and int(o["death_tick"]) < int(end)
        rec_w = _vuln_class(lost_w, died_w, tol)
        out["cause"], out["cause_detail"], out["also"] = _cause(
            h, deciding, (pred == "held") == (rec_w == "held"),
            reacted=bool(deciding and deciding["answer"].get("reactions")))
    return out


def judge_leak(h: dict[str, Any], forks: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Leak positions: does the no-reaction fork (or the baseline, without a plan) lose a life, as the defender did."""
    if h["event"] != "leak":
        return None
    sets = _by_set(forks, "vuln")
    r = (sets.get("none") or sets.get("baseline") or [None])[0]
    rec = bool((h["outcome"]["lives_lost"] or 0) > 0)
    out: dict[str, Any] = {"recorded": rec, "deciding": _brief(r)}
    if r is None or r["answer"]["verdict"] in ("error",):
        out.update(predicted=None, status="unjudged", why_unjudged="no fork" if r is None else "error")
        return out
    pred = int(r["answer"].get("lives_lost") or 0) > 0
    out["predicted"] = pred
    out["status"] = "agree" if pred == rec else "disagree"
    if out["status"] == "disagree":
        end = r["answer"].get("end_tick")
        lost_w = _lost_until(h, end)
        out["cause"], out["cause_detail"], out["also"] = _cause(h, r, pred == bool((lost_w or 0) > 0),
                                                                reacted=False)
    return out


def causes(h: dict[str, Any], deciding: dict[str, Any] | None, agrees_in_window: bool, *,
           reacted: bool) -> list[tuple[str, str]]:
    """Every cause class that applies to a disagreement, in the order of the module docstring, with a one-line
    detail each (``other`` only when nothing else applies). The first is the disagreement's cause."""
    out: list[tuple[str, str]] = []
    if h.get("diverged_in_window"):
        d = h.get("window_divergence") or {}
        out.append(("unreproducible", f"sim diverged at frame {d.get('frame')} ({d.get('path')}) inside the outcome "
                                      f"window"))
    rej = list((deciding or {}).get("answer", {}).get("rejected") or [])
    if rej or h.get("powers_not_played") or int(h.get("extra_sends") or 0) > 0:
        parts = []
        if rej:
            parts.append(f"sends refused in the fork: {', '.join(rej[:4])}")
        if h.get("powers_not_played"):
            parts.append("sender powers not in the plan: " + ", ".join(str(p["power"]) for p in h["powers_not_played"]))
        if int(h.get("extra_sends") or 0) > 0:
            parts.append(f"{h['extra_sends']} other attacker sends in the window")
        out.append(("plan", "; ".join(parts)))
    note = str((deciding or {}).get("answer", {}).get("note") or "")
    if agrees_in_window or "frozen defender" in note:
        end = (deciding or {}).get("answer", {}).get("end_tick")
        out.append(("horizon", f"the recorded lives inside the fork's window (to tick {end}) agree; the difference "
                               f"comes after it" + (f" ({note})" if note else "")))
    kinds = _human_kinds(h)
    if kinds or reacted:
        delay = h["reaction"].get("delay")
        out.append(("reaction", f"human response {kinds[:6] or 'none'} (delay {delay} ticks) vs the finder's "
                                f"reactions {(deciding or {}).get('question', {}).get('reaction_set')}"))
    return out or [("other", "no reaction on either side, the plan played as recorded, inside the fork's window")]


def _cause(h: dict[str, Any], deciding: dict[str, Any] | None, agrees_in_window: bool, *,
           reacted: bool) -> tuple[str, str, list[str]]:
    """(cause class, its detail, the other classes that also apply) of a disagreement."""
    cs = causes(h, deciding, agrees_in_window, reacted=reacted)
    return cs[0][0], "; ".join(f"[{c}] {d}" if i else d for i, (c, d) in enumerate(cs)), [c for c, _ in cs[1:]]


def judge(line: dict[str, Any], forks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Every finder's judgement of one position (``line``: a position line with its ``human`` group; ``forks``: its
    fork records)."""
    h = line["human"]
    pid = position_id_of(line)
    if not h.get("reproducible"):
        status = "unjudged"
        why = "not reproducible" if h.get("reproducible") is False else "not replayed"
        return {f: {"status": status, "why_unjudged": why, "cause": "unreproducible"} for f in FINDERS
                if f != "leak" or h["event"] == "leak"} | {"position_id": pid}
    if h.get("native"):
        return {f: {"status": "unjudged", "why_unjudged": f"native: {h['native']}"} for f in FINDERS
                if f != "leak" or h["event"] == "leak"} | {"position_id": pid}
    out: dict[str, Any] = {"position_id": pid, "kill": judge_kill(h, forks), "vuln": judge_vuln(h, forks)}
    lk = judge_leak(h, forks)
    if lk is not None:
        out["leak"] = lk
    return out


def position_id_of(line: dict[str, Any]) -> str:
    from bloonsim.decision.declog import PositionRecord
    from bloonsim.decision.positions import position_id

    return position_id(PositionRecord.from_dict(line))


# ------------------------------------------------------------------------------------------------------------------
# the report
# ------------------------------------------------------------------------------------------------------------------

def reaction_delays(lines: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The recorded human reaction delays (ticks from a rush's first spawn to the defender's first defensive action)
    over every rush position, overall and per ``mode/ruleset`` group: quantiles, a log-normal fit, the samples, the
    rushes without a response; and the delay to the first defensive power use."""
    from bloonsim.trace import dataset_tables as DT

    def block(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
        d = sorted(int(h["reaction"]["delay"]) for h in rows if h["reaction"]["delay"] is not None)
        pdl = sorted(int(h["reaction"]["power_delay"]) for h in rows if h["reaction"]["power_delay"] is not None)
        q = DT.quantiles(d)
        return {"rushes": len(rows), "quantiles": q,
                "seconds": {k: round(v / 60.0, 3) for k, v in q.items() if k != "n"} if q else None,
                "lognormal": DT._lognormal(d), "samples": d,
                "no_response": sum(1 for h in rows if h["reaction"]["delay"] is None),
                "power_delay": DT.quantiles(pdl), "power_samples": pdl}

    rush = [ln["human"] for ln in lines if ln["human"]["event"] == "rush"]
    groups: dict[str, list[dict[str, Any]]] = {}
    for ln in lines:
        if ln["human"]["event"] == "rush":
            groups.setdefault(f"{ln['source'].get('mode')}/{ln['source'].get('ruleset')}", []).append(ln["human"])
    return {"unit": "ticks (60 per second)", "definition": "first defensive action (PlaceTower, UpgradeTower, "
            "SellTower, SetTargeting, UseAbility, TowerCommand, Tower / Track power) after the rush's first spawn on "
            "the defender's track (D5 rush_events)", "all": block(rush),
            "by_group": {g: block(v) for g, v in sorted(groups.items())}}


def agreement_report(lines: Sequence[dict[str, Any]], forks: Sequence[dict[str, Any]], *,
                     header: dict[str, Any] | None = None, errors: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """The agreement report (module docstring "Report") from the position lines and their fork records."""
    by_pos: dict[str, list[dict[str, Any]]] = {}
    for r in forks:
        if r.get("type", "fork") == "fork":
            by_pos.setdefault(str(r["ids"]["position_id"]), []).append(r)
    rows = []
    tot = {f: Counter() for f in FINDERS}
    exact = Counter()
    n_cause = {f: Counter() for f in FINDERS}
    traces: dict[str, dict[str, Any]] = {}
    disagreements = []
    err = {e["position_id"]: e["error"] for e in errors}
    for ln in lines:
        h = ln["human"]
        pid = position_id_of(ln)
        key = str(ln["source"].get("key"))
        t = traces.setdefault(key, {"trace": ln["source"].get("trace"), "map": ln["map"],
                                    "group": f"{ln['source'].get('mode')}/{ln['source'].get('ruleset')}",
                                    "positions": 0, "rushes": 0, "leaks": 0, "reproducible": 0,
                                    "not_reproducible": 0, "native": 0, "labelled": 0, "causes": Counter()})
        t["positions"] += 1
        t["rushes" if h["event"] == "rush" else "leaks"] += 1
        if h.get("reproducible"):
            t["reproducible"] += 1
            if h.get("native"):
                t["native"] += 1
        else:
            t["not_reproducible"] += 1
            d = h.get("divergence") or {}
            t["causes"][f"frame {d.get('frame')}: {d.get('path') or d.get('note')}"] += 1
        j = judge(ln, by_pos.get(pid, []))
        if pid in err:
            j["labeller_error"] = err[pid]
        if by_pos.get(pid):
            t["labelled"] += 1
        row = {"position_id": pid, "trace": key, "event": h["event"], "id": h["id"], "round": h["round"],
               "attacker": h["attacker"], "defender": h["defender"], "tick": ln["tick"],
               "reproducible": h.get("reproducible"), "native": h.get("native"),
               "plan": {"sends": len(h["sends"]), "cost": h["cost"], "composition": h.get("composition"),
                        "boost": bool(h.get("boost"))},
               "recorded": {k: h["outcome"][k] for k in ("class", "lives_before", "lives_after", "lives_lost",
                                                         "died", "leak_tick", "death_tick")},
               "reaction": {"delay": h["reaction"]["delay"], "responses": h["reaction"]["responses"],
                            "kinds": _human_kinds(h)[:8]},
               "diverged_in_window": h.get("diverged_in_window"), **{f: j[f] for f in FINDERS if f in j}}
        if "labeller_error" in j:
            row["labeller_error"] = j["labeller_error"]
        rows.append(row)
        for f in FINDERS:
            if f not in j:
                continue
            s = j[f]["status"]
            if s == "unjudged" and j[f].get("why_unjudged") in ("not reproducible", "not replayed"):
                tot[f]["not_reproducible"] += 1
            else:
                tot[f][s] += 1
            if f == "vuln" and s != "unjudged" and j[f].get("exact"):
                exact["vuln"] += 1
            if s == "disagree":
                n_cause[f][j[f]["cause"]] += 1
                disagreements.append({"position_id": pid, "finder": f, "predicted": j[f].get("predicted"),
                                      "recorded": j[f].get("recorded"), "cause": j[f]["cause"],
                                      "also": j[f].get("also", []), "detail": j[f].get("cause_detail"),
                                      "round": h["round"], "trace": key, "event": h["event"]})
    agreement = {}
    for f in FINDERS:
        c = tot[f]
        judged = c["agree"] + c["disagree"]
        agreement[f] = {"agree": c["agree"], "disagree": c["disagree"], "unjudged": c["unjudged"],
                        "not_reproducible": c["not_reproducible"], "rate": (c["agree"] / judged) if judged else None,
                        "causes": {k: n_cause[f][k] for k in CAUSES if n_cause[f][k]}}
        if f == "vuln":
            agreement[f]["exact_class"] = exact["vuln"]
    for t in traces.values():
        t["causes"] = dict(t["causes"])
    return {"schema": REPORT_SCHEMA, "version": 1, "header": header or {}, "traces": traces,
            "agreement": agreement, "target": ">= 90 % of reproducible positions (ALPHAGO §3 stage 6)",
            "disagreements": disagreements, "reaction_delay": reaction_delays(lines), "positions": rows,
            "labeller_errors": list(errors),
            "cause_classes": {"unreproducible": "the sim diverged from the trace inside the outcome window (or before "
                                                "the position: not judged)",
                              "plan": "the fork could not play the recorded plan (a send refused, a sender power the "
                                      "plan cannot express, other attacker sends in the window)",
                              "horizon": "the recorded lives inside the deciding fork's window agree: the difference "
                                         "comes after the fork ended (or the frozen-defender cap cut it)",
                              "reaction": "the defender's recorded response differs from the finder's reaction sets",
                              "belief": "reserved: labels are on the exact replayed state (a spectator sees both "
                                        "fields exactly), so belief vs truth cannot occur until positions are "
                                        "labelled on the belief",
                              "other": "none of the above"}}


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100.0 * x:.0f} %"


def report_markdown(rep: dict[str, Any]) -> str:
    """The report as markdown (``docs/decision/results/d9_agreement.md``)."""
    hd = rep.get("header") or {}
    L = ["# D9 human positions: finder agreement", ""]
    L.append(f"Builder `bloonsim/trace/humanpos.py` v{hd.get('builder_version', BUILDER_VERSION)}, labels by the batch "
             f"forker (`run_forks`, ForkRecord schema) at commit `{hd.get('code_commit', '?')}`; positions in "
             f"`{FIXTURE}`, fork records in `{FORKS_FIXTURE}`. Rebuild: `{REBUILD}`. ROADMAP D9, ALPHAGO §3 stage 6 "
             f"(target: {rep['target']}). Human data is a test set here, not training data.")
    L.append("")
    L.append("## Positions per trace")
    L.append("")
    L.append("| trace | map | group | positions | rushes | leaks | reproducible | not reproducible (cause) | "
             "native refused | labelled |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for k, t in rep["traces"].items():
        cs = "; ".join(f"{n} x {c}" for c, n in t["causes"].items()) or "-"
        L.append(f"| {k} | {t['map']} | {t['group']} | {t['positions']} | {t['rushes']} | {t['leaks']} | "
                 f"{t['reproducible']} | {t['not_reproducible']} ({cs}) | {t['native']} | {t['labelled']} |")
    L.append("")
    L.append("## Agreement per finder")
    L.append("")
    L.append("| finder | agree | disagree | unjudged (reproducible) | not reproducible | agreement | disagreement causes |")
    L.append("|---|---|---|---|---|---|---|")
    for f, a in rep["agreement"].items():
        cs = ", ".join(f"{k} {v}" for k, v in a["causes"].items()) or "-"
        extra = f" (exact class {a['exact_class']})" if f == "vuln" and "exact_class" in a else ""
        L.append(f"| {f} | {a['agree']}{extra} | {a['disagree']} | {a['unjudged']} | {a.get('not_reproducible', 0)} | "
                 f"{_pct(a['rate'])} | {cs} |")
    L.append("")
    L.append("`kill`: the kill finder on the recorded plan from the attacker's side (robust kill = lethal) vs the "
             "defender dying in the window; `vuln`: the vulnerability finder's verdict from the defender's side (held "
             "by some reaction set vs broken / dead) vs the recorded lives lost against the fork's tolerance + "
             "allowance; `leak`: leak positions only, the no-reaction fork loses a life. Agreement = agree / (agree + "
             "disagree). Unjudged: reproducible but the deciding fork unresolved (or native refused).")
    L.append("")
    L.append("## Disagreements")
    L.append("")
    if not rep["disagreements"]:
        L.append("None.")
    else:
        L.append("| position | finder | round | predicted | recorded | cause | also | detail |")
        L.append("|---|---|---|---|---|---|---|---|")
        for d in rep["disagreements"]:
            L.append(f"| `{d['position_id']}` | {d['finder']} | {d['round']} | {d['predicted']} | {d['recorded']} | "
                     f"{d['cause']} | {', '.join(d.get('also') or []) or '-'} | {d['detail']} |")
    L.append("")
    L.append("## Recorded human reaction delays (B8 input)")
    L.append("")
    rd = rep["reaction_delay"]
    L.append(f"Definition: {rd['definition']}; unit {rd['unit']}.")
    L.append("")
    L.append("| group | rushes | no response | p10 | p25 | p50 | p75 | p90 | mean | log-normal (mu, sigma) |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for g, b in [("all", rd["all"])] + list(rd["by_group"].items()):
        q = b["quantiles"] or {}
        ln = b["lognormal"]
        lns = f"{ln['mu']:.3f}, {ln['sigma']:.3f}" if ln else "-"

        def v(k: str) -> str:
            return f"{q[k]:.0f}" if k in q else "-"

        L.append(f"| {g} | {b['rushes']} | {b['no_response']} | {v('p10')} | {v('p25')} | {v('p50')} | {v('p75')} | "
                 f"{v('p90')} | {v('mean')} | {lns} |")
    L.append("")
    L.append(f"Samples (all, ticks): {rd['all']['samples']}.")
    L.append("")
    L.append("## Positions")
    L.append("")
    L.append("Cells: status: predicted / recorded. Forks: the verdicts of the kill finder's no-reaction fork (the "
             "fork's own verdict in brackets when the frozen-defender cap changed it), its joint set(s) and the first "
             "reaction alone; then the vulnerability finder's no-reaction / joint / single forks (lives lost); "
             "`base` = the no-rush baseline (a position without a plan).")
    L.append("")
    L.append("| position | event | round | sends | cost | recorded | lost | delay | kill | vuln | leak | kill forks | "
             "vuln forks |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rep["positions"]:
        def cell(f: str) -> str:
            j = r.get(f)
            if not j:
                return ""
            if j["status"] == "unjudged":
                return f"unjudged ({j.get('why_unjudged')})"
            return f"{j['status']}: {j.get('predicted')} / {j.get('recorded')}"

        def forks_cell(f: str) -> str:
            j = r.get(f) or {}
            if "none" not in j:
                return ""

            def v(b: Any, lost: str) -> str:
                if not b:
                    return "-"
                raw = f"({b['raw_verdict']})" if b.get("raw_verdict") else ""
                return f"{b['verdict']}{raw} {b.get(lost)}"

            lost = "lives_taken" if f == "kill" else "lives_lost"
            if j.get("none") is None:
                return f"base {v(j.get('baseline'), lost)}"
            joint = j.get("joint")
            joint = ", ".join(v(x, lost) for x in joint) if isinstance(joint, list) else v(joint, lost)
            return f"{v(j['none'], lost)} / {joint or '-'} / {v(j.get('single'), lost)}"

        L.append(f"| `{r['position_id']}` | {r['event']} | {r['round']} | {r['plan']['sends']} | {r['plan']['cost']:g} | "
                 f"{r['recorded']['class']} | {r['recorded']['lives_lost']} | {r['reaction']['delay']} | "
                 f"{cell('kill')} | {cell('vuln')} | {cell('leak')} | {forks_cell('kill')} | {forks_cell('vuln')} |")
    L.append("")
    L.append("## Cause classes")
    L.append("")
    for k, v in rep["cause_classes"].items():
        L.append(f"- `{k}`: {v}.")
    L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------------------------------------------------------
# files
# ------------------------------------------------------------------------------------------------------------------

def file_header(builds: Sequence[TraceBuild], *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    from bloonsim.decision.declog import git_ref

    return {"type": "header", "schema": SCHEMA, "schema_version": SCHEMA_VERSION,
            "builder_version": BUILDER_VERSION, "code_commit": git_ref("HEAD", short=True),
            "params": {"leak_gap_ticks": LEAK_GAP_TICKS, "leak_lead_ticks": LEAK_LEAD_TICKS,
                       "fork_config": FORK_CONFIG, "replay_config": REPLAY_CONFIG,
                       "replay_ignore": list(REPLAY_IGNORE), **(params or {})},
            "traces": {b.key: {**b.info, "replay": b.replay} for b in builds}, "rebuild": REBUILD,
            "note": "traces are git-ignored: this file holds positions and recorded outcomes only; the states are "
                    "rebuilt from the traces (bloonsim/trace/humanpos.py)"}


def write_positions(path: str | Path, header: dict[str, Any], lines: Sequence[dict[str, Any]]) -> Path:
    from bloonsim.decision.declog import canonical_json

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(canonical_json(x) + "\n" for x in [header, *lines]), encoding="utf-8")
    return p


def read_positions(path: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(header, position lines) of a test-set file."""
    header: dict[str, Any] = {}
    lines = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        d = json.loads(raw)
        if d.get("type") == "header":
            header = d
        elif d.get("type") == "position":
            lines.append(d)
    return header, lines


__all__ = ["BUILDER_VERSION", "CAUSES", "DEFAULT_TRACES", "FINDERS", "FIXTURE", "FORKS_FIXTURE", "HumanKillSpec",
           "HumanVulnSpec", "KIND", "LEAK_GAP_TICKS", "LEAK_LEAD_TICKS", "ReplayResult", "SCHEMA", "TraceBuild",
           "agreement_report", "build_trace", "default_specs", "file_header", "find_events", "fork_state", "judge",
           "label_positions", "leak_episodes", "native_reason", "outcome", "read_positions", "reaction_delays",
           "recorded_plan", "replay_snapshots", "report_markdown", "write_positions"]
