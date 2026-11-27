"""The full-tick C++ engine (``bloonsim._cfull``): the whole tick in C++ for fast rollouts.  [perf]

The Python engine (``bloonsim.engine`` / ``bloonsim.match``) stays the reference. This package moves a ``MatchState``
into the C++ state and back, bit for bit (``state_digest`` equal):

* :mod:`bloonsim.fast.static`: GameData -> the C++ static tables (compiled once per GameData);
* :mod:`bloonsim.fast.bridge`: ``MatchState`` <-> ``Sim`` (import, export in place), and the support check:
  a state the C++ engine cannot simulate yet (an entity, task or status type it does not model, or a tower type
  outside ``bridge.NATIVE_TOWER_TYPES``) is refused up front with a :class:`FallbackReason` and runs on Python
  instead, never diverging silently;
* :mod:`bloonsim.fast.rollout`: :class:`~bloonsim.fast.rollout.Rollout`, a stepper for lookahead rollouts (C++ state,
  memcpy-style clone, cheap accessors, sends / Bloon Boost applied natively).

``MatchConfig.core = "cpp_full"`` runs a ``Match`` through this engine (with automatic fallback to Python for what it
does not support). Build: ``python tools/build_core.py`` (``--only full``). See docs/simulator/PERFORMANCE.md §9
"Bridge".

No silent fallback [C5]: ``Rollout(require_native=True)``, ``Match.require_native = True`` (``drive.make_strict``),
``run_what_ifs(require_native=True)`` or ``BLOONSIM_REQUIRE_NATIVE=1`` raise :class:`NativeRequired` the first time
a tick would run on Python; :func:`training_check` refuses a training configuration up front (extension missing or
stale, a loadout tower outside the native set, a config the C++ engine never runs). Training runs matches through
the process pool ``bloonsim.match.pool.run_matches``; :func:`state_hash` / ``Rollout.state_hash`` is the cheap
native 64-bit hash for sampling checks (not the Python ``state_digest``).
"""

from __future__ import annotations

import os
from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig

#: ABI of bloonsim/cpp/full this Python code calls; a stale build is ignored
ABI = 28  # [redeploy] (24) the side pack's mask modifiers, the AirState redeploy tuple; 25: the "transfer_game" live
# tuple and the TransferGame node (code 55); 26: [limited] the player pack's PlayerState.limited; 27: [pw-bloon] the
# bloons pack's upgrade_to (29 items); 28: [ug-hold] ug_hold values are a bool, the route tuple's gaps / ug_raw

#: why ``lib`` is None ("" when the extension loaded)
LOAD_ERROR = ""
try:  # pragma: no cover - depends on the local build
    from bloonsim import _cfull as lib  # type: ignore[attr-defined]
except ImportError as _e:  # not built
    lib = None  # type: ignore[assignment]
    LOAD_ERROR = f"bloonsim._cfull is not built (run tools/build_core.py): {_e}"
if lib is not None and getattr(lib, "ABI", None) != ABI:  # pragma: no cover
    import warnings

    LOAD_ERROR = (f"bloonsim._cfull ABI {getattr(lib, 'ABI', None)} != {ABI}: stale build ignored (run "
                  "tools/build_core.py)")
    warnings.warn(LOAD_ERROR, RuntimeWarning, stacklevel=1)
    lib = None


def available() -> bool:
    """True when the full-tick extension is built and importable."""
    return lib is not None


# ------------------------------------------------------------------------------------------------------------------
# fallback reasons
# ------------------------------------------------------------------------------------------------------------------

