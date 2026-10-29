"""Battles TV replay wire format (BTD Battles 1, Steam/macOS 6.24). Spec: ``docs/ground_truth/REPLAY_FORMAT.md``.

Three layers, all little-endian:

1. **Container** (the file the client downloads; ``CReplay+0x290`` bytes, read by
   ``Replays::CSpectateClient::DigestReplay`` @0x1000ef82a)::

       u32 header_len; char header[header_len]; u32 header_u32; u32 count
       count x { f64 time; u32 client; u32 len; u8 payload[len] }

2. **CNetworkMessage** payload: a sequence of parts written by ``CNetworkMessage::Add`` (strings: ``u32 len`` + bytes,
   @0x1000e2414; scalars: raw bytes, ``Add<T>``). The first part is a string tag: ``GE`` (game event), ``GT`` (net
   tick), ``PD`` (player defeated), ``RPLYD`` (wrapped replayed message), ...

3. **SNetworkEventData** (body of a ``GE`` message, read from a ``std::stringstream``): ``u32 type`` then the
   type-specific fields (``*::Deserialise(std::istream&)`` @0x100059fd0..0x10005c092). Strings inside a body are
   ``u32 len`` (<= 0xffff) + bytes (``SerialiseTypeHelper<string>::read`` @0x10006235a).

This module is pure decoding/encoding (no game data, no sim imports). ``Writer`` builds synthetic streams for tests.
"""

from __future__ import annotations

import enum
import math
import struct
from dataclasses import dataclass, field
from typing import Any

#: fixed simulation step (``CGameScreen+0x1120`` = 0.016666668f, ES §1.1)
DT = 0.016666668
TICKS_PER_SECOND = 60.0
#: centre of a player's side in side-local map px (240x320 side; positions on the wire are relative to it,
#: ``CNetworkGameController::HandleEvent(15)`` @0x10021c4ac adds the centre of the field rect ``+0x68..+0x74``)
FIELD_CENTRE = (120.0, 160.0)


class ReplayFormatError(ValueError):
    """The bytes do not follow the replay container / message format."""


class EventType(enum.IntEnum):
    """``eNetworkEventType`` (names from ``GetNetworkEventName`` @0x10005d681, jump table @0x10005da10)."""

    SendingPlayerInfo = 1
    OpponentDisconnected = 2
    OpponentSelectedTower = 3
    OpponentDeselectedTower = 4
    OpponentReadyStatus = 5
    ChangeGameMode = 6
    ChangeMap = 7
    OpponentLoaded = 8
    OpponentSyncRetrieved = 9  # carries the sender's lives (handler @0x10021d242 sets CGameProfile+0xbc)
    OpponentStillSyncing = 10
    OpponentResponseless = 11
    OpponentRequestsSync = 12
    HostStartingARound = 13
    OpponentRoundComplete = 14
    OpponentBuiltATower = 15
    OpponentSoldATower = 16
    OpponentUpgradedATower = 17
    OpponentSentBloonWave = 18
    OpponentRemovedBloonWave = 19
    OpponentLived = 20
    OpponentDied = 21
    OpponentSurrendered = 22
    OpponentTowerTargetModeChanged = 23
    OpponentFlightPathChanged = 24
    OpponentUsedAbility = 25
    OpponentTargetPositionChanged = 26
    OpponentMovementPositionChanged = 27
    OpponentPatrolPositionChanged = 28
    OpponentRedeploy = 29
    OpponentOverclock = 30
    OpponentCollectedCollectable = 31
    OpponentActivatedTowerBoost = 32
    OpponentActivatedBloonBoost = 33
    SkipMap = 34
    HostConfirmedOptions = 35
    HostCancelledOptions = 36
    SkipMapComplete = 37
    GameNetTick = 38  # not a GE body: the GT message (GetEventTypeForMessage @0x10005c341)
    SharedBonusTowerRollStart = 39
    SharedBonusTowerRollComplete = 40
    OpponentLobbyLoaded = 41
    DisconnectHostResume = 42
    OpponentDisconnectGone = 43
    ReconnectedMatch = 44
    OpponentRematchAccepted = 45
    OpponentRematchDeclined = 46
    PrivateMatchHostData = 47
    CannedChatMessage = 48
    OpponentActivatedTowerMegaBoost = 49
    OpponentSentCardBloonWave = 50
    OpponentPlayedAPower = 51
    OpponentTaxCollected = 52
    OpponentSelectedCards = 53
    SpectatorJoinResponse = 54
    RematchReady = 55
    OpponentCardsChanged = 56
    OpponentDeclaredMonkeyFarmers = 57
    OpponentDeclaredEmptyRegions = 58
    SpectatorStats = 59
    OpponentDeclaredLoadout = 60
    OpponentRoundLimitHit = 61
    OpponentSelectedPower = 62
    OpponentBloonLeaks = 63
    OpponentRoomCRC = 64
    OpponentTowerSwitchedHand = 65
    OpponentEcoData = 66


