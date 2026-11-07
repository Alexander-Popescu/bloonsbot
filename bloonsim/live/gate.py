"""Equality gate: the Observation imported from memory == the Observation of the sim replaying the same inputs.  [IO]

For a recorded trace (``game_data/traces/``) the sim replays the inputs derived from the trace in the existing
validation path (``trace.dataset.open_context`` / ``derive``, ``trace.diff.run_diff``'s loop: spectator mode for a
Battles TV trace, tower RNGs synced on first sight). At every compared tick, for each player:

* ``live``: the trace's frames of that tick imported by :class:`bloonsim.live.importer.Importer` (fed every tick, in
  order) and ``build_observation(imported, gd, player, VisibilityConfig.memory(), since_tick)``;
* ``engine``: ``build_observation(replay_state, gd, player, VisibilityConfig.memory(), since_tick)``.

The two are compared field by field (``id`` fields aside: the client's ids are not the sim's; entities compare in
container order, which is CONFIRMED identical, ES §10). Each mismatch is attributed:

* **builder**: the trace section the field is read from (``trace.view.canonical``: player.cash, towers, bloons,
  sent_queue, ...) is equal between the trace and the sim at that tick, so the importer (or the Observation path) is
  wrong. The gate requires zero of these on every field memory provides exactly;
* **sim**: that section differs between the trace and the replay at that tick (the sim's own divergence, reported by
  ``trace.diff``): not a property of the memory feed;
* **documented**: a field whose memory value is not the engine's by design (``DOCUMENTED``, with the cause).
  ``round_phase`` / ``next_round_in`` are documented only on a trace without the v6 round-ended flag
  (``NO_ROUND_END_DOCUMENTED``); on a v6 trace they are exact, the flag compared with the replay's
  (:func:`round_end_divergence`). ``opponent.cash`` / ``.income`` are documented unless the observer's mirror has a
  v6 nettick hook record (``NET_EXACT_FIELDS``); then they are compared, a mismatch "sim" where the trace's last
  record differs from the replay's synced values (:func:`net_tick_divergence`).

The fork check (:func:`fork_check`): at sampled ticks, ``Importer.fork()`` exported with the recorder's encoder and
compared with the trace frame itself (``trace.view.canonical``: the fork must reproduce every recorded field) and with
the replay state (a projection digest: sha256 of the canonical views without projectiles), plus the full
``state_digest`` with the top-level fields that differ.

CLI: ``python -m bloonsim.live.gate TRACE [--max-ticks N] [--every K]``.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Sequence

from bloonsim.trace.view import POS_ABS_TOL, close

if TYPE_CHECKING:
    from bloonsim.match.observation import Observation

#: fields whose memory value differs from the engine's by design: field -> cause
DOCUMENTED: dict[str, str] = {
    # documented only where the observer's opponent slot has no v6 nettick hook record yet (NET_EXACT_FIELDS)
    "opponent.cash": "both NET_SYNCED (the last net tick's raw value), but without the v6 hook record the client's "
                     "net tick is detected from the mirror's cash / income changes (an invisible one keeps the older "
                     "value), and the sim posts its own net ticks on its own 2 s cadence (phase differs from the "
                     "client's); the opponent's view of our local slot (their mirror of us) is not in our memory",
    "opponent.income": "same as opponent.cash",
    "action_results": "own action results come from the live executor (MemoryFeed.note_results), not from memory; the "
                      "replay's are the results of the trace-derived inputs",
    "my_board.collectables": "imported from the CCollectableTask records (live-collect): positions as recorded, but "
                             "the pickup's money and elapsed are not recorded (recorder gap): value = the owner "
                             "tower's expected value (MoneyRange midpoint), expires_in counted from the first frame "
                             "listing it; the replay's pickups follow the sim's farm (tower RNG, hover timing)",
    "opponent_board.collectables": "same (a mirror's pickups leave when the owner's collection arrives)",
    "time":"the frame clock (CGameProfile+0x28) vs the sim's profile clock: the spectator replay starts its clock "
            "at its own first tick",
    "opponent_board.incoming_sends": "engine: my queued sends on the opponent's field plus the ones in flight "
                                     "(network); memory: the mirror's queue only (a send is on it from its purchase)",
    "my_board.towers[*].angle": "memory = the game's facing (CBaseTower+0xbc mod 360; it stays 0 on towers that never "
                                "turn); the engine's TowerView.angle of a tower is its own heading, updated on every "
                                "target even where the game does not turn the sprite, and never compared by trace.diff",
    "opponent_board.towers[*].angle": "same",
    "match_over": "the game's over flags vs the sim's MatchResult (spectator: lives from SetLives)",
    "winner": "same",
}

#: documented only in a trace without the v6 round-ended flag (``frame.round_end``, CGame+0xe17; format v1-v5). On a
#: v6 trace both are exact: a mismatch is "sim" where the trace's round record / flag / timers differ from the
#: replay's (:func:`round_end_divergence`, :func:`field_sections`), else "builder"
NO_ROUND_END_DOCUMENTED: dict[str, str] = {
    "round_phase": "ROUND vs BETWEEN needs CGame+0xe17 (not recorded before v6): approximated from the spawning flag "
                   "and the natural bloons the importer tracked",
    "next_round_in": "the round-start timers are recorded but the sim's (trace-derived HostStartRound in spectator "
                     "mode) are not compared by trace.diff either",
}

#: exact (not documented) for an observer whose opponent slot's last net tick is a v6 hook record
#: (``Importer.net_exact``): compared against the replay's synced values, attributed to the ``net_tick`` section (the
#: trace's last record of that slot vs the replay's ``synced_opponent_cash / income``: :func:`net_tick_divergence`)
NET_EXACT_FIELDS = ("opponent.cash", "opponent.income")

#: ``events.lives_lost`` where the tick's totals agree: the engine emits one LIVES_LOST per leaked bloon
#: (``economy.lose_lives``), a frame holds the lives total only, so the importer emits one event with the tick's sum
#: (trace btdb_20261021_163615 slot 1, tick 17769: 108 -> 100 in one frame, the engine's 5 + 3). Documented when, per
#: (tick, player), the summed amounts and the lives after them are equal (:func:`_lives_totals`)
MULTI_LEAK = ("several leaks in one tick: the frame holds the lives total, the engine emits one LIVES_LOST per leaked "
              "bloon; the tick's summed amount and the lives after it are equal")

#: ``round_phase`` "OVER" (the engine's MatchResult) against the importer's phase: the cause of ``match_over``
ROUND_PHASE_OVER = "the engine's OVER phase is its MatchResult; the importer builds none (match_over / winner)"

#: documented only when the observer's own slot is a mirror (a spectating trace): the live bot's own slot is local
MIRROR_DOCUMENTED: dict[str, str] = {
    "next_income_in": "a mirror's income timer is CNetworkGameController's double (+0x268); the engine keeps the "
                      "f32 timer of the owner's CPlayerGameController (exact for the live bot's own slot); the "
                      "f32/f64 sums drift apart by ~1e-4 s per minute",
}

#: documented in a Sandbox trace only (not the bot's mode; the sim's Sandbox is a comparison aid, MatchConfig.sandbox)
SANDBOX_DOCUMENTED: dict[str, str] = {
    "events.lives_lost": "Sandbox lives stop at 0 without ending the game: every further leak emits LIVES_LOST in the "
                         "sim, while the client's lives stay at 0 (no change for the importer to see; trace "
                         "btdb_20261017_030424 slot 1: 7 changes, the last 130 -> 0 at tick 3427)",
    "events.round_started": "Sandbox rounds start per field from the HUD button (SandboxStartRound inputs); a "
                            "restart of the same round number is not a rise the importer can see",
    "events.targeting_changed": "the trace-derived inputs carry a SetTargeting for a mode an upgrade set; the engine "
                                "emits TARGETING_CHANGED for it, the client's mode only changed with the upgrade",
}

#: documented when the trace records no aircraft (format v1-v3): the importer keeps the engine-created aircraft at
#: their spawn point (only v4 aircraft records carry their position / facing)
NO_AIRCRAFT_DOCUMENTED = ("my_board.aircraft", "opponent_board.aircraft")

#: event kinds the importer synthesises (others are not compared)
SYNTH_EVENTS = ("round_started", "tower_placed", "tower_upgraded", "tower_sold", "targeting_changed",
                "power_activated", "send_queued", "send_started", "lives_lost")
#: event data keys compared per kind (ids and values the client does not hold are left out)
EVENT_KEYS = {"round_started": ("round",), "tower_placed": ("type",), "tower_upgraded": ("path", "tier"),
              "tower_sold": ("type",), "targeting_changed": ("mode",), "power_activated": ("power", "uses"),
              "send_queued": ("bloonset", "camo", "regrow"), "send_started": ("bloonset", "starts_tick"),
              "lives_lost": ("amount", "lives")}


# ------------------------------------------------------------------------------------------------------------------
# field-by-field comparison of two Observations
# ------------------------------------------------------------------------------------------------------------------
def _plain(o: Any) -> Any:
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: _plain(getattr(o, f.name)) for f in dataclasses.fields(o)}
    if isinstance(o, tuple):
        return [_plain(x) for x in o]
    return o


def event_key(e: Any) -> tuple:
    keys = EVENT_KEYS.get(e.kind.value, ())
    return (e.kind.value, int(e.tick), e.player, e.side) + tuple(_round_val(e.data.get(k)) for k in keys)


def _round_val(v: Any) -> Any:
    return round(v, 4) if isinstance(v, float) else v


def compare_observations(a: "Observation", b: "Observation", *, tol: float = 1e-5,
                         pos_tol: float = 5e-3) -> list[tuple[str, Any, Any]]:
    """Differences ``(generic field path, live, engine)``. ``id`` fields are skipped, events compare as multisets
    of :func:`event_key` over :data:`SYNTH_EVENTS`."""
    out: list[tuple[str, Any, Any]] = []
    da, db = _plain(a), _plain(b)
    for d in (da, db):  # aircraft apart: their memory source is the v4 aircraft record
        for bk in ("my_board", "opponent_board"):
            tw = d[bk].get("towers")
            if isinstance(tw, list):
                d[bk]["towers"] = [t for t in tw if t.get("kind") != "aircraft"]
                d[bk]["aircraft"] = [t for t in tw if t.get("kind") == "aircraft"]
    for name in da:
        if name == "events":
            ea = Counter(event_key(e) for e in a.events if e.kind.value in SYNTH_EVENTS)
            eb = Counter(event_key(e) for e in b.events if e.kind.value in SYNTH_EVENTS)
            for k in set(ea) | set(eb):
                if ea[k] != eb[k]:
                    out.append((f"events.{k[0]}", (k, ea[k]), (k, eb[k])))
            continue
        _cmp(da[name], db[name], name, out, tol, pos_tol)
    return out


_POS = {"x", "y", "distance"}


def _cmp(a: Any, b: Any, path: str, out: list, tol: float, pos_tol: float) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a:
            if k == "id":
                continue
            _cmp(a.get(k), b.get(k), f"{path}.{k}", out, tol, pos_tol)
        return
    if isinstance(a, list) and isinstance(b, list):
        for x, y in zip(a, b):
            _cmp(x, y, f"{path}[*]", out, tol, pos_tol)
        if len(a) != len(b):
            out.append((f"{path}.length", len(a), len(b)))
        return
    if (a is None) != (b is None):
        out.append((path, a, b))
        return
    if isinstance(a, float) or isinstance(b, float):
        key = path.rsplit(".", 1)[-1]
        fa, fb = float(a), float(b)
        if math.isnan(fa) and math.isnan(fb):
            return
        if not close(fa, fb, tol, pos_tol if key in _POS else POS_ABS_TOL):
            out.append((path, a, b))
        return
    if a != b:
        out.append((path, a, b))


# ------------------------------------------------------------------------------------------------------------------
# attribution: which trace sections back each Observation field
# ------------------------------------------------------------------------------------------------------------------
def field_sections(path: str, player: int, net_exact: bool = False) -> list[tuple[int, str]]:
    """``(slot, canonical section prefix)`` the Observation field ``path`` is computed from. ``net_exact``: the
    observer's opponent cash / income come from a v6 nettick record (section ``net_tick`` of the opponent slot)."""
    me, op = player, 1 - player
    head = path.split(".")[0].split("[")[0]
    rest = path[len(head):].lstrip(".")
    if net_exact and path in NET_EXACT_FIELDS:
        return [(op, "net_tick")]
    if head in ("me", "opponent"):
        s = me if head == "me" else op
        sub = rest.split(".")[0]
        return {"cash": [(s, "player.cash")], "income": [(s, "player.income")], "lives": [(s, "player.lives")],
                "powers[*]": [(s, "powers"), (s, "towers")]}.get(sub, [(s, "player")])
    if head in ("my_board", "opponent_board"):
        s = me if head == "my_board" else op
        sub = rest.split(".")[0].split("[")[0]
        if rest.startswith("aircraft"):
            return [(s, "aircraft"), (s, "towers")]
        return {"towers": [(s, "towers"), (s, "round")], "bloons": [(s, "bloons")],
                "incoming_sends": [(s, "sent_queue")], "collectables": [(s, "projectiles")]}.get(sub, [(s, sub)])
    if head == "next_income_in":
        return [(me, "player.income_timer")]
    # round_phase: the round records and (v6) their round_end flag; next_round_in: the round-start timers (slot 0
    # frames only) and the round records. Both are documented on a v1-v5 trace, where these sections never decide
    if head == "round_phase":
        return [(0, "round"), (1, "round")]
    if head == "next_round_in":
        return [(0, "timers"), (0, "round"), (1, "round")]
    if head == "round":
        return [(0, "round"), (1, "round"), (me, "bloons")]
    if head == "send_menu":
        return [(me, "round"), (me, "towers"), (op, "round")]
    if head == "own_field_sends":
        return [(me, "sent_queue"), (me, "bloons")]
    if head == "events":
        kind = rest
        sec = {"round_started": "round", "power_activated": "powers", "send_queued": "sent_queue",
               "send_started": "sent_queue", "lives_lost": "player.lives"}.get(kind, "towers")
        return [(0, sec), (1, sec)]
    return [(me, "player"), (op, "player")]


