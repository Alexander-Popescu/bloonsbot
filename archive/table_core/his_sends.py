"""His sends against us, read one way for every reader (the review of core-next, 2026-11-13, item 1: the farm-sale gate
``rules.RuleCoreV2._rush_on_field`` and the DefenceLab's re-base trigger ``runner.LabRunner._new_send`` read them
differently: one ignored the waves in network flight and took a queued wave without a ``sent`` flag as sent, the other
counted the flight and took it as natural).

:func:`his_sends` returns, for side ``me``'s field, the sends of his (``1 - me``) in all three places a send can be:

* **in flight**: ``sent_wave`` network messages he posted and our field has not received yet (``state.network``);
* **queued**: the waves in our send queue (``sides[me].spawner.send_queue``) whose sender is him. The engine keeps only
  sent waves in that queue (the natural waves are ``natural_waves``), so a wave without a ``sent`` attribute is a sent
  one; a wave that says ``sent=False`` is not counted;
* **on our field**: the sent bloons alive on our track (``bloons.alive & bloons.sent``).

Each with its RBE (a wave in flight: the send's quantity x its bloon's RBE; a queued wave: its remaining count x its
bloon's RBE), and his purchase counter ``players[him].stats["sends"]`` (None when the state keeps none). ``keys`` are
(1, posted tick, seq) for a wave in flight and (0, queued tick, bloonset) for a queued one: the re-base trigger compares
them across states. A state that cannot be read gives what could be read (``ok`` False when nothing could).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HisSends:
    """His sends against our field (module docstring)."""

    counter: int | None
    keys: frozenset
    rbe_flight: float
    rbe_queue: float
    rbe_field: float
    ok: bool = True

    @property
    def rbe(self) -> float:
        """The RBE of his sends in flight, queued and on our field."""
        return float(self.rbe_flight) + float(self.rbe_queue) + float(self.rbe_field)

    @property
    def flying(self) -> int:
        return sum(1 for k in self.keys if k[0] == 1)


def _bloon_rbe(gd: Any, bloon: str) -> float:
    try:
        bd = gd.bloons.get(str(bloon))
        return float(bd.rbe) if bd is not None else 1.0
    except Exception:  # noqa: BLE001 - no game data: one per bloon
        return 1.0


def his_sends(state: Any, me: int, gd: Any = None) -> HisSends:
    """His (``1 - me``) sends in flight toward our field, in our send queue and alive on our track (module
    docstring). ``gd``: the game data for the RBEs (None: the RBEs are 0, the counter and keys are read)."""
    me = int(me)
    him = 1 - me
    ok = False
    try:
        n = (getattr(state.players[him], "stats", None) or {}).get("sends")
        n = None if n is None else int(n)
        ok = True
    except Exception:  # noqa: BLE001 - a stand-in state
        n = None
    keys: set = set()
    flight = queue = field_rbe = 0.0
    try:
        for m in getattr(state, "network", ()) or ():
            if getattr(m, "kind", "") == "sent_wave" and int(m.sender) == him:
                keys.add((1, int(m.posted_tick), int(m.seq)))
                if gd is not None:
                    try:
                        sd = gd.send(str((m.payload or {})["bloonset"]))
                        flight += float(int(sd.quantity)) * _bloon_rbe(gd, sd.bloon)
                    except Exception:  # noqa: BLE001 - an unknown set: counted, not priced
                        pass
        ok = True
    except Exception:  # noqa: BLE001 - a stand-in state
        pass
    try:
        for w in state.sides[me].spawner.send_queue:
            if not getattr(w, "sent", True):
                continue
            snd = getattr(w, "sender", him)
            if snd is not None and int(snd) != him:
                continue
            keys.add((0, int(getattr(w, "queued_tick", -1)), str(getattr(w, "bloonset", ""))))
            if gd is not None and int(getattr(w, "remaining_count", 0)) > 0:
                queue += float(int(w.remaining_count)) * _bloon_rbe(gd, w.bloon)
        ok = True
    except Exception:  # noqa: BLE001 - a stand-in state
        pass
    if gd is not None:
        try:
            import numpy as np

            b = state.sides[me].bloons
            k = int(b.n)
            if k:
                table = np.asarray([float(gd.bloons[o].rbe) for o in gd.bloon_order], dtype=np.float64)
                on = np.asarray(b.alive[:k], dtype=bool) & np.asarray(b.sent[:k], dtype=bool)
                if on.any():
                    field_rbe = float(table[np.asarray(b.type_idx[:k])[on]].sum())
            ok = True
        except Exception:  # noqa: BLE001 - a stand-in state
            pass
    return HisSends(counter=n, keys=frozenset(keys), rbe_flight=float(flight), rbe_queue=float(queue),
                    rbe_field=float(field_rbe), ok=ok)


__all__ = ["HisSends", "his_sends"]