#: ``ReceiveMessage`` marks a client "game end received" for these (bitmask 0x80000600000 @0x1000ef6d4)
GAME_END_EVENTS = frozenset({EventType.OpponentDied, EventType.OpponentSurrendered, EventType.OpponentDisconnectGone})
#: a spectate client is "ready" after receiving all four (flags +0x80..+0x83, handlers @0x1000ee874.. 0x1000eea64)
READY_EVENTS = (EventType.SendingPlayerInfo, EventType.OpponentLobbyLoaded, EventType.OpponentLoaded,
                EventType.OpponentDeclaredMonkeyFarmers)
#: ``CPlayerDefeatedMessage`` reason -> event (table @0x100b0f470 = {21, 22, 22, 21})
DEFEATED_REASON_EVENT = {0: EventType.OpponentDied, 1: EventType.OpponentSurrendered,
                         2: EventType.OpponentSurrendered, 3: EventType.OpponentDied}
#: PD reasons outside that table (seen in the 2026-10-29 dumps: 4 after the DC / DCD disconnect messages)
DEFEATED_OTHER_NAME = {4: "Disconnected"}

# ---- name tables (CFlagStringConvertor categories) ----

#: tower types, category 0 of CTowerFactory's convertor (52 names, bit-flag mode: flag = 1 << index;
#: string list built in ``CTowerFactory::CTowerFactory`` @0x1000361b1..0x10003660e, LoadCategory @0x100036c30)
TOWER_TYPES: tuple[str, ...] = (
    "TestTower", "DartMonkey", "TackTower", "SniperMonkey", "BoomerangThrower", "NinjaMonkey", "BombTower",
    "IceTower", "GlueGunner", "MonkeyBuccaneer", "MonkeyAce", "SuperMonkey", "MonkeyApprentice", "MonkeyVillage",
    "BananaFarm", "MortarTower", "DartlingGun", "SpikeFactory", "HeliPilot", "MonkeyEngineer", "Bloonchipper",
    "MonkeySub", "CobraMonkey", "RoadSpikes", "ExplodingPineapple", "AcePlane", "AircraftCarrier", "PhoenixPlane",
    "SupplyDropPlane", "HeliPilotAircraft", "MonkeyEngineerSentry", "MonkeyEngineerSentryTier4", "Power",
    "MonkeyFarmer", "RoboFarmer", "TowerPower", "BloonPower", "TrackPower_RedHotSpikes", "TrackPower_BetterBundles",
    "TrackPower_EvenBetterBundles", "TrackPower_BestBundles", "TrackPower_SpikeStorm", "TrackPower_MonkeyGlue",
    "TrackPower_LotsOfGlue", "TrackPower_MonkeyAcid", "TrackPower_GlueStorm", "TrackPower_ExplodingMegaPineapples",
    "TrackPower_LightningBolts", "TrackPower_Juggerlanche", "TrackPower_Shield", "SabotagePower", "EconomyPower",
)
#: targeting modes, category 2 (11 names, bit flags; ES §0)
TARGET_MODES: tuple[str, ...] = ("First", "Last", "Close", "Strong", "AnyInRange", "Any", "ManualActive",
                                 "ManualPassive", "Arc", "None", "Submerged")