def diverged_sections(real: dict[int, Any], sim: dict[int, Any], names: Any, sim_names: Any, sim_xform: Any,
                      tol: float = 1e-5) -> dict[int, set[str]]:
    """Per slot, the generic paths where the trace frame and the replay differ (``trace.view.compare``, no ignore)."""
    from bloonsim.trace.view import canonical, compare

    out: dict[int, set[str]] = {}
    for s, fr in real.items():
        if s not in sim:
            continue
        rv = canonical(fr, names, None)
        sv = canonical(sim[s], sim_names, sim_xform)
        out[s] = {d.generic for d in compare(rv, sv, tol=tol)}
    return out


def round_end_divergence(real: dict[int, Any], sim: dict[int, Any]) -> dict[int, set[str]]:
    """Per slot, ``{"round.round_end"}`` where a v6 trace frame's round-ended flag (CGame+0xe17) differs from the
    replay's (``sim_export`` writes ``completed_at is not None``); the canonical view (``trace.view``) does not carry
    the flag. Empty for a frame without it (v1-v5)."""
    out: dict[int, set[str]] = {}
    for s, fr in real.items():
        rv = fr.frame.get("round_end")
        if rv is None or s not in sim:
            continue
        if int(rv) != int(sim[s].frame.get("round_end") or 0):
            out[s] = {"round.round_end"}
    return out


