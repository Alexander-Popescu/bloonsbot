"""Parse a captured Battles TV replay dump into match metadata, decoded per-client message streams and timing.

Entry points: :func:`load_replay` (file + optional ``.meta.json`` sidecar written by ``tools/replay/capture.py``)
and :func:`parse_replay` (bytes). Sim actions come from :mod:`bloonsim.replay.mapping` and are attached as
``ParsedReplay.actions``.

Timing (REPLAY_FORMAT.md §4):

* ``time``: the f64 seconds stored per message (recording clock of the relay; one clock for both clients).
* ``t_rel``: ``time - start_offset``. ``start_offset`` is what ``DigestReplay`` computes (@0x1000efb19): per client
  the time of the last message received before that client was "ready" (events 1, 41, 8 and 57 seen), then the max
  over both clients. The spectator releases a queued message once ``t_rel <= spectate clock``
  (``CSpectateClient::Process`` @0x1000eee13).
* ``game_time``: the sender's own match clock (``CGameProfile+0x28``) estimated from that client's ``GT`` net ticks:
  ``game_time = time - (gt.time - gt.game_time)`` with the latest GT at or before the message (the first GT for
  messages before it). Without GTs, ``game_time = t_rel``.
* ``tick``: ``floor(game_time / DT)``, the sim tick (1/60 s steps of the sender's match clock).
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from bloonsim.replay import format as F

if TYPE_CHECKING:
    from bloonsim.match.actions import Action, StampedAction
    from bloonsim.replay.mapping import ReplayAction

TICK_BASES = ("net_tick", "spectate")


@dataclass(slots=True)
class DecodedMessage:
    index: int
    time: float
    client: int
    tag: str
    kind: str  # "event" | "net_tick" | "defeated" | "other" | "invalid"
    event: F.GameEvent | None = None
    net_tick: F.NetTick | None = None  # with carried-forward values filled in
    defeated: tuple[int, int] | None = None  # (reason, flag) of a PD message
    error: str | None = None
    wrapped: bool = False  # came out of an RPLYD wrapper
    t_rel: float = 0.0
    game_time: float = 0.0
    tick: int = 0

    @property
    def event_type(self) -> int | None:
        if self.kind == "event" and self.event is not None:
            return self.event.type
        if self.kind == "net_tick":
            return int(F.EventType.GameNetTick)
        if self.kind == "defeated" and self.defeated is not None:
            return int(F.DEFEATED_REASON_EVENT.get(self.defeated[0], F.EventType.OpponentDied))
        return None


@dataclass(slots=True)
class PlayerInfo:
    client: int
    name: str | None = None
    towers: list[str] = field(default_factory=list)  # loadout (event 60)
    powers: list[str] = field(default_factory=list)
    info_strings: list[str] = field(default_factory=list)  # SSendingPlayerInfo strings (positional)
    ready_time: float | None = None
    final_lives: int | None = None
    final_round: int | None = None
    lost: bool = False
    end_event: str | None = None


@dataclass(slots=True)
class MatchMetadata:
    match_id: str | None
    map: str | None
    players: list[PlayerInfo]
    header: str
    header_u32: int
    message_count: int
    start_offset: float
    duration: float  # last message t_rel
    winner: int | None  # client index
    end_reason: str | None
    rounds_reached: int | None
    tick_base: str
    sha256: str
    source: dict[str, Any] = field(default_factory=dict)  # sidecar content (capture method, timestamps, ...)
    #: [end-tick] the tick of the message that ended the match (the deciding PD, else the loser's first game-end
    #: event: death, surrender, disconnect); None when the dump holds neither
    end_tick: int | None = None

    def to_json(self) -> dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__slots__ if k != "players"}  # type: ignore[attr-defined]
        d["players"] = [{k: getattr(p, k) for k in p.__slots__} for p in self.players]  # type: ignore[attr-defined]
        return d


@dataclass(slots=True)
class ParsedReplay:
    metadata: MatchMetadata
    messages: list[DecodedMessage]
    actions: list["ReplayAction"] = field(default_factory=list)
    #: [sub-ids] events ``replay.mapping.map_actions`` left out or rewrote, by key (engine echoes, sentry refs)
    mapping_counts: dict[str, int] = field(default_factory=dict)

    # ---- the interface consumed by the game-vs-sim diff tool ----

    def action_tuples(self) -> list[tuple[int, int, "Action"]]:
        """``[(tick, player, action)]`` sorted by (tick, player, message order)."""
        return [(a.tick, a.player, a.action) for a in self.actions]

    def per_player(self) -> dict[int, list["ReplayAction"]]:
        out: dict[int, list[ReplayAction]] = {0: [], 1: []}
        for a in self.actions:
            out.setdefault(a.player, []).append(a)
        return out

    def stamped_actions(self) -> list["StampedAction"]:
        """``bloonsim.match.actions.StampedAction`` list (seq = order within the replay). Tower ids inside the
        actions are the **game's** ids; remap with :func:`bloonsim.replay.mapping.remap_tower_ids`."""
        from bloonsim.match.actions import StampedAction

        return [StampedAction(a.tick, a.player, i, a.action) for i, a in enumerate(self.actions)]

    def events(self, *types: int, client: int | None = None) -> list[DecodedMessage]:
        want = {int(t) for t in types}
        return [m for m in self.messages if (client is None or m.client == client)
                and (not want or m.event_type in want)]

    def net_ticks(self, client: int) -> list[DecodedMessage]:
        return [m for m in self.messages if m.client == client and m.kind == "net_tick"]

    def lives_timeline(self, client: int) -> list[tuple[int, int]]:
        """(tick, lives) from event 9 (``OpponentSyncRetrieved``, sent by ``CGame::ApplyPlayerDamage``)."""
        return [(m.tick, int(m.event.fields["lives"])) for m in self.events(F.EventType.OpponentSyncRetrieved,
                                                                             client=client)
                if m.event is not None and m.event.ok]


