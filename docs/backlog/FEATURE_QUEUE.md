# Feature queue (requested by the user 2026-10-17)

Read this at the start of a development session and pick items from it. Keep entries until they are done; mark
done items with the commit that finished them. Local file only (no cloud docs).

The order of work (phases A-E, hygiene) is in [`docs/ROADMAP.md`](../ROADMAP.md); this queue holds feature requests.

## 1. Live bot cursor and clicks on screen

Show, live, what the bot is doing with the mouse, so a human watching can follow it.

- Draw the bot's cursor position every frame (a distinct cursor sprite or crosshair).
- Mark every click or press: a short-lived ring or flash at the click point, with the action it belongs to
  (place / upgrade / sell / target / send / power / collect / aim).
- Show hover/drag paths too: drag-to-place, Dartling aim following the cursor, hover banana collection.
- Two places this is needed:
  - **Simulator UI** (`bloonsim/ui/`): when a bot plays (ScriptedPlayer / SearchPlayer), render its cursor and
    clicks. The actions come from `bloonsim/match/actions.py`; give the bot a cursor model (where its mouse is,
    moving between targets at a realistic speed) so the overlay matches what live play would look like.
  - **Live play on the real game** (`bloonsim/screen/`): a transparent overlay window (or the dry-run log viewer)
    that shows the planned and executed cursor positions and click times from the actuator, next to what the
    screen reader saw. Must never send input itself; display only.
- Optional: a click timeline strip (last ~10 s) with action labels.

## 2. Remove hiding of one side's bloons / towers

Hiding bloons or towers on one side of the screen is not a feature of the game: both fields are fully visible
to both players. Check what is still hidden and remove it.

- Where to look: `bloonsim/match/observation.py` (`VisibilityConfig`, `Visibility.HIDDEN`; opponent `towers` can be
  `None` "when hidden", opponent tower targeting, bloon health), `bloonsim/ui/hud.py:735` (draws "hidden"),
  `bloonsim/ui/app.py:43` (`debug_overlay` "reveals hidden info").
- Make opponent towers, upgrades and bloons visible by default in both the observation and the UI.
- Only keep hidden what the real client actually hides from a player (check in the game / binary, don't assume).
  Likely candidates that ARE hidden in the real game: the opponent's exact cash and income, the opponent's
  pending (not yet spawned) sends, and bloon health numbers. Verify each one before keeping it hidden.
- Update the decision layer / analysis if it relied on hidden opponent towers (`bloonsim/decision/belief.py`,
  `opponent.py`).

## 3. Real-time board analysis table in a corner

A small, always-on status table in a screen corner showing the bot's live analysis, refreshed as it thinks.

- Example rows:
  - **Rushes that would kill the opponent now** (from `analysis.find_weakness` / the decision layer's kill check):
    cheapest lethal rush (bloon type x count, camo/regrow, with/without Bloon Boost), its cost, and whether we can
    afford it now or in N seconds.
  - **Rushes that would break us** (threat check, `analysis.coverage`): worst affordable enemy rush, lives it
    would cost, and the planned fix.
  - Opponent estimated cash / income (with error bounds from `decision/opponent.py`).
  - Our eco plan: income, next eco send, time to the next planned buy (`analysis.eco`).
  - Power status: Tower Boost / Bloon Boost / Red Hot Spikes readiness and the plan for them.
  - Current decision and why (e.g. "saving for 12x regrow ceramics in 6 s").
- Show it in the simulator UI and in the live-play overlay. Keep it small and readable; colour rows by urgency.
- Data should come from what the bot actually computed (no extra simulation just for the table), with timestamps
  so stale analysis is visible.
