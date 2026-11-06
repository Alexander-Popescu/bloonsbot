"""The live Observation: the engine's ``build_observation`` on the state imported from memory.  [IO]

There is no second Observation builder: :func:`build_observation_from_snapshot` imports the snapshot
(:class:`bloonsim.live.importer.Importer`, once per snapshot) and returns
``match.observation.build_observation(ms, gd, player, VisibilityConfig.memory(), since_tick)`` on it, the same
frozen dataclass the headless engine and the native builder return (equal field by field: ``tests/live``).

Values the client holds only at the 2 s net-tick cadence (the opponent's cash and income) come as the mirror holds
them; their age is not part of the ``Observation`` (the dataclass is the engine's, unchanged): :func:`ages` returns
it beside the Observation (``MemoryFeed`` stamps it on each step), exact on a v6 trace whose recorder hooked the net
tick (``ObservationAges.opponent_cash_exact``). No interpolation happens here: the belief layer keeps the intervals.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.live.importer import Importer
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import Observation

_MEMORY_VIS: list["VisibilityConfig"] = []


def memory_visibility() -> "VisibilityConfig":
    """``VisibilityConfig.memory()`` (one shared object, so the native path's per-object pack cache hits)."""
    if not _MEMORY_VIS:
        from bloonsim.match.config import VisibilityConfig

        _MEMORY_VIS.append(VisibilityConfig.memory())
    return _MEMORY_VIS[0]


def _importer_of(snapshot: "LiveSnapshot", importer: "Importer | None") -> "Importer":
    imp = importer if importer is not None else snapshot.extra.get("importer")
    if imp is None:
        raise ValueError("build_observation_from_snapshot needs the match's Importer (argument or "
                         "snapshot.extra['importer'])")
    return imp


def import_snapshot(snapshot: "LiveSnapshot", importer: "Importer") -> None:
    """Import ``snapshot`` once (several players / calls on the same snapshot share the import)."""
    if importer.__dict__.get("_last_seq") != (id(snapshot), snapshot.seq):
        importer.update(snapshot)
        importer.__dict__["_last_seq"] = (id(snapshot), snapshot.seq)


def build_observation_from_snapshot(snapshot: "LiveSnapshot", player: int, since_tick: int,
                                    importer: "Importer | None" = None,
                                    visibility: "VisibilityConfig | None" = None) -> "Observation":
    """The engine Observation of ``player`` for the client state in ``snapshot`` (``VisibilityConfig.memory()``
    unless ``visibility`` is given). Snapshots must be fed in tick order (the importer keeps the history that events
    and ``own_field_sends`` need)."""
    from bloonsim.match.observation import build_observation, with_flight_paths

    imp = _importer_of(snapshot, importer)
    import_snapshot(snapshot, imp)
    vis = visibility if visibility is not None else memory_visibility()
    return with_flight_paths(build_observation(imp.ms, imp.gd, int(player), vis, int(since_tick)), imp.ms)


@dataclass(frozen=True, slots=True)
class ObservationAges:
    """Ages in ticks of the values a player sees at a coarser cadence than the tick: the opponent's cash and income
    (ticks since the last net tick on the mirror; None before the first one).

    ``opponent_cash_exact``: the age is exact (the last net tick is a v6 ``nettick`` record from the recorder's
    ``HandleGameNetTick`` hook); False: an upper bound (detected from the mirror's cash / income changes,
    ``Importer._net_tick``, or a record with ``source`` 1). ``net_source``: the last record's ``source`` (0 hook,
    1 detected by the recorder), None without records (v1-v5 traces, Training)."""

    opponent_cash_age_ticks: int | None
    opponent_income_age_ticks: int | None
    opponent_cash_exact: bool = False
    net_source: int | None = None


def ages(importer: "Importer", player: int) -> ObservationAges:
    s = 1 - int(player)
    a = importer.net_age(s)
    src = (getattr(importer, "net_source", None) or [None, None])[s]
    exact = getattr(importer, "net_exact", None)
    return ObservationAges(a, a, opponent_cash_exact=bool(exact(s)) if callable(exact) else False, net_source=src)