# ---- decoding ----

def _decode_payload(payload: bytes, depth: int = 0) -> tuple[str, str, Any, bool]:
    """-> (tag, kind, decoded, wrapped). ``decoded`` is GameEvent | NetTick-ish tuple | (reason, flag) | error."""
    try:
        tag, r = F.message_tag(payload)
    except F.ReplayFormatError as e:
        return "", "invalid", str(e), False
    try:
        if tag == "GE":
            return tag, "event", F.decode_event(r.lbytes()), False
        if tag == "GT":
            return tag, "net_tick", F.decode_net_tick(r), False
        if tag == "PD":
            return tag, "defeated", (r.u8(), r.u8()), False
        if tag == "RPLYD" and depth == 0:
            # CReplayedMessage::Deserialize @0x1000607ae: f32 time, u32 client, u32 n, n bytes (inner message)
            r.f32()
            r.u32()
            inner = r.lbytes()
            t2, k2, d2, _ = _decode_payload(inner, depth + 1)
            return t2, k2, d2, True
    except F.ReplayFormatError as e:
        return tag, "invalid", str(e), False
    return tag, "other", None, False


def decode_messages(container: F.Container) -> list[DecodedMessage]:
    out: list[DecodedMessage] = []
    last_gt: dict[int, F.NetTick] = {}
    for m in container.messages:
        tag, kind, dec, wrapped = _decode_payload(m.payload)
        dm = DecodedMessage(m.index, m.time, m.client, tag, kind, wrapped=wrapped)
        if kind == "event":
            dm.event = dec
        elif kind == "net_tick":
            nt: F.NetTick = dec
            prev = last_gt.get(m.client)
            if prev is not None:  # Deserialize(msg, prev): absent fields keep the previous values
                for name in ("ping_ms", "process_multiplier", "round", "cash", "income"):
                    if getattr(nt, name) is None:
                        setattr(nt, name, getattr(prev, name))
            last_gt[m.client] = nt
            dm.net_tick = nt
        elif kind == "defeated":
            dm.defeated = dec
        elif kind == "invalid":
            dm.error = dec
        out.append(dm)
    return out


def _ready_times(msgs: list[DecodedMessage]) -> dict[int, float]:
    """Emulates ReceiveMessage/DigestReplay: +0x90 = time of each message received while not ready."""
    flags: dict[int, set[int]] = {0: set(), 1: set()}
    ready_time: dict[int, float] = {}
    need = {int(t) for t in F.READY_EVENTS}
    for m in msgs:
        if m.client not in (0, 1):
            continue
        if need <= flags[m.client]:
            continue
        ready_time[m.client] = m.time
        et = m.event_type
        if et is not None and et in need:
            flags[m.client].add(et)
    return ready_time


#: [clock-stall] A step of at least this many seconds in a client's ``relay - game`` offset between two consecutive GTs
#: means its game clock stood still in between (loading / sync pause: the relay time ran on, the game time did not).
#: Normal jitter between consecutive GTs is a few hundredths of a second. Evidence: DUEFYPH host GTs (relay, game)
#: (102.577, 5.767) (103.514, 5.767) (103.893, 5.767) (105.914, 6.133): the round-1 HostStartingARound at relay
#: 105.763 was stamped 7.636 s (tick 458) on the stalled offset, past the next GT's own 6.133 s; the field clears
#: (host 1103, guest 1096) put the round-1 start near tick 360, as in every other record (355-364).
CLOCK_STALL_S: float = 0.25