class TraceNetTicks:
    """The trace's own view of each mirror's last net tick, kept apart from the importer (the gate's reference):
    a v6 ``nettick`` record of mirror ``slot`` holds from the frame of its ``mirror_tick`` on (``(cash, income)``,
    the handler's values); records naming the local slot are not net ticks of a mirror."""

    def __init__(self, local_slot: int) -> None:
        self.local_slot = int(local_slot)
        self.last: dict[int, tuple[float, float]] = {}
        self._pending: list[dict[str, Any]] = []

    def update(self, by_slot: dict[int, Any]) -> None:
        for s in sorted(by_slot):
            for r in getattr(by_slot[s], "netticks", None) or ():
                if int(r.get("slot", -1)) in (0, 1) and int(r["slot"]) != self.local_slot:
                    self._pending.append(r)
        keep = []
        for r in self._pending:
            fr = by_slot.get(int(r["slot"]))
            if fr is None or int(r["mirror_tick"]) > int(fr.tick):
                keep.append(r)
                continue
            self.last[int(r["slot"])] = (float(r["cash"]), float(r["income"]))
        self._pending = keep


def net_tick_divergence(net: TraceNetTicks, ms: Any) -> dict[int, set[str]]:
    """Per mirror slot with a record, ``{"net_tick"}`` where the trace's last record (cash, income) differs from the
    replay's synced values of the observer (``players[1 - slot].synced_opponent_cash / income``): the sim's net model
    (its own 2 s cadence) against the client's."""
    out: dict[int, set[str]] = {}
    for s, v in net.last.items():
        p = ms.players[1 - s]
        rv = (p.synced_opponent_cash, p.synced_opponent_income)
        if rv[0] is None or rv[1] is None or (float(rv[0]), float(rv[1])) != v:
            out[s] = {"net_tick"}
    return out


