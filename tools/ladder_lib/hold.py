"""The frozen hold test (``ROUND_LADDER.md`` §2.1 item 4, brief L2).

"Does the end-of-round-j position hold the opponent's recorded sends of round j+1 if the bot does nothing more": on a
clone of the rollout taken at T(j+1), the bot submits nothing (what it had already submitted still lands); every
logged submission of the opponent whose simulator round is in ``[round_from, round_to]`` is submitted at its apply
tick; the clone is stepped until round ``round_to + 1`` starts, the bot dies, or ``tick_cap``.
"""

from __future__ import annotations

from typing import Any, Sequence


def frozen_hold(base_rollout: Any, gd: Any, bot_slot: int, opp_slot: int, opp_actions: Sequence[tuple],
                round_from: int, round_to: int, tick_cap: int) -> dict[str, Any]:
    """``{lost, lost_sent, lost_natural, dead, end_tick, end_round, stopped, submitted, refused}`` of the frozen hold
    (module docstring). ``opp_actions``: ``(apply tick, round at submission, slot, seq, action)`` rows (the
    :class:`ladder_lib.game.Driver` log); only ``opp_slot``'s are played. ``lost_sent`` / ``lost_natural``: the RBE
    of the ``BLOON_LEAKED`` events on the bot's field, sent / natural (``row.Sampler``'s split); ``lost``: lives
    before minus lives after (capped at the lives there were)."""
    from bloonsim.fast.rollout import StopWhen

    b, o = int(bot_slot), int(opp_slot)
    c = base_rollout.clone()
    n0 = len(c.state.events.events)
    r0 = len(c.state.action_results)
    t0 = int(c.tick)
    lives0 = int(c.lives(b))
    seqs = []
    late = 0
    for at, rnd, slot, _seq, a in opp_actions:
        if int(slot) != o or not (int(round_from) <= int(rnd) <= int(round_to)):
            continue
        if int(at) < t0:  # cannot happen for a log of submissions made after the clone point
            late += 1
            continue
        sa = c.submit(o, a, at_tick=int(at))
        seqs.append(int(sa.seq))
    lb: list[int | None] = [None, None]
    lb[b] = 1
    stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=int(round_to) + 1)
    n = max(0, int(tick_cap) - t0)
    if n:
        c.step(n, stop=stop)
    ms = c.state
    sent = natural = 0
    for e in ms.events.events[n0:]:
        k = getattr(e, "kind", "")
        k = str(getattr(k, "value", k))
        if k != "bloon_leaked" or getattr(e, "player", None) != b:
            continue
        d = getattr(e, "data", None) or {}
        rbe = int(d.get("rbe") or 0)
        if d.get("sent"):
            sent += rbe
        else:
            natural += rbe
    want = set(seqs)
    refused = sum(1 for x in ms.action_results[r0:] if int(x.seq) in want and not x.accepted)
    lives1 = int(ms.players[b].lives)
    return {"lost": max(0, lives0 - max(0, lives1)), "lost_sent": sent, "lost_natural": natural,
            "dead": bool(lives1 <= 0 or getattr(ms.players[b], "game_over", False)), "end_tick": int(ms.tick),
            "end_round": int(ms.round.current or 0), "stopped": c.stopped or ("over" if c.over else "cap"),
            "submitted": len(seqs), "refused": refused, "late": late, "lives_before": lives0}


__all__ = ["frozen_hold"]
