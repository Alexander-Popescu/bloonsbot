"""Battles TV replay dumps: wire format, parser and mapping to sim actions.

    from bloonsim.replay import load_replay
    rep = load_replay("replayDumps/<match>.btdbreplay")
    rep.metadata.map, rep.metadata.winner
    rep.action_tuples()      # [(tick, player, Action)] with bloonsim.match.actions types
    rep.events(EventType.OpponentSyncRetrieved, client=0)   # lives, net ticks, rounds ... (ground truth)

Format reference: docs/ground_truth/REPLAY_FORMAT.md. Not to be confused with ``bloonsim.players.replay`` (the
sim's own action-log replays).
"""

from bloonsim.replay.format import EventType, ReplayFormatError
from bloonsim.replay.mapping import ReplayAction, remap_tower_ids
from bloonsim.replay.parser import (DecodedMessage, MatchMetadata, ParsedReplay, load_replay, looks_like_replay,
                                    parse_replay)

__all__ = ["EventType", "ReplayFormatError", "ReplayAction", "remap_tower_ids", "DecodedMessage", "MatchMetadata",
           "ParsedReplay", "load_replay", "looks_like_replay", "parse_replay"]
