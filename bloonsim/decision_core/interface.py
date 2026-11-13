"""The decision core's interface (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6): a core reads the status tables
(one immutable ``lab.store.TableSet``) and returns a :class:`Decision` (or None: the tables are not ready to decide
on), a list of table row keys plus the actions they stand for, which ``live.transaction.build`` turns into inputs
(:meth:`Decision.transaction`).

A Decision carries the row keys it chose per table (``keys``: ``answer`` / ``rush`` / ``economy``), the snapshot's
version and per-table versions it read, its kind (``hold`` / ``answer`` / ``rush`` / ``economy``), the rule that
chose it (``how``), the actions as ``(offset ticks, Action)`` rows (the first at offset 0: the enact latency the
labs fork with is the real world's, not a wait the transaction should add), the cash cost and the towers it sells,
a one-line reason, the P1 / P3 readings behind it and flags.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

SCHEMA = "core_decision/1"
KINDS = ("hold", "answer", "rush", "economy")


@dataclass(frozen=True)
class Decision:
    """One decision of a :class:`DecisionCore` (module docstring)."""

    tick: int
    round: int
    kind: str
    how: str
    keys: Mapping[str, Any]
    actions: tuple[tuple[int, Any], ...]
    cost: float
    sells: tuple[int, ...]
    reason: str
    p1: Mapping[str, Any]
    p3: Mapping[str, Any]
    table_versions: Mapping[str, Any]
    tables_version: int
    flags: tuple[str, ...] = ()
    p2: Mapping[str, Any] = field(default_factory=dict)
    token: str = ""
    seq: int = 0

    @property
    def id(self) -> str:
        """``<kind>:<the chosen row's key>`` (``hold`` for a hold)."""
        k = self.keys.get(self.kind) if self.kind != "hold" else None
        return "hold" if k is None else f"{self.kind}:{k}"

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe (actions as ``lab.answers.action_to_dict``)."""
        from bloonsim.lab.answers import action_to_dict
        from bloonsim.lab.store import thaw

        return {"schema": SCHEMA, "tick": int(self.tick), "round": int(self.round), "kind": self.kind,
                "how": self.how, "id": self.id, "keys": thaw(dict(self.keys), json_safe=True),
                "actions": [[int(o), action_to_dict(a)] for o, a in self.actions], "cost": float(self.cost),
                "sells": [int(t) for t in self.sells], "reason": self.reason,
                "p1": thaw(dict(self.p1), json_safe=True), "p3": thaw(dict(self.p3), json_safe=True),
                "p2": thaw(dict(self.p2), json_safe=True),
                "table_versions": thaw(dict(self.table_versions), json_safe=True),
                "tables_version": int(self.tables_version), "flags": list(self.flags), "token": self.token,
                "seq": int(self.seq)}

    def transaction(self, obs: Any = None, **kw: Any) -> Any:
        """``live.transaction.build`` of this decision's actions (None for a hold or no action)."""
        if not self.actions:
            return None
        from bloonsim.live.transaction import build

        cand = SimpleNamespace(id=self.id, actions=tuple(self.actions))
        dec = SimpleNamespace(tick=int(self.tick), token=str(self.token), record={"seq": int(self.seq)})
        return build(cand, dec, obs, **kw)


@dataclass
class CoreContext:
    """What a core needs beyond the tables: ``gd``; ``economy_moves`` (``economy.moves.EconomyMove`` rows of this
    state, :class:`~bloonsim.decision_core.runner.LabRunner` enumerates them); ``cash`` (default the ECO row's);
    ``seq`` (the decision counter, for the token); ``notes`` (appended to); ``inflight`` (enact-fix: the player's
    in-flight defence rows, ``{"tokens", "spend", "proceeds", "paths": [(tower, path)], "selling": [tower]}``, read
    by ``RuleCoreV2`` when its ``inflight_guard`` is on; None: nothing in flight)."""

    gd: Any = None
    economy_moves: Sequence[Any] = ()
    cash: float | None = None
    seq: int = 0
    notes: list[str] = field(default_factory=list)
    inflight: Mapping[str, Any] | None = None


@runtime_checkable
class DecisionCore(Protocol):
    """``decide(tables, *, eco, belief, obs, state, me, tick, ctx) -> Decision | None``: ``tables`` the latest
    ``TableSet``; ``eco`` (ours, his) ``EcoRow`` (default the snapshot's); ``belief`` the opponent belief
    (``opponent.belief.Belief`` or None); ``obs`` the Observation (may be None offline); ``state`` the fork base;
    ``ctx`` a :class:`CoreContext`. None: nothing to decide on yet (the hold row has not landed)."""

    def decide(self, tables: Any, *, eco: Any, belief: Any, obs: Any, state: Any, me: int, tick: int,
               ctx: Any) -> Decision | None: ...


__all__ = ["CoreContext", "Decision", "DecisionCore", "KINDS", "SCHEMA"]