#: bloon sets, CBloonSetFactory category 0 (26 names, bit flags; @0x1000c1e10..0x1000c202e, LoadCategory @0x1000c2055)
BLOONSETS: tuple[str, ...] = (
    "<UnknownBloonSet>", "RedGroup1", "BlueSpaced1", "BlueGroup1", "PinkSpaced1", "GreenGroup1", "BlackSpaced1",
    "YellowGroup1", "WhiteSpaced1", "PinkGroup1", "LeadSpaced1", "WhiteGroup1", "ZebraSpaced1", "BlackGroup1",
    "RainbowSpaced1", "ZebraGroup1", "RainbowGroup1", "LeadGroup1", "CeramicSpaced1", "CeramicGroup1", "MOABSpaced1",
    "MOABGroup1", "BFBSpaced1", "BFBGroup1", "ZOMGSpaced1", "ZOMGGroup1",
)
#: power types, CPowerFactory category 0 (78 names, **index** mode: value = index; @0x1000398ba..0x100039f3d,
#: LoadCategory(mode 1) @0x10003a91e)
POWER_TYPES: tuple[str, ...] = (
    "TestPower", "OrbitalStrike", "ChainLightning", "Bounty", "Tax", "Purge", "MonkeyChill", "Kidnap",
    "CleansingBomb", "Juggerlanche", "TrackPower_RedHotSpikes", "TrackPower_BetterBundles",
    "TrackPower_EvenBetterBundles", "TrackPower_BestBundles", "TrackPower_SpikeStorm", "TrackPower_MonkeyGlue",
    "TrackPower_LotsOfGlue", "TrackPower_MonkeyAcid", "TrackPower_GlueStorm", "TrackPower_ExplodingMegaPineapples",
    "TrackPower_LightningBolts", "TrackPower_Juggerlanche", "TrackPower_Shield", "BloonPower_MegaBoost",
    "BloonPower_Boost", "BloonPower_CrowdedBloons", "BloonPower_JamPacked", "BloonPower_UpgradeBloons",
    "BloonPower_CamoRegrowEfficiency", "BloonPower_ImprovedBoost", "BloonPower_QuickShot", "BloonPower_LongBoost",
    "BloonPower_SuperBoost", "BloonPower_MoabBoost", "BloonPower_BeefyMoabs", "BloonPower_TurboMoabs",
    "BloonPower_EmpoweredMoabs", "TowerPower_MegaBoost", "TowerPower_Boost", "TowerPower_RangeBoost",
    "TowerPower_CamoShred", "TowerPower_PopBoost", "TowerPower_DamageBoost", "TowerPower_ImprovedBoost",
    "TowerPower_LongBoost", "TowerPower_IntenseBoost", "TowerPower_Empowered", "TowerPower_BigBloonBeatdown",
    "TowerPower_BigBloonBuster", "TowerPower_BigBloonSlow", "TowerPower_Snipe", "SabotagePower_Slow",
    "SabotagePower_LongSlow", "SabotagePower_ExtraSlow", "SabotagePower_TowerBlindness", "SabotagePower_Cripple",
    "SabotagePower_SellFreeze", "SabotagePower_EcoNerf", "SabotagePower_EcoChoke", "SabotagePower_PriceGouge",
    "SabotagePower_DeactivatedAbilities", "SabotagePower_KnockOut", "SabotagePower_TeamTowerStun",
    "SabotagePower_PowerLock", "EconomyPower_EcoBoost", "EconomyPower_SaltedWounds", "EconomyPower_CashInjection",
    "EconomyPower_RubberToGold", "EconomyPower_BudgetBloons", "EconomyPower_CopyEco", "EconomyPower_ImprovedEcoBoost",
    "EconomyPower_EcoAmplifier", "EconomyPower_SuperEcoBoost", "EconomyPower_BetterSoil", "EconomyPower_FertileSoil",
    "EconomyPower_GeneticallyEnhancedCrops", "EconomyPower_DualEcoBoost", "BLANK",
)
assert len(TOWER_TYPES) == 52 and len(TARGET_MODES) == 11 and len(BLOONSETS) == 26 and len(POWER_TYPES) == 78


def flag_index(flag: int) -> int:
    """``CFlagStringConvertor::FlagToString`` @0x100094b0c, mode 0: index of the highest set bit (-1 for 0)."""
    return int(flag).bit_length() - 1


def flag_name(table: tuple[str, ...], flag: int) -> str | None:
    i = flag_index(flag)
    return table[i] if 0 <= i < len(table) else None


def name_flag(table: tuple[str, ...], name: str) -> int:
    return 1 << table.index(name)


def tower_name(flag: int) -> str | None:
    return flag_name(TOWER_TYPES, flag)


def bloonset_name(flag: int) -> str | None:
    return flag_name(BLOONSETS, flag)


def target_mode_name(flag: int) -> str | None:
    return flag_name(TARGET_MODES, flag)


def power_name(index: int) -> str | None:
    return POWER_TYPES[index] if 0 <= index < len(POWER_TYPES) else None


