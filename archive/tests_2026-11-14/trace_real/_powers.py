"""Helpers of the power trace tests (ROADMAP A6 / A7, ``docs/ground_truth/PHASE_A_PLAN_2026-10-19.md`` §5 row
``sim-a-powers``).

* :func:`trace_config`: the ``MatchConfig``, ``GameData`` and auto tick offset that ``bloonsim.trace.diff.main``
  builds for a trace (same steps: recorded setup, ``diff._rules_powers``, spectator flag, round-1 alignment), for
  tests that step the sim themselves.
* :func:`power_uses`: every power use a trace records, as ``(frame, slot, power)`` from the trackers' ``uses``.
* :func:`run_diff_capturing`: ``diff.main(args)`` with the sim ``Match`` and the ``DiffReport`` captured, so a test
  can check what the run applied (power uses, modifier windows) besides "no divergence".
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Callable, Sequence


def trace_config(path: str | Path) -> tuple[Any, Any, int]:
    """(config, gd, offset) as ``diff.main`` derives them with ``--tick-offset auto`` (non-Sandbox traces)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace import diff
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(str(path))
    st = trace_setup(tr, load_game_data(), fit_map=True)
    gd = load_game_data(None, st.mode, st.ruleset)
    notes: list[str] = []
    loadouts = tuple(Loadout(tuple(st.towers[i]), tuple(diff._rules_powers(list(st.powers[i]), gd, i, notes)))
                     for i in (0, 1))
    cfg = MatchConfig(map_name=st.map_name, loadouts=loadouts, seed=0, map_sides=st.map_sides, mode=st.mode,
                      ruleset=st.ruleset, lottery_tower=st.lottery_tower, spectator=st.spectating,
                      local_slot=None if st.spectating else diff.client_local_slot(tr, st.mode == "Sandbox"))
    rt = diff.trace_round_start_tick(tr.frames(0))
    sst = diff.sim_round_start_tick(dataclasses.replace(cfg, spectator=False, local_slot=None), gd)
    assert rt is not None and sst is not None, "no round 1 in the trace or the sim"
    return cfg, gd, rt - sst


def power_uses(path: str | Path, until: int | None = None) -> list[tuple[int, int, str]]:
    """``(frame, slot, power)`` for every tracker ``uses`` increment, in frame order, up to frame ``until``."""
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(str(path))
    nm = Names.of_trace(tr)
    last: dict[tuple[int, str], int] = {}
    out = []
    for fr in tr.frames():
        if until is not None and fr.tick > until:
            break
        for p in fr.powers:
            name = nm.power(p["key"])
            k = (fr.slot, name)
            if k in last and p["uses"] > last[k]:
                out.extend((fr.tick, fr.slot, name) for _ in range(p["uses"] - last[k]))
            last[k] = p["uses"]
    return sorted(out)


@dataclasses.dataclass
class Pile:
    """One Red Hot Spikes pile as a trace records it: the new projectile with pierce 20 in the use frame whose owner
    is the transient power tower (never listed among the frame's towers, ES §9.4)."""

    slot: int
    task_id: int
    first: int  # use frame
    last: int  # last frame listed alive
    x: float
    y: float
    pierce: list[tuple[int, int]] = dataclasses.field(default_factory=list)  # (frame, pierce) at every change


def rhs_piles(path: str | Path, until: int | None = None,
              visit: Callable[[Any, Pile, int], None] | None = None) -> list[Pile]:
    """Every Red Hot Spikes pile up to frame ``until``; ``visit(frame, pile, old_pierce)`` is called on each pierce
    loss (with the whole frame, e.g. to look at the bloons near the pile)."""
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(str(path))
    nm = Names.of_trace(tr)
    uses: dict[int, int] = {}
    prev_ids: dict[int, set[int]] = {0: set(), 1: set()}
    piles: dict[tuple[int, int], Pile] = {}
    for fr in tr.frames():
        if until is not None and fr.tick > until:
            break
        s = fr.slot
        used = False
        for p in fr.powers:
            if nm.power(p["key"]) == "TrackPower_RedHotSpikes":
                used = s in uses and p["uses"] > uses[s]
                uses[s] = p["uses"]
        listed = {t["id"] for t in fr.towers}
        ids = set()
        for t in fr.tasks:
            if not t["is_projectile"]:
                continue
            ids.add(t["id"])
            key = (s, t["id"])
            if used and t["id"] not in prev_ids[s] and t["owner_tower_id"] not in listed and t["pierce"] == 20:
                piles[key] = Pile(s, t["id"], fr.tick, fr.tick, float(t["x"]), float(t["y"]), [(fr.tick, 20)])
            pile = piles.get(key)
            if pile is None or t["dead"]:
                continue
            pile.last = fr.tick
            old = pile.pierce[-1][1]
            if t["pierce"] != old:
                pile.pierce.append((fr.tick, int(t["pierce"])))
                if visit is not None and t["pierce"] < old:
                    visit(fr, pile, old)
        prev_ids[s] = ids
    return sorted(piles.values(), key=lambda p: (p.first, p.slot))


def round_starts(path: str | Path, slot: int, until: int | None = None) -> list[int]:
    """Frames in which ``slot``'s round number changes (round 1, 2, ...)."""
    from bloonsim.trace.reader import Trace

    out, last = [], None
    for fr in Trace.open(str(path)).frames(slot):
        if until is not None and fr.tick > until:
            break
        r = fr.round["round"] if fr.round else None
        if last is not None and r != last:
            out.append(fr.tick)
        last = r
    return out


@dataclasses.dataclass
class Captured:
    code: int
    report: Any = None
    match: Any = None


def run_diff_capturing(args: Sequence[str], monkeypatch: Any,
                       hooks: Sequence[Callable[[Any], None]] = ()) -> Captured:
    """``diff.main(args)``; the run's ``Match`` (from ``diff._new_match``) and ``DiffReport`` (from
    ``diff.run_diff``) are captured through ``monkeypatch``. ``hooks`` get the monkeypatch first (to wrap engine
    functions before the run)."""
    from bloonsim.trace import diff

    cap = Captured(code=-1)
    new_match, run_diff = diff._new_match, diff.run_diff

    def _nm(*a: Any, **k: Any) -> Any:
        m, rr = new_match(*a, **k)
        cap.match = m
        return m, rr

    def _rd(*a: Any, **k: Any) -> Any:
        cap.report = run_diff(*a, **k)
        return cap.report

    monkeypatch.setattr(diff, "_new_match", _nm)
    monkeypatch.setattr(diff, "run_diff", _rd)
    for h in hooks:
        h(monkeypatch)
    cap.code = diff.main(list(args))
    return cap


def accepted_power_uses(match: Any, offset: int) -> list[tuple[int, int, str]]:
    """``(frame, player, power)`` of the sim's accepted ``ActivatePower`` results; frame = tick index + offset (the
    diff compares frame ``t`` with the state after tick index ``t - offset``)."""
    from bloonsim.match.actions import ActivatePower

    return sorted((r.tick + offset, r.player, r.action.power) for r in match.state.action_results
                  if r.accepted and isinstance(r.action, ActivatePower))
