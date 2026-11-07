"""The rush specification and enumeration (moved out of ``bloonsim.decision``, 2026-11-07).

* :mod:`.lattice`: the rush lattice (``RushPlan``, ``PowerAvail``, ``SpacingOption``, ``Lattice``, ``dispatch``,
  ``lattice_for_state``, ``enumerate_for_state``, ``upcoming_threat_plans``, ``bloon_boost_power``,
  ``boost_power_of_names``, ``board_camo_detection``, ``warm_caches`` / ``clear_caches`` / ``catalogue_cached``);
  the pro rush profile it is judged against is ``rush_profile.json`` here (read by :mod:`.profiles` and
  ``search.evaluate``);
* :mod:`.profiles`: the pro rush profile (``RushProfile``, ``load_profile``, ``PROFILE_PATH``;
  ``python -m bloonsim.rush.profiles build``; ``decision/profiles.py`` until 2026-11-07);
* :mod:`.burst`: the pros' rush burst table (``rush_burst.json``: in-rush send gaps, boost lead, ``gaps_for``,
  ``boost_lead``, ``exit_boost_tick``, ``human_gap_s``, ``SLIP_CANCEL_S``; ``python -m bloonsim.rush.burst build``)
  and the executor timing tables ``human_timing.json`` (``tools/timing_tables.py``; read by ``screen.actuator``);
* :mod:`.powers`: when the pros use their powers (``power_use.json``: ``schedule_round``, ``reserve_round``,
  ``purchase_threshold``, ``eco_boost_round``; ``python -m bloonsim.rush.powers build``);
* :mod:`.enumerate`: the RUSH table's rows before their forks (PLAN_2026-11-07 §2.3, T2): ``enumerate_rushes(state,
  me, gd, funding)`` gives every rush we could send now as plain-data ``RushSpec`` rows (the ``RushPlan``, its
  funding tier L0 / L1 / L1b / L2:k from ``FundingTiers`` or ``funding_from_state``, family RBG / YP / BWZ / Lead /
  Rainbow / Ceramic / MOAB / BFB / ZOMG with shape and camo / regrow, the full count and the 3/4 and 1/2 fractions,
  spacing allout / human, Bloon Boost none / first / exit, the bait twin when his Tower Boost is ready, a stable
  ``key``), built per bloonset through ``lattice_for_state``; MOAB-class families from their first legal round;
  pruned per (tier, family), budgeted to ``MAX_SPECS`` (``enumeration_budget`` reports the counts). Not called by
  the live bot yet (the OffenceLab, T5, will fork these rows).

The submodules are not imported here: ``bloonsim.rush.burst`` stays a light import for the live executor.
"""

__all__ = ["burst", "lattice", "powers", "profiles"]  # not "enumerate": a star import would shadow the builtin