# ---- low-level reader / writer ----

class Reader:
    __slots__ = ("data", "pos")

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    @property
    def remaining(self) -> int:
        return len(self.data) - self.pos

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise ReplayFormatError(f"need {n} bytes at {self.pos}, have {self.remaining}")
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b

    def _u(self, fmt: str, n: int) -> Any:
        return struct.unpack("<" + fmt, self.take(n))[0]

    def u8(self) -> int: return self._u("B", 1)
    def i8(self) -> int: return self._u("b", 1)
    def u16(self) -> int: return self._u("H", 2)
    def i16(self) -> int: return self._u("h", 2)
    def u32(self) -> int: return self._u("I", 4)
    def i32(self) -> int: return self._u("i", 4)
    def u64(self) -> int: return self._u("Q", 8)
    def f32(self) -> float: return self._u("f", 4)
    def f64(self) -> float: return self._u("d", 8)

    def lstr(self, max_len: int = 0xffff) -> str:
        n = self.u32()
        if n > max_len:
            raise ReplayFormatError(f"string length {n} > {max_len} at {self.pos - 4}")
        return self.take(n).decode("utf-8", "replace")

    def lbytes(self) -> bytes:
        return self.take(self.u32())


class Writer:
    __slots__ = ("buf",)

    def __init__(self) -> None:
        self.buf = bytearray()

    def raw(self, b: bytes) -> "Writer":
        self.buf += b
        return self

    def _p(self, fmt: str, v: Any) -> "Writer":
        self.buf += struct.pack("<" + fmt, v)
        return self

    def u8(self, v: int) -> "Writer": return self._p("B", v)
    def i8(self, v: int) -> "Writer": return self._p("b", v)
    def u16(self, v: int) -> "Writer": return self._p("H", v)
    def i16(self, v: int) -> "Writer": return self._p("h", v)
    def u32(self, v: int) -> "Writer": return self._p("I", v)
    def i32(self, v: int) -> "Writer": return self._p("i", v)
    def u64(self, v: int) -> "Writer": return self._p("Q", v)
    def f32(self, v: float) -> "Writer": return self._p("f", v)
    def f64(self, v: float) -> "Writer": return self._p("d", v)

    def lstr(self, s: str) -> "Writer":
        b = s.encode("utf-8")
        return self.u32(len(b)).raw(b)

    def lbytes(self, b: bytes) -> "Writer":
        return self.u32(len(b)).raw(b)

    def bytes(self) -> bytes:
        return bytes(self.buf)


# ---- layer 1: container ----

@dataclass(slots=True)
class RawMessage:
    index: int
    time: float  # f64 seconds on the recording clock (DigestReplay casts to f32 for ReceiveMessage)
    client: int  # 0 or 1 (DigestReplay passes only <= 1; clients[i] = array base + i*0x318)
    payload: bytes


@dataclass(slots=True)
class Container:
    header: str
    header_u32: int
    messages: list[RawMessage] = field(default_factory=list)
    trailing: int = 0  # bytes after the last message (DigestReplay ignores them)


MAX_MESSAGES = 2_000_000


def read_container(data: bytes) -> Container:
    """Parse the replay file bytes exactly as ``DigestReplay`` does (raises :class:`ReplayFormatError`)."""
    r = Reader(data)
    header = r.lstr(max_len=1 << 20)
    header_u32 = r.u32()
    count = r.u32()
    if count > MAX_MESSAGES:
        raise ReplayFormatError(f"implausible message count {count}")
    msgs: list[RawMessage] = []
    for i in range(count):
        t = r.f64()
        client = r.u32()
        payload = r.lbytes()
        msgs.append(RawMessage(i, t, client, payload))
    return Container(header, header_u32, msgs, r.remaining)


def write_container(header: str, header_u32: int, messages: list[tuple[float, int, bytes]]) -> bytes:
    w = Writer().lstr(header).u32(header_u32).u32(len(messages))
    for t, client, payload in messages:
        w.f64(t).u32(client).lbytes(payload)
    return w.bytes()


# ---- layer 2: CNetworkMessage ----

KNOWN_TAGS = ("GE", "GT", "DC", "DCD", "DHR", "PD", "RPLYD", "SSM", "TKR", "SJRR", "FIN", "ERPLY")