def _attributed(path: str, player: int, div: dict[int, set[str]], net_exact: bool = False) -> bool:
    for s, sec in field_sections(path, player, net_exact):
        for g in div.get(s, ()):
            if g == sec or g.startswith(sec + ".") or g.startswith(sec + "*"):
                return True
    return False


# ------------------------------------------------------------------------------------------------------------------
# the gate
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class FieldStat:
    compared: int = 0
    builder: int = 0
    sim: int = 0
    documented: int = 0
    first_builder: tuple | None = None
    first_sim: tuple | None = None


@dataclass
class GateReport:
    trace: str
    mode: str
    spectator: bool
    offset: int
    ticks: int = 0
    observations: int = 0
    fields: dict[str, FieldStat] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    import_ms: list[float] = field(default_factory=list)
    obs_ms: list[float] = field(default_factory=list)
    skipped_towers: list[str] = field(default_factory=list)
    first_sim_divergence: int | None = None
    net_ages: list[float] = field(default_factory=list)  # opponent cash age (ticks since the last detected net tick)
    #: v6: the trace's frames carry the round-ended flag (round_phase / next_round_in exact, not documented)
    round_end_flag: bool = False
    #: v6 nettick records the importer applied, per mirror slot; observations whose cash age was exact (a hook record)
    net_records: list[int] = field(default_factory=lambda: [0, 0])
    net_exact_ages: int = 0

    @property
    def builder_mismatches(self) -> int:
        return sum(f.builder for f in self.fields.values())

    def summary(self) -> dict[str, Any]:
        def q(v: list[float], p: float) -> float:
            if not v:
                return 0.0
            s = sorted(v)
            return round(s[min(len(s) - 1, int(p * (len(s) - 1)))], 3)

        return {"trace": self.trace, "mode": self.mode, "spectator": self.spectator, "offset": self.offset,
                "ticks": self.ticks, "observations": self.observations,
                "builder_mismatches": self.builder_mismatches,
                "first_sim_divergence": self.first_sim_divergence,
                "import_ms": {"p50": q(self.import_ms, 0.5), "p90": q(self.import_ms, 0.9), "max": q(self.import_ms, 1)},
                "observation_ms": {"p50": q(self.obs_ms, 0.5), "p90": q(self.obs_ms, 0.9), "max": q(self.obs_ms, 1)},
                "opponent_cash_age_ticks": {"p50": q(self.net_ages, 0.5), "p90": q(self.net_ages, 0.9),
                                            "max": q(self.net_ages, 1)},
                "round_end_flag": self.round_end_flag, "net_records": list(self.net_records),
                "net_exact_ages": self.net_exact_ages,
                "skipped_towers": self.skipped_towers,
                "fields": {k: dataclasses.asdict(v) for k, v in sorted(self.fields.items())
                           if v.builder or v.sim or v.documented}}

    def format(self) -> str:
        s = self.summary()
        lines = [f"== {s['trace']}: mode {s['mode']} spectator={s['spectator']} offset {s['offset']} ticks {s['ticks']} "
                 f"observations {s['observations']} builder mismatches {s['builder_mismatches']} "
                 f"(first sim divergence at trace tick {s['first_sim_divergence']})",
                 f"   import ms {s['import_ms']}  observation ms {s['observation_ms']}  opponent cash age ticks "
                 f"{s['opponent_cash_age_ticks']}"
                 + (f" (exact on {s['net_exact_ages']} of {len(self.net_ages)}; nettick records {s['net_records']})"
                    if any(self.net_records) else "")
                 + ("  [v6 round_end: round_phase / next_round_in exact]" if self.round_end_flag else "")]
        if self.skipped_towers:
            lines.append(f"   skipped towers: {self.skipped_towers}")
        for k, v in sorted(self.fields.items()):
            if not (v.builder or v.sim or v.documented):
                continue
            n = self.fields[_top(k)].compared if _top(k) in self.fields else v.compared
            lines.append(f"   {k}: compared {n} builder {v.builder} sim {v.sim} documented {v.documented}"
                         + (f"  first builder {v.first_builder}" if v.first_builder else "")
                         + (f"  first sim {v.first_sim}" if v.first_sim and not v.first_builder else ""))
        lines += [f"   note: {n}" for n in self.notes]
        return "\n".join(lines)


