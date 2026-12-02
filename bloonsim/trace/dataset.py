"""Real-match dataset: one record per recorded match, extracted from recorder traces (``.btrace``) only.

ROADMAP D5 (reframed 2026-10-18): opponent priors, rush-timing distributions and opening books come from recorded
real matches (Battles TV spectator traces, private matches), never from the game's replay dump format. This module
turns one trace into one **match record** (JSON, one line of ``matches.jsonl``) plus the trace's complete timed-input
stream (``inputs/<match_id>.json``, the ``bloonsim-timed-actions`` format of :mod:`bloonsim.trace.inputs`), and keeps
a manifest. :mod:`bloonsim.trace.dataset_tables` derives the tables and priors from the records;
``tools/build_dataset.py`` is the command line (build, ``--ingest``, ``--check``, ``--validate``).

Layout of a dataset directory (default ``game_data/datasets/real_matches``, git-ignored)::

    manifest.json                 schema, extractor version, one entry per match (source trace, size, sha256,
                                  recorder format version, game build, record and inputs fingerprints)
    matches.jsonl                 one match record per line (schema below), sorted by match_id
    inputs/<match_id>.json        every derived input of the trace (mirror inputs included), for sim replays
    tables.json, priors.json      derived (bloonsim.trace.dataset_tables), rebuilt from matches.jsonl
    pro_tables.json, pro_priors.json  the same over the top-100 leaderboard players only (rank filter)

Match record (``SCHEMA`` / ``SCHEMA_VERSION``)::

    match_id, kind ("battles_tv" | "private" | "sandbox" | "training" | "offline"), map, sides, mode, ruleset, rules,
    sends_attributed (False when a rule sends to self, Play With Fire: sends / SendBloons are credited to both players
    and stay out of the send / rush / reaction tables), spectating, local_slot, tick_offset (sim stamp = trace tick - tick_offset), ticks [first, last],
    lottery_tower (the lobby's random-roll slot was used: a 4th loadout tower is the lottery tower),
    players: [{slot, side, towers, powers, lottery, name, rank, rank_date, rank_board}] (the recorded loadouts;
             ``lottery`` = the lottery tower or None; ``name`` from the trace's ``players`` record (None before
             recorder v7); ``rank`` / ``rank_date`` / ``rank_board`` = the leaderboard rank from the auto-recorder's
             attribution (sidecar / session log, :func:`read_session_log`), None when unranked or unknown),
    room: the arena room from the trace's v8 ``players`` record ({name, crc, icon}; None before recorder v8),
    attribution: {status, source, session_id, picked_via, board, board_date, t100_player, opponent, t100_slot}
             (status "matched" | "no_entry" | "no_players_record" | "unmatched" | "ambiguous"),
    rounds: [{round, start: [tick slot 0, tick slot 1]}],
    series: per slot [[tick, cash, income, lives], ...] every SERIES_PERIOD ticks plus round starts,
    round_state: per slot {round: {tick, cash, income, lives, board_spent, farms}} at each round start,
    lives: per slot [[tick, lives], ...] at every change (network event 9 on a mirror),
    actions: the players' decisions in trace ticks (PlaceTower, UpgradeTower, SellTower, SetTargeting, UseAbility,
             TowerCommand, SendBloons, ActivatePower, WithdrawBank), each {tick, p, r, dt, type, cash_before,
             income_before, ...} (the actor's cash and income in the latest frame before the action's tick),
    sends: every sent wave seen in a receiver's sent queue (independent of the deriver): {tick (sender stamp),
           p (sender), r, dt, bloonset, bloon, count, interval, camo, regen, cost, eco, arrive, head, end, wave_id},
    counts: per slot counts of the high-volume inputs not listed in actions (CollectAt, HoverCollect, SetAimPoint,
            SetCursor) per round,
    result: {final_lives, final_round, winner (slot or None), ended ("lives" | "trace_end"), leader},
    derive_notes, fingerprint: {inputs_sha256, actions_sha256}

Ticks are trace frame ticks (60 per second); ``r`` is the acting player's round at that tick and ``dt`` the ticks
since that round started on the actor's field. Tower references are placement ordinals per player (``tower``: 0 =
the player's first placed tower). Cash on a mirror is a network copy (RUNBOOK §4 "Cash"): purchases are debited when
the owner's message arrives, so cash values are within a few ticks of the owner's ledger, not exact.
"""

from __future__ import annotations

import bisect
import dataclasses
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame, Trace
from bloonsim.trace.view import Names, bloon_name

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.trace.diff import DiffReport

SCHEMA = "bloonsim-real-match"
#: 2: players[].name / rank / rank_date / rank_board / lottery, attribution, lottery_tower, actions[].cash_before /
#: income_before; 3: sends_attributed (False on Play With Fire), room (recorder v8)
SCHEMA_VERSION = 3
#: bump when the extraction changes what a record contains (the manifest records it; --check flags old records).
#: 3: [every-ab] / [every-send] deriver fixes for subsampled traces, sends[].count = the definition's quantity,
#: sends_attributed
EXTRACTOR_VERSION = 3
MANIFEST = "manifest.json"
MATCHES = "matches.jsonl"
INPUTS_DIR = "inputs"
#: state samples (cash, income, lives) every second
SERIES_PERIOD = 60
#: decisions kept in the record's ``actions`` list
DECISION_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "UseAbility", "TowerCommand",
                  "SendBloons", "ActivatePower", "WithdrawBank")
#: high-volume player inputs only counted per round
COUNTED_TYPES = ("CollectAt", "HoverCollect", "SetAimPoint", "SetCursor")
#: inputs a mirror needs that are not player decisions (spectator round flow, network copies, region sync)
MIRROR_TYPES = ("HostStartRound", "HostRoundScheduled", "SetLives", "SetCash", "RemoveBloon", "SandboxSpawn",
                "SandboxStartRound")