class GameClocks:
    """[clocks] Each client's game clock read from its own GT net ticks: ``series[c]`` = [(relay time, GT game_time)]
    (only finite game times). :meth:`game_time` maps a relay time onto client c's clock with the latest GT at or before
    it (the first GT for earlier times): ``time - (gt.time - gt.game_time)``. :func:`_assign_times` stamps every
    message on its SENDER's clock with it; the extractor also reads a cross-field message's relay time on the
    RECEIVER's clock (``replay.record`` [recv-tick]): the two clocks differ by up to ~18 ticks at one relay time.

    [clock-stall] Between two GTs whose offsets step by :data:`CLOCK_STALL_S` or more the clock stood still for part
    of the gap. A time there whose reading on the earlier GT lies past the later GT's own game time (impossible: the
    message came after the clock resumed) is read as ``max(gt.game_time, time - next.offset)`` (resumed and ran at the
    relay rate up to the next GT). Every other time, a stable clock included, is read as before (a message that may
    precede the pause keeps the earlier GT's reading)."""

    def __init__(self, msgs: Iterable[DecodedMessage]) -> None:
        self.series: dict[int, list[tuple[float, float]]] = {0: [], 1: []}
        for m in msgs:
            if m.kind == "net_tick" and m.net_tick is not None and m.client in self.series \
                    and F.float_ok(m.net_tick.game_time):
                self.series[m.client].append((m.time, m.net_tick.game_time))
        self.keys = {c: [t for t, _ in v] for c, v in self.series.items()}

    def game_time(self, client: int, time: float) -> float | None:
        """``time`` (relay seconds) on client ``client``'s game clock; None when that client has no GT."""
        series = self.series.get(client)
        if not series:
            return None
        i = bisect.bisect_right(self.keys[client], time) - 1
        t0, g0 = series[max(i, 0)]
        g = time - (t0 - g0)
        if 0 <= i < len(series) - 1:
            t1, g1 = series[i + 1]
            # [clock-stall] stood still between GT i and GT i + 1 and the stalled offset reads past GT i + 1's own
            # game time (impossible): the message came after the clock resumed
            if (t1 - g1) - (t0 - g0) >= CLOCK_STALL_S and g > g1:
                return max(g0, time - (t1 - g1))
        return g

    def tick(self, client: int, time: float) -> int | None:
        """:meth:`game_time` as a sim tick (:func:`time_to_tick`); None without a GT of ``client``."""
        g = self.game_time(client, time)
        return None if g is None else time_to_tick(g)


def _assign_times(msgs: list[DecodedMessage], start: float, tick_base: str) -> None:
    clocks = GameClocks(msgs)
    for m in msgs:
        m.t_rel = m.time - start
        g = clocks.game_time(m.client, m.time) if tick_base == "net_tick" else None
        m.game_time = m.t_rel if g is None else g
        m.tick = time_to_tick(m.game_time)


def time_to_tick(game_time: float) -> int:
    """``floor(game_time / DT)`` with 1e-4 tick of slack (DT is the f32 0.016666668 > 1/60)."""
    return max(0, int(math.floor(game_time / F.DT + 1e-4)))