def message_tag(payload: bytes) -> tuple[str, Reader]:
    """First part of a CNetworkMessage (``CNetworkMessage::Retrieve`` @0x10005f9c0)."""
    r = Reader(payload)
    return r.lstr(max_len=64), r


@dataclass(slots=True)
class NetTick:
    """``LegacyNet::CGameNetTickMessage`` (tag ``GT``; ctor @0x10022340c, Deserialize @0x100059c3c).
    Fields absent from a delta message keep the previous message's value (Deserialize copies ``prev`` first)."""

    game_time: float  # CGameProfile+0x28 (s, float64 match clock)
    flags: int
    ping_ms: int | None = None  # bit 0
    process_multiplier: float | None = None  # bit 1 (CGameProfile+0x30)
    round: int | None = None  # bit 2 (CGameProfile+0x148)
    cash: float | None = None  # bit 3 (CGameProfile+0xe0, float64)
    income: float | None = None  # bit 4 (CGameProfile::GetBaseIncome)


def decode_net_tick(r: Reader) -> NetTick:
    t = r.f64()
    flags = r.u32()
    nt = NetTick(game_time=t, flags=flags)
    if flags & 1:
        nt.ping_ms = r.u32()
    if flags & 2:
        nt.process_multiplier = r.f32()
    if flags & 4:
        nt.round = r.u32()
    if flags & 8:
        nt.cash = r.f64()
    if flags & 16:
        nt.income = r.f64()
    return nt


def encode_net_tick(game_time: float, *, ping_ms: int | None = 0, process_multiplier: float | None = 1.0,
                    round: int | None = None, cash: float | None = None, income: float | None = None) -> bytes:
    flags = ((ping_ms is not None) << 0 | (process_multiplier is not None) << 1 | (round is not None) << 2
             | (cash is not None) << 3 | (income is not None) << 4)
    w = Writer().lstr("GT").f64(game_time).u32(flags)
    if ping_ms is not None:
        w.u32(ping_ms)
    if process_multiplier is not None:
        w.f32(process_multiplier)
    if round is not None:
        w.u32(round)
    if cash is not None:
        w.f64(cash)
    if income is not None:
        w.f64(income)
    return w.bytes()


def encode_game_event(body: bytes) -> bytes:
    """``CGameEventNetworkMessage(body)`` @0x100060c18: parts ``"GE"`` and the serialised event."""
    return Writer().lstr("GE").lbytes(body).bytes()


def encode_player_defeated(reason: int, flag: bool = False) -> bytes:
    return Writer().lstr("PD").u8(reason).u8(int(flag)).bytes()


# ---- layer 3: SNetworkEventData bodies ----

