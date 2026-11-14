"""Parse a synthetic replay built per docs/ground_truth/REPLAY_FORMAT.md (no game, no captured data needed)."""

from __future__ import annotations

import struct

import pytest

from bloonsim.replay import format as F
from bloonsim.replay.parser import looks_like_replay, parse_replay, time_to_tick

from . import synth


@pytest.fixture(scope="module")
def rep():
    return parse_replay(synth.scenario_bytes(), sidecar={"match_id": "m-1"})


def test_container_layout_round_trip():
    msgs = synth.scenario_messages()
    c = F.read_container(synth.scenario_bytes())
    assert c.header == "1.6" and c.header_u32 == 7 and c.trailing == 0
    assert [(m.time, m.client, m.payload) for m in c.messages] == msgs
    # the encoder in format.py writes the same bytes as the struct-built synth
    assert F.write_container("1.6", 7, msgs) == synth.scenario_bytes()


def test_truncated_container_raises():
    data = synth.scenario_bytes()
    with pytest.raises(F.ReplayFormatError):
        F.read_container(data[:-3])
    with pytest.raises(F.ReplayFormatError):
        F.read_container(b"\x05\x00\x00\x00ab")


def test_message_kinds_and_tags(rep):
    kinds = {m.kind for m in rep.messages}
    assert kinds == {"event", "net_tick"}
    assert all(m.tag in ("GE", "GT") for m in rep.messages)
    assert all(m.event.ok for m in rep.messages if m.kind == "event"), \
        [(m.index, m.event.error) for m in rep.messages if m.kind == "event" and not m.event.ok]


def test_built_event_fields(rep):
    b = rep.events(F.EventType.OpponentBuiltATower, client=0)[0].event.fields
    assert b["tower_id"] == 7 and F.tower_name(b["tower_flag"]) == "DartMonkey"
    assert (b["x"], b["y"]) == (-20.0, 30.0) and b["seed"] == 12345 and b["value"] == 170
    assert b["subtower_ids"] == [] and (b["tier_p1"], b["tier_p2"]) == (0, 0)


def test_net_tick_delta_carries_previous_values(rep):
    gts = rep.net_ticks(0)
    assert [g.net_tick.round for g in gts] == [0, 1]
    second = gts[1].net_tick
    assert second.flags & 0b11000 == 0  # cash/income absent on the wire
    assert second.cash == 650.0 and second.income == 250.0  # carried forward like Deserialize(msg, prev)
    assert second.ping_ms == 40 and second.process_multiplier == 1.0


def test_start_offset_and_ready_times(rep):
    m = rep.metadata
    assert m.players[0].ready_time == pytest.approx(10.2)
    assert m.players[1].ready_time == pytest.approx(10.5)
    assert m.start_offset == pytest.approx(10.5)


def test_ticks_follow_sender_net_tick_clock(rep):
    built0 = rep.events(F.EventType.OpponentBuiltATower, client=0)[0]
    built1 = rep.events(F.EventType.OpponentBuiltATower, client=1)[0]
    assert built0.game_time == pytest.approx(2.5) and built0.tick == 150
    assert built1.game_time == pytest.approx(2.5) and built1.tick == 150  # client 1 clock offset is 10.6
    sends1 = rep.events(F.EventType.OpponentSentBloonWave, client=1)
    assert [s.tick for s in sends1] == [564, 624, 684]


def test_spectate_tick_base():
    r = parse_replay(synth.scenario_bytes(), tick_base="spectate")
    built1 = r.events(F.EventType.OpponentBuiltATower, client=1)[0]
    assert built1.t_rel == pytest.approx(13.1 - 10.5) and built1.tick == time_to_tick(13.1 - 10.5)


def test_metadata(rep):
    m = rep.metadata
    assert m.match_id == "m-1" and m.map == "Park"
    assert m.players[0].name == "alice" and m.players[1].name == "bob"
    assert m.players[0].towers == ["DartMonkey", "BananaFarm", "MortarTower"]
    assert m.players[0].powers == ["TowerPower_Boost", "TrackPower_RedHotSpikes"]
    assert m.players[1].towers == ["BananaFarm", "DartMonkey"]
    assert m.winner == 0 and m.end_reason == "OpponentDied"
    assert m.players[1].lost and m.players[1].final_lives == 0 and m.players[0].final_lives == 150
    assert m.rounds_reached == 1 and m.message_count == len(synth.scenario_messages())


def test_lives_timeline(rep):
    assert rep.lives_timeline(1) == [(804, 120), (1164, 0)]


