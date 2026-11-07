"""Per-map placement AI: placement grids and path-coverage scores (:mod:`.spots`), a greedy non-overlapping
layout planner for a build order (:mod:`.layout`), an opening book of exact spots for the meta tower set on all
66 maps (:mod:`.book`) and the placement of the decisions (:mod:`.placement`: the field geometry, the coverage
``SpotPlanner``, the "new tower at the best spot" candidates and the search's pro / book / farm / coverage spots).

Coordinates are side-local mask px (240x320), as everywhere in the simulator. There is no line of sight in this
game version (research/maps/placement.md §6), so coverage is purely by range.
"""
