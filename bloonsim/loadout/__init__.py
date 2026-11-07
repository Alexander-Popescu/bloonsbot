"""The loadout: which towers the bot takes and the lines it plays with them (moved out of ``bloonsim/decision``,
2026-11-07).

Modules:

* :mod:`~bloonsim.loadout.loadouts` (was ``decision/loadouts.py``, with ``loadouts.json``): the loadout table and
  pick (``loadout_key``, ``MANUAL_AIM_TOWERS``, the pro-line lookup under ``plans/pro``);
* :mod:`~bloonsim.loadout.lines` (was ``decision/lines.py``, with ``bot_base.json`` and the ``plans/`` directory:
  ``plans/<map>.json``, ``plans/pro/<map>/<key>.json``, ``plans/pro/_pool``, ``plans/pro_full``): the stored lines,
  ``PLANS_DIR``, ``bot_config``;
* :mod:`~bloonsim.loadout.targeting` (was ``decision/targeting.py``): ``NO_TARGET_TYPES``, ``tower_options``,
  ``path_offsets``.
"""
