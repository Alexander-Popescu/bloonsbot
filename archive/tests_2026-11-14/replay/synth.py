"""Synthetic replay files built with ``struct`` straight from REPLAY_FORMAT.md (independent of the encoders in
``bloonsim.replay.format``), so the parser is tested against the documented layout.

Scenario (``scenario_bytes``): two clients become ready at t=10.2 / 10.5 (start offset 10.5). Client 0 (map Park,
loadout Dart/Farm/Mortar) builds, upgrades, retargets, aims, sends, boosts, plays Red Hot Spikes and sells; client 1
builds a farm, sends a MOAB rush, loses lives and dies (winner = client 0).
"""

from __future__ import annotations

import struct

TOWER = {"DartMonkey": 1 << 1, "MonkeyAce": 1 << 10, "BananaFarm": 1 << 14, "MortarTower": 1 << 15,
         "HeliPilot": 1 << 18, "MonkeyEngineer": 1 << 19}
BLOONSET = {"RedGroup1": 1 << 1, "BlueGroup1": 1 << 3, "MOABSpaced1": 1 << 20, "MOABGroup1": 1 << 21}
TARGET = {"First": 1, "Strong": 8}
POWER_INDEX = {"TrackPower_RedHotSpikes": 10, "TowerPower_Boost": 38}


def lstr(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<I", len(b)) + b


def ge(body: bytes) -> bytes:
    return lstr("GE") + struct.pack("<I", len(body)) + body


def ev(etype: int, fmt: str = "", *vals) -> bytes:
    return ge(struct.pack("<I" + fmt, etype, *vals))


def ev_raw(etype: int, rest: bytes) -> bytes:
    return ge(struct.pack("<I", etype) + rest)


def gt(game_time: float, *, rnd: int | None, cash: float | None, income: float | None, ping: int = 40,
       pm: float = 1.0) -> bytes:
    flags = 0b11 | (rnd is not None) << 2 | (cash is not None) << 3 | (income is not None) << 4
    b = lstr("GT") + struct.pack("<dIIf", game_time, flags, ping, pm)
    if rnd is not None:
        b += struct.pack("<I", rnd)
    if cash is not None:
        b += struct.pack("<d", cash)
    if income is not None:
        b += struct.pack("<d", income)
    return b


def container(messages: list[tuple[float, int, bytes]], header: str = "1.6", header_u32: int = 7) -> bytes:
    out = lstr(header) + struct.pack("<II", header_u32, len(messages))
    for t, client, payload in messages:
        out += struct.pack("<dII", t, client, len(payload)) + payload
    return out


def player_info(name: str) -> bytes:
    body = b"".join(lstr(s) for s in (name, "id-" + name, "", "", "", "")) + struct.pack("<I", 3)
    body += struct.pack("<7d", *range(7)) + struct.pack("<BBIII", 1, 0, 1, 2, 3)
    return ev_raw(1, body)


def ready_sequence(name: str, towers: list[str], powers: list[str], map_name: str | None) -> list[bytes]:
    msgs = [player_info(name), ev_raw(41, struct.pack("<I", 5) + lstr("lobby") + lstr("x"))]
    if map_name:
        msgs.append(ev_raw(7, lstr(map_name)))
    msgs.append(ev_raw(60, struct.pack("<I", len(towers)) + b"".join(lstr(t) for t in towers)
                       + struct.pack("<I", len(powers)) + b"".join(lstr(p) for p in powers)))
    msgs.append(ev(8, "B", 1))
    msgs.append(ev(57, "II", 0, 0))
    return msgs


def built(tower_id: int, tower: str, x: float, y: float, subs: tuple[int, ...] = (), tiers=(0, 0)) -> bytes:
    rest = struct.pack("<IQffII", tower_id, TOWER[tower], x, y, 12345, 170)
    rest += struct.pack("<I", len(subs)) + b"".join(struct.pack("<I", s) for s in subs)
    rest += struct.pack("<bb", *tiers)
    return ev_raw(15, rest)


def scenario_messages() -> list[tuple[float, int, bytes]]:
    m: list[tuple[float, int, bytes]] = []
    for i, p in enumerate(ready_sequence("alice", ["DartMonkey", "BananaFarm", "MortarTower"],
                                         ["TowerPower_Boost", "TrackPower_RedHotSpikes"], "Park")):
        m.append((10.0 + 0.04 * i, 0, p))  # client 0 ready at 10.2
    for i, p in enumerate(ready_sequence("bob", ["BananaFarm", "DartMonkey"], ["BloonPower_Boost"], None)):
        m.append((10.1 + 0.1 * i, 1, p))  # client 1 ready at 10.5
    # client 0: GT offset 10.5 (game clock 2.0 at t=12.5)
    m.append((12.5, 0, gt(2.0, rnd=0, cash=650.0, income=250.0)))
    m.append((13.0, 0, built(7, "DartMonkey", -20.0, 30.0)))                 # tick 150, local (100, 190)
    m.append((13.5, 0, ev(17, "IhhI", 7, 1, 0, 0)))                           # path 1 -> tier 1
    m.append((14.0, 0, ev(17, "IhhI", 7, 2, 1, 0)))                           # p1 2, p2 1 -> two upgrades
    m.append((14.5, 0, ev(23, "II", 7, TARGET["Strong"])))
    m.append((14.6, 0, gt(4.1, rnd=1, cash=None, income=None)))               # delta: cash/income carried
    m.append((15.0, 0, built(9, "MortarTower", 10.0, -40.0)))
    m.append((15.2, 0, ev(26, "Iff", 9, 5.0, -60.0)))                         # aim relative to the mortar
    m.append((16.0, 0, ev(18, "IIBB", BLOONSET["BlueGroup1"], 1, 1, 0)))
    m.append((16.5, 0, ev(32)))
    m.append((17.0, 0, ev(51, "IQIffI", 0, POWER_INDEX["TrackPower_RedHotSpikes"], 0, 0.0, 0.0, 0)))
    m.append((18.0, 0, ev(16, "I", 7)))
    # client 1: GT offset 10.6
    m.append((12.6, 1, gt(2.0, rnd=0, cash=650.0, income=250.0)))
    m.append((13.1, 1, built(3, "BananaFarm", 0.0, 0.0)))
    m.append((13.4, 1, ev(17, "IhhI", 3, 0, 1, 0)))
    for k, t in enumerate((20.0, 21.0, 22.0)):
        m.append((t, 1, ev(18, "IIBB", BLOONSET["MOABSpaced1"], 10 + k, 0, 0)))
    m.append((20.5, 0, ev(9, "i", 150)))
    m.append((24.0, 1, ev(9, "i", 120)))
    m.append((30.0, 1, ev(9, "i", 0)))
    m.append((30.1, 1, ev(21)))
    m.sort(key=lambda x: x[0])
    return m


def scenario_bytes() -> bytes:
    return container(scenario_messages())