# ------------------------------------------------------------------------------------------------------------------
# locations
def repo_roots(start: Path | None = None) -> list[Path]:
    """Directories above ``start`` (default: this file) containing ``pyproject.toml``, nearest first (a worktree,
    then the main checkout it sits in)."""
    p = (start or Path(__file__)).resolve()
    return [d for d in p.parents if (d / "pyproject.toml").is_file()]


def default_traces_root() -> Path:
    """``$BLOONSIM_TRACES``, else ``game_data/traces`` of the first repository root that has one (worktrees under
    ``<main>/wt/`` find the main checkout's traces; same rule as ``tests/conftest.py``)."""
    env = os.environ.get("BLOONSIM_TRACES", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    roots = repo_roots()
    for r in roots:
        if (r / "game_data" / "traces").is_dir():
            return r / "game_data" / "traces"
    return (roots[0] if roots else Path.cwd()) / "game_data" / "traces"


def default_dataset_dir() -> Path:
    """``game_data/datasets/real_matches`` next to the traces root."""
    return default_traces_root().parent / "datasets" / "real_matches"


def human_traces(root: Path) -> list[Path]:
    """Traces of real human matches under ``root``: ``battles_tv/*.btrace`` (spectated), ``private/*.btrace``
    (own private matches), then the auto-recorder's traces in ``root`` itself (the recorder's ``--dir``): a
    ``*.btrace`` there counts only when it has the picker's sidecar ``<stem>.meta.json`` (other root-level traces
    are the user's own sessions). Each group sorted by name."""
    out: list[Path] = []
    for sub in ("battles_tv", "private"):
        d = root / sub
        if d.is_dir():
            out += sorted(p for p in d.iterdir() if p.suffix == ".btrace")
    if root.is_dir():
        out += sorted(p for p in root.iterdir() if p.suffix == ".btrace" and sidecar_path(p).is_file())
    return out


def traces_root_of(trace: Path) -> Path:
    """The traces root a trace belongs to: the parent of ``battles_tv/`` / ``private/`` / ``validation/``, else the
    trace's own directory (the auto-recorder writes into the root)."""
    trace = Path(trace)
    return trace.parent.parent if trace.parent.name in ("battles_tv", "private", "validation") else trace.parent


# ------------------------------------------------------------------------------------------------------------------
# attribution: the auto-recorder's sidecars and session logs (player name and leaderboard rank per match)
SIDECAR_SUFFIX = ".meta.json"
#: the picker's per-match fields a sidecar / session-log ``match`` row carries (``bloonsim.btv.picker.Pick``)
ATTRIBUTION_FIELDS = ("t100_player", "rank", "board", "board_date", "opponent", "opponent_rank", "picked_via",
                      "row_text", "replay_kind", "session_id", "matched_by")


def sidecar_path(trace: str | Path) -> Path:
    """``<dir>/<trace stem>.meta.json`` (the rule of ``bloonsim.btv.picker.sidecar_path``)."""
    p = Path(trace)
    return p.with_name(p.stem + SIDECAR_SUFFIX)


def session_log_paths(traces_root: Path) -> list[Path]:
    """The auto-recorder's JSONL session logs that belong to ``traces_root``: ``session_*.jsonl`` in the root, in
    ``battles_tv/`` and in ``sessions/``, and the CLI default ``screen_calibration/btv/session_*.jsonl`` of the
    checkout that holds ``game_data/traces`` (``bloonsim/btv/__main__.py``: ``--log`` defaults there)."""
    root = Path(traces_root)
    dirs = [root, root / "battles_tv", root / "sessions"]
    if root.parent.name == "game_data":
        dirs.append(root.parent.parent / "screen_calibration" / "btv")
    out: list[Path] = []
    for d in dirs:
        if d.is_dir():
            out += sorted(p for p in d.glob("session_*.jsonl") if p.is_file())
    return out


def _attribution_row(d: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(d, dict) or not d.get("t100_player") or d.get("rank") is None:
        return None
    out = {k: d.get(k) for k in ATTRIBUTION_FIELDS}
    try:
        out["rank"] = int(out["rank"])
        out["opponent_rank"] = int(out["opponent_rank"]) if out.get("opponent_rank") is not None else None
    except (TypeError, ValueError):
        return None
    return out


def session_entries(traces_root: Path, logs: Sequence[Path] | None = None) -> dict[str, dict[str, Any]]:
    """match_id (trace stem) -> the picker's attribution of that match: every sidecar ``*.meta.json`` in the root,
    ``battles_tv/`` and ``private/`` (``source = "sidecar"``), and every row of the session logs (``logs``, default
    :func:`session_log_paths`) that carries ``t100_player``, ``rank`` and ``trace`` (the session's ``match`` rows;
    ``source = "session_log"``). A sidecar wins over a log row; a later log row over an earlier one."""
    root = Path(traces_root)
    out: dict[str, dict[str, Any]] = {}
    for path in (session_log_paths(root) if logs is None else [Path(p) for p in logs]):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            row = _attribution_row(d) if isinstance(d, dict) and d.get("trace") else None
            if row is None:
                continue
            row.update(source="session_log", log=path.name, trace=Path(str(d["trace"])).name)
            out[Path(str(d["trace"])).stem] = row
    for d in (root, root / "battles_tv", root / "private"):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*" + SIDECAR_SUFFIX)):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            row = _attribution_row(raw)
            if row is None:
                continue
            stem = Path(str(raw.get("trace") or "")).stem or p.name[: -len(SIDECAR_SUFFIX)]
            row.update(source="sidecar", trace=stem + ".btrace")
            out[stem] = row
    return out


def _slot_of_name(name: str | None, names: Sequence[str | None]) -> tuple[int | None, str]:
    """The slot whose recorded name is ``name`` read off the leaderboard: the picker's key (case and
    glyph-confusable fold) equal, else Levenshtein <= 1 for names of 6+ glyphs, else a prefix of 5+ glyphs (the
    picker's own matching rules, ``bloonsim.btv.picker.T100Index``). (slot, how) or (None, "unmatched" |
    "ambiguous")."""
    from bloonsim.btv.picker import FUZZY_MIN_GLYPHS, PREFIX_MIN_GLYPHS, levenshtein, name_key

    k = name_key(name or "")
    if not k:
        return None, "unmatched"
    keys = [name_key(n or "") for n in names]
    tests = (
        ("exact", lambda c: c == k),
        ("fuzzy", lambda c: len(k) >= FUZZY_MIN_GLYPHS and len(c) >= FUZZY_MIN_GLYPHS and levenshtein(k, c, cap=1) <= 1),
        ("prefix", lambda c: len(k) >= PREFIX_MIN_GLYPHS and len(c) >= PREFIX_MIN_GLYPHS
         and (k.startswith(c) or c.startswith(k))),
    )
    for how, ok in tests:
        hits = [i for i, c in enumerate(keys) if c and ok(c)]
        if len(hits) == 1:
            return hits[0], how
        if len(hits) > 1:
            return None, "ambiguous"
    return None, "unmatched"


def entry_sha256(entry: dict[str, Any] | None) -> str | None:
    """Fingerprint of a match's attribution entry (the build re-extracts a match whose sidecar / log row changed)."""
    return sha256_json(entry) if entry is not None else None


def attribute_slots(entry: dict[str, Any] | None, names: Sequence[str | None] | None
                    ) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """({slot: {name, rank, date, board}}, attribution summary) of one match: the T100 player's slot is the one
    whose name in the trace's ``players`` record matches the attribution's ``t100_player``; the other slot is the
    opponent (rank = the picker's ``opponent_rank`` when the opponent is T100 too, else None). Without a players
    record, or when the name matches neither (or both) slots, no slot is attributed."""
    summary: dict[str, Any] = {"status": "no_entry", "source": None, "entry_sha256": entry_sha256(entry)}
    if entry is None:
        return {}, summary
    summary.update({k: entry.get(k) for k in ("session_id", "picked_via", "board", "board_date", "t100_player",
                                              "opponent")}, source=entry.get("source"), t100_slot=None)
    if not names or not any(names):
        summary["status"] = "no_players_record"
        return {}, summary
    s, how = _slot_of_name(entry.get("t100_player"), list(names)[:2])
    if s is None:
        summary["status"] = how
        return {}, summary
    summary.update(status="matched", t100_slot=s, slot_match=how)
    date, board = entry.get("board_date"), entry.get("board")
    o = 1 - s
    return ({s: {"name": names[s], "rank": entry["rank"], "date": date, "board": board},
             o: {"name": names[o] if len(names) > o else None, "rank": entry.get("opponent_rank"), "date": date,
                 "board": board}}, summary)


def trace_player_names(trace: Path) -> list[str | None] | None:
    """The two player names of the trace's ``players`` record (recorder v7), empty names as None; None without one."""
    names = Trace.open(trace).player_names()
    return [n or None for n in names] if names is not None else None


def find_trace_file(traces_root: Path, match_id: str, hint: str | None = None) -> Path | None:
    root = Path(traces_root)
    if hint and Path(hint).is_file():
        return Path(hint)
    for sub in ("battles_tv", "private", "validation", "."):
        q = root / sub / f"{match_id}.btrace"
        if q.is_file():
            return q
    return None


def read_session_log(traces_root: str | Path, logs: Sequence[Path] | None = None,
                     names: Any = None) -> dict[str, dict[int, dict[str, Any]]]:
    """``{match_id: {slot: {name, rank, date, board}}}`` for every attributed match under ``traces_root``
    (:func:`session_entries`), the slots resolved by name against each trace's ``players`` record
    (:func:`attribute_slots`). ``names``: ``{match_id: [name0, name1]}`` or a callable ``match_id -> names`` instead
    of opening the traces. A match whose slots cannot be resolved maps to ``{}``. The one place that knows the
    auto-recorder's attribution format."""
    root = Path(traces_root)
    out: dict[str, dict[int, dict[str, Any]]] = {}
    for mid, e in sorted(session_entries(root, logs).items()):
        if callable(names):
            nm = names(mid)
        elif names is not None:
            nm = names.get(mid)
        else:
            p = find_trace_file(root, mid)
            nm = trace_player_names(p) if p is not None else None
        out[mid] = attribute_slots(e, nm)[0]
    return out


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_json(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------------------------
# trace context (the same configuration bloonsim.trace.diff.main builds for a trace with no CLI overrides)
@dataclass
class TraceContext:
    path: Path
    trace: Trace
    gd: "GameData"
    config: "MatchConfig"
    map_name: str
    sides: tuple[str, str]
    mode: str
    ruleset: str
    rules: list[str]
    towers: tuple[tuple[str, ...], tuple[str, ...]]
    powers: tuple[tuple[str, ...], tuple[str, ...]]
    spectator: bool
    sandbox: bool
    offset: int
    xform: Any
    ignore: list[str]
    notes: list[str] = field(default_factory=list)
    #: [client] the recording player's slot of an online player's trace (``MatchConfig.local_slot``), else None
    local_slot: int | None = None


def open_context(path: str | Path) -> TraceContext:
    """Configuration for ``path`` exactly as ``python -m bloonsim.trace.diff <path>`` (no flags) sets it up."""
    from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace import diff as D
    from bloonsim.trace.setup import describe, trace_setup

    path = Path(path)
    tr = Trace.open(path)
    st = trace_setup(tr, load_game_data(), fit_map=True)
    if not st.map_name:
        raise ValueError(f"{path.name}: no map recorded and none could be fitted")
    mode = st.mode or DEFAULT_MODE
    ruleset = st.ruleset or DEFAULT_RULESET
    gd = load_game_data(None, mode, ruleset)
    notes = [f"setup: {line}" for line in describe(st)]
    loadouts = []
    sandbox = mode == "Sandbox"
    tracked = D.recorded_tracker_powers(tr) if sandbox else {}
    for i in (0, 1):
        t = list(st.towers[i]) or ["DartMonkey"]
        if tracked.get(i):  # [s-powers] the Sandbox profile's trackers, as the diff's loadout
            p = [x for x in tracked[i] if x in gd.powers]
        else:
            p = D._rules_powers(list(st.powers[i]), gd, i, notes)
        loadouts.append(Loadout(tuple(t), tuple(p)))
    spectator = bool(st.spectating)
    client_slot = D.client_local_slot(tr, sandbox) if not spectator else None  # [client]
    from bloonsim.unknowns import UnknownsConfig

    config = MatchConfig(map_name=st.map_name, loadouts=(loadouts[0], loadouts[1]), seed=0, map_sides=st.map_sides,
                         mode=mode, ruleset=ruleset, sandbox=sandbox, lottery_tower=st.lottery_tower,
                         spectator=spectator, local_slot=client_slot,
                         unknowns=UnknownsConfig(round_timer_list=D.GAME_TIMER_LIST))
    use_rect = D.rect_usable(tr.match)
    xform = D.rect_xform(tr.match) if (use_rect and tr.match) else None
    ignore: list[str] = []
    if sandbox:
        ignore += list(D.SANDBOX_IGNORE)
    if D.is_spectating(tr):
        ignore += [p for p in D.SPECTATOR_IGNORE if p not in ignore]
    if client_slot is not None:
        ignore += [p for p in D.client_ignore(client_slot) if p not in ignore]
    if sandbox:
        offset = D.sandbox_offset(tr.frames())
    else:
        rt = D.trace_round_start_tick(tr.frames(0))
        sst = D.sim_round_start_tick(dataclasses.replace(config, spectator=False, local_slot=None), gd)
        offset = (rt - sst) if (rt is not None and sst is not None) else 0
    rules = list((tr.setup(0) or {}).get("rules", []))
    return TraceContext(path, tr, gd, config, st.map_name, tuple(st.map_sides), mode, ruleset, rules,
                        (loadouts[0].towers, loadouts[1].towers), (loadouts[0].powers, loadouts[1].powers),
                        spectator, sandbox, offset, xform, ignore, notes, client_slot)


def derive(ctx: TraceContext, frames: Iterable[Frame] | None = None) -> tuple[list[I.TimedAction], list[str]]:
    """``inputs.derive_actions`` with the diff's arguments (``frames`` defaults to a fresh pass over the trace)."""
    from bloonsim.trace import diff as D

    tr = ctx.trace
    return I.derive_actions(
        tr.frames() if frames is None else frames, lambda: Names.of_trace(tr), ctx.gd, tick_offset=ctx.offset,
        send_latency_ticks=1, loadouts=ctx.towers, sandbox=ctx.sandbox, xform=ctx.xform,
        classes=lambda: tr.classes, local_slot=(tr.match or {}).get("local_slot"), spectator=ctx.spectator,
        underground=D.underground_test(ctx.gd, ctx.map_name, ctx.sides) if ctx.spectator else None,
        client=ctx.local_slot is not None, host_slot=int(ctx.config.unknowns.host_slot))


def replay_config(ctx: TraceContext) -> "MatchConfig":
    """``ctx.config`` for a replay against the trace, as ``trace.diff``'s CLI sets it: [dec-aim] the recorded aims
    only (``hand_aim`` "off": the auto-aim stand-in re-aimed the park Battles TV trace's Dartling Gun projectiles,
    diverged at tick 2657); [client-rc] on a host client the guest's round completions are the recorded inputs
    (``recorded_opponent_rounds``; without it every ``OpponentRoundComplete`` is refused)."""
    host = ctx.local_slot is not None and int(ctx.local_slot) == int(ctx.config.unknowns.host_slot)
    return dataclasses.replace(ctx.config, hand_aim="off", recorded_opponent_rounds=host)


def replay(ctx: TraceContext, actions: Sequence[I.TimedAction], *, max_ticks: int | None = None,
           tol: float = 1e-5, ignore: Sequence[str] = ()) -> "DiffReport":
    """Run ``actions`` through the simulator alongside the trace (``trace.diff.run_diff``, spectator mode for a
    spectating trace) and return the report (first divergent tick, rejected actions)."""
    from bloonsim.trace import diff as D

    ig = list(ctx.ignore) + [p for p in ignore if p not in ctx.ignore]
    tr = ctx.trace
    return D.run_diff(tr.frames(), lambda: Names.of_trace(tr), ctx.gd, replay_config(ctx), list(actions),
                      tower_ref=I.REF_ORDINAL, offset=ctx.offset, tol=tol, ignore=ig, max_ticks=max_ticks,
                      xform=None, sim_xform=D.rect_inverse_xform(tr.match) if ctx.xform else None)


# ------------------------------------------------------------------------------------------------------------------
# one pass over the frames: state the deriver does not report (round starts, lives, cash, sent waves, boards)
class StateScan:
    """Fed every frame (both slots, file order). Collects per slot: round starts, lives changes, (cash, income,
    lives) samples, the board at each round start, and every sent wave by wave id (arrival, head, end)."""

    def __init__(self, names: Any, period: int = SERIES_PERIOD) -> None:
        self.names = names  # callable -> Names
        self.period = period
        self.round_start: list[dict[int, int]] = [{}, {}]
        self.round_state: list[dict[int, dict[str, Any]]] = [{}, {}]
        self.lives: list[list[list[int]]] = [[], []]
        self.series: list[list[list[float]]] = [[], []]
        self.waves: list[dict[int, dict[str, Any]]] = [{}, {}]
        self.cash_at: list[dict[int, tuple[float, float]]] = [{}, {}]  # recent ticks only (pruned)
        #: per slot every change of (cash, income): ticks and values, for the decisions' cash_before
        self.cash_ticks: list[list[int]] = [[], []]
        self.cash_vals: list[list[tuple[float, float]]] = [[], []]
        self.first_tick: int | None = None
        self.last_tick = 0
        self.last: list[dict[str, Any] | None] = [None, None]
        self.every = 1

    def feed(self, fr: Frame) -> None:
        s = fr.slot
        if s not in (0, 1):
            return
        t = fr.tick
        self.every = max(self.every, int(fr.frame.get("recorded_every", 1) or 1))
        if self.first_tick is None:
            self.first_tick = t
        self.last_tick = max(self.last_tick, t)
        pl = fr.player
        rd = fr.round
        if pl is not None:
            cash, income, lives = float(pl["cash"]), float(pl["income"]), int(pl["lives"])
            if not self.lives[s] or self.lives[s][-1][1] != lives:
                self.lives[s].append([t, lives])
            ca = self.cash_at[s]
            ca[t] = (cash, income)
            if len(ca) > 600:
                for k in sorted(ca)[:300]:
                    del ca[k]
            cv = self.cash_vals[s]
            if not cv or cv[-1] != (cash, income):
                self.cash_ticks[s].append(t)
                cv.append((cash, income))
            new_round = False
            if rd is not None and int(rd["round"]) >= 1 and int(rd["active"]) and int(rd["round"]) not in self.round_start[s]:
                r = int(rd["round"])
                self.round_start[s][r] = t
                new_round = True
                nm = self.names()
                live = [tw for tw in fr.towers if not tw["removed"]]
                self.round_state[s][r] = {
                    "tick": t, "cash": _r2(cash), "income": _r2(income), "lives": lives,
                    "board_spent": int(sum(int(tw["spent"]) for tw in live)),
                    "towers": len(live),
                    "farms": sum(1 for tw in live if nm.tower(tw["type"]) == "BananaFarm"),
                }
            if new_round or t % self.period == 0:
                self.series[s].append([t, _r2(cash), _r2(income), lives])
            self.last[s] = {"tick": t, "cash": _r2(cash), "income": _r2(income), "lives": lives,
                            "round": int(rd["round"]) if rd is not None else 0}
        for w in fr.waves:
            if not int(w.get("sent", 1)):
                continue
            wid = int(w["id"])
            e = self.waves[s].get(wid)
            if e is None:
                e = self.waves[s][wid] = {
                    "wave_id": wid, "field": s, "arrive": t, "head": None, "end": t,
                    "bloon": bloon_name(int(w["bloon_type"])), "count": int(w["count"]),
                    "interval": float(w["raw_interval"]), "camo": bool(w["camo"]), "regen": bool(w["regen"]),
                    "queue_pos": int(w["index"]),
                }
            e["end"] = t
            if e["head"] is None and int(w["index"]) == 0:
                e["head"] = t

    def cash_before(self, slot: int, tick: int) -> tuple[float, float] | None:
        """(cash, income) of ``slot`` in the latest recorded frame before ``tick``."""
        ca = self.cash_at[slot]
        for k in range(tick - 1, tick - 8, -1):
            if k in ca:
                return ca[k]
        return None

    def cash_until(self, slot: int, tick: int) -> tuple[float, float] | None:
        """(cash, income) of ``slot`` in the latest frame before ``tick`` (whole-trace history; None before the
        slot's first frame)."""
        i = bisect.bisect_left(self.cash_ticks[slot], tick) - 1
        return self.cash_vals[slot][i] if i >= 0 else None


def _r2(x: float) -> float:
    return round(float(x), 2) if math.isfinite(float(x)) else 0.0


def _tee(frames: Iterable[Frame], scan: StateScan, send_cash: dict[tuple[int, int], tuple[float, float]]) -> Iterator[Frame]:
    """Feed ``scan`` and remember the sender's cash just before each new wave's arrival."""
    for fr in frames:
        s = fr.slot
        if s in (0, 1):
            known = scan.waves[s]
            new = [int(w["id"]) for w in fr.waves if int(w.get("sent", 1)) and int(w["id"]) not in known]
        else:
            new = []
        scan.feed(fr)
        for wid in new:
            cb = scan.cash_before(1 - s, fr.tick - 1)  # sender stamp = arrival - 1
            if cb is not None:
                send_cash[(s, wid)] = cb
        yield fr


# ------------------------------------------------------------------------------------------------------------------
def classify_kind(tr: Trace, mode: str, path: Path) -> str:
    m = tr.match or {}
    if int(m.get("spectating", 0) or 0):
        return "battles_tv"
    if mode == "Sandbox":
        return "sandbox"
    if mode == "Training":
        return "training"
    if int(m.get("online_flag", 0) or 0) or path.parent.name == "private":
        return "private"
    return "offline"


def round_of(starts: dict[int, int], tick: int) -> tuple[int, int]:
    """(round, ticks since its start) on a field with round starts ``starts`` (round 0 before round 1)."""
    rs = sorted(starts.items())
    ticks = [t for _, t in rs]
    i = bisect.bisect_right(ticks, tick) - 1
    if i < 0:
        return 0, tick - (ticks[0] if ticks else 0)
    return rs[i][0], tick - rs[i][1]


def _send_def(gd: "GameData", name: str) -> Any:
    sends = gd.sends if isinstance(gd.sends, dict) else {s.name: s for s in gd.sends}
    return sends.get(name)


def _upgrade_name(gd: "GameData", tower: str, path: int, tier: int) -> str:
    td = gd.towers.get(tower)
    try:
        return str(td.upgrade_names[path][tier - 1]) if td is not None else ""
    except (IndexError, TypeError):
        return ""


_SACRIFICE_NOTE = re.compile(r"tick (\d+): tower \d+ on field (\d) sacrificed")


def _decisions(ctx: TraceContext, actions: Sequence[I.TimedAction], scan: StateScan,
               notes: Sequence[str] = ()) -> tuple[list[dict[str, Any]], dict]:
    """Player decisions in trace ticks with tower ordinals resolved to types / tiers, each with the actor's
    ``cash_before`` / ``income_before`` (latest frame before the action's tick; a mirror's cash is the network copy);
    per-round counts of the high-volume inputs. A ``SellTower`` the deriver noted as a Temple sacrifice gets
    ``sacrificed: true``."""
    gd = ctx.gd
    sacrificed = {(int(m.group(1)), int(m.group(2))) for n in notes for m in [_SACRIFICE_NOTE.match(n)] if m}
    placed: list[list[dict[str, Any]]] = [[], []]
    out: list[dict[str, Any]] = []
    counts: list[dict[str, dict[str, int]]] = [{}, {}]
    for ta in actions:
        a = ta.action
        typ = type(a).__name__
        p = int(ta.player)
        if p not in (0, 1):
            continue
        t = int(ta.tick) + ctx.offset
        r, dt = round_of(scan.round_start[p], t)
        if typ in COUNTED_TYPES:
            c = counts[p].setdefault(str(r), {})
            c[typ] = c.get(typ, 0) + 1
            continue
        if typ not in DECISION_TYPES:
            continue
        e: dict[str, Any] = {"tick": t, "p": p, "r": r, "dt": dt, "type": typ}
        cb = scan.cash_until(p, t)
        if cb is not None:
            e["cash_before"], e["income_before"] = _r2(cb[0]), _r2(cb[1])
        args ={f.name: getattr(a, f.name) for f in dataclasses.fields(a)}
        tid = args.pop("tower_id", None)
        if tid is not None:
            k = I.ref_ordinal(int(tid))
            e["tower"] = k
            if k is not None and 0 <= k < len(placed[p]):
                e["tower_type"] = placed[p][k]["type"]
        if typ == "PlaceTower":
            e["tower"] = len(placed[p])
            e["tower_type"] = a.tower
            e["x"], e["y"] = round(float(a.x), 2), round(float(a.y), 2)
            placed[p].append({"type": a.tower, "tiers": [0, 0]})
        elif typ == "UpgradeTower":
            k = e.get("tower")
            e["path"] = int(a.path)
            if k is not None and 0 <= k < len(placed[p]):
                tw = placed[p][k]
                tw["tiers"][a.path] += 1
                e["tier"] = tw["tiers"][a.path]
                e["tiers"] = list(tw["tiers"])
                e["upgrade"] = _upgrade_name(gd, tw["type"], a.path, e["tier"])
        elif typ == "SendBloons":
            e["bloonset"] = a.bloonset
            e["camo"], e["regen"] = bool(a.camo), bool(a.regrow)
            sd = _send_def(gd, a.bloonset)
            if sd is not None:
                e["bloon"], e["count"] = sd.bloon, int(sd.quantity)
                e["cost"], e["eco"] = float(sd.cost), float(sd.income_change)
        elif typ == "ActivatePower":
            e["power"] = a.power
            pd = gd.powers.get(a.power)
            e["category"] = pd.category if pd is not None else ""
            if a.x is not None:
                e["x"], e["y"] = round(float(a.x), 2), round(float(a.y), 2)
            if a.target_tower_id is not None:
                e["target_tower"] = I.ref_ordinal(int(a.target_tower_id))
            if ta.tracker_only:
                e["tracker_only"] = True
        elif typ == "SellTower":
            if (t, p) in sacrificed:
                e["sacrificed"] = True
        elif typ == "SetTargeting":
            e["mode"] = a.mode
        elif typ == "UseAbility":
            e["slot"] = a.slot
            if a.target_tower_id is not None:
                e["target_tower"] = I.ref_ordinal(int(a.target_tower_id))
        elif typ == "TowerCommand":
            e["command"] = a.command
            e["args"] = [x if not isinstance(x, float) else round(x, 2) for x in a.args]
        out.append(e)
    return out, {str(s): counts[s] for s in (0, 1)}


def _sends(ctx: TraceContext, scan: StateScan, send_cash: dict) -> list[dict[str, Any]]:
    """Every sent wave from the receivers' queues (independent of the deriver's SendBloons)."""
    from bloonsim.match.sends import is_moab_class

    gd = ctx.gd
    out = []
    for s in (0, 1):
        for wid, w in scan.waves[s].items():
            sender = 1 - s
            t = int(w["arrive"]) - 1
            r, dt = round_of(scan.round_start[sender], t)
            name = I._find_send(gd, w["bloon"], w["count"], w["interval"])
            sd = _send_def(gd, name)
            # [every-send] the definition's quantity: a wave first seen spawning shows a reduced count
            count = int(sd.quantity) if sd is not None else w["count"]
            cost = float(sd.cost) if sd is not None else None
            if cost is not None and not is_moab_class(gd, sd.bloon):
                if w["camo"]:
                    cost *= float(gd.rules.camo_cost_mod)
                if w["regen"]:
                    cost *= float(gd.rules.regen_cost_mod)
            e = {"tick": t, "p": sender, "r": r, "dt": dt, "bloonset": name, "bloon": w["bloon"],
                 "count": count, "interval": round(w["interval"], 4), "camo": w["camo"], "regen": w["regen"],
                 "cost": round(cost, 2) if cost is not None else None,
                 "eco": float(sd.income_change) if sd is not None else None,
                 "arrive": w["arrive"], "head": w["head"], "end": w["end"], "queue_pos": w["queue_pos"],
                 "wave_id": wid}
            cb = send_cash.get((s, wid))
            if cb is not None:
                e["cash_before"], e["income_before"] = _r2(cb[0]), _r2(cb[1])
            out.append(e)
    out.sort(key=lambda e: (e["tick"], e["p"], e["wave_id"]))
    return out


def _result(scan: StateScan) -> dict[str, Any]:
    final = [scan.last[s]["lives"] if scan.last[s] else None for s in (0, 1)]
    rnd = max((scan.last[s] or {}).get("round", 0) for s in (0, 1))
    dead = [s for s in (0, 1) if final[s] is not None and final[s] <= 0]
    winner = (1 - dead[0]) if len(dead) == 1 else None
    leader = None
    if None not in final and final[0] != final[1]:
        leader = 0 if final[0] > final[1] else 1
    return {"final_lives": final, "final_round": rnd, "winner": winner,
            "ended": "lives" if dead else "trace_end", "leader": leader}


def sends_attributed_of(ctx: TraceContext) -> bool:
    """[pwf] False when the match's sends cannot be told apart by sender: a recorded rule that sends to self
    (``Modes/PlayWithFire.mode``, ``BloonSpawnSendToSelf``: every wave also enters the sender's own field, so both
    fields' queues get it and the queue scan and the deriver credit it to both players). The record's ``sends`` and
    ``SendBloons`` are then kept as recorded but stay out of the send / rush / reaction tables
    (:func:`bloonsim.trace.dataset_tables.sends_attributed`)."""
    from bloonsim.trace.dataset_tables import rules_attribute_sends

    rules = getattr(ctx.gd, "rules", None)
    return rules_attribute_sends(ctx.rules) and not bool(getattr(rules, "bloon_spawn_send_to_self", False))


def lottery_of(towers: Sequence[str], lottery_tower: bool) -> str | None:
    """The lottery tower of a loadout: the 4th tower when the match used the lobby's random-roll slot."""
    return str(towers[3]) if lottery_tower and len(towers) > 3 else None


def extract(path: str | Path, ctx: TraceContext | None = None,
            entries: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(match record, timed-inputs JSON) for one trace. One pass over the frames feeds both the deriver and the
    state scan. ``entries``: the auto-recorder's attributions (:func:`session_entries`; default: those of the
    trace's own traces root); the player names come from the trace's ``players`` record."""
    path = Path(path)
    ctx = ctx or open_context(path)
    tr = ctx.trace
    if entries is None:
        entries = session_entries(traces_root_of(path))
    names = tr.player_names()
    names = [n or None for n in names] if names is not None else None
    slots, attribution = attribute_slots(entries.get(path.stem), names)
    lottery = bool(getattr(ctx.config, "lottery_tower", False))
    scan = StateScan(lambda: Names.of_trace(tr))
    send_cash: dict[tuple[int, int], tuple[float, float]] = {}
    actions, dnotes = derive(ctx, _tee(tr.frames(), scan, send_cash))
    inputs_json = I.to_json(actions, I.REF_ORDINAL, dnotes)
    decisions, counts = _decisions(ctx, actions, scan, dnotes)
    sends = _sends(ctx, scan, send_cash)
    rounds = sorted(set(scan.round_start[0]) | set(scan.round_start[1]))
    hdr = tr.header
    m = tr.match or {}
    players = []
    for s in (0, 1):
        su = tr.setup(s) or {}
        a = slots.get(s, {})
        players.append({"slot": s, "side": ctx.sides[s], "towers": list(ctx.towers[s]),
                        "powers": list(su.get("powers", ctx.powers[s])),
                        "powers_sim": list(ctx.powers[s]),
                        "lottery": lottery_of(ctx.towers[s], lottery),
                        "name": names[s] if names is not None and len(names) > s else None,
                        "rank": a.get("rank"), "rank_date": a.get("date"), "rank_board": a.get("board")})
    rec: dict[str, Any] = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "extractor_version": EXTRACTOR_VERSION,
        "match_id": path.stem,
        "kind": classify_kind(tr, ctx.mode, path),
        "map": ctx.map_name, "sides": list(ctx.sides), "mode": ctx.mode, "ruleset": ctx.ruleset,
        "rules": ctx.rules,
        "sends_attributed": sends_attributed_of(ctx),
        "spectating": bool(int(m.get("spectating", 0) or 0)), "local_slot": m.get("local_slot"),
        "recorded_every": scan.every,
        "tick_offset": ctx.offset, "ticks": [scan.first_tick, scan.last_tick],
        "lottery_tower": lottery,
        "players": players,
        "room": tr.room(),  # [v8] the arena room {name, crc, icon}; None before recorder v8
        "attribution": attribution,
        "rounds": [{"round": r, "start": [scan.round_start[0].get(r), scan.round_start[1].get(r)]} for r in rounds],
        "series": {str(s): scan.series[s] for s in (0, 1)},
        "round_state": {str(s): {str(r): v for r, v in sorted(scan.round_state[s].items())} for s in (0, 1)},
        "lives": {str(s): scan.lives[s] for s in (0, 1)},
        "actions": decisions,
        "sends": sends,
        "counts": counts,
        "result": _result(scan),
        "derive_notes": dnotes,
        "source": {"trace": path.name, "dir": path.parent.name, "size": path.stat().st_size,
                   "format_version": int(hdr.get("version", 1)), "game": hdr.get("game"), "uuid": hdr.get("uuid"),
                   "unix_time": hdr.get("unix_time")},
    }
    rec["fingerprint"] = {"inputs_sha256": sha256_json(inputs_json), "actions_sha256": sha256_json(decisions),
                          "sends_sha256": sha256_json(sends)}
    return rec, inputs_json


# ------------------------------------------------------------------------------------------------------------------
# storage
def load_matches(ds: Path) -> list[dict[str, Any]]:
    f = Path(ds) / MATCHES
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def load_manifest(ds: Path) -> dict[str, Any]:
    f = Path(ds) / MANIFEST
    if not f.is_file():
        return {"schema": SCHEMA + "-manifest", "schema_version": SCHEMA_VERSION, "matches": {}}
    return json.loads(f.read_text(encoding="utf-8"))


def load_inputs(ds: Path, match_id: str) -> tuple[list[I.TimedAction], str]:
    return I.load(Path(ds) / INPUTS_DIR / f"{match_id}.json")


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def store(ds: Path, rec: dict[str, Any], inputs_json: dict[str, Any], source: Path) -> dict[str, Any]:
    """Insert or replace ``rec`` (by match_id) in ``ds``; write its inputs file and manifest entry."""
    ds = Path(ds)
    (ds / INPUTS_DIR).mkdir(parents=True, exist_ok=True)
    mid = rec["match_id"]
    _write_atomic(ds / INPUTS_DIR / f"{mid}.json", json.dumps(inputs_json, separators=(",", ":")))
    recs = {r["match_id"]: r for r in load_matches(ds)}
    recs[mid] = rec
    _write_atomic(ds / MATCHES, "".join(canonical_json(recs[k]) + "\n" for k in sorted(recs)))
    man = load_manifest(ds)
    man["schema"], man["schema_version"] = SCHEMA + "-manifest", SCHEMA_VERSION
    man["extractor_version"] = EXTRACTOR_VERSION
    man.setdefault("matches", {})[mid] = {
        "source": str(source), "source_sha256": sha256_file(source), "source_size": source.stat().st_size,
        "format_version": rec["source"].get("format_version"), "game": rec["source"].get("game"),
        "extractor_version": EXTRACTOR_VERSION, "record_sha256": sha256_json(rec),
        "inputs_sha256": rec["fingerprint"]["inputs_sha256"], "kind": rec["kind"], "map": rec["map"],
        "mode": rec["mode"], "ruleset": rec["ruleset"], "final_round": rec["result"]["final_round"],
        "ranks": [pl.get("rank") for pl in rec.get("players", [])],
        "attribution": (rec.get("attribution") or {}).get("status"),
        "attribution_entry_sha256": (rec.get("attribution") or {}).get("entry_sha256"),
    }
    _write_atomic(ds / MANIFEST, json.dumps(man, indent=1, sort_keys=True))
    return man["matches"][mid]


def ingest(trace: str | Path, ds: str | Path, entries: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Extract one trace and store it in the dataset ``ds``. Returns the record. ``entries`` as :func:`extract`."""
    trace = Path(trace).resolve()
    rec, inputs_json = extract(trace, entries=entries)
    store(Path(ds), rec, inputs_json, trace)
    return rec


# ------------------------------------------------------------------------------------------------------------------
# validation
def independent_counts(rec: dict[str, Any]) -> dict[str, Any]:
    """Cross-checks between the deriver's decisions and the independent state scan: SendBloons per sender vs sent
    waves seen in the receiver's queue (bloonset by bloonset)."""
    out: dict[str, Any] = {}
    for p in (0, 1):
        da = sorted((a["tick"], a.get("bloonset"), a.get("camo"), a.get("regen"))
                    for a in rec["actions"] if a["type"] == "SendBloons" and a["p"] == p)
        sc = sorted((s["tick"], s["bloonset"], s["camo"], s["regen"]) for s in rec["sends"] if s["p"] == p)
        out[str(p)] = {"derived_sends": len(da), "queue_sends": len(sc), "identical": da == sc}
    return out


#: fields a mirror's replay does not compare by default: a mirror's cash is a lagging network copy (RUNBOOK §4
#: "Cash"; the same flags as tests/trace_real/test_battles_tv_speed_bananza.py)
VALIDATE_IGNORE = ("player.cash", "player.income")


def _sim_summary(r: "DiffReport") -> dict[str, Any]:
    return {"diverged": r.diverged, "tick": r.tick if r.diverged else None, "last_tick": r.last_tick,
            "frames": r.frames_compared, "rejected": len(r.rejected),
            "first": [str(d) for d in (r.differences or [])[:3]] if r.diverged else []}


def validate(rec: dict[str, Any], ds: Path, trace: Path, *, max_ticks: int | None = None,
             rederive: bool = True, sim: bool = True, ignore: Sequence[str] = VALIDATE_IGNORE) -> dict[str, Any]:
    """Check one stored match against its trace.

    * ``integrity``: the stored inputs file hashes to the record's fingerprint;
    * ``rederive``: a fresh extraction gives the same inputs / decisions / sends fingerprints (determinism, and the
      record still matches the trace and the current deriver);
    * ``sends``: the deriver's SendBloons equal the sent waves seen in the receivers' queues;
    * ``sim``: the stored inputs replayed through the simulator (spectator mode for a spectating trace) reach the
      same first divergent tick as the freshly derived inputs (both clean up to ``max_ticks`` on the traces that
      match the sim end to end).
    """
    ds = Path(ds)
    rep: dict[str, Any] = {"match_id": rec["match_id"]}
    stored = json.loads((ds / INPUTS_DIR / f"{rec['match_id']}.json").read_text(encoding="utf-8"))
    rep["integrity"] = sha256_json(stored) == rec["fingerprint"]["inputs_sha256"]
    rep["sends"] = independent_counts(rec)
    ctx = open_context(trace)
    if rederive:
        rec2, inp2 = extract(trace, ctx)
        rep["rederive"] = {k: rec2["fingerprint"][k] == rec["fingerprint"][k] for k in rec["fingerprint"]}
        fresh = I.from_json(inp2)[0]
    else:
        fresh = None
    if sim:
        acts, _ = I.from_json(stored)
        rep["sim_stored"] = _sim_summary(replay(ctx, acts, max_ticks=max_ticks, ignore=ignore))
        if fresh is not None:
            rep["sim_fresh"] = _sim_summary(replay(ctx, fresh, max_ticks=max_ticks, ignore=ignore))
            rep["sim_same"] = rep["sim_stored"] == rep["sim_fresh"]
    rep["ok"] = bool(rep["integrity"] and all(v["identical"] for v in rep["sends"].values())
                     and all(rep.get("rederive", {}).values())
                     and rep.get("sim_same", True))
    return rep