def _documented(path: str, table: dict[str, str] = DOCUMENTED) -> bool:
    head = path.split("[")[0]
    return any(p == k or p.startswith(k + ".") for k in table for p in (head, path))


def run_gate(path: str | Path, *, max_ticks: int | None = None, every: int = 1, players: Sequence[int] = (0, 1),
             fork_ticks: Iterable[int] = (), fork_out: list | None = None, tol: float = 1e-5,
             on_tick: Any = None) -> GateReport:
    """Replay ``path`` (spectator mode for a spectating trace) and compare the imported Observation with the replay's
    at every ``every``-th tick (``since_tick`` = the previous compared tick). ``fork_ticks``: trace ticks at which
    :func:`fork_check` runs (results appended to ``fork_out``)."""
    from bloonsim.engine.phases import Phase
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.observation import build_observation
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import diff as D
    from bloonsim.trace import format as F
    from bloonsim.trace import inputs as I
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    from bloonsim.trace.view import Names

    tc = DS.open_context(path)
    actions, _notes = DS.derive(tc)
    tr = tc.trace
    gd = tc.gd
    vis = memory_visibility()
    rep = GateReport(Path(path).name, tc.mode, tc.spectator, int(tc.offset))
    # v6: the frames carry CGame+0xe17 (round_phase / next_round_in exact, compared against the replay's flag)
    round_end = "round_end" in tr.schemas[F.R_FRAME].fields
    rep.round_end_flag = round_end
    lctx = LiveContext.from_trace_context(tc)
    imp = Importer(lctx)
    tnet = TraceNetTicks(lctx.local_slot)
    match, _rr = D._new_match(tc.config, gd, I.REF_ORDINAL, [a for a in actions if a.late],
                              [a for a in actions if a.rng_after])
    ms = match.state
    ex = SimExporter(gd, dead=match.phase_overrides[Phase.CLEAN_TARGETS])
    sim_xform = D.rect_inverse_xform(tr.match) if tc.xform else None
    queue = sorted((a for a in actions if not a.late), key=lambda a: a.tick)
    # [spectator] power uses the spectator's CheckPlayerHasPower refuses only count on the tracker (no event)
    tracker_only = {(int(a.tick), int(a.player), str(getattr(a.action, "power", ""))) for a in actions
                    if a.tracker_only}
    qi = 0
    seen_towers: list[set[int]] = [set(), set()]
    names = Names.of_trace(tr)
    since: dict[int, int] = {}
    window_div: dict[int, set[str]] = {}
    forks = set(int(t) for t in fork_ticks)
    for t, by_slot in D.group_ticks(tr.frames()):
        target = t - tc.offset + 1
        if target < 1:
            continue
        if max_ticks is not None and target > max_ticks:
            break
        while ms.tick < target and ms.result is None:
            while qi < len(queue) and queue[qi].tick <= ms.tick:
                ta = queue[qi]
                if ta.tracker_only:
                    D.use_power_tracker(ms, ta)
                else:
                    match.submit(ta.player, [ta.action], at_tick=ms.tick)
                qi += 1
            match.step()
        if ms.tick != target:
            rep.notes.append(f"sim ended at tick {ms.tick} before trace tick {t}")
            break
        for s, fr in by_slot.items():  # tower RNG sync on first sight (trace.diff.run_diff)
            real_towers = [tw for tw in fr.towers if not tw["removed"]]
            for i, st in enumerate(D.listed_sim_towers(ms.sides[s])):
                if st.id in seen_towers[s]:
                    continue
                seen_towers[s].add(st.id)
                if i < len(real_towers) and names.tower(real_towers[i]["type"]) == st.type_name:
                    st.rng_state = int(real_towers[i]["rng"])
        snap = LiveSnapshot(tick=int(t), frames=dict(by_slot), seq=rep.ticks)
        t0 = time.perf_counter()
        imp.update(snap)
        rep.import_ms.append(1000 * (time.perf_counter() - t0))
        tnet.update(by_slot)
        rep.ticks += 1
        if on_tick is not None:
            on_tick(int(t), imp, ms)
        if int(t) in forks and fork_out is not None:
            fork_out.append(fork_check(imp, ms, by_slot, ex, names, sim_xform, tol))
        # the trace sections where the replay differs, over every tick since the last compared one (an event in the
        # window may come from a tick where the replay diverged)
        sims = {f.slot: f for f in sim_frames(ex, ms, tuple(sorted(by_slot)))}
        simnames = Names(ex.tower_names, ex.power_names, 0, 1)
        div_now = diverged_sections(by_slot, sims, names, simnames, sim_xform, tol)
        if round_end:
            for s, g in round_end_divergence(by_slot, sims).items():
                div_now.setdefault(s, set()).update(g)
        for s, g in net_tick_divergence(tnet, ms).items():
            div_now.setdefault(s, set()).update(g)
        for s, g in div_now.items():
            window_div.setdefault(s, set()).update(g)
        if rep.first_sim_divergence is None and any(window_div.values()):
            rep.first_sim_divergence = int(t)
        if (rep.ticks - 1) % max(1, every) != 0 or len(by_slot) < 2:
            continue
        div_win, window_div = window_div, {}
        for p in players:
            st = since.get(p, max(0, target - 1))
            t1 = time.perf_counter()
            live = build_observation(imp.ms, gd, p, vis, st)
            rep.obs_ms.append(1000 * (time.perf_counter() - t1))
            eng = build_observation(ms, gd, p, vis, st)
            age = imp.net_age(1 - p)
            if age is not None:
                rep.net_ages.append(age)
                rep.net_exact_ages += int(imp.net_exact(1 - p))
            since[p] = target
            rep.observations += 1
            diffs = compare_observations(live, eng, tol=tol)
            for name in _field_names(live):
                rep.fields.setdefault(name, FieldStat()).compared += 1
            net_ex = imp.net_exact(1 - p)
            for path_, a, b in diffs:
                fk = rep.fields.setdefault(path_, FieldStat())
                if ((_documented(path_) and not (net_ex and path_ in NET_EXACT_FIELDS))
                        or (not round_end and _documented(path_, NO_ROUND_END_DOCUMENTED))
                        or (path_ == "round_phase" and "OVER" in (a, b))
                        or (path_ in MIRROR_DOCUMENTED and p != lctx.local_slot)
                        or (tc.sandbox and path_ in SANDBOX_DOCUMENTED)
                        or (not tr.has_aircraft and path_.startswith(NO_AIRCRAFT_DOCUMENTED))
                        or (path_ == "events.power_activated" and _tracker_only(a, b, tracker_only))
                        or (path_ == "events.lives_lost" and _multi_leak(a, b, live, eng))):
                    fk.documented += 1
                elif _attributed(path_, p, div_win if path_.startswith("events") else div_now, net_ex):
                    fk.sim += 1
                    if fk.first_sim is None:
                        fk.first_sim = (int(t), p, _short(a), _short(b))
                else:
                    fk.builder += 1
                    if fk.first_builder is None:
                        fk.first_builder = (int(t), p, _short(a), _short(b))
    rep.skipped_towers = sorted(imp.skipped_towers)
    rep.net_records = list(imp.net_records)
    return rep


