# Limited towers (STowerInfo LimitedAmount): binary readings and the port (2026-11-26)

Database `game_data/ida/limited.i64` (`tools/ida_run.py --db limited`). Sim: Python `bloonsim/match/state.py`
(`PlayerState.limited`), `bloonsim/match/match.py` (`limited_towers`, `new_state`, `_do_place`),
`bloonsim/match/actions.py` (`RejectReason.LIMITED_TOWER`), `bloonsim/match/observation.py`
(`PlayerView.limited_towers`); C++ `bloonsim/cpp/full/fs.h` (`Player::limited`), `fs_actions.cpp do_place`,
`fs_io.cpp player_from / player_to` (player pack item 19), `fs_obs.cpp limited_towers`, `fullsim.cpp` state hash;
the bridge `bloonsim/fast/bridge.py` (`_player_pack`, `_player_unpack`); native ABI 26. Check:
`tests/fast/test_limited_native.py`.

## Which towers (6.24 data, `tools/data_keys.py . LimitedAmount`)

- `TowerDefinitions/RoadSpikes.tower`: 10. The only loadout tower with the key.
- The 13 `TrackPower_*.tower` files (1 to 10): power towers, never in a loadout list.

## When the count is set up

- STowerInfo ctor @0x1000a69ce: +0x4c "TI_LA" = LimitedAmount.
- `CGame::LoadSetup` @0x100215094 (from `CGame::ResetGame` @0x100214944): for each tower name of the setup's tower
  list (+0x70, from the player packet's tower names), LimitedAmount > 0 -> (type, LimitedAmount) appended to the
  setup's limited list (+0x40). `CGameProfile::StartGame` @0x10024e100 copies it into the profile's limited map
  (+0x170; a `std::map<u64, CCryptVar<u32>>`, key the tower type flag).
- `CGame::ResetGame` then: the profile's category-2 power (`GetPowerInfoForCategory(2)`) adds its tower type with
  `Count (+0x14c) - GetLimitedTowersRemaining(type)` through `CGameProfile::AddLimitedTower` @0x10024efd8 (adds to an
  existing entry, else inserts). AddLimitedTower has no other caller.
- Sim: `match.limited_towers(gd, loadout)` -> `PlayerState.limited` {tower: LimitedAmount} in loadout order, set by
  `new_state` for each player from its own loadout.

## What uses one, and what does not

- `tower_placement::buy_tower` @0x10053d749 (the owner's placement): with rules +0x3b8 == 1 nothing is used (and the
  tower costs nothing); else an inventory tower (`TryUseInventoryTower`) returns before it; else `IsLimitedTower` ->
  `UseLimitedTower` @0x10024f07e (count - 1 when > 0), then `RemoveMoney`.
- `CNetworkGameController::HandleEvent<15>` @0x10021c3dc (the opponent's placement on this client's mirror):
  `GetLimitedTowersRemaining != 0` -> `UseLimitedTower`; no refusal.
- A sale gives none back: UseLimitedTower and AddLimitedTower have no other callers (xrefs). CreateTower sub-towers
  and power effects do not go through buy_tower: they use none.
- Sim `_do_place`: after the placement, `limited[tower] -= 1` when > 0, except in [sandbox] (taken as rules +0x3b8
  == 1: INFERRED, the flag's mode key was not read); a mirror field (spectator / client) uses one like event 15.
  C++ `do_place` does the same (a native match is never sandbox, spectator or client).

## The refusal

- `tower_placement::can_place_another_tower` @0x10053d410: `affordable && (!IsLimitedTower || remaining != 0)`;
  then allowed when (limited, or in the inventory, or priced) and that, or always when rules +0x3b8 == 1. The cash
  and limit tests are one boolean: the game shows no separate reason.
- Sim: PlaceTower of a tower whose `limited` entry is 0 is rejected `limited_tower` (`RejectReason.LIMITED_TOWER`),
  tested after the loadout test and before the price, when cash-gated (`economy.cash_gated`: not sandbox, not a
  mirror field). C++ `do_place`: the same reason, same place.

## What the observation shows

- `CTowerSelectionButtons::Process` @0x100310e28: for a limited tower the button's label is the remaining count
  (`"%lu"`, GetLimitedTowersRemaining); no label otherwise. Only the player's own buttons exist.
- Sim: `PlayerView.limited_towers` = ((tower, left), ...) of `PlayerState.limited`; the opponent's under the
  `opponent_loadout` visibility (the game shows the opponent no count; it follows from the loadout and the
  opponent's placements seen on the board). Both engines (`fs_obs.cpp limited_towers`).

## Check (tests/fast/test_limited_native.py)

Loadout RoadSpikes / DartMonkey / TackTower on park, both engines (Python `Match` and `Rollout(require_native=True)`,
RoadSpikes added to the native tower set for the test), digest-equal every tick, no Python tick: ten RoadSpikes
placements accepted (one a tick), the first sold, the eleventh refused `limited_tower` in both;
`limited == {"RoadSpikes": 0}` for player 0 and 10 for player 1 in both; `limited_towers == (("RoadSpikes", 0),)` in
both observations. No recorded game of the pool (35 records, `tools/tower_use.py`) places a RoadSpikes, so there is
no strict replay before / after.

## Not done

- The category-2 power entry of ResetGame: with the power's tower absent from the map, `Count - 0xffffffff` is
  `Count + 1` (u32); which power has category 2 and whether its placement reaches can_place_another_tower was not
  read. The sim's track powers keep their own use count (`PowerTrackerState`, Count), which is the lower cap.
- RoadSpikes is not in `bridge.NATIVE_TOWER_TYPES` (its tower code was not swept); a match with one runs those
  towers on Python. The test adds it for the check only.
- `decision_core/player.py REFUSED_FOR_GOOD` does not list `limited_tower` (the bot's loadout has no limited tower).