def _metadata(msgs: list[DecodedMessage], container: F.Container, start: float, ready: dict[int, float],
              tick_base: str, sha: str, sidecar: dict[str, Any]) -> MatchMetadata:
    players = [PlayerInfo(0, ready_time=ready.get(0)), PlayerInfo(1, ready_time=ready.get(1))]
    map_name = None
    end_reason = None
    loser: int | None = None
    rounds = None
    pds: list[DecodedMessage] = []
    ge_msg: DecodedMessage | None = None  # [end-tick] the first game-end event
    for m in msgs:
        if m.client not in (0, 1):
            continue
        p = players[m.client]
        et = m.event_type
        ev = m.event
        if m.kind == "net_tick" and m.net_tick is not None and m.net_tick.round is not None:
            p.final_round = m.net_tick.round
            rounds = max(rounds or 0, m.net_tick.round)
        if ev is None or not ev.ok:
            if m.kind == "defeated" and m.defeated is not None:
                pds.append(m)
            continue
        f = ev.fields
        if et == F.EventType.ChangeMap and f.get("map"):
            map_name = f["map"]
        elif et == F.EventType.OpponentDeclaredLoadout:
            p.towers, p.powers = list(f.get("towers", [])), list(f.get("powers", []))
        elif et == F.EventType.SendingPlayerInfo:
            p.info_strings = list(f.get("strings", []))
            if p.info_strings and p.name is None:
                p.name = p.info_strings[0] or None
        elif et == F.EventType.OpponentSyncRetrieved:
            p.final_lives = int(f["lives"])
        if et in F.GAME_END_EVENTS and loser is None:
            loser, end_reason = m.client, F.EventType(et).name
            p.lost, p.end_event = True, end_reason
            ge_msg = m
    # [pd-winner] the relay's verdict: a PD message goes to both client streams at the same time (reason, flag),
    # flag 1 on the winner's copy, 0 on the loser's (16 dumps of 2026-10-29: in every death the flag-0 client's lives
    # reach 0). The first PD with a known reason decides; reason 4 (sent after a disconnect, the last messages of a
    # dump that ended without a death or a surrender) only when no other PD exists. It overrides a GE end event.
    pd = next((m for m in pds if m.defeated[0] in F.DEFEATED_REASON_EVENT), pds[0] if pds else None)
    if pd is not None:
        reason, flag = pd.defeated
        for q in players:
            q.lost, q.end_event = False, None
        loser = pd.client if not flag else 1 - pd.client
        end_reason = (F.DEFEATED_REASON_EVENT[reason].name if reason in F.DEFEATED_REASON_EVENT
                      else F.DEFEATED_OTHER_NAME.get(reason, f"PD reason {reason}"))
        players[loser].lost, players[loser].end_event = True, end_reason
    if loser is None:
        for p in players:  # lives reached 0 without an end message in the dump
            if p.final_lives is not None and p.final_lives <= 0:
                loser, end_reason = p.client, "lives<=0"
                p.lost, p.end_event = True, end_reason
                break
    side_players = sidecar.get("players") or []
    for p, sp in zip(players, side_players):
        if isinstance(sp, dict) and sp.get("name") and not p.name:
            p.name = sp["name"]
    # [end-tick] the earliest of the deciding PD and the first game-end event (DUEKWGM: the opponent surrenders before
    # round 1's first payout; the field stops there although both clients send GTs for another 110 ticks)
    ends = [int(x.tick) for x in (pd, ge_msg) if x is not None and getattr(x, "tick", None) is not None]
    return MatchMetadata(
        match_id=sidecar.get("match_id"), map=map_name or sidecar.get("map"), players=players,
        header=container.header, header_u32=container.header_u32, message_count=len(msgs), start_offset=start,
        duration=max((m.t_rel for m in msgs), default=0.0), winner=None if loser is None else 1 - loser,
        end_reason=end_reason, rounds_reached=rounds, tick_base=tick_base, sha256=sha, source=dict(sidecar),
        end_tick=min(ends) if ends else None)


def maybe_decompress(data: bytes) -> bytes:
    """Cached HTTP bodies are normally stored decoded; accept gzip/zlib-wrapped dumps too."""
    if data[:2] == b"\x1f\x8b" or data[:1] == b"\x78":
        for wbits in (47, 15, -15):
            try:
                return zlib.decompress(data, wbits)
            except zlib.error:
                pass
    return data


def parse_replay(data: bytes, *, sidecar: dict[str, Any] | None = None, tick_base: str = "net_tick",
                 with_actions: bool = True) -> ParsedReplay:
    if tick_base not in TICK_BASES:
        raise ValueError(f"tick_base must be one of {TICK_BASES}")
    data = maybe_decompress(data)
    container = F.read_container(data)
    msgs = decode_messages(container)
    ready = _ready_times(msgs)
    start = max(ready.values()) if ready else (msgs[0].time if msgs else 0.0)
    _assign_times(msgs, start, tick_base)
    meta = _metadata(msgs, container, start, ready, tick_base, hashlib.sha256(data).hexdigest(), sidecar or {})
    rep = ParsedReplay(meta, msgs)
    if with_actions:
        from bloonsim.replay.mapping import map_actions

        rep.actions = map_actions(msgs, rep.mapping_counts)
    return rep


def sidecar_path(path: Path) -> Path:
    return path.with_name(path.name + ".meta.json")


def load_replay(path: str | Path, *, tick_base: str = "net_tick", with_actions: bool = True) -> ParsedReplay:
    path = Path(path)
    sc = sidecar_path(path)
    sidecar = json.loads(sc.read_text(encoding="utf-8")) if sc.is_file() else {}
    return parse_replay(path.read_bytes(), sidecar=sidecar, tick_base=tick_base, with_actions=with_actions)


def looks_like_replay(data: bytes, *, min_messages: int = 1) -> bool:
    """Cheap structural check used by the cache scanner (container parses and most payloads carry known tags)."""
    try:
        c = F.read_container(maybe_decompress(data))
    except F.ReplayFormatError:
        return False
    if len(c.messages) < min_messages or c.trailing > 16:
        return False
    if any(m.client > 1 for m in c.messages):
        return False
    sample = c.messages[:50]
    good = 0
    for m in sample:
        try:
            tag, _ = F.message_tag(m.payload)
        except F.ReplayFormatError:
            continue
        good += tag in F.KNOWN_TAGS
    return good >= max(1, int(0.8 * len(sample)))


def iter_dumps(root: str | Path) -> Iterable[Path]:
    """Replay dump files under ``root`` (``*.btdbreplay``)."""
    yield from sorted(Path(root).glob("*.btdbreplay"))
