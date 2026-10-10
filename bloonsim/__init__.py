"""bloonsim: deterministic simulator of Bloons TD Battles 1 (Steam/macOS 6.24).

Rules in scope: Assault mode, Boosts Only arena (ruleset ``FreePowerups_BoostsOnly``).
Architecture: ``docs/simulator/ARCHITECTURE.md``. Work split: ``docs/simulator/WORK_BREAKDOWN.md``.

Layering (imports only point downward): data <- engine <- match <- players <- ui.
"""

__version__ = "0.0.1"

#: Game build the data and research describe.
GAME_VERSION = "6.24"

__all__ = ["__version__", "GAME_VERSION"]