def _lives_totals(o: "Observation") -> dict[tuple[int, Any], tuple[int, int]]:
    """Per (tick, player) of the LIVES_LOST events: (summed amount, lives after the last one)."""
    out: dict[tuple[int, Any], tuple[int, int]] = {}
    for e in o.events:
        if e.kind.value != "lives_lost":
            continue
        k = (int(e.tick), e.player)
        amt, _lv = out.get(k, (0, 0))
        out[k] = (amt + int(e.data.get("amount", 0)), int(e.data.get("lives", 0)))
    return out


def _multi_leak(a: Any, b: Any, live: "Observation", eng: "Observation") -> bool:
    """A ``events.lives_lost`` mismatch whose (tick, player) totals agree between the two Observations
    (:data:`MULTI_LEAK`)."""
    k = a[0] if isinstance(a, tuple) else None
    if not k or len(k) < 3:
        return False
    key = (int(k[1]), k[2])
    tl, te = _lives_totals(live), _lives_totals(eng)
    return key in tl and tl.get(key) == te.get(key)


def _tracker_only(a: Any, b: Any, keys: set[tuple[int, int, str]]) -> bool:
    """A POWER_ACTIVATED the importer saw (the tracker's uses rose) that the spectator replay applied as a
    tracker-only use (``trace.diff.use_power_tracker``: no event)."""
    k = a[0] if isinstance(a, tuple) else None
    if not k or len(k) < 5:
        return False
    _kind, tick, player, _side, power = k[:5]
    return any((t, player, power) in keys for t in (tick - 1, tick, tick + 1))


