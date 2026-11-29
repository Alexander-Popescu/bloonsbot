"""What the client's memory gives: the live snapshot, its fields, sources, cadences, latencies, and the gaps.  [IO]

The reader is the read-only recorder dylib (``tools/trace/recorder.cpp``, format ``bloonsim/trace/format.py``). Once
per fixed tick (1/60 s) and per slot, right after ``CGame::Process(slot)`` and the slot controller's
``FixedProcess``, it snapshots that slot's ``CGame``: a *frame* = "end of tick n of slot s" = the engine state after
``Match.step`` with ``state.tick == n - offset + 1``. A :class:`LiveSnapshot` is the pair of frames (slot 0 and slot
1) of one tick, decoded by :class:`bloonsim.trace.reader.FrameAssembler` into plain dicts keyed by the record schema.

Two kinds of slot in a live match (ES §1.3):

* the **local** slot (``match.local_slot``, simulation type 0): the client's own authoritative field and
  ``CGameProfile``. Everything is exact and current (latency = the reader's delivery delay only);
* the **mirror** slot (type 1): the client's copy of the opponent's field, driven by the opponent's network
  commands (events 15-30, 32/33/49/51) one network latency after the opponent issued them; cash and income are
  overwritten from the opponent's ``CGameNetTickMessage`` every 2.0 s (the mirror also runs its own income timer in
  between); lives come from network event 9 (sent on each change). A Battles TV spectator has two mirrors.

:data:`FIELD_TABLE` lists every field the importer reads, with its record, source, cadence and latency.
:data:`RECORDER_GAPS` lists what the importer / Observation would need but the recorder does not capture, with the
hook that would provide it (a spec for the user or a later agent: this module never changes the dylib) and its
status: recorder v6 (G3 ``live-recorder``) closed the low-latency channel, the wall-clock stamp, the net-tick arrival
and the round-ended flag (statically checked; the live test is the user's E8 session).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.trace.reader import Frame

#: sources
MEMORY = "memory"  # read from the client's own (authoritative) structures
MIRROR = "mirror"  # read from the opponent mirror, driven by the opponent's network commands
NETWORK = "network"  # a value the mirror holds only as of the last network message (2 s net tick, event 9)
DERIVED = "derived"  # computed by the importer from several snapshots (history) or from game data
GAP = "gap"  # not captured: default / approximation, see RECORDER_GAPS

#: cadences
PER_TICK = "per tick"
NET_TICK = "2.0 s (CGameNetTickMessage)"
ON_EVENT = "on network event"
ONCE = "once per match"


@dataclass(frozen=True, slots=True)
class FieldSource:
    """One field of the live state: where it is read (``record``: ``<record>.<field>`` of the trace schema), what it
    feeds in the engine state (``target``), its source / cadence / latency, and notes."""

    target: str
    record: str
    source: str
    cadence: str
    latency: str
    notes: str = ""


#: latency strings
L_READER = "reader delay only (ring: 0-2 ticks; file channel: chunk flush, about 0.5-1.5 s; see feed.py)"
L_MIRROR = "opponent's network latency + reader delay"
L_NET = "age of the last net tick (0-2 s; exact with v6 nettick records) + network latency + reader delay"

#: Every field the importer reads. "own" = the local slot, "mirror" = the opponent slot; a field marked for both
#: has the local source for the own slot and the mirror source for the opponent slot.
FIELD_TABLE: tuple[FieldSource, ...] = (
    # ---- match / setup
    FieldSource("config.map_name, map_sides", "setup.map, setup.side", MEMORY, ONCE, "-", "per slot"),
    FieldSource("config.mode, ruleset", "setup.game_mode, setup.rules", MEMORY, ONCE, "-",
                "rule files -> mode/ruleset (trace.setup.resolve_mode_ruleset)"),
    FieldSource("config.loadouts (towers, powers)", "setup.towers, setup.powers", MEMORY, ONCE, "-",
                "both slots: the opponent's loadout is in its CGame's packet"),
    FieldSource("slot roles", "match.local_slot, match.spectating, simtype0/1", MEMORY, ONCE, "-",
                "-1 = spectator (both mirrors)"),
    FieldSource("coordinates", "match.rect{0,1}_{a..d}", MEMORY, ONCE, "-",
                "screen -> side-local through the CMap rect (trace.diff.rect_xform), float rounding only"),
    # ---- tick / time
    FieldSource("ms.tick (engine numbering)", "frame.tick", DERIVED, PER_TICK, L_READER,
                "frame tick - offset + 1; offset from round-1 alignment (trace) or the own income timer (live)"),
    FieldSource("players[s].game_time", "frame.clock (CGameProfile+0x28)", MEMORY, PER_TICK, L_READER),
    # ---- player (CGameProfile + controller)
    FieldSource("players[own].cash, income", "player.cash, player.income", MEMORY, PER_TICK, L_READER,
                "encrypted doubles, decrypted by the recorder"),
    FieldSource("players[opp].cash, income (mirror state, the fork base)", "player.cash, player.income (mirror)",
                NETWORK, NET_TICK, L_NET, "the mirror's value = last net tick + the mirror's own income payouts since"),
    FieldSource("players[me].synced_opponent_cash, income (Observation opponent.cash / income, NET_SYNCED)",
                "v6: nettick.cash, income (the last record of the mirror); v1-v5: player.cash, income (mirror) in the "
                "frame of the last detected net tick", NETWORK, NET_TICK, L_NET,
                "the last net tick's raw values, as the engine's NET_SYNCED (the belief adds the payouts since; the "
                "mirror's own payouts are not in it); None before the first net tick; v6: exact (gate-compared), "
                "v1-v5: an invisible net tick keeps the older value"),
    FieldSource("opponent cash / income age (memobs.ObservationAges)",
                "nettick.slot, mirror_tick, source (v6); v1-v5: player.cash, income, net_income_timer (mirror)",
                NETWORK, NET_TICK, L_READER,
                "v6: one record per CGameNetTickMessage (HandleGameNetTick hook, source 0): age exact "
                "(opponent_cash_exact); v1-v5: a mirror cash / income change no mirror payout explains (upper bound)"),
    FieldSource("belief latency_s (Importer.mirror_latency_s)", "nettick.ping, nettick.opp_game_time (v6)", DERIVED,
                NET_TICK, "-",
                "median of the last 8 pings (msg+0x64 / 1000), else our clock at arrival - the sender's clock "
                "(msg+0x58); None without records (the feed's value is used)"),
    FieldSource("players[s].income_multiplier", "player.income_mult", MEMORY, PER_TICK, L_READER),
    FieldSource("players[own].lives", "player.lives", MEMORY, PER_TICK, L_READER),
    FieldSource("players[opp].lives / synced_opponent_lives", "player.lives (mirror)", NETWORK, ON_EVENT, L_MIRROR,
                "network event 9 on every change"),
    FieldSource("players[own].income_timer", "player.income_timer (CPlayerGameController+0x10, f32)", MEMORY,
                PER_TICK, L_READER),
    FieldSource("players[opp].income_timer", "player.net_income_timer (CNetworkGameController+0x268, f64)", MIRROR,
                PER_TICK, L_MIRROR, "the mirror's own timer (double); rounded to f32"),
    FieldSource("players[s].global_power_lock", "player.global_cd", MEMORY, PER_TICK, L_READER,
                "0 on a mirror (never set there)"),
    FieldSource("players[s].powers[*].elapsed, uses", "power.key, power.elapsed, power.uses", MEMORY, PER_TICK,
                L_READER, "mirror: PowerUseTracker::Use on events 32/33/49/51 (latency)"),
    FieldSource("players[s].game_over / ms.result", "frame.over1, frame.over2, player.lives", DERIVED, PER_TICK,
                L_READER, "approximation: over flag or lives <= 0"),
    # ---- round
    FieldSource("ms.round.current, sides[s].round.round", "round.round (CRoundManager+0x28)", MEMORY, PER_TICK,
                L_READER),
    FieldSource("sides[s].round.active", "round.active (+0x40)", MEMORY, PER_TICK, L_READER),
    FieldSource("sides[s].round.spawn_window", "round.window (+0x3c)", MEMORY, PER_TICK, L_READER),
    FieldSource("sides[s].round.completed_at", "frame.round_end (v6, CGame+0xe17)", MEMORY, PER_TICK, L_READER,
                "exact (Observation.round_phase); v1-v5 traces: approximated from round.spawning and the natural "
                "bloons tracked (spawning done and no natural bloon left)"),
    FieldSource("ms.round.timers", "timer.threshold, timer.elapsed, timer.round (slot 0 frame)", MEMORY, PER_TICK,
                L_READER, "CGameScreen round-start timers; reason unknown ('recorded')"),
    FieldSource("ms.round.round_rng", "round.rf_rng (CRoundFactory MINSTD)", MEMORY, PER_TICK, L_READER),
    FieldSource("sides[s].round natural waves", "-", GAP, PER_TICK, "-",
                "natural wave runtimes are not recorded: rebuilt from the round file at the round's age"),
    # ---- sent queue (rm+0x48)
    FieldSource("sides[s].spawner.send_queue", "wave (queue 0): bloon_type, count, interval, timer, camo, regen, id",
                MEMORY, PER_TICK, L_READER,
                "own field: the opponent's sends as they arrive; mirror: our sends at purchase (one latency ahead)"),
    FieldSource("send bloonset", "wave.bloon_type + first-seen count + interval", DERIVED, ON_EVENT, "-",
                "identified on the send menu (trace.inputs._find_send)"),
    FieldSource("SEND_STARTED events (own_field_sends)", "wave queue deltas", DERIVED, PER_TICK, L_READER,
                "a wave becoming head; starts_tick from its timer state (importer.Importer)"),
    FieldSource("wave modifiers (Bloon Boost)", "wave.n_mods", GAP, PER_TICK, "-",
                "count only: IntervalMult / RemainingTime not recorded"),
    # ---- bloons
    FieldSource("sides[s].bloons (id, type, x, y, distance, health, max_health)",
                "bloon.id, type, x, y, distance, health, max_health", MEMORY, PER_TICK, L_READER,
                "mirror bloons are simulated locally from the sends: exact up to the send latency"),
    FieldSource("bloons.camo / regrow", "bloon.status_mask", MEMORY, PER_TICK, L_READER),
    FieldSource("bloons.popped", "bloon.flags[4]", MEMORY, PER_TICK, L_READER),
    FieldSource("bloons.route", "bloon.path_index + position", DERIVED, PER_TICK, L_READER,
                "recorder path index = order of first sight; resolved to the route by geometry"),
    FieldSource("bloons.statuses (other than camo / regen)", "status.type, duration, remaining, layers", GAP,
                PER_TICK, "-", "status parameters (slow factors, damage, owner) are not recorded: not imported"),
    FieldSource("bloons.sent / natural / spawned type / regrow timer", "-", GAP, PER_TICK, "-", ""),
    # ---- towers
    FieldSource("sides[s].towers (type, x, y, placement order)", "tower.type, x, y", MEMORY, PER_TICK, L_READER,
                "mirror: event 15 (latency)"),
    FieldSource("towers.upgrade_seq", "tower.ul0, tower.ul1", DERIVED, PER_TICK, L_READER,
                "tiers per path; the purchase order comes from the snapshot history (path 0 first when unknown)"),
    FieldSource("towers.total_spent", "tower.spent (u32)", MEMORY, PER_TICK, L_READER, "integer in the game"),
    FieldSource("towers.targeting", "tower.target_mode", MEMORY, PER_TICK, L_READER, "mirror: event 23"),
    FieldSource("towers.rng_state", "tower.rng", MEMORY, PER_TICK, L_READER),
    FieldSource("towers.aim_point / angle", "tower.manual_x/y, tower.angle (v3)", MEMORY, PER_TICK, L_READER),
    FieldSource("towers.weapons (phase, timer, target, ammo, shots)",
                "weapon.state, timer, target_id, ammo_left, shots", MEMORY, PER_TICK, L_READER),
    FieldSource("aircraft (v4)", "aircraft.*", MEMORY, PER_TICK, L_READER,
                "position / flight state of the sim-created aircraft are overwritten (v4 traces only)"),
    FieldSource("towers.modifiers (buffs), bank, store", "-", GAP, PER_TICK, "-",
                "re-derived by the engine from the placed towers (auras) on the next tick"),
    # ---- tasks
    FieldSource("sides[s].tasks (projectiles)", "task.* (projectiles)", GAP, PER_TICK, "-",
                "position / pierce / hits / target only: motion, damage and task parameters are not recorded"),
    FieldSource("collectables", "task (CCollectableTask) x, y, duration", DERIVED, PER_TICK, L_READER,
                "imported: value = the owner tower's expected money, expires_in from the first frame listing it"),
    # ---- not in memory at all
    FieldSource("opponent's commands in flight", "-", GAP, "-", "-",
                "by definition unknown to the client until they arrive"),
    FieldSource("action_results", "-", DERIVED, ON_EVENT, "-",
                "the live executor's own results (MemoryFeed.note_results), not memory"),
)


@dataclass(frozen=True, slots=True)
class RecorderGap:
    """A value the importer needs but the recorder does not capture (or did not before format v6), the hook that
    provides it, the workaround for traces without it, and the gap's ``status`` ("open..." or "closed by ...")."""

    name: str
    needed_for: str
    hook: str
    workaround: str
    status: str = "open"


