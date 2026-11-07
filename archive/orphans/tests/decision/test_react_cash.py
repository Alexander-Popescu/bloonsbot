"""[archived from tests/decision/test_react_cash.py at bbeff39a] The stub player of the fix-need test: what the
deleted ``SearchPlayer._react`` read (the reaction policy, ``decision.actions.FixNeed``, the pending purchases). No
test used it at bbeff39a (its test went with ``SearchPlayer``). Revive together with
archive/orphans/bloonsim/decision/actions.py."""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.decision.reactions import ReactionPolicy


class _Player:
    """What ``SearchPlayer._react`` reads (the reaction policy, the fix need, the pending purchases)."""

    def __init__(self, pol: ReactionPolicy, label: str) -> None:
        from bloonsim.decision.actions import FixNeed

        self.reactions = pol
        self._need = FixNeed(cand=SimpleNamespace(label=label, cost=500.0), created=0, expires=10_000,
                             needed_by=200)
        self._pending = []
        self._dec_last = None
        self._dec_period = 6
        self.orders: list[str] = []
        self.rush_events: list[dict] = []
        self.scfg = SimpleNamespace(react_window_s=8.0)
        self.dropped: list[str] = []

    def _dt(self) -> float:
        return 1.0 / 60.0

    def _drop_need(self, obs, why: str) -> None:
        self.dropped.append(why)
        self._need = None

    def _farm_scan_feed(self, obs) -> None:  # the scan feed to the sell gate (bdfb92d): nothing here
        return None

    def _react_natural_leak(self, obs) -> None:  # the natural-leak scan launch (1da8e24): nothing here
        return None

    def _react_deadline_tick(self, obs):
        return None
