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
  ``purchase_threshold``, ``eco_boost_round``; ``python -m bloonsim.rush.powers build``).

The submodules are not imported here: ``bloonsim.rush.burst`` stays a light import for the live executor.
"""

__all__ = ["burst", "lattice", "powers", "profiles"]