# kinds: u8 i8 u16 i16 u32 i32 u64 f32 f64 str | vec_u32 vec_u64 vec_str(max) | bytes2
EVENT_FIELDS: dict[int, tuple[tuple[str, str], ...]] = {
    EventType.OpponentSelectedTower: (("tower_id", "u32"), ("tower_flag", "u64")),
    EventType.OpponentDeselectedTower: (("tower_id", "u32"),),
    EventType.OpponentReadyStatus: (("ready", "u8"),),
    EventType.ChangeGameMode: (("mode", "u32"),),
    EventType.ChangeMap: (("map", "str"),),
    EventType.OpponentLoaded: (("loaded", "u8"),),
    EventType.OpponentSyncRetrieved: (("lives", "i32"),),
    # HandleHostStartingARound @0x1004dbd36: timer threshold max(0.0001, host_time - own clock), round +0x18,
    # +0x1c -> CRoundFactory::Seed (freeplay seed)
    EventType.HostStartingARound: (("host_time", "f64"), ("round", "u32"), ("seed", "u32")),
    EventType.OpponentRoundComplete: (("round", "u32"),),
    EventType.OpponentBuiltATower: (("tower_id", "u32"), ("tower_flag", "u64"), ("x", "f32"), ("y", "f32"),
                                    ("seed", "u32"), ("value", "u32"), ("subtower_ids", "vec_u32"),
                                    ("tier_p1", "i8"), ("tier_p2", "i8")),
    EventType.OpponentSoldATower: (("tower_id", "u32"),),
    EventType.OpponentUpgradedATower: (("tower_id", "u32"), ("tier_p1", "i16"), ("tier_p2", "i16"),
                                       ("u14", "u32")),
    EventType.OpponentSentBloonWave: (("bloonset_flag", "u32"), ("wave_id", "u32"), ("camo", "u8"),
                                      ("regen", "u8")),
    EventType.OpponentSentCardBloonWave: (("u0c", "u32"), ("card", "str")),
    EventType.OpponentRemovedBloonWave: (("u0c", "u32"),),
    EventType.OpponentSurrendered: (("u0c", "u32"),),
    EventType.OpponentTowerTargetModeChanged: (("tower_id", "u32"), ("mode_flag", "u32")),
    EventType.OpponentFlightPathChanged: (("tower_id", "u32"), ("path", "u32")),
    EventType.OpponentUsedAbility: (("tower_id", "u32"), ("ability_index", "u32"), ("aircraft", "u8")),
    EventType.OpponentTargetPositionChanged: (("tower_id", "u32"), ("x", "f32"), ("y", "f32")),
    EventType.OpponentMovementPositionChanged: (("tower_id", "u32"), ("x", "f32"), ("y", "f32")),
    EventType.OpponentPatrolPositionChanged: (("tower_id", "u32"), ("x1", "f32"), ("y1", "f32"), ("x2", "f32"),
                                              ("y2", "f32")),
    EventType.OpponentRedeploy: (("tower_id", "u32"), ("u10", "u32"), ("u14", "u32"), ("u18", "u32")),
    EventType.OpponentOverclock: (("tower_id", "u32"), ("target_tower_id", "u32"), ("u14", "u32")),
    EventType.OpponentCollectedCollectable: (("collectable_ids", "vec_u64"),),
    EventType.OpponentActivatedTowerBoost: (),
    EventType.OpponentActivatedBloonBoost: (),
    EventType.SkipMap: (),
    EventType.SkipMapComplete: (("map", "str"),),
    EventType.SharedBonusTowerRollStart: (),
    EventType.SharedBonusTowerRollComplete: (("tower_flag", "u64"),),
    EventType.OpponentLobbyLoaded: (("u0c", "u32"), ("s1", "str"), ("s2", "str")),
    EventType.DisconnectHostResume: (),
    EventType.ReconnectedMatch: (("b0", "u8"), ("b1", "u8")),
    EventType.CannedChatMessage: (("u0c", "u32"), ("message", "u32")),
    EventType.OpponentActivatedTowerMegaBoost: (("b0c", "u8"), ("u10", "u32")),
    EventType.OpponentPlayedAPower: (("u0c", "u32"), ("power_index", "u64"), ("target_tower_id", "u32"),
                                     ("x", "f32"), ("y", "f32"), ("target_player", "u32")),
    EventType.OpponentTaxCollected: (("d10", "f64"), ("d18", "f64"), ("d20", "f64")),
    EventType.SpectatorJoinResponse: (("u0c", "u32"), ("u10", "u32"), ("b0", "u8"), ("b1", "u8")),
    EventType.RematchReady: (("s", "str"),),
    EventType.OpponentDeclaredMonkeyFarmers: (("u0c", "u32"), ("u10", "u32")),
    EventType.OpponentDeclaredEmptyRegions: (("time", "f64"), ("masks", "vec_u64")),
    EventType.SpectatorStats: (("viewers", "u32"), ("likes", "u32")),
    EventType.OpponentDeclaredLoadout: (("towers", "vec_str5"), ("powers", "vec_str3")),
    EventType.OpponentRoundLimitHit: (("round", "u32"),),
    EventType.OpponentSelectedPower: (("u0c", "u32"), ("power_index", "u64")),
    EventType.OpponentBloonLeaks: (("u0c", "u32"), ("u10", "u32")),
    EventType.OpponentRoomCRC: (("crc", "u32"),),
    EventType.OpponentTowerSwitchedHand: (("tower_id", "u32"), ("hand", "u8")),
    EventType.OpponentEcoData: (("d10", "f64"), ("d18", "f64")),
    # SendingPlayerInfo (1), PrivateMatchHostData (47), SelectedCards (53), CardsChanged (56): custom below
}
_TYPE_ONLY = (EventType.OpponentDisconnected, EventType.OpponentStillSyncing, EventType.OpponentResponseless,
              EventType.OpponentRequestsSync, EventType.OpponentLived, EventType.OpponentDied,
              EventType.HostConfirmedOptions, EventType.HostCancelledOptions, EventType.OpponentDisconnectGone,
              EventType.OpponentRematchAccepted, EventType.OpponentRematchDeclined)
