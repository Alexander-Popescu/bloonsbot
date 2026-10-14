"""Typed event log.  [WS0 contract]

Events are facts that already happened. Observations filter them by visibility, and analyzers, tests and the UI
consume them. ``side``/``player`` say whose they are. Append new kinds at the end (tag ``# [WSn]``).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class EventKind(enum.Enum):
    MATCH_STARTED = "match_started"
    ROUND_STARTED = "round_started"
    ROUND_COMPLETED = "round_completed"  # one field completed its round (CRoundEndedEvent; per player)
    ROUND_SCHEDULED = "round_scheduled"  # host added a round-start timer (reason in data)
    INCOME_PAID = "income_paid"
    INCOME_CHANGED = "income_changed"
    CASH_CHANGED = "cash_changed"
    TOWER_PLACED = "tower_placed"
    TOWER_UPGRADED = "tower_upgraded"
    TOWER_SOLD = "tower_sold"
    TARGETING_CHANGED = "targeting_changed"
    ABILITY_USED = "ability_used"
    SEND_QUEUED = "send_queued"
    SEND_STARTED = "send_started"
    BLOON_LEAKED = "bloon_leaked"
    LIVES_LOST = "lives_lost"
    LIVES_GAINED = "lives_gained"  # [WS9] CGiveLivesEvent (collectable lives)
    POWER_ACTIVATED = "power_activated"
    POWER_EXPIRED = "power_expired"
    COLLECTED = "collected"
    ACTION_REJECTED = "action_rejected"
    MATCH_ENDED = "match_ended"
    UNKNOWN_FALLBACK = "unknown_fallback"  # an UnknownsConfig fallback was used
    UNIMPLEMENTED = "unimplemented"  # a task type / feature without implementation was reached
    SEND_PURCHASED = "send_purchased"  # sender paid for a send (SEND_QUEUED = it reached the receiver's queue)  # [WS5]
    COLLECTABLE_SPAWNED = "collectable_spawned"  # [WS4] a pickup appeared (data: id, value, x, y, tower)
    COLLECTABLE_EXPIRED = "collectable_expired"  # [WS4] a pickup vanished uncollected (data: id, value)
    BANK_DEPOSITED = "bank_deposited"  # [WS4] Bank:true collectable went into a tower's bank (data: tower, amount)
    BANK_INTEREST = "bank_interest"  # [WS4] interest, at ROUND START [RE-ECO] (data: tower, before, after)
    BANK_WITHDRAWN = "bank_withdrawn"  # [WS4] WithdrawBank paid the balance (data: tower, amount)


@dataclass(frozen=True, slots=True)
class Event:
    kind: EventKind
    tick: int
    player: int | None = None  # acting/affected player
    side: int | None = None  # side where it happened
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class EventLog:
    """Append-only list. ``trim_before(tick)`` lets long headless runs bound memory."""

    events: list[Event] = field(default_factory=list)
    keep_all: bool = True

    def append(self, e: Event) -> None:
        self.events.append(e)

    def since(self, tick: int) -> list[Event]:
        """Events with ``e.tick >= tick``, in emission order (ticks are non-decreasing)."""
        i = len(self.events)
        while i > 0 and self.events[i - 1].tick >= tick:
            i -= 1
        return self.events[i:]

    def trim_before(self, tick: int) -> None:
        """Drop events older than ``tick`` unless ``keep_all``."""
        if not self.keep_all:
            self.events = [e for e in self.events if e.tick >= tick]