#: status of the gaps recorder v6 closed (branch live-recorder: built and statically checked, never run on the client)
CLOSED_V6 = "closed by recorder v6, static checks; live test: G3 session E8"

RECORDER_GAPS: tuple[RecorderGap, ...] = (
    RecorderGap(
        "live online recording",
        "everything (the bot plays matchmaking)",
        "recorder.cpp classify(): a live online match (not spectating, CGameScreen+0x6c4 set, "
        "_g_bSkipGameConnection clear) puts the recorder DORMANT unless BTDB_TRACE_ALLOW_ONLINE=private, or "
        "=matchmaking in a dylib built with build.py --matchmaking-mode (mode file; launch_traced.py "
        "--allow-matchmaking + typed line; ring only, input allowed in the bot's own match; RUNBOOK §0).",
        "none: static checks and launcher tests only; the first online match validates it",
        "closed 2026-11-01 (branch live-armed, compiled out by default); live test: the first armed online match"),
    RecorderGap(
        "low-latency live channel",
        "Observation age (the decision layer's reaction delay)",
        "recorder.cpp ring_commit(): every commit_frame buffer also goes into the POSIX shared-memory ring /btdb_live "
        "(64 x 1 MiB slots, seq 2j+1 / 2j+2, crc32, write_seq last; G3 plan §4.1), read by live.ring.RingReader. "
        "The file channel (a zlib chunk every >= 1 s after a 500 ms wait: 0.5-1.5 s) stays the fallback.",
        "MemoryFeed reads the growing file incrementally (complete chunks only); FallbackReader switches to it on a "
        "ring gap",
        CLOSED_V6),
    RecorderGap(
        "wall-clock stamp per frame",
        "exact Observation age (t_capture_start of MemoryFeed)",
        "frame record v6: wall_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) taken right after the slot's "
        "FixedProcess returned (also in each ring slot header).",
        "v1-v5: MemoryFeed anchors the game clock to the best-delivered tick (a lower bound of the delivery delay)",
        CLOSED_V6),
    RecorderGap(
        "net-tick arrival",
        "age_ticks of the opponent's cash / income (NET_SYNCED); exact synced value; the mirror latency",
        "v6 'nettick' record, one per CGameNetTickMessage: the CGameScreen INetworkEventDelegate vtable entry "
        "(thunk of HandleGameNetTick @0x1004dc122) is hooked; after the handler: the slot, both tick counters, "
        "wall_ns, the mirror profile's cash / income, GS+0x112c, ping (msg+0x64 / 1000) and the sender's clock "
        "(msg+0x58). Importer._net_records: age exact, the synced value (Importer.net_synced: the record's cash / "
        "income), mirror_latency_s.",
        "v1-v5: the importer detects a net tick as a mirror cash/income change not explained by a mirror payout "
        "(an upper bound of the age); the synced value is the mirror's in that frame",
        CLOSED_V6),
    RecorderGap(
        "round-ended flag",
        "Observation.round_phase (ROUND vs BETWEEN), sides[s].round.completed_at",
        "frame record v6: round_end = CGame+0xe17 (set by HandleEvent(CRoundEndedEvent), cleared by "
        "HandleEvent(CRoundStartedEvent), tested by ProcessGame's round-end check). Importer._round_completion: "
        "exact.",
        "v1-v5: completed = round active, natural spawning done (round.spawning == 0) and no natural bloon left",
        CLOSED_V6),
    RecorderGap(
        "natural wave runtimes",
        "fork: natural spawns of the current round",
        "for each CBloonWave of the current CRound held by the CRoundManager (offset to be located with "
        "gen_layout.py, as RM_SENT was): count, interval, timer, like the sent 'wave' record with a new queue value.",
        "rebuilt from the round file at the round's age (exact while no spawn modifier is active)"),
    RecorderGap(
        "bloon natural / sent flag and regrow state",
        "fork: round completion (natural list), regrow target and timer",
        "bloon record: CBloon natural-list membership, spawned type (CRegenStatusEffect type), regrow timer.",
        "sent = spawned while a sent wave was head; regrow history and timer tracked from the spawn seen, a child's "
        "or a regrown bloon's from the nearest gone bloon on its path (Importer._bloons); none for a bloon first "
        "seen with neither"),
    RecorderGap(
        "status-effect parameters",
        "fork: slows, glue, stun, DoT on bloons",
        "status record: the effect's parameters (speed multiplier, damage per tick, owner tower id).",
        "statuses other than Camo / Regen are dropped in the fork (the Observation does not expose them)"),
    RecorderGap(
        "projectile state",
        "fork: projectiles in flight",
        "task record: direction / speed, damage, damage type, task-tree reference of CProjectile-derived tasks.",
        "projectiles are dropped in the fork (they matter for a few ticks after the fork)"),
    RecorderGap(
        "collectable value and expiry",
        "Observation collectables (value, expires_in)",
        "task record for CCollectableTask: value (+cash amount), lifetime and elapsed.",
        "imported now (value = the owner tower's expected money, expires_in from the first frame listing it)"),
    RecorderGap(
        "sent-wave modifiers",
        "fork / own_field_sends under a Bloon Boost",
        "wave record: each (IntervalMult, RemainingTime, id) of the wave's +0x38 modifier list.",
        "modifier count only; own_field_sends then lists first_tick -1 as the engine does"),
)


@dataclass(slots=True)
class LiveSnapshot:
    """One tick of the client: the frames of both slots (``frames[slot]``, decoded records) and when the reader
    delivered them (``t_read``: monotonic seconds; ``t_source``: when the data left the client, if known)."""

    tick: int
    frames: dict[int, "Frame"]
    t_read: float = math.nan
    t_source: float = math.nan
    seq: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def frame(self, slot: int) -> "Frame | None":
        return self.frames.get(slot)

    @property
    def complete(self) -> bool:
        return 0 in self.frames and 1 in self.frames


def table_markdown() -> str:
    """:data:`FIELD_TABLE` as a markdown table (docs/io/LIVE_MEMORY.md)."""
    rows = ["| engine target | record field | source | cadence | latency | notes |", "|---|---|---|---|---|---|"]
    for f in FIELD_TABLE:
        rows.append(f"| {f.target} | {f.record} | {f.source} | {f.cadence} | {f.latency} | {f.notes} |")
    return "\n".join(rows)
