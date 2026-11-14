"""M9 (``docs/league/DECISION_DESIGN_2026-11-13.md`` §11): his side acts in our line forks.

``HisSidePolicy`` plays his field inside a line fork (``VulnForker.run_vuln`` drives it beside our own policy, from
the line policy's ``his_policy``), with his real cash, loadout and board:

1. **typed**: his fitted defender type (``opponent.policy.OpponentPolicy`` of the belief's top type, latency and
   spend at their medians) where it triggers (a non-eco wave of ours started on his field);
2. **mirror**: the bot's own reaction policy run for his seat (``opponent.instant.ReactionPolicy`` armed with his
   monotone catalogue, the line forks' gate ``pi_react_rbe``), triggered by leaks on his field and by our waves
   there, eco waves included (no eco-stream exemption, no scan gate);
3. **economy** between reactions: the continuation our own lines use (``decision_core.line_policy.LinePolicy`` with
   no steps: the best farm tier / new farm by its closed-form gain), on his board with his farm spots, so he does
   not sit on unspent income (the fitted types carry no economy line of their own: [A-HIS]).

``mode`` (``RuleCoreV2.line_his_policy``): "static" (none of this: today's fork), "typed", "mirror",
"typed+mirror". Each part reads every action result (each matches its own). Plain data: pickled to the fork workers.
"""

from __future__ import annotations

import copy
from typing import Any, Sequence

MODES = ("static", "typed", "mirror", "typed+mirror")


class HisSidePolicy:
    """His side's policy in a line fork (module docstring)."""

    plan_free = True

    def __init__(self, *, typed: Any = None, mirror: Any = None, cont: Any = None, mode: str = "typed+mirror") -> None:
        self.typed = typed
        self.mirror = mirror
        self.cont = cont
        self.mode = str(mode)
        self.log: list[tuple[int, str, int]] = []  # (tick, part, actions issued)

    @property
    def idle(self) -> bool:
        return all(p is None or bool(getattr(p, "idle", True)) for p in (self.typed, self.mirror, self.cont))

    @property
    def wants_towers(self) -> bool:
        return any(p is not None and bool(getattr(p, "wants_towers", False))
                   for p in (self.typed, self.mirror, self.cont))

    def fork_copy(self, *_a: Any, **_k: Any) -> "HisSidePolicy":
        out = copy.copy(self)
        out.typed = None if self.typed is None else self.typed.fork_copy()
        out.mirror = None if self.mirror is None else self.mirror.fork_copy()
        out.cont = None if self.cont is None else self.cont.fork_copy()
        out.log = list(self.log)
        return out

    def decide(self, view: Any) -> list[Any]:
        now = int(getattr(view, "tick", 0) or 0)
        for name in ("typed", "mirror"):
            p = getattr(self, name)
            if p is None:
                continue
            try:
                acts = list(p.decide(view) or ())
            except Exception:  # noqa: BLE001 - a part that fails leaves the fork (his side plays on without it)
                setattr(self, name, None)
                acts = []
            if acts:
                self.log.append((now, name, len(acts)))
                if self.cont is not None:
                    self.cont._line_decide(view, issue=False)  # its results are still read
                return acts
        if self.cont is None:
            return []
        try:
            acts = list(self.cont.decide(view) or ())
        except Exception:  # noqa: BLE001
            self.cont, acts = None, []
        if acts:
            self.log.append((now, "eco", len(acts)))
        return acts


def make_his_policy(state: Any, me: int, gd: Any, *, mode: str, his_loadout: Sequence[str], belief: Any = None,
                    gate_rbe: float | None = None, value_rounds: float, sell_mod: float, tick: int,
                    notes: list[str] | None = None) -> HisSidePolicy | None:
    """His side's policy for the line forks of a root (``me`` = our seat; None for "static" or when no part can be
    built). Notes say what was left out."""
    from dataclasses import replace

    mode = str(mode)
    if mode not in MODES or mode == "static":
        return None
    him = 1 - int(me)
    notes = notes if notes is not None else []
    typed = mirror = cont = None
    if "typed" in mode and belief is not None:
        try:
            from bloonsim.opponent.policy import make_policy
            from bloonsim.opponent.types import band_of

            name = str(belief.top())
            dt = dict(getattr(belief, "types", {}) or {}).get(name)
            if dt is not None:
                band = band_of(int(state.round.current or state.sides[him].round.round or 1))
                typed = make_policy(dt, state, him, gd, band=band, cls=None, u_latency=0.5, u_spend=0.5,
                                    tick0=int(tick), loadout=tuple(his_loadout))
            else:
                notes.append(f"his typed policy: no type {name!r}")
        except Exception as e:  # noqa: BLE001
            notes.append(f"his typed policy: {type(e).__name__}: {e}")
    if "mirror" in mode:
        try:
            from bloonsim.opponent.instant import ReactionConfig, ReactionPolicy, reaction_catalogue
            from bloonsim.search.evaluate import P1_KINDS

            cfg = ReactionConfig(sell_rush_only=True)
            # his field: a leak or our waves (eco ones included) trigger it; no scan gate (the scan is ours)
            cfg = replace(cfg, on_leak=True, eco_stream_max_rbe=0.0, scan_gated=False)
            base = ReactionPolicy(gd, him, cfg)
            cat = reaction_catalogue(state, gd, him, cfg)
            joint = tuple(r for r in cat if r.kind in P1_KINDS)
            if joint:
                mirror = base.fork_copy()
                if gate_rbe is None:
                    mirror.arm(joint, from_tick=int(tick))
                else:
                    mirror.arm(joint, from_tick=int(tick), gate_rbe=float(gate_rbe))
            else:
                notes.append("his mirror: no monotone reaction in his catalogue")
        except Exception as e:  # noqa: BLE001
            notes.append(f"his mirror: {type(e).__name__}: {e}")
    try:
        from bloonsim.decision_core import options as O

        spots = O.continuation_farm_spots(state, him, gd, tuple(his_loadout))
        cont = O.make_line_policy(None, state, him, gd, tuple(his_loadout), value_rounds=value_rounds,
                                  sell_mod=sell_mod, farm_spots=spots, stop_round=None)
        if getattr(cont, "cont", None) is None:
            notes.append("his economy: no continuation (no eco tower in his loadout)")
    except Exception as e:  # noqa: BLE001
        notes.append(f"his economy: {type(e).__name__}: {e}")
        cont = None
    if typed is None and mirror is None and cont is None:
        return None
    return HisSidePolicy(typed=typed, mirror=mirror, cont=cont, mode=mode)


__all__ = ["HisSidePolicy", "MODES", "make_his_policy"]
