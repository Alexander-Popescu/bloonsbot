"""Re-export shim (2026-11-07): the instant reaction policy moved verbatim to :mod:`bloonsim.opponent.instant`, the
placement candidates to :mod:`bloonsim.maps_ai.placement`, the eco towers and their sell-back to
:mod:`bloonsim.economy.sells`. The decision-internal importers (killfinder, vulnfinder, counters, humanreact,
tools/proof.py, tools/build_defence_curve.py) keep importing from here; new code imports the new modules.

The names are the same objects (a monkeypatch must target :mod:`bloonsim.opponent.instant`, where the policy looks
them up)."""

from bloonsim.economy.sells import ECO_GROUP_SETS, ECO_TOWERS, _towers, sell_values  # noqa: F401
from bloonsim.maps_ai.placement import _PLACE_PLANNERS, _place_planner, placement_candidates  # noqa: F401
from bloonsim.opponent.instant import *  # noqa: F401,F403
from bloonsim.opponent.instant import (CATALOGUE_STATS, DEFENSIVE_CATEGORIES, ECO_MEMORY_TICKS,  # noqa: F401
                                       RED_HOT_SPIKES, RETRY_REASONS, RHS_FRACTION, TOWER_BOOST, TRIGGER_KINDS,
                                       _CATALOGUES, _CATALOGUES_SIZE, _POPS, _POWER_POLICY_FIELDS, _TRACK_POINTS,
                                       IntervalHeads, PolicyLog, PowerReserve, Reaction, ReactionConfig,
                                       ReactionPolicy, ReactionView, RushDetector, RushEvent, Trigger, _eco_spent,
                                       _is_purchase, _Issued, _other_cover, action_key, clear_catalogue_cache,
                                       field_fit, field_props, make_trigger, plan_classes, pop_props, pops,
                                       power_allowed, power_policy, power_price, power_ready_tick, reaction_catalogue,
                                       reaction_catalogue_cached, reaction_catalogue_key, reaction_set_key,
                                       reactions_by_key, rhs_point, rush_classes, sell_buy_actions, send_rbe,
                                       tower_damage, tower_pops, track_point, upgrades_native, with_delay)
from bloonsim.opponent.instant import __all__ as _instant_all

__all__ = list(_instant_all) + ["placement_candidates"]