#: The fallback reason kinds (``FallbackReason.kind``):
#:
#: * ``extension``: ``bloonsim._cfull`` missing or stale (ABI mismatch, or [C7] sources changed after the build);
#: * ``disabled``: the C++ engine is switched off for this stepper (``Rollout(native=False)``, phase overrides);
#: * ``tower_type``: a placed tower whose type is not in ``bridge.NATIVE_TOWER_TYPES``;
#: * ``tower_state``: a native-type tower in a state the C++ engine does not model (sub-tower / aircraft, modifiers,
#:   bank / store, lifetime, flags, manual aim, weapon private keys);
#: * ``spec``: the compiled tower spec is unsupported (``static.ensure_spec`` raised ``SpecUnsupported``: an unported
#:   task type, movement, status, weapon flag ...);
#: * ``task``: a live task the C++ engine does not model (non-projectile, projectile kind / movement / reference);
#: * ``homing``: homing projectiles on a field;
#: * ``status``: a bloon status (bit, params, field types, DoT / source tower);
#: * ``bloons``: other bloon-table content (engine flags, overflow types);
#: * ``spawn_modifier``: spawn modifiers / wave modifiers / Bloon powers the C++ engine does not apply;
#: * ``power``: a power loadout or network payload the C++ engine does not apply;
#: * ``network``: a network message kind the C++ engine does not deliver;
#: * ``config``: non-default UnknownsConfig, mode / ruleset differing from GameData, Sandbox, spectator;
#: * ``stats``: a stats dict value the C++ state cannot hold;
#: * ``round``: round state the C++ engine cannot hold;
#: * ``action``: a due action the C++ engine does not apply (anything but SendBloons / a native Bloon power);
#: * ``import``: the state passed the check but the C++ import refused it;
#: * ``observation``: [D] an Observation field the native builder (``Sim.observation``, fs_obs.cpp) does not produce,
#:   so ``Rollout.observe`` used the Python builder on the exported state (the engine itself stays native).
REASON_KINDS = ("extension", "disabled", "tower_type", "tower_state", "spec", "task", "homing", "status", "bloons",
                "spawn_modifier", "power", "network", "config", "stats", "round", "action", "import", "observation")


class FallbackReason(str):
    """Why a state (or tick) runs on the Python engine: ``kind`` (one of :data:`REASON_KINDS`), ``detail`` (human
    text) and ``tower_id`` (the tower concerned, or None).

    It *is* a ``str`` (its value is ``detail``), so code comparing reasons with strings keeps working; use
    :attr:`label` for ``"kind: detail"`` and the attributes for structured handling. Picklable (crosses process
    boundaries inside :class:`NativeRequired`)."""

    kind: str
    detail: str
    tower_id: int | None

    def __new__(cls, kind: str, detail: str = "", tower_id: int | None = None) -> "FallbackReason":
        s = super().__new__(cls, detail or kind)
        s.kind = kind
        s.detail = detail or kind
        s.tower_id = tower_id
        return s

    def __getnewargs__(self) -> tuple[Any, ...]:  # pickle
        return (self.kind, self.detail, self.tower_id)

    def counted(self) -> "FallbackReason":
        """The counter key: the same reason without ``tower_id`` (one entry per kind + detail)."""
        return self if self.tower_id is None else FallbackReason(self.kind, self.detail)

    @property
    def label(self) -> str:
        t = f" (tower {self.tower_id})" if self.tower_id is not None else ""
        return f"{self.kind}: {self.detail}{t}"

    def __repr__(self) -> str:
        t = f", tower_id={self.tower_id}" if self.tower_id is not None else ""
        return f"FallbackReason({self.kind!r}, {self.detail!r}{t})"


class Unsupported(Exception):
    """The state holds something the C++ engine does not simulate yet (``reason``: a :class:`FallbackReason`)."""

    def __init__(self, reason: Any) -> None:
        if not isinstance(reason, FallbackReason):
            reason = FallbackReason("import", str(reason))
        super().__init__(reason)
        self.reason: FallbackReason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.reason,))


class NativeRequired(RuntimeError):
    """A strict (``require_native``) run met a tick that would run on Python, or :func:`training_check` refused a
    configuration. ``reason`` is the first :class:`FallbackReason`, ``reasons`` all of them; ``tick`` the state tick
    when it was raised by a stepper (None from :func:`training_check`)."""

    def __init__(self, reason: Any, reasons: tuple[Any, ...] = (), tick: int | None = None) -> None:
        if not isinstance(reason, FallbackReason):
            reason = FallbackReason("disabled", str(reason))
        self.reason: FallbackReason = reason
        self.reasons: tuple[FallbackReason, ...] = tuple(reasons) or (reason,)
        self.tick = tick
        at = f" at tick {tick}" if tick is not None else ""
        more = f" (+{len(self.reasons) - 1} more: " + "; ".join(r.label for r in self.reasons[1:]) + ")" \
            if len(self.reasons) > 1 else ""
        super().__init__(f"native C++ engine required{at}, but {reason.label}{more}")

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.reason, self.reasons, self.tick))