for _t in _TYPE_ONLY:
    EVENT_FIELDS[_t] = ()


def _read_kind(r: Reader, kind: str) -> Any:
    if kind == "str":
        return r.lstr()
    if kind == "vec_u32":
        n = r.u32()
        if n > 200:  # NETERROR-0xBT2 (count >= 0xc9 is clamped to 200)
            raise ReplayFormatError(f"vector length {n} > 200")
        return [r.u32() for _ in range(n)]
    if kind == "vec_u64":
        n = r.u32()
        if n > 100_000:
            raise ReplayFormatError(f"vector length {n}")
        return [r.u64() for _ in range(n)]
    if kind.startswith("vec_str"):
        cap = int(kind[7:])
        n = r.u32()
        if n > cap:
            raise ReplayFormatError(f"string vector length {n} > {cap}")
        return [r.lstr() for _ in range(n)]
    return getattr(r, kind)()


def _write_kind(w: Writer, kind: str, v: Any) -> None:
    if kind == "str":
        w.lstr(v)
    elif kind in ("vec_u32", "vec_u64"):
        w.u32(len(v))
        for x in v:
            (w.u32 if kind == "vec_u32" else w.u64)(x)
    elif kind.startswith("vec_str"):
        w.u32(len(v))
        for x in v:
            w.lstr(x)
    else:
        getattr(w, kind)(v)


def _read_sending_player_info(r: Reader) -> dict[str, Any]:
    """``SSendingPlayerInfo::Deserialise`` @0x100059fea (field names unknown; positional)."""
    f: dict[str, Any] = {"strings": [r.lstr() for _ in range(6)], "u_a0": r.u32(),
                         "doubles": [r.f64() for _ in range(7)], "b_e0": r.u8(), "b_e1": r.u8(),
                         "u_e4": r.u32(), "u_e8": r.u32(), "u_ec": r.u32()}
    if r.remaining:
        f.update({"u_f0": r.u32(), "u_f4": r.u32(), "s_f8": r.lstr(), "d_110": r.f64(), "s_118": r.lstr(),
                  "s_130": r.lstr()})
        n = r.u32()
        if n >= 0x23:  # NETERROR-0xP1
            raise ReplayFormatError(f"SendingPlayerInfo list length {n}")
        f["list"] = [r.lstr() for _ in range(n)]
    return f


@dataclass(slots=True)
class GameEvent:
    type: int
    fields: dict[str, Any]
    ok: bool = True  # False: body shorter than the fields (istream would leave defaults) or unknown type
    trailing: int = 0
    error: str | None = None

    @property
    def name(self) -> str:
        try:
            return EventType(self.type).name
        except ValueError:
            return f"Unknown{self.type}"


def decode_event(body: bytes) -> GameEvent:
    """Decode a ``GE`` body (type + fields). Never raises: malformed bodies yield ``ok=False`` with partial fields."""
    r = Reader(body)
    try:
        etype = r.u32()
    except ReplayFormatError as e:
        return GameEvent(-1, {}, ok=False, error=str(e))
    fields: dict[str, Any] = {}
    try:
        if etype == EventType.SendingPlayerInfo:
            fields = _read_sending_player_info(r)
        elif etype in EVENT_FIELDS:
            for name, kind in EVENT_FIELDS[etype]:
                fields[name] = _read_kind(r, kind)
        else:
            fields["raw"] = r.take(r.remaining).hex()
            return GameEvent(etype, fields, ok=False, error="no decoder for this event type")
    except ReplayFormatError as e:
        return GameEvent(etype, fields, ok=False, error=str(e), trailing=r.remaining)
    return GameEvent(etype, fields, ok=True, trailing=r.remaining)


def encode_event(etype: int, **fields: Any) -> bytes:
    """Serialise an event body with the same field layout (``*::Serialise`` @0x10005db94..0x10005f530)."""
    if etype not in EVENT_FIELDS:
        raise KeyError(f"no encoder for event type {etype}")
    w = Writer().u32(int(etype))
    for name, kind in EVENT_FIELDS[etype]:
        _write_kind(w, kind, fields[name])
    return w.bytes()


def game_event_message(etype: int, **fields: Any) -> bytes:
    """Convenience: full ``GE`` CNetworkMessage payload for an event."""
    return encode_game_event(encode_event(etype, **fields))


def float_ok(x: float) -> bool:
    return isinstance(x, float) and math.isfinite(x)
