"""The belief state: our view of the match as a simulatable ``MatchState``.

The search needs a whole ``MatchState`` to fork (round timing depends on both fields). In the simulator we start
from a clone of the true state and **scrub everything a player cannot know**, replacing it with the opponent
model's estimates:

=====================================  ================================================================
hidden in the real client               belief
=====================================  ================================================================
opponent cash / income                  ``OpponentModel`` upper bound / estimate
opponent's sends queued against us      removed (not started: invisible); the threat search covers them
(not yet spawning) and in flight
opponent's Bloon Boost in flight        removed
opponent's pending (future) actions     removed
opponent's lives                        the last observed value (``Observation.opponent.lives``, EXACT by
                                        default: the HUD shows both lives bars; verify in-game); when hidden
                                        and never seen, the starting lives (an upper bound)
opponent's power uses and cooldowns     derived from the activation banners seen (``power_activated``
                                        events) and the cooldown rules (``OpponentModel.power_state``)
=====================================  ================================================================

Kept because a player sees them: both boards (``opponent_towers``/``opponent_bloons`` EXACT), the round timers,
our own everything. Bloon health and tower targeting of the opponent are kept as a simplification (documented
limit).

A live bot builds the same state from perception through ``match.scenario`` (towers with purchase sequences,
bloons on track, power uses); this module is the in-simulator shortcut with the same information content.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.opponent import OpponentModel
    from bloonsim.match.state import MatchState


def build_belief(ms: "MatchState", gd: "GameData", me: int, model: "OpponentModel", cfg: "SearchConfig"
                 ) -> "MatchState":
    """A private, scrubbed clone of ``ms`` for player ``me`` (events dropped)."""
    from bloonsim.match.snapshot import clone_state

    opp = 1 - me
    b = clone_state(ms, drop_events=True)
    p = b.players[opp]
    p.cash = model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
    p.income = model.income_est
    p.stats = {}
    # lives: what the HUD showed (never the true field value)
    if not p.game_over:
        p.lives = int(model.lives) if model.lives is not None else int(gd.rules.start_lives)
    # power trackers: from the activation banners seen + the cooldown rules
    for t in p.powers:
        t.uses, t.elapsed = model.power_state(b, t.power, b.tick)
    pgc = float(gd.rules.power_global_cooldown)  # 0 in Boosts Only
    last = max((tk for tk, _ in model.activations), default=None)
    if pgc <= 0.0 or last is None:
        p.global_power_lock = 0.0
    else:
        from bloonsim.constants import DT

        p.global_power_lock = max(0.0, pgc - (b.tick - last) * float(DT))
    b.players[me].synced_opponent_cash = None
    b.players[me].synced_opponent_income = None
    # sends against us that have not started spawning (the head wave is spawning once it was promoted)
    sp = b.sides[me].spawner
    if sp.send_queue:
        keep_head = not sp.head_starts_next_tick
        sp.send_queue = sp.send_queue[:1] if keep_head else []
        if not keep_head:
            sp.head_starts_next_tick = False
    b.network = [m for m in b.network if not (m.sender == opp and m.kind in ("sent_wave", "bloon_boost"))]
    b.pending_actions = [a for a in b.pending_actions if a.player == me]
    b.action_results = []
    return b