def _field_names(o: "Observation") -> list[str]:
    return [f.name for f in dataclasses.fields(o)]


def _top(path: str) -> str:
    return path.split(".")[0].split("[")[0]


def _short(v: Any) -> Any:
    s = repr(v)
    return s if len(s) <= 160 else s[:157] + "..."


# ------------------------------------------------------------------------------------------------------------------
# fork from the live state
# ------------------------------------------------------------------------------------------------------------------
FORK_SECTIONS = ("player", "round", "powers", "sent_queue", "bloons", "towers")
#: what the fork loses by design (memstate.RECORDER_GAPS "status-effect parameters"): statuses other than Camo / Regen
FORK_LOSSES = frozenset({"bloons.*.statuses"})


def projection(view: dict[str, Any]) -> dict[str, Any]:
    """The part of a canonical view the fork reproduces from memory (no projectiles, no aircraft, no ids)."""
    def strip(o: Any) -> Any:
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if not str(k).startswith("_")}
        if isinstance(o, (list, tuple)):
            return [strip(x) for x in o]
        if isinstance(o, float):
            return float.hex(o) if o == o else "nan"
        return o

    return {k: strip(view.get(k)) for k in FORK_SECTIONS}


def projection_digest(view: dict[str, Any], masked: Iterable[str] = ()) -> str:
    """sha256 of :func:`projection`; ``masked``: generic paths (``player.cash``, ``towers.*.rng``) replaced by a
    constant first (fields where the replay itself differs from the trace)."""
    pv = projection(view)
    for g in masked:
        _mask(pv, g.split("."))
    return hashlib.sha256(json.dumps(pv, sort_keys=True, default=str).encode()).hexdigest()


def _mask(o: Any, parts: list[str]) -> None:
    if not parts:
        return
    k, rest = parts[0], parts[1:]
    if k == "*" and isinstance(o, list):
        for i in range(len(o)):
            if rest:
                _mask(o[i], rest)
            else:
                o[i] = "<masked>"
    elif isinstance(o, dict) and k in o:
        if rest:
            _mask(o[k], rest)
        else:
            o[k] = "<masked>"
    elif k == "length" and isinstance(o, list):
        o.clear()


def fork_check(imp: Any, ms: Any, by_slot: dict[int, Any], ex: Any, names: Any, sim_xform: Any,
               tol: float = 1e-5) -> dict[str, Any]:
    """Fork from the imported state at this tick and compare (see the module docstring). Returns per slot: the
    differences fork vs trace frame (canonical, tolerance ``tol``), the projection digests of fork / replay, and the
    full ``state_digest`` equality with the top-level fields that differ."""
    from bloonsim.match.snapshot import state_digest
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    from bloonsim.trace.view import Names, canonical, compare

    fork = imp.fork()
    fex = SimExporter(imp.gd)
    ff = {f.slot: f for f in sim_frames(fex, fork, tuple(sorted(by_slot)))}
    sf = {f.slot: f for f in sim_frames(ex, ms, tuple(sorted(by_slot)))}
    fnames = Names(fex.tower_names, fex.power_names, 0, 1)
    snames = Names(ex.tower_names, ex.power_names, 0, 1)
    out: dict[str, Any] = {"tick": int(next(iter(by_slot.values())).tick), "engine_tick": int(fork.tick), "slots": {}}
    for s, fr in by_slot.items():
        real_v = canonical(fr, names, None)
        # fork vs trace: in the game's coordinates, the trace diff's tolerance (trace.diff)
        d_real = list(compare(real_v, canonical(ff[s], fnames, sim_xform), tol=tol, sections=FORK_SECTIONS))
        # fork vs replay: two engine states, side-local coordinates, exact (tol 0) and digested
        fork_v = canonical(ff[s], fnames, None)
        sim_v = canonical(sf[s], snames, None)
        d_sim = list(compare(sim_v, fork_v, tol=0.0, sections=FORK_SECTIONS))
        losses = [d for d in d_real if d.generic in FORK_LOSSES]
        d_real = [d for d in d_real if d.generic not in FORK_LOSSES]
        # explained: where the fork differs from the replay but equals the trace (within the trace diff's tolerance),
        # the replay is the one off (its own divergence, also below the tolerance: f32 ulps); a fork-vs-replay
        # difference is unexplained only where the fork also differs from the trace
        off_trace = {d.path for d in d_real}
        unexplained = [d for d in d_sim if d.path in off_trace]
        masked = sorted({d.generic for d in d_sim if d.path not in off_trace})
        out["slots"][s] = {"fork_vs_trace": [str(d) for d in d_real[:12]], "n_fork_vs_trace": len(d_real),
                           "n_fork_losses": len(losses), "fork_losses": [str(d) for d in losses[:3]],
                           "fork_vs_replay": [str(d) for d in d_sim[:12]], "n_fork_vs_replay": len(d_sim),
                           "n_fork_vs_replay_unexplained": len(unexplained),
                           "fork_vs_replay_unexplained": [str(d) for d in unexplained[:12]], "masked": masked,
                           "digest_fork": projection_digest(fork_v, masked),
                           "digest_replay": projection_digest(sim_v, masked)}
    a, b = state_digest(fork, events=False), state_digest(ms, events=False)
    out["full_digest_equal"] = a == b
    out["full_digest_differs_in"] = _state_field_diff(fork, ms)
    return out