def test_player_defeated_and_replayed_wrapper():
    pd = synth.lstr("PD") + struct.pack("<BB", 1, 0)  # reason 1 -> OpponentSurrendered
    inner = synth.built(4, "DartMonkey", 1.0, 2.0)
    rplyd = synth.lstr("RPLYD") + struct.pack("<fII", 3.5, 1, len(inner)) + inner
    msgs = [(1.0, 0, rplyd), (2.0, 1, pd)]
    r = parse_replay(synth.container(msgs))
    assert r.messages[0].wrapped and r.messages[0].event.type == F.EventType.OpponentBuiltATower
    assert r.messages[1].kind == "defeated" and r.messages[1].event_type == F.EventType.OpponentSurrendered
    assert r.metadata.winner == 0 and r.metadata.end_reason == "OpponentSurrendered"


def test_pd_pair_names_the_winner_by_its_flag():
    """[pd-winner] The relay sends PD to both streams at once, flag 1 on the winner's copy (2026-10-29 dumps: client 1
    first, so taking the first PD's client as the loser made client 0 the winner of all 16)."""
    def pd(reason: int, flag: int) -> bytes:
        return synth.lstr("PD") + struct.pack("<BB", reason, flag)

    def winner(msgs):
        m = parse_replay(synth.container(msgs)).metadata
        return m.winner, m.end_reason, [p.lost for p in m.players]

    # client 0 died (its lives 0): client 1's copy carries flag 1
    died = [(1.0, 0, synth.ev(9, "i", 0)), (2.0, 1, pd(3, 1)), (2.0, 0, pd(3, 0))]
    assert winner(died) == (1, "OpponentDied", [True, False])
    assert winner([(2.0, 1, pd(3, 0)), (2.0, 0, pd(3, 1))]) == (0, "OpponentDied", [False, True])
    # a surrender, then the reason-4 pair after the disconnect: the first known reason decides
    assert winner([(2.0, 1, pd(2, 0)), (2.0, 0, pd(2, 1)), (9.0, 1, pd(4, 1)), (9.0, 0, pd(4, 0))])[:2] == \
        (0, "OpponentSurrendered")
    # only reason 4 (the dump ended with a disconnect)
    assert winner([(9.0, 1, pd(4, 1)), (9.0, 0, pd(4, 0))])[:2] == (1, "Disconnected")
    # the relay's verdict overrides a GE end event
    assert winner([(1.0, 1, synth.ev(21)), (2.0, 1, pd(3, 1)), (2.0, 0, pd(3, 0))]) == (1, "OpponentDied",
                                                                                      [True, False])


def test_unknown_and_malformed_events_do_not_raise():
    msgs = [(1.0, 0, synth.ev(200, "I", 5)), (2.0, 0, synth.ge(struct.pack("<II", 15, 7))),
            (3.0, 1, synth.lstr("FIN") + b"\x01")]
    r = parse_replay(synth.container(msgs))
    assert [m.kind for m in r.messages] == ["event", "event", "other"]
    assert not r.messages[0].event.ok and not r.messages[1].event.ok
    assert r.actions == []


@pytest.mark.parametrize("etype", sorted(F.EVENT_FIELDS))
def test_event_encode_decode_round_trip(etype):
    sample = {"u8": 1, "i8": -1, "u16": 2, "i16": -2, "u32": 3, "i32": -3, "u64": 1 << 40, "f32": 1.5, "f64": 2.25,
              "str": "abc", "vec_u32": [1, 2], "vec_u64": [5], "vec_str5": ["a", "b"], "vec_str3": ["c"]}
    fields = {name: sample[kind] for name, kind in F.EVENT_FIELDS[etype]}
    ev = F.decode_event(F.encode_event(etype, **fields))
    assert ev.ok and ev.type == etype and ev.trailing == 0
    assert ev.fields == fields


def test_flag_tables():
    assert F.tower_name(1 << 1) == "DartMonkey" and F.tower_name(1 << 34) == "RoboFarmer"
    assert F.bloonset_name(1 << 1) == "RedGroup1" and F.bloonset_name(1 << 25) == "ZOMGGroup1"
    assert F.target_mode_name(8) == "Strong" and F.target_mode_name(0) is None
    assert F.power_name(38) == "TowerPower_Boost" and F.power_name(24) == "BloonPower_Boost"
    assert F.power_name(10) == "TrackPower_RedHotSpikes" and F.power_name(78) is None


def test_looks_like_replay():
    assert looks_like_replay(synth.scenario_bytes())
    assert not looks_like_replay(b'{"guildID":"6088f36db03b922608f67f32","name":"x"}')
    assert not looks_like_replay(bytes(range(256)) * 4)
    assert not looks_like_replay(b"")
