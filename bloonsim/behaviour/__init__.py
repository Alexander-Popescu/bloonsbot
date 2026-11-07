"""The behaviour: the decision player's versioned parameter vector, its score functions and its config block (moved
out of ``bloonsim/decision``, 2026-11-07; contents unchanged except import paths).

Modules:

* :mod:`~bloonsim.behaviour.spec` (was ``decision/behaviour.py``): :class:`Behaviour`, :func:`load_behaviour`,
  :func:`behaviour_source` / :func:`behaviour_for` / :func:`apply_behaviour`, the hooks (:class:`CheapPrior`),
  :class:`PlanPrior`, :class:`NetPolicy`, :func:`rank_eco_options` / :func:`eco_sends_limit`, :func:`line_hashes`;
  the behaviour files are ``behaviours/<name>.json`` (+ ``<name>.npz`` weights), ``BEHAVIOURS_DIR``;
* :mod:`~bloonsim.behaviour.config` (was ``decision/config.py``): :class:`SearchConfig`, ``PRESETS``,
  :func:`preset`, :func:`leak_tolerance`;
* :mod:`~bloonsim.behaviour.nets` (was ``decision/nets.py``): the numpy float32 nets a weights file builds
  (``MLP``, ``MLPScoreFn``, ``NetBundle``, ``net_fns_from_arrays``, ``weights_digest``);
* :mod:`~bloonsim.behaviour.forkprior` (was ``decision/forkprior.py``): the learned fork order of the
  ``plan_prior`` hook (``apply_prior``, ``floor_slots``, ``context_features``);
* :mod:`~bloonsim.behaviour.options` (was ``decision/options.py``): the margin options and ``PriorityPolicy``;
* :mod:`~bloonsim.behaviour.optype` / :mod:`~bloonsim.behaviour.optype_hooks` (were ``decision/optype.py`` /
  ``decision/optype_hooks.py``): the opponent-type posterior and the consumers' shared hooks (``TypeView``,
  ``typed_order``, ``compute_table``).

The names below resolve lazily (``bloonsim.behaviour.load_behaviour`` imports ``behaviour.spec`` on first use), so
importing the package costs nothing and never changes when the modules' imports run.
"""

from __future__ import annotations

import importlib
from typing import Any

_NAMES = {
    "ALIASES": "spec", "BEHAVIOURS_DIR": "spec", "Behaviour": "spec", "CheapPrior": "spec", "HOOKS": "spec",
    "NetPolicy": "spec", "PLANS_DIR": "spec", "POLICY_BLOCKS": "spec", "PlanPrior": "spec",
    "TOLERANCE_ZERO_FROM_ROUND": "spec", "apply_behaviour": "spec", "available": "spec", "behaviour_for": "spec",
    "behaviour_source": "spec", "eco_sends_limit": "spec", "line_hashes": "spec", "load_behaviour": "spec",
    "rank_eco_options": "spec", "resolve_path": "spec",
    "PRESETS": "config", "SearchConfig": "config", "leak_tolerance": "config", "preset": "config",
}

__all__ = sorted(_NAMES)


def __getattr__(name: str) -> Any:
    mod = _NAMES.get(name)
    if mod is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f"{__name__}.{mod}"), name)