#: process-wide count of the ticks run on Python by a C++-capable stepper (Rollout / ``core="cpp_full"``), by kind
FALLBACK_TICKS: "Counter[str]" = Counter()

#: environment switch: "1" makes every Rollout / cpp_full Match strict unless told otherwise
REQUIRE_NATIVE_ENV = "BLOONSIM_REQUIRE_NATIVE"


def strict_default() -> bool:
    """``BLOONSIM_REQUIRE_NATIVE`` is set to a true value (1 / true / yes / on)."""
    return os.environ.get(REQUIRE_NATIVE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def build_info() -> dict[str, Any]:
    """[C7] The build stamp of the loaded extension (``_cfull.BUILD_INFO``: compiler, flags, Python / numpy versions,
    ABI, source hash, toolchain pin verdict; ``tools/build_core.py``); {} when not loaded or built before C7."""
    import json

    raw = getattr(lib, "BUILD_INFO", None) if lib is not None else None
    try:
        return dict(json.loads(raw)) if raw else {}
    except (TypeError, ValueError):
        return {}


def stale_build_problem() -> FallbackReason | None:
    """[C7] Kind ``extension`` when the loaded extension is older than its sources (a file in ``bloonsim/cpp/full``
    newer than the library and hashing differently from the build's stamp), else None."""
    if lib is None:
        return None
    from bloonsim import toolchain

    why = toolchain.stale_reason(getattr(lib, "__file__", None), build_info())
    return FallbackReason("extension", why) if why else None


def extension_problem() -> FallbackReason | None:
    """None when ``bloonsim._cfull`` is loaded and current, else why not (kind ``extension``: missing, stale ABI, or
    [C7] a stale build whose sources changed after it was built: ``training_check`` refuses it)."""
    if lib is not None:
        return stale_build_problem()
    return FallbackReason("extension", LOAD_ERROR or "bloonsim._cfull is not built (run tools/build_core.py)")


def require_extension() -> Any:
    """The extension module; :class:`NativeRequired` when it is missing or stale."""
    why = extension_problem()
    if why is not None:
        raise NativeRequired(why)
    return lib


def compiled_problem() -> str:
    """"" when both compiled engines are loaded and current (``bloonsim._ccore``, ``bloonsim._cfull``), else which
    one is not and how to rebuild it. Without them a think runs on the Python engine (seconds, not milliseconds)."""
    from bloonsim import core

    why = [] if core.available() else ["bloonsim._ccore is not loaded (missing, or its ABI is not "
                                       f"core.ABI {core.ABI}: stale build ignored)"]
    ext = extension_problem()
    if ext is not None:
        why.append(ext.detail)
    if not why:
        return ""
    return ("; ".join(why) + ". Rebuild: python3 -I \"<main>/tools/venv_run.py\" \"<this worktree>\" "
            "tools/build_core.py")


def lib_or_raise() -> Any:
    if lib is None:
        raise RuntimeError(LOAD_ERROR or "bloonsim._cfull is not built (run tools/build_core.py)")
    return lib


def format_counts(counts: "Counter[Any] | dict[Any, int]", limit: int = 12) -> str:
    """``"N ticks: label; ..."`` for a fallback counter (most frequent first), "" when empty."""
    if not counts:
        return ""
    items = sorted(counts.items(), key=lambda kv: -kv[1])
    parts = [f"{n} x {getattr(r, 'label', r)}" for r, n in items[:limit]]
    if len(items) > limit:
        parts.append(f"... {len(items) - limit} more")
    return "; ".join(parts)


# ------------------------------------------------------------------------------------------------------------------
# training gate
# ------------------------------------------------------------------------------------------------------------------

def _upgrade_sequences(gd: "GameData", type_name: str) -> list[tuple[int, ...]]:
    """Every purchase order of every legal upgrade combo of ``type_name`` (``()`` first)."""
    from itertools import combinations

    td = gd.towers.get(type_name)
    combos = list(getattr(td, "legal_combos", None) or [(0, 0)])
    out: list[tuple[int, ...]] = [()]
    seen = {()}
    prices = getattr(td, "upgrade_prices", ((), ()))
    for a, b in combos:
        if a > len(prices[0]) or b > len(prices[1]):
            continue
        n = a + b
        for ones in combinations(range(n), b):
            seq = tuple(1 if i in ones else 0 for i in range(n))
            if seq not in seen:
                seen.add(seq)
                out.append(seq)
    return out


def native_problems(config: "MatchConfig", gd: "GameData", *, upgrades: bool = False) -> list[FallbackReason]:
    """Everything that would make a match of ``config`` run on Python: the extension, the config, every loadout
    tower outside ``bridge.NATIVE_TOWER_TYPES``, and every native loadout type whose base spec does not compile (with
    ``upgrades``: whose spec does not compile at some legal upgrade sequence; the first such sequence is reported).
    Empty = a training run can start strict."""
    out: list[FallbackReason] = []
    ext = extension_problem()
    if ext is not None:
        out.append(ext)
    from bloonsim.fast import bridge

    why = bridge.config_reason(config, gd)
    if why is not None:
        out.append(why)
    types: list[str] = []
    for lo in config.loadouts:
        for t in lo.towers:
            if t not in types:
                types.append(t)
    for t in types:
        if not bridge.tower_type_native(t):
            out.append(bridge.tower_type_reason(t))
            continue
        if ext is not None:
            continue  # specs compile into the extension's Data
        seqs = _upgrade_sequences(gd, t) if upgrades else [()]
        for seq in seqs:
            try:
                r = bridge.spec_reason(gd, t, seq)
            except (LookupError, ValueError, TypeError) as e:  # an upgrade order GameData does not resolve
                r = FallbackReason("spec", f"{t}{tuple(seq)}: {type(e).__name__}: {e}")
            if r is not None:
                out.append(r)
                break  # one reason per tower type
    return out


def training_check(config: "MatchConfig", gd: "GameData", *, upgrades: bool = False) -> None:
    """Fail hard (:class:`NativeRequired`, every reason listed) unless a match of ``config`` can start on the C++
    engine: the extension is built with the right ABI, the config is one the C++ engine runs, and every loadout tower
    type is in ``bridge.NATIVE_TOWER_TYPES`` with a compilable base spec (``upgrades=True``: at every legal upgrade
    sequence). What only shows up later (an upgrade whose spec does not compile, an action the C++ engine does not
    apply yet, C3) is caught per tick by ``require_native`` steppers."""
    probs = native_problems(config, gd, upgrades=upgrades)
    if probs:
        raise NativeRequired(probs[0], tuple(probs))


def state_hash(ms: Any, gd: "GameData", *, logs: bool = False) -> int:
    """[C5] The native 64-bit ``Sim.state_hash`` of a ``MatchState`` (imported into a temporary Sim; raises
    :class:`Unsupported` when the C++ engine cannot hold it). It hashes the export pack in C++ (every field the
    export writes, in pack order): not the Python ``state_digest``, but stable across runs and processes and equal
    across clones, and equal for a Python-stepped state and the C++-stepped one at the same tick. ``logs=True`` also
    hashes the event / action-result logs collected since the last export (always empty right after an import)."""
    from bloonsim.fast import bridge

    sim = bridge.to_sim(ms, gd)
    if not hasattr(sim, "state_hash"):  # pragma: no cover - a build older than this Python code
        raise NativeRequired(FallbackReason("extension", "bloonsim._cfull has no state_hash (run tools/build_core.py)"))
    return int(sim.state_hash(logs=logs))


def __getattr__(name: str) -> Any:
    if name == "Rollout":  # lazy: importing bloonsim.fast (bloonsim.core does) must not pull in the match layer
        import importlib

        return importlib.import_module("bloonsim.fast.rollout").Rollout
    raise AttributeError(name)