def _state_field_diff(a: Any, b: Any) -> list[str]:
    """Top-level (and players / sides / round sub-) fields whose digests differ between two MatchStates."""
    from bloonsim.match.snapshot import _walk

    def dg(o: Any) -> str:
        h = hashlib.sha256()
        _walk(o, h.update)
        return h.hexdigest()

    out = []
    for f in dataclasses.fields(a):
        if f.name in ("events", "action_results", "config", "reported"):
            continue
        va, vb = getattr(a, f.name), getattr(b, f.name)
        if f.name in ("players", "sides"):
            for i, (x, y) in enumerate(zip(va, vb)):
                for g in dataclasses.fields(x):
                    try:
                        gx, gy = getattr(x, g.name), getattr(y, g.name)
                        if dg(gx) == dg(gy):
                            continue
                        sub = _sub_diff(gx, gy, dg)
                        out.append(f"{f.name}[{i}].{g.name}" + (f"({','.join(sub)})" if sub else ""))
                    except TypeError:
                        out.append(f"{f.name}[{i}].{g.name} (undigestable)")
            continue
        try:
            if dg(va) != dg(vb):
                out.append(f.name)
        except TypeError:
            out.append(f"{f.name} (undigestable)")
    return out


def _sub_diff(a: Any, b: Any, dg: Any) -> list[str]:
    """Field names that differ inside a dataclass (BloonTable columns, SideSpawnerState) or across the towers of two
    tower dicts (zipped in order: TowerState fields; ids aside)."""
    if isinstance(a, dict) and isinstance(b, dict) and all(dataclasses.is_dataclass(v) for v in list(a.values())[:1]):
        names: set[str] = set()
        if len(a) != len(b):
            names.add("count")
        for x, y in zip(a.values(), b.values()):
            if not dataclasses.is_dataclass(x):
                continue
            for g in dataclasses.fields(x):
                if g.name in ("id", "parent_id", "children"):
                    continue
                if dg(getattr(x, g.name)) != dg(getattr(y, g.name, None)):
                    names.add(g.name)
        return sorted(names)
    if dataclasses.is_dataclass(a) and dataclasses.is_dataclass(b):
        return [g.name for g in dataclasses.fields(a) if dg(getattr(a, g.name)) != dg(getattr(b, g.name))]
    return []


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("trace", nargs="+")
    ap.add_argument("--max-ticks", type=int, default=None)
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--forks", default="", help="comma-separated trace ticks for the fork check")
    ap.add_argument("--json", default=None, help="write the summaries (and fork checks) to this file")
    a = ap.parse_args(argv)
    res = []
    fails = 0
    for p in a.trace:
        forks: list = []
        ft = [int(x) for x in a.forks.split(",") if x.strip()]
        r = run_gate(p, max_ticks=a.max_ticks, every=a.every, fork_ticks=ft, fork_out=forks)
        print(r.format(), flush=True)
        for fc in forks:
            print(f"   fork at {fc['tick']}: " + "; ".join(
                f"slot {s}: vs trace {v['n_fork_vs_trace']} diffs (+{v['n_fork_losses']} status losses), vs replay {v['n_fork_vs_replay']} (exact), "
                f"unexplained {v['n_fork_vs_replay_unexplained']}, projection digest "
                f"{'==' if v['digest_fork'] == v['digest_replay'] else '!='} replay (masked {v['masked']})"
                + (f" {v['fork_vs_replay_unexplained'][:3]}" if v['fork_vs_replay_unexplained'] else "")
                + (f" trace: {v['fork_vs_trace'][:3]}" if v['fork_vs_trace'] else "")
                for s, v in fc["slots"].items()) + f"; full state_digest equal {fc['full_digest_equal']} "
                f"(differs in {fc['full_digest_differs_in']})", flush=True)
        res.append({"summary": r.summary(), "forks": forks})
        fails += r.builder_mismatches > 0
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1, default=str))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
