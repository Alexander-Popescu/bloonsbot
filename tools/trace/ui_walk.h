// UI widget tree of the visible screens -> the /btdb_ui segment (ui-tree-dylib). Header-only so that the recorder
// (tools/trace/recorder.cpp) and the offline bench / layout test (tools/trace/tests/ui_walk_bench.cpp) share one
// walker and one segment writer. Reader: bloonsim/live/ui_tree.py (keep the layouts below in sync with it).
//
// What the game's UI is (BTDB-Steam 6.24, statically from the symbols and the disassembly; every offset is pinned
// by a `ui.*` row of tools/trace/gen_layout.py, so `gen_layout.py --check-only` fails if a build moves one):
//   * Screens (CBaseScreen, the tree CScreenManager keeps, see the screen segment in recorder.cpp) own no common
//     UI root: each screen class draws its own objects in its Draw() (vtable slot +0x98, CBaseScreen::_Draw
//     0x10074d399). Most draw one embedded root object (CMainMenuScreen::Draw 0x1005aea80: `add rdi, 0x7c8` then
//     `jmp CBasePositionableObject::Draw`); others draw pointer members or several roots. The walker therefore
//     finds roots generically: it scans the screen object (its malloc block) for embedded objects (a qword that is
//     a vtable address point whose class derives from CBasePositionableObject) and pointer members (a malloc block
//     start whose first qword is such a vtable), climbs each to its parentless root and walks the root's tree.
//   * Every widget derives from CBasePositionableObject (CSprite, CSpriteButton, CTextObject, CCompoundSprite,
//     CUIList, ...). Its layout (relative to the CBasePositionableObject subobject P):
//       +0x00 vptr
//       +0x08 sibling hook {next, prev}: a node of the parent's child list (_AddChild 0x10073e992..0x10073e99d)
//       +0x18 u8 shown (Draw returns when 0: 0x10073e46b; GetVisibleConcat ANDs it up the parents 0x1008e26b3)
//       +0x20 parent* (_AddChild 0x10073e969 `mov [rbx+0x20], r14`; GetVisibleConcat 0x1008e26a1)
//       +0x28 child list head {next, prev} (ctor 0x10073e118); node = child + 0x08: BaseDrawChildren 0x10073e4a6
//             `mov r14, [rdi+0x28]` ... 0x10073e4b3 `lea rdi, [r14-0x8]` (child) ... `mov r14, [r14]` (next)
//       +0x3c / +0x40 f32 W / H unscaled (GetW 0x100079f98, GetH 0x100079fac); +0x44 / +0x48 = W/2, H/2
//             (SetW 0x1000f3488: mulps by (0.5, 0.5) at 0x100b0da70)
//       +0x4c / +0x50 f32 custom anchor offset (alignment 5: CRenderableTextureObject::SetVerts 0x100831276 /
//             0x10083135f)
//       +0x54 CMatrix world transform, 16 f32 column major (GetTransform 0x10073e514); world = parent * local
//             (UpdateTransform 0x10073e692..0x10073e6af); point: x' = m0 x + m4 y + m12, y' = m1 x + m5 y + m13
//             (CMatrix::operator*(CVec3) 0x1008d4f32); local = Reset(pos, angle) then Scale(sx, sy)
//             (UpdateLocalTransform 0x10073e5f7 / 0x10073e62c): m0 = cos, m1 = sin, m4 = -sin, m5 = cos
//             (CMatrix::Reset 0x1008d428c..0x1008d42a1), angle in degrees (* pi / 180: 0x1008d424e / 0x1008d4256),
//             Scale multiplies column 0 by sx and column 1 by sy (CMatrix::Scale 0x1008d5384 / 0x1008d539e)
//       +0x94 u8 transform dirty (FlagDirty 0x10073e55c; UpdateLocalTransform clears it 0x10073e637)
//       +0x98 / +0x9c SPRITE_ALIGNMENT x / y (SetAlignmentXY 0x1000f34b4 / 0x1000f34ba). The box centre relative
//             to the position (SetVerts jump tables 0x1008313a0 / 0x1008313b8): x: 0 centre, 1 +W/2, 2 -W/2,
//             5 custom +0x4c; y: 0 centre, 3 +H/2, 4 -H/2, 5 custom +0x50 (other values log an error)
//       +0xb0 / +0xb4 / +0xb8 f32 x, y, z (SetXY 0x100079ea0, SetZ 0x100079ec8); +0xbc f32 angle (SetAngle
//             0x100079f28); +0xc0 / +0xc4 f32 scale (SetScale 0x100079ef8 / 0x100079f00)
//       sizeof = 0xc8 (CCompoundSprite ctor: operator new(0xc8) + CBasePositionableObject() 0x1008e170e)
//     Game screen units: y grows downwards (alignment 3 = top edge puts the box below the position; the view's
//     convertPoint:fromView: flips y with trueHeight 0x1008b8f96), and they are the units CInput positions are in
//     (-[NSGLView mouseDown:] divides the converted point by inputScale 0x1008b9061 / 0x1008b9069).
//   * Buttons: CBaseButton is a (primary) base of CSpriteButton, the CSprite part sits at +0x108 (CSpriteButton
//     ctor 0x1008e8e5f; RTTI: __vmi_class_type_info {CBaseButton +0, CSprite +0x108}, CFlashingButton the same through
//     CCompoundSpriteButton {CBaseButton +0, CCompoundSprite +0x108}); the tree holds the CSprite part, so the walker
//     finds the CBaseButton subobject B from the RTTI base-class descriptors (classify_rtti, cached per vtable; not
//     __dynamic_cast, which answers null for a base of the complete type: see classify_rtti). B layout: +0x40 CInput*, +0x78 u32 bit 0 = disabled (SetDisabled
//     0x10072887e / 0x10072889d), +0x80 std::string name (the ctor copy-constructs its name argument there:
//     0x100727bce..0x100727bd5), +0xe0 u8 pressed (CSpriteButton::SetPressed 0x1008e9144 / SetReleased
//     0x1008e91b6), +0xe1 u8 second press state (CSpriteButton::Input 0x1008e905c / 0x1008e90c7). CBaseButton
//     registers itself as the IInput callback (ctor 0x100727bc9: CInput::RegisterCallback(this)), so a widget that
//     derives from IInput handles touches (the touch-target flag).
//   * Text: CTextObject +0xf8 std::string text (SetText 0x10093c924 .. 0x10093c94c).
//   * Lobby tower cards and loadout slots are CTowerButton (CLobbyModule_TowerSelect ctor 0x1003a85f1, name "Tower"
//     / "TowerLoadout"): a CBasePositionableObject holding its inner button at +0x138 (ctor 0x10032f4e8);
//     CTowerButton::Change 0x10032fb22 stores the tower flag at +0x140 (0 = empty) and STowerInfo* at +0x148, and
//     sets the icon sprite STowerInfo+0x8 (texture shop_towers), else the +0x150 sprite (texture lobby_screen,
//     e.g. bonus_tower_question_mark). Send cells are CBloonButton (a CSpriteButton): +0x240 SBloonSetInfo*
//     (ctor 0x1003388b8), whose +0x10 CCryptVar<uint> is the bloon type (0x1003388f6). The in-match shop cards
//     are CTowerSelectionButtons (CTowerSelectionScreen_Tablet::CreateTowerScroller 0x1006c274f), scroller items,
//     not buttons (the CDynamicScroller takes the touch: CTowerSelectionScreen::ScrollerClickedItem): +0x148 the
//     tower flag (ctor 0x100310a3f), +0x158 std::string the tower type name (the profile's tower list entry that
//     CreateTowerScroller also passes to StringToFlag 0x1006c263f), +0x170 std::string the icon sprite.
//     CToggleButton (Camo / Regen): on = (+0x240 sprite)->shown, locked = (+0x248 sprite)->shown (IsOn 0x1004b2b48,
//     IsLocked 0x1004b2b38). CIncomeBoostButton: +0x260 / +0x270 CCryptVar<uint> cost / boost (ctor 0x1003493fc /
//     0x100349413), +0x280 f32 cooldown. CPowerButton (a CSpriteButton): +0x370 u64 the power type (ctor
//     0x1004639c2 stores its rcx argument; GetPowerCategory 0x100466673 passes it to CPowerFactory::GetPowerInfo).
//   * The tower panel: CTowerUpgradeScreen_Tablet +0x4f8 CBaseTower* = the selected tower (Init 0x1006c8684 from
//     IScreenData+0x8; Input 0x1006ca3d3 when another tower is picked, then CBaseTower::SetSelected; HandleEvent
//     (CTowerRemovedEvent) 0x1006cd940 compares it); the tower's u32 id (+0x110) and u64 type flag (+0x118) are the
//     recorder's TOWER_ID / TOWER_TYPE (the trace's tower records).
//   * Screen draw state: CBaseScreen +0x110 u32 flags (bit 0x80: not drawn, _DrawVector 0x10074d2ed),
//     +0x138 u32 state (2 = drawn, _Draw 0x10074d38c), +0x13c f32 z (UiScreen.fade), +0x118 name.
//     z order (ui-tree-2): CBaseScreen::Load stores its float argument at +0x13c (0x10074c9e5; popups load with -10,
//     the matchmaking screen with -1); _DrawVector first calls SyncScreens, which sorts the child list with
//     CompareScreenZValue (a.z > b.z: descending, 0x10074be50 / 0x10074c6a9), then draws the children in list order
//     and the parent itself just before its first child with z < 0 (0x10074d2db), or after all of them. So children
//     with z >= 0 are under their parent, negative ones over it, the most negative on top (ui_tree.Snapshot.draw_order).
//   * ui-tree-2 additions (each pinned by a ui.* EVIDENCE row):
//     - CSprite: +0xcc u32 vertex count, +0xd0 vertex array (stride 0x14, colour CRGBA at +0x8; SetTexture
//       0x1008e648c / 0x1008e64c6 / 0x1008e64f0, SetColour 0x1008e679d), +0xf8 SSpriteInfo* (SetTexture 0x1008e643a),
//       whose +0xb8 std::string is the sprite's name (CTextureManager::AddSpriteInfoStruct 0x10091c57c). CRGBA packs r
//       in the low byte, a in the high byte (CRGBA::CRGBA 0x1008d655a). A greyed widget is a texture swap in this
//       client (CSpriteButton has no SetDisabled override; CTowerUpgradeButtons uses upgrade_box_green / _red / _grey,
//       the shop cards <icon>_greyed: UpdateTowerAvailability 0x1005767de), so the sprite name is published.
//     - CTowerSelectionButtons +0x1a0 u32 availability (UpdateTowerAvailability 0x1005765a0: CheckTowerAvailability's
//       result, 0 = available, else the greyed icon); CBloonButton +0x250 the lock sprite* (Lock 0x1003394dc shows it,
//       Unlock 0x100339524 hides it); CTowerButton +0x194 u8 disabled (SetDisabled 0x10032f1e1).
//     - CTowerPlacementScreen +0x238 the ghost CBaseTower* (Init 0x100539d39 make_tower; Input 0x10053b9b9 passes it
//       to can_place). move_tower calls update_tower_can_place(ghost, can_place(..)) (0x10053a122), which sets the
//       ghost's CBaseTower +0x164 range indicator CRGBA (SetRangeIndicatorColour 0x1002b2240) to (0, 0, 0, 0x40) when
//       it can be placed, (0xff, 0, 0, 0x40) when not (0x10053dd09); the CBaseTower ctor's (0xff, 0xff, 0xff, 0x80)
//       (0x1002b1134) means "not moved yet". can_place = cash >= price (0x10053bcd2) and CMap::CanPlaceTower
//       (0x10053bce4): the mask, the track, the edge and the other towers.
//     - CLobbyScreen +0x2b0 the current CLobbyModule* (Process 0x100558659); module +0x8 u32 phase (2 = taking input:
//       0x1005585bb), +0xc eLobbyState (SetLobbyState 0x10055866c), +0x10 the next state (-1 none: 0x100558600). Its
//       class (CLobbyModule_TowerSelect, _Loadout, _WaitForOpponent, ...) is the lobby stage; its block is scanned for
//       roots like a screen's.
//   * ui-walk-text (layout 3): per-glyph text. CExplodedTextObject (typeinfo si -> CTextObject; CRipplingTextObject
//     derives from it) draws its own CTextObject +0xf8 string one glyph at a time: RefreshVertices 0x1007ff608 reads
//     +0xf8 (0x1007ff6c2, count_text_details 0x1007ff6dd), makes a holder CBasePositionableObject (new 0xc8
//     0x1007ff658) at +0x1a8 parented to itself (0x1007ff67a), and for every non-whitespace code point (IsWhitespace
//     0x1007ff7eb) a CTextObject (new 0x1a8, ctor 0x1007ff8e2) holding that one glyph (SetText 0x1007ff922) parented to
//     the holder (0x1007ff9fa) and kept in the vector<CTextObject*> +0x1b0. CExplodedPoppingObject::AddExplodedText
//     (0x10058011a) then wraps each glyph in a CPoppingObject parented to the holder (AddItem 0x1005800cb /
//     0x1005800ec). The room select cards hold 13 of them: 188 glyph CTextObjects + 188 CPoppingObjects + 13 holders
//     (observe_rooms_2), which filled the record cap and cut the screen's Back button. The walker publishes such an
//     object as ONE record (its text = the whole string, the source the glyphs are made from), does not walk its
//     subtree (kFFolded + kFChildrenCut; xkind kXExplodedText, xval = its descendants not walked | the glyph
//     CTextObjects among them << 32) and counts them in the slot header (folded_recs / folded).
//   * Cut policy (layout 3): the walk fills a scratch of kMaxWalk records (popups first, then the screens bottom-up,
//     as before); when it holds more than kMaxRecs, the published kMaxRecs are chosen by tier, each tier in walk order
//     (so popups first within a tier), a record taken with every ancestor it needs: 1. button-like (kFButton /
//     kFTouch / a class-specific widget), 2. text (kFText) and anything inside a button's subtree (its label, its
//     sprite), 3. the rest (sprites / decoration). A cut drops tier 3 first, so it never drops a button unless the
//     buttons alone exceed the cap. The slot header counts the cut records per class (cut_button / cut_text /
//     cut_sprite / cut_other, cut_unwalked: children never walked because the scratch was full).
//
// Safety: the walk runs on the game thread right after the frame (the DrawView hook), when the game is not
// changing any list. Every pointer is range- and alignment-checked before it is read; a scanned candidate must be a
// live malloc block start (Env::block_size > 0) before its first qword is read; a vtable must lie inside the main
// image with a typeinfo whose own vtable is one of libc++abi's class_type_info vtables (Env::classify). A child the
// RTTI does not prove to be a CBasePositionableObject is still walked when its first qword points into the image
// (kFUncertain: only the positionable fields are read); one that fails that is skipped and its parent gets kFBad. Caps: kMaxRecs widgets, kMaxDepth levels, kMaxRoots
// roots, kMaxScanBytes per screen. Screens are walked popups first, then the rest from the last one in tree order
// to the first (children before their parents); the record cap (kMaxRecs of the kMaxWalk walked) keeps buttons, then
// texts, then the rest, each in that order (the cut policy above), so it drops the bottom of the stack's decoration
// first, never a modal's button; a screen that lost widgets to the cap gets kSCut. Cut texts are copied whole
// (kLongLen) into the slot's long-text table in walk order (popups first), at most kMaxLong a frame.
#pragma once

#include "btdb_layout.h"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace btdb_ui {

// ---- game layout (see above; generated from gen_layout.py LAYOUT "UI" / "SCREEN" / "LNODE", EVIDENCE ui.*)
constexpr uint32_t PO_VISIBLE = btdb::UI_PO_VISIBLE;
constexpr uint32_t PO_PARENT = btdb::UI_PO_PARENT;
constexpr uint32_t PO_CHILDREN = btdb::UI_PO_CHILDREN;
constexpr uint32_t PO_NODE = btdb::UI_PO_NODE;  // the sibling hook: child = node - PO_NODE
constexpr uint32_t PO_W = btdb::UI_PO_W;
constexpr uint32_t PO_H = btdb::UI_PO_H;
constexpr uint32_t PO_ANCHOR = btdb::UI_PO_ANCHOR;
constexpr uint32_t PO_WORLD = btdb::UI_PO_WORLD;
constexpr uint32_t PO_DIRTY = btdb::UI_PO_DIRTY;
constexpr uint32_t PO_ALIGN_X = btdb::UI_PO_ALIGN_X;
constexpr uint32_t PO_ALIGN_Y = btdb::UI_PO_ALIGN_Y;
constexpr uint32_t PO_POS = btdb::UI_PO_POS;
constexpr uint32_t PO_ANGLE = btdb::UI_PO_ANGLE;
constexpr uint32_t PO_SCALE = btdb::UI_PO_SCALE;
constexpr uint32_t PO_SIZE = btdb::UI_PO_SIZE;
constexpr uint32_t BTN_FLAGS = btdb::UI_BTN_FLAGS;
constexpr uint32_t BTN_NAME = btdb::UI_BTN_NAME;
constexpr uint32_t BTN_PRESSED = btdb::UI_BTN_PRESSED;
constexpr uint32_t BTN_STATE2 = btdb::UI_BTN_STATE2;
constexpr uint32_t TXT_TEXT = btdb::UI_TXT_TEXT;
constexpr uint32_t TWB_FLAG = btdb::UI_TWB_FLAG;        // CTowerButton +0x140 tower flag (ui.towerbtn_flag)
constexpr uint32_t TWB_INFO = btdb::UI_TWB_INFO;        // +0x148 STowerInfo* (ui.towerbtn_info)
constexpr uint32_t TWB_DEFAULT = btdb::UI_TWB_DEFAULT;  // +0x150 std::string sprite of an empty slot
constexpr uint32_t TINFO_ICON = btdb::UI_TINFO_ICON;    // STowerInfo +0x8 std::string icon (ui.towerbtn_icon)
constexpr uint32_t BLB_SET = btdb::UI_BLB_SET;          // CBloonButton +0x240 SBloonSetInfo* (ui.bloonbtn_set)
constexpr uint32_t BSET_TYPE = btdb::UI_BSET_TYPE;      // SBloonSetInfo +0x10 CCryptVar<uint> bloon type
constexpr uint32_t SHP_FLAG = btdb::UI_SHP_FLAG;        // CTowerSelectionButtons +0x148 tower flag (ui.shop_flag)
constexpr uint32_t SHP_TYPE = btdb::UI_SHP_TYPE;        // +0x158 std::string tower type name (ui.shop_type)
constexpr uint32_t SHP_ICON = btdb::UI_SHP_ICON;        // +0x170 std::string icon sprite (ui.shop_icon)
constexpr uint32_t TGL_ON = btdb::UI_TGL_ON;            // CToggleButton +0x240 the "on" sprite* (IsOn: its +0x18)
constexpr uint32_t TGL_LOCK = btdb::UI_TGL_LOCK;        // +0x248 the lock sprite* (IsLocked: its +0x18)
constexpr uint32_t IBB_COST = btdb::UI_IBB_COST;        // CIncomeBoostButton +0x260 CCryptVar<uint> cost
constexpr uint32_t IBB_BOOST = btdb::UI_IBB_BOOST;      // +0x270 CCryptVar<uint> income boost
constexpr uint32_t PWR_TYPE = btdb::UI_PWR_TYPE;        // CPowerButton +0x370 u64 power type (ui.power_type)
// ability-icon (EVIDENCE ui.ability_*): CAbilityButton's own sprite is the box frame (tower_thumbs_box); the ability's
// icon is a separate CSprite at +0x258 (ctor 0x10033bc3c / 0x10033bee5), its CAbilityCooldownIcon* at +0x260
// (0x10033bcbf); Process stores CalculateAvailableWeapons() (weapons of the +0x278 set whose +0x60 state == 2) at
// +0x270 (0x10033c378) and shows the cooldown icon when it is 0 (0x10033c3b1); ButtonPressed fires only when
// +0x270 != 0 (0x100576e6d)
constexpr uint32_t ABL_ICON = btdb::UI_ABL_ICON;        // CAbilityButton +0x258 the icon CSprite*
constexpr uint32_t ABL_COOL = btdb::UI_ABL_COOL;        // +0x260 CAbilityCooldownIcon* (shown = cooling)
constexpr uint32_t ABL_COUNT = btdb::UI_ABL_COUNT;      // +0x270 u32 ready weapons (0 = none ready)
constexpr uint32_t PANEL_TOWER = btdb::UI_PANEL_TOWER;  // CTowerUpgradeScreen_Tablet +0x4f8 CBaseTower* (ui.panel_tower)
constexpr uint32_t TWR_ID = btdb::TOWER_ID;             // CBaseTower +0x110 u32 id
constexpr uint32_t TWR_TYPE = btdb::TOWER_TYPE;         // +0x118 u64 type flag
constexpr uint32_t SCR_CHILDREN = btdb::SCREEN_CHILDREN;            // child std::list end node (screen.list_end)
constexpr uint32_t SCR_CHILDREN_NEXT = btdb::SCREEN_CHILDREN_NEXT;  // end node .next = the first node (list_begin)
constexpr uint32_t SCR_LNODE_NEXT = btdb::LNODE_NEXT;               // std::list node +0x8 next (screen.list_next)
constexpr uint32_t SCR_LNODE_VALUE = btdb::LNODE_VALUE;             // node +0x10 value (screen.list_value)
constexpr uint32_t SCR_FLAGS = btdb::UI_SCR_FLAGS;
constexpr uint32_t SCR_NAME = btdb::SCREEN_NAME;
constexpr uint32_t SCR_STATE = btdb::UI_SCR_STATE;
constexpr uint32_t SCR_FADE = btdb::UI_SCR_FADE;
constexpr uint32_t SCR_DRAWN_STATE = btdb::UI_SCR_DRAWN_STATE;
constexpr uint32_t SCR_FLAG_NODRAW = btdb::UI_SCR_FLAG_NODRAW;
// ui-tree-2 (EVIDENCE ui.sprite_* / ui.shop_avail / ui.bloonbtn_lock / ui.towerbtn_disabled / ui.place_* / ui.lobby_*)
constexpr uint32_t SPR_NVERTS = btdb::UI_SPR_NVERTS;    // CSprite +0xcc u32 vertex count
constexpr uint32_t SPR_VERTS = btdb::UI_SPR_VERTS;      // +0xd0 vertex array (stride SPR_VSTRIDE)
constexpr uint32_t SPR_VSTRIDE = btdb::UI_SPR_VSTRIDE;  // 0x14
constexpr uint32_t SPR_VCOLOUR = btdb::UI_SPR_VCOLOUR;  // vertex +0x8 CRGBA
constexpr uint32_t SPR_INFO = btdb::UI_SPR_INFO;        // +0xf8 SSpriteInfo*
constexpr uint32_t SINFO_NAME = btdb::UI_SINFO_NAME;    // SSpriteInfo +0xb8 std::string name
constexpr uint32_t SHP_AVAIL = btdb::UI_SHP_AVAIL;      // CTowerSelectionButtons +0x1a0 u32 availability (0 = ok)
constexpr uint32_t BLB_LOCK = btdb::UI_BLB_LOCK;        // CBloonButton +0x250 the lock sprite* (shown = locked)
constexpr uint32_t TWB_DISABLED = btdb::UI_TWB_DISABLED;  // CTowerButton +0x194 u8 disabled
constexpr uint32_t PLC_GHOST = btdb::UI_PLC_GHOST;      // CTowerPlacementScreen +0x238 the ghost CBaseTower*
constexpr uint32_t TWR_RANGE_RGBA = btdb::UI_TWR_RANGE_RGBA;  // CBaseTower +0x164 range indicator CRGBA
constexpr uint32_t RGBA_PLACE_OK = btdb::UI_RGBA_PLACE_OK;    // (0, 0, 0, 0x40): can place
constexpr uint32_t RGBA_PLACE_BAD = btdb::UI_RGBA_PLACE_BAD;  // (0xff, 0, 0, 0x40): cannot
constexpr uint32_t TWR_POS = btdb::TOWER_POS;           // CBaseTower +0xb0 CVec2 field position
constexpr uint32_t LOBBY_MODULE = btdb::UI_LOBBY_MODULE;  // CLobbyScreen +0x2b0 CLobbyModule*
constexpr uint32_t LMOD_PHASE = btdb::UI_LMOD_PHASE;    // module +0x8 u32 (2 = taking input)
constexpr uint32_t LMOD_STATE = btdb::UI_LMOD_STATE;    // +0xc eLobbyState
constexpr uint32_t LMOD_NEXT = btdb::UI_LMOD_NEXT;      // +0x10 next state (-1: none)
static_assert(btdb::D_typeinfo_for_CExplodedTextObject != 0, "ui-walk-text: the per-glyph text class is pinned");

// ---- segment layout (bloonsim/live/ui_tree.py). All little endian.
//   [0, 4096)        UiSegHdr (magic "BTDBUI03") + UiGeom at 128 (the window mapping, its own seqlock)
//   [4096, 36864)    class table: kMaxClasses x 64 bytes (NUL-terminated Itanium typeinfo name; entry i valid when
//                    i < n_classes, n_classes is stored with release after the entry is written; append-only)
//   [36864, ...)     kSlots snapshot slots of kSlotBytes: UiSlotHdr (128) + kMaxScreens x UiScreen (96) +
//                    kMaxRecs x UiRec (272) + kMaxLong x UiLongText (512). Snapshot k goes to slot k mod kSlots:
//                    seq = 2k+1, content, seq = 2k+2, then write_seq = k+1 (release stores). A reader takes slot
//                    (write_seq-1) mod kSlots and accepts it when seq == 2*(write_seq-1)+2 before and after its copy.
// Layout 3 (ui-walk-text): kMaxRecs 1024 -> 2048, UiSlotHdr 64 -> 128 bytes (the cut counts); UiRec / UiScreen /
// UiLongText unchanged (layout-2 records still decode), kFFolded + kXExplodedText new.
constexpr char kMagic[9] = "BTDBUI03";
constexpr uint32_t kVersion = 3;
constexpr uint32_t kMaxRecs = 2048;
constexpr uint32_t kMaxWalk = 4096;  // records one walk may produce before the cut policy picks kMaxRecs of them
constexpr uint32_t kMaxLong = 16;    // whole texts of cut text records per snapshot
constexpr uint32_t kLongLen = 504;   // bytes of text kept per long-text entry (NUL included)
constexpr uint32_t kMaxScreens = 24;
constexpr uint32_t kMaxClasses = 512;
constexpr uint32_t kMaxRoots = 96;
constexpr uint32_t kMaxDepth = 24;
constexpr uint32_t kMaxChildren = 512;      // listed per widget (more: kFChildrenCut)
constexpr uint32_t kMaxScanBytes = 0x4000;  // scanned per screen object
constexpr uint32_t kMaxScreenDepth = 6;
constexpr uint32_t kStrLen = 48;
constexpr uint32_t kExtraLen = 32;
constexpr uint32_t kClassLen = 64;
constexpr uint32_t kHdrBytes = 4096;
constexpr uint32_t kClassesOff = kHdrBytes;
constexpr uint32_t kSlotsOff = kClassesOff + kMaxClasses * kClassLen;  // 36864
constexpr uint32_t kSlots = 8;

// record flags (UiRec.flags)
constexpr uint16_t kFVisible = 1u << 0;       // own shown byte (+0x18)
constexpr uint16_t kFShown = 1u << 1;         // shown, every ancestor shown, and the screen is drawn
constexpr uint16_t kFEnabled = 1u << 2;       // not a disabled button (non-buttons: set)
constexpr uint16_t kFPressed = 1u << 3;       // button pressed (+0xe0)
constexpr uint16_t kFTouch = 1u << 4;         // derives from IInput (handles touches)
constexpr uint16_t kFButton = 1u << 5;        // derives from CBaseButton (name = the button's name)
constexpr uint16_t kFText = 1u << 6;          // derives from CTextObject (text = its string)
constexpr uint16_t kFNameCut = 1u << 7;
constexpr uint16_t kFTextCut = 1u << 8;
constexpr uint16_t kFStale = 1u << 9;         // transform dirty: rect composed from the local fields, not +0x54
constexpr uint16_t kFBad = 1u << 10;          // a field or a child failed a check (skipped / zeroed)
constexpr uint16_t kFChildrenCut = 1u << 11;  // children not listed (depth / count / record cap)
constexpr uint16_t kFHeld = 1u << 12;         // root referenced directly by its screen (member or pointer)
constexpr uint16_t kFEmbedded = 1u << 13;     // root embedded in its screen object
constexpr uint16_t kFUncertain = 1u << 14;    // walked though the RTTI did not prove a CBasePositionableObject here
                                              // (only its positionable fields were read; ui-walk-fix)
constexpr uint16_t kFFolded = 1u << 15;       // a per-glyph text (CExplodedTextObject): one record, its subtree not
                                              // walked (xkind kXExplodedText; ui-walk-text)
// screen flags (UiScreen.flags)
constexpr uint8_t kSDrawn = 1u << 0;          // state == 2 and not flag 0x80 (CBaseScreen::_Draw would draw it)
constexpr uint8_t kSNameCut = 1u << 1;
constexpr uint8_t kSNoBlock = 1u << 2;        // not a malloc block start: not scanned for roots
constexpr uint8_t kSTop = 1u << 3;            // the manager's last child (GetTopScreenName)
constexpr uint8_t kSPopup = 1u << 4;          // derives from CPopupScreenBase (RTTI)
constexpr uint8_t kSCut = 1u << 5;            // lost widgets to the record cap
// UiRec.vflags (ui-tree-2)
constexpr uint8_t kVSprite = 1u << 0;         // derives from CSprite: sprite[] / colour read
constexpr uint8_t kVColour = 1u << 1;         // colour = vertex 0's CRGBA (the sprite has vertices)
constexpr uint8_t kVLong = 1u << 2;           // the whole text is in the slot's long-text table
constexpr uint8_t kVSpriteCut = 1u << 3;
// slot flags (UiSlotHdr.flags)
constexpr uint32_t kSlotTruncated = 1u << 0;  // widgets cut (dropped counts them; the cut_* fields by class)
constexpr uint32_t kSlotRootsCut = 1u << 1;
constexpr uint32_t kSlotScreensCut = 1u << 2;
constexpr uint32_t kSlotNoManager = 1u << 3;
// header flags (UiSegHdr.flags)
constexpr uint32_t kHdrActive = 1u << 0;
constexpr uint32_t kHdrDormant = 1u << 1;
constexpr uint32_t kHdrClassesFull = 1u << 2;

constexpr uint16_t kNoParent = 0xffff;
constexpr uint16_t kNoClass = 0xffff;

// natural alignment, no padding anywhere (the static_asserts below pin the sizes and offsets)
struct UiRec {             // 272 bytes
    uint16_t parent;       // record index of the parent (kNoParent: a root)
    uint8_t depth;         // 0 = root
    uint8_t screen;        // index into the slot's screen table
    uint16_t cls;          // class table index
    uint16_t flags;        // kF*
    float x, y, w, h;      // world AABB of the widget's box, game screen units (y down)
    float ox, oy;          // world position of the widget's origin (the transform's translation)
    uint64_t obj;          // the CBasePositionableObject subobject's address (identity across frames)
    uint16_t n_children;   // children in the game's list (saturating)
    uint8_t align_x, align_y;
    uint8_t btn_flags;     // CBaseButton +0x78 low byte (bit 0 disabled); 0 for non-buttons
    uint8_t btn_pressed;   // +0xe0
    uint8_t btn_state2;    // +0xe1
    uint8_t shown_raw;     // +0x18
    float lw, lh;          // unscaled size +0x3c / +0x40
    float sx, sy;          // world scale (length of the transform's columns)
    char name[kStrLen];    // button name (CBaseButton +0x80), NUL-terminated, cut
    char text[kStrLen];    // text (CTextObject +0xf8), NUL-terminated, cut
    char extra[kExtraLen]; // class-specific (xkind): 3 shop card = the tower type name (+0x158)
    char extra2[kExtraLen];// class-specific: 1 lobby card / slot = the icon sprite (STowerInfo+0x8, else +0x150);
                           // 3 shop card = the icon sprite (+0x170)
    uint64_t xval;         // class-specific: 1 / 3 = the tower flag (+0x140 / +0x148; 0 = empty slot); 2 send cell =
                           // the bloon type flag of its SBloonSetInfo (+0x240 -> +0x10 CCryptVar<uint>)
    uint8_t xkind;         // kX* below
    uint8_t xstate;        // class-specific: 1 lobby card = +0x194 disabled; 2 send cell = 1 locked (+0x250 shown);
                           // 3 shop card = the availability +0x1a0 (0 = available, saturated at 255)
    uint8_t vflags;        // kV*
    uint8_t pad;
    uint32_t colour;       // CSprite: vertex 0's CRGBA (r low byte .. a high byte); 0 when not read
    char sprite[kExtraLen];// CSprite: the SSpriteInfo name (+0xf8 -> +0xb8), NUL-terminated, cut
};
constexpr uint8_t kXNone = 0;
constexpr uint8_t kXTowerButton = 1;   // CTowerButton: lobby picker card / loadout slot
constexpr uint8_t kXBloonButton = 2;   // CBloonButton: send cell
constexpr uint8_t kXShopCard = 3;      // CTowerSelectionButtons: in-match shop card (a scroller item, not a button)
constexpr uint8_t kXToggle = 4;        // CToggleButton (Camo / Regen): xval bit 0 on, bit 1 locked
constexpr uint8_t kXIncomeBoost = 5;   // CIncomeBoostButton: xval = cost | boost << 32
constexpr uint8_t kXPower = 6;         // CPowerButton: xval = the power type
constexpr uint8_t kXTowerPanel = 7;    // (screens) CTowerUpgradeScreen_Tablet: xval = tower type flag, xid = tower id
constexpr uint8_t kXPlacement = 8;     // (screens) CTowerPlacementScreen: the ghost tower (xval type flag, xid id,
                                       // xstate kPlace*, xaux its +0x164 CRGBA, xf0 / xf1 its field position)
constexpr uint8_t kXLobby = 9;         // (screens) CLobbyScreen: the current module (xval its class table index + 1,
                                       // 0 none; xid its eLobbyState; xstate its phase; xaux the next state)
constexpr uint8_t kXExplodedText = 10; // CExplodedTextObject (kFFolded): xval = its descendants not walked (low 32) |
                                       // the glyph CTextObjects among them << 32; text = the whole string
constexpr uint8_t kXAbility = 11;      // CAbilityButton: extra2 = the icon sprite name (+0x258 CSprite -> SSpriteInfo
                                       // +0xb8), xstate = 1 ready (+0x270 != 0), xval = the ready count (low 32) |
                                       // the cooldown icon's shown byte (+0x260 -> +0x18) << 32
constexpr uint8_t kPlaceUnknown = 0;   // no ghost / its colour is neither of the two (not moved yet)
constexpr uint8_t kPlaceOk = 1;
constexpr uint8_t kPlaceBad = 2;
struct UiScreen {          // 96 bytes
    uint64_t ptr;
    uint16_t cls;
    uint8_t depth;
    uint8_t flags;         // kS*
    uint32_t state;        // CBaseScreen +0x138
    uint32_t raw_flags;    // +0x110
    float fade;            // +0x13c: the z value (Load's float; children sorted by it, descending)
    uint16_t first_rec;    // its first record (records of one screen are contiguous)
    uint16_t n_recs;
    uint16_t n_roots;
    uint16_t parent;       // screen table index of the parent screen (0xffff: a child of the manager)
    char name[32];         // +0x118
    uint64_t xval;         // class-specific (xkind): kXTowerPanel = the selected tower's type flag
    uint32_t xid;          // kXTowerPanel: the selected tower's id (the trace's tower id)
    uint8_t xkind;         // kX* (0: none; kXTowerPanel with xid 0 / xval 0: no tower readable)
    uint8_t xstate;        // class-specific small state (kXPlacement: kPlace*, kXLobby: the module phase)
    uint8_t pad[2];
    float xf0, xf1;        // kXPlacement: the ghost's position (field units)
    uint32_t xaux;         // kXPlacement: the ghost's +0x164 CRGBA; kXLobby: the module's next state
    uint32_t order;        // its position in the walk order (0 = walked first)
};
struct UiSlotHdr {         // 128 bytes (layout 3)
    uint64_t seq;
    uint64_t frame;        // heartbeat counter of the frame it was taken after
    uint64_t wall_ns;      // clock_gettime_nsec_np(CLOCK_UPTIME_RAW) at the end of the walk
    uint32_t n_recs;
    uint32_t n_screens;
    uint32_t flags;        // kSlot*
    uint32_t walk_ns;      // cost of this walk
    uint32_t n_roots;
    uint32_t top_screen;   // screen table index of the top screen (0xffffffff none)
    uint32_t dropped;      // widgets not listed (record cap): the cut_* fields' sum
    uint32_t n_classes;
    uint32_t n_long;       // long-text entries
    uint32_t long_dropped; // cut texts beyond kMaxLong (not copied whole)
    // layout 3 (ui-walk-text): the cut policy's counts
    uint32_t walked;       // records the walk produced (n_recs + the cut ones)
    uint32_t cut_button;   // cut records by class: button-like (kFButton / kFTouch / a class-specific widget)
    uint32_t cut_text;     // kFText (not button-like)
    uint32_t cut_sprite;   // kVSprite (neither of those)
    uint32_t cut_other;    // the rest
    uint32_t cut_unwalked; // children never walked: the walk scratch (kMaxWalk) was full (class unknown)
    uint32_t folded_recs;  // per-glyph texts published as one record (kFFolded)
    uint32_t folded;       // their descendants not walked (holder, glyph wrappers, glyphs)
    uint8_t reserved[32];
};
struct UiLongText {        // 512 bytes: the whole text of a cut text record
    uint16_t rec;          // record index
    uint16_t len;          // the text's full length (saturating)
    uint32_t cut;          // 1 = longer than kLongLen - 1 (cut again)
    char text[kLongLen];
};
struct UiGeom {            // 128 bytes, at segment offset 128; written by the main-thread geometry timer
    uint64_t seq;          // seqlock (odd while written)
    uint64_t wall_ns;
    float input_scale;     // NSGLView ivars (class_getInstanceVariable at run time)
    float input_off_x;
    float input_off_y;
    int32_t true_height;
    double win_x, win_y, win_w, win_h;     // [window frame] (screen coordinates, bottom-left origin)
    double view_x, view_y, view_w, view_h; // [view convertRect:[view bounds] toView:nil] (window base coordinates)
    double backing_scale;  // [window backingScaleFactor]
    uint32_t retina_fix;   // [view shouldUseMojaveRetinaFix]
    uint32_t window_number;
    uint32_t valid;        // the method (kGeom*): 0 none; 1 the NSGLView ivars; 2 the -[NSGLView reshape] formula over
                           // [view convertRectToBacking:[view bounds]] and the targetRes ivar; 3 the frames only (no
                           // input mapping: input_scale 0)
    uint32_t win_state;    // kW* (ui-tree-2): AppKit getters of the window / the app, read by the same timer
    uint32_t overlay;      // kOverlay*: the last Steam GameOverlayActivated_t (hooked callback), 0 none seen
    uint32_t overlay_events;  // callbacks seen
};
constexpr uint32_t kGeomNone = 0;
constexpr uint32_t kGeomIvars = 1;
constexpr uint32_t kGeomReshape = 2;
constexpr uint32_t kGeomFrames = 3;
// UiGeom.win_state bits
constexpr uint32_t kWMiniaturized = 1u << 0;  // [window isMiniaturized]
constexpr uint32_t kWVisible = 1u << 1;       // [window isVisible]
constexpr uint32_t kWOccVisible = 1u << 2;    // [window occlusionState] & NSWindowOcclusionStateVisible
constexpr uint32_t kWKey = 1u << 3;           // [window isKeyWindow]
constexpr uint32_t kWMain = 1u << 4;          // [window isMainWindow]
constexpr uint32_t kWAppActive = 1u << 5;     // [NSApp isActive]
constexpr uint32_t kWAppHidden = 1u << 6;     // [NSApp isHidden]
constexpr uint32_t kWActiveSpace = 1u << 7;   // [window isOnActiveSpace]
constexpr uint32_t kWOnScreen = 1u << 8;      // the frame meets some NSScreen (more than a 16 pt sliver)
constexpr uint32_t kWFullyOnScreen = 1u << 9; // the screens' parts of the frame add up to the whole frame
constexpr uint32_t kWRead = 1u << 31;         // the bits above were read (a window exists)
constexpr uint32_t kOverlayNone = 0;          // no callback seen (Steam not running, or the overlay never opened)
constexpr uint32_t kOverlayInactive = 1;
constexpr uint32_t kOverlayActive = 2;
struct UiSegHdr {          // the first 256 bytes of the segment
    char magic[8];
    uint32_t version, size;
    uint32_t n_slots, slot_bytes, max_recs, rec_size;
    uint32_t max_screens, screen_size, max_classes, class_size;
    uint64_t write_seq;    // snapshots completed
    uint64_t frames;       // heartbeat: frames seen (DrawView)
    uint64_t frame_wall_ns;
    uint32_t flags;        // kHdr*
    uint32_t n_classes;
    uint32_t classes_off, slots_off;
    uint32_t walk_ns_max, walk_ns_last;
    uint64_t walks;        // walks done (frames with a manager)
    uint8_t reserved[24];
    UiGeom geom;           // offset 128
};
static_assert(sizeof(UiRec) == 272 && offsetof(UiRec, obj) == 32 && offsetof(UiRec, name) == 64 &&
                  offsetof(UiRec, text) == 112 && offsetof(UiRec, extra) == 160 && offsetof(UiRec, extra2) == 192 &&
                  offsetof(UiRec, xval) == 224 && offsetof(UiRec, xkind) == 232 && offsetof(UiRec, colour) == 236 &&
                  offsetof(UiRec, sprite) == 240,
              "UiRec layout = ui_tree.py");
static_assert(offsetof(UiScreen, name) == 32 && offsetof(UiSlotHdr, n_classes) == 52, "layout = ui_tree.py");
static_assert(offsetof(UiSegHdr, write_seq) == 48 && offsetof(UiSegHdr, walks) == 96, "layout = ui_tree.py");
static_assert(sizeof(UiScreen) == 96 && offsetof(UiScreen, xval) == 64 && offsetof(UiScreen, xkind) == 76 &&
                  offsetof(UiScreen, xf0) == 80 && offsetof(UiScreen, order) == 92,
              "UiScreen is 96 bytes");
static_assert(sizeof(UiSlotHdr) == 128 && offsetof(UiSlotHdr, n_long) == 56 && offsetof(UiSlotHdr, walked) == 64 &&
                  offsetof(UiSlotHdr, folded) == 92,
              "UiSlotHdr is 128 bytes");
static_assert(sizeof(UiLongText) == 512, "UiLongText is 512 bytes");
static_assert(sizeof(UiGeom) == 128 && offsetof(UiGeom, win_state) == 116, "UiGeom is 128 bytes");
static_assert(offsetof(UiSegHdr, geom) == 128 && sizeof(UiSegHdr) == 256, "UiSegHdr layout = ui_tree.py");
constexpr uint32_t kSlotContent = sizeof(UiSlotHdr) + kMaxScreens * sizeof(UiScreen) + kMaxRecs * sizeof(UiRec) +
                                  kMaxLong * sizeof(UiLongText);
constexpr uint32_t kSlotBytes = (kSlotContent + 4095u) & ~4095u;  // 569344 (segment: 4591616)
constexpr uint32_t kSegBytes = kSlotsOff + kSlots * kSlotBytes;
constexpr uint32_t kScreensOff = sizeof(UiSlotHdr);                          // within a slot
constexpr uint32_t kRecsOff = kScreensOff + kMaxScreens * sizeof(UiScreen);  // within a slot
constexpr uint32_t kLongOff = kRecsOff + kMaxRecs * sizeof(UiRec);           // within a slot
static_assert(kSlotBytes == 569344 && kSegBytes == 4591616, "slot / segment size = ui_tree.py");
static_assert(kMaxWalk <= 0xfffe && kMaxRecs <= kMaxWalk, "record indexes are u16 (kNoParent = 0xffff)");

template <class T>
inline T rd(uintptr_t p, uint32_t off = 0) {
    T v;
    memcpy(&v, reinterpret_cast<const void*>(p + off), sizeof(T));
    return v;
}

inline bool in_range(uintptr_t p) {
    // macOS x86_64: __PAGEZERO covers [0, 4 GiB); user space ends below 0x7fffffffffff
    return p >= 0x100000000ull && p < 0x7ffffffff000ull;
}

// ---- per-vtable class facts (Env::classify fills one on a cache miss)
struct ClassInfo {
    uintptr_t vptr = 0;
    uintptr_t ti = 0;        // the complete object's typeinfo
    const char* name = nullptr;  // its (mangled) name
    bool valid = false;      // a C++ object of the image
    bool pos = false;        // derives from CBasePositionableObject
    bool button = false;     // derives from CBaseButton
    bool text = false;       // derives from CTextObject
    bool input = false;      // derives from IInput
    bool sprite = false;     // derives from CSprite (ui-tree-2)
    bool popup = false;      // (screens) derives from CPopupScreenBase (ui-tree-2)
    bool exploded = false;   // derives from CExplodedTextObject: one record, its per-glyph subtree folded (ui-walk-text)
    int32_t pos_delta = 0;   // P - (address holding vptr)
    int32_t btn_delta = 0;   // B - P
    int32_t txt_delta = 0;   // T - P
    int32_t spr_delta = 0;   // S - P (the CSprite subobject)
    uint8_t xkind = 0;       // kX*: the class-specific fields to read (first match of the cast list)
    int32_t x_delta = 0;     // that class's subobject - P
    uint16_t cls = kNoClass;
    uint8_t n_pos = 0;       // CBasePositionableObject subobjects of the complete object (> 1: repeated base)
    bool uncertain = false;  // part of the RTTI could not be read (unknown typeinfo kind, budget, a virtual base)
};

// ---- Itanium C++ ABI RTTI (2.9.5) without __dynamic_cast (ui-walk-fix)
// ui-tree-dylib classified with __dynamic_cast(complete object, its own typeinfo, target, -1). For a proper base
// that answers null: libc++abi's __dynamic_cast searches from the dynamic type for dst_type nodes that lead to the
// static object, and with static_type == the dynamic type, search_below_dst meets the static type at the very top
// (process_static_type_below_dst) and never looks for dst. Only an object whose class IS the target matched, so on
// the main menu only plain CBasePositionableObject nodes were walked and every CSprite / CTextObject / button child
// was dropped (its parent got kFBad). The walker now reads the typeinfo base-class descriptors itself:
//   __class_type_info      {vptr, name}                                         no bases
//   __si_class_type_info   {vptr, name, base*}                                  one public non-virtual base at +0
//   __vmi_class_type_info  {vptr, name, u32 flags, u32 count, {base*, long offset_flags}[count]}
//                          offset_flags: bit 0 virtual, bit 1 public, >> 8 = the base's offset (non-virtual), or the
//                          offset in the deriving subobject's vtable of its virtual-base offset (virtual)
// so every subobject of a target class is found (multiple, repeated, non-public and virtual bases), once per vtable.
struct Rtti {
    uintptr_t vt_class = 0, vt_si = 0, vt_vmi = 0;  // libc++abi __class_type_info / __si_ / __vmi_ address points
    uintptr_t img_lo = 0, img_hi = 0;               // typeinfos and vtables of the game's classes lie inside
};
constexpr int kRttiMaxHits = 4;
struct RttiHits {
    int32_t off[kRttiMaxHits] = {};  // offsets of the target subobjects in the complete object
    int n = 0;
    bool more = false;  // more than kRttiMaxHits
};

// every subobject of class `target` in the complete object at `full` (typeinfo `ti`); *uncertain when part of the
// hierarchy could not be read
inline void rtti_find(const Rtti& R, uintptr_t full, uintptr_t ti, uintptr_t target, RttiHits* hits,
                      bool* uncertain) {
    struct W {
        const Rtti& R;
        uintptr_t full, target;
        RttiHits* h;
        bool* unc;
        int budget;
        bool ti_ok(uintptr_t t) const { return t >= R.img_lo && t + 16 <= R.img_hi && !(t & 7); }
        void add(int64_t off) {
            for (int i = 0; i < h->n; ++i)
                if (h->off[i] == off) return;  // a virtual base reached twice
            if (h->n >= kRttiMaxHits) {
                h->more = true;
                return;
            }
            h->off[h->n++] = static_cast<int32_t>(off);
        }
        void visit(uintptr_t t, int64_t off, int depth) {
            if (--budget < 0 || depth > 24 || off < -0x100000 || off > 0x100000) {
                *unc = true;
                return;
            }
            if (!ti_ok(t)) return;  // a library class (outside the image): no game class derives below it
            if (t == target) {
                add(off);
                return;
            }
            uintptr_t tv = rd<uintptr_t>(t);
            if (tv == R.vt_class) return;
            if (tv == R.vt_si) {
                visit(rd<uintptr_t>(t, 16), off, depth + 1);
                return;
            }
            if (tv != R.vt_vmi || t + 24 > R.img_hi) {
                *unc = true;  // another typeinfo kind (not a class) or a cut descriptor
                return;
            }
            uint32_t cnt = rd<uint32_t>(t, 20);
            if (cnt == 0 || cnt > 64 || t + 24 + 16ull * cnt > R.img_hi) {
                *unc = true;
                return;
            }
            for (uint32_t k = 0; k < cnt; ++k) {
                uintptr_t bt = rd<uintptr_t>(t, 24 + 16 * k);
                int64_t of = rd<int64_t>(t, 32 + 16 * k);
                int64_t bo = of >> 8;
                if (of & 1) {  // virtual: the deriving subobject's vtable holds the base's offset at [vptr + bo]
                    uintptr_t at = full + static_cast<uintptr_t>(off);
                    if (!in_range(at) || (at & 7)) {
                        *unc = true;
                        continue;
                    }
                    uintptr_t vp = rd<uintptr_t>(at);
                    uintptr_t slot = vp + static_cast<uintptr_t>(bo);
                    if (vp < R.img_lo + 16 || vp >= R.img_hi || (vp & 7) || slot < R.img_lo || slot + 8 > R.img_hi) {
                        *unc = true;
                        continue;
                    }
                    int64_t vbo = rd<int64_t>(slot);
                    if (vbo < -0x100000 || vbo > 0x100000) {
                        *unc = true;
                        continue;
                    }
                    visit(bt, off + vbo, depth + 1);
                } else {
                    visit(bt, off + bo, depth + 1);
                }
            }
        }
    } w{R, full, target, hits, uncertain, 512};
    hits->n = 0;
    hits->more = false;
    if (target) w.visit(ti, 0, 0);
}

// the classes the walker reads, by typeinfo address (0 = absent)
struct RttiTargets {
    uintptr_t pos = 0, btn = 0, txt = 0, input = 0, sprite = 0, popup = 0;
    uintptr_t exploded = 0;      // CExplodedTextObject (ui-walk-text; 0 = never folded)
    uintptr_t wkind_ti[8] = {};  // widget class-specific fields: the first of these the class derives from
    uint8_t wkind[8] = {};
    uint32_t n_wkind = 0;
    uintptr_t skind_ti[4] = {};  // screens with class-specific fields
    uint8_t skind[4] = {};
    uint32_t n_skind = 0;
};

// Env::classify over RTTI (the recorder over the live image, the bench over its own classes). 1 = a C++ object of
// the image (facts in *out), 0 = `vptr` is not a vtable address point, -1 = this object is not a consistent instance
// (nothing cached). pos_delta: the CBasePositionableObject P this vtable belongs to (the one at the vtable's own
// subobject, else the first one after it, else the first) minus the address holding vptr; the other deltas are
// relative to P.
inline int classify_rtti(const Rtti& R, const RttiTargets& T, uintptr_t obj, uintptr_t vptr, ClassInfo* out) {
    if (vptr < R.img_lo + 16 || vptr + 8 > R.img_hi || (vptr & 7)) return 0;
    int64_t ott = rd<int64_t>(vptr - 16);    // offset to top
    uintptr_t ti = rd<uintptr_t>(vptr - 8);  // typeinfo of the complete object
    if (ott > 0 || ott < -0x100000) return 0;
    if (ti < R.img_lo || ti + 16 > R.img_hi || (ti & 7)) return 0;
    uintptr_t tv = rd<uintptr_t>(ti);
    if (!tv || (tv != R.vt_class && tv != R.vt_si && tv != R.vt_vmi)) return 0;
    uintptr_t np = rd<uintptr_t>(ti, 8) & ~(1ULL << 63);
    if (np < R.img_lo || np >= R.img_hi) return 0;
    // the complete object: its own (primary) vtable must say offset 0 and the same typeinfo
    uintptr_t full = static_cast<uintptr_t>(static_cast<int64_t>(obj) + ott);
    if (!in_range(full) || (full & 7)) return -1;
    uintptr_t fv = rd<uintptr_t>(full);
    if (fv < R.img_lo + 16 || fv >= R.img_hi || (fv & 7)) return -1;
    if (rd<int64_t>(fv - 16) != 0 || rd<uintptr_t>(fv - 8) != ti) return -1;
    out->ti = ti;
    out->name = reinterpret_cast<const char*>(np);
    const int32_t at = static_cast<int32_t>(-ott);  // this vtable's subobject in the complete object
    bool unc = false;
    RttiHits P, H;
    rtti_find(R, full, ti, T.pos, &P, &unc);
    if (P.n) {
        int32_t pick = P.off[0];
        bool exact = false, after = false;
        for (int i = 0; i < P.n; ++i) {
            if (P.off[i] == at) {
                pick = at;
                exact = true;
                break;
            }
            if (P.off[i] > at && (!after || P.off[i] < pick)) {
                pick = P.off[i];
                after = true;
            }
        }
        out->pos = true;
        out->pos_delta = pick - at;
        out->n_pos = static_cast<uint8_t>(P.more ? 255 : P.n);
        // a base that is itself positionable (CTextObject, CSprite) must be the one holding P; others: the first
        auto own = [&](uintptr_t target, bool* has, int32_t* delta) {
            rtti_find(R, full, ti, target, &H, &unc);
            for (int i = 0; i < H.n; ++i)
                if (H.off[i] == pick) {
                    *has = true;
                    *delta = 0;
                    return;
                }
            if (H.n == 1 && P.n == 1) {
                *has = true;
                *delta = H.off[0] - pick;
            }
        };
        auto first = [&](uintptr_t target, bool* has, int32_t* delta) {
            rtti_find(R, full, ti, target, &H, &unc);
            if (H.n) {
                *has = true;
                *delta = H.off[0] - pick;
            }
        };
        own(T.txt, &out->text, &out->txt_delta);
        own(T.sprite, &out->sprite, &out->spr_delta);
        if (T.exploded) {  // the per-glyph text must be the CTextObject holding P (folded only through its own text)
            int32_t ed = 0;
            own(T.exploded, &out->exploded, &ed);
            if (out->exploded && (ed != 0 || !out->text || out->txt_delta != 0)) out->exploded = false;
        }
        first(T.btn, &out->button, &out->btn_delta);
        int32_t dummy = 0;
        first(T.input, &out->input, &dummy);
        for (uint32_t k = 0; k < T.n_wkind; ++k) {
            bool has = false;
            int32_t d = 0;
            first(T.wkind_ti[k], &has, &d);
            if (has) {
                out->xkind = T.wkind[k];
                out->x_delta = d;
                break;
            }
        }
        (void)exact;
    } else {
        // a screen (or any other object): a popup, and the screens with class-specific fields (x_delta relative to
        // the address holding vptr)
        rtti_find(R, full, ti, T.popup, &H, &unc);
        out->popup = H.n > 0;
        for (uint32_t k = 0; k < T.n_skind; ++k) {
            rtti_find(R, full, ti, T.skind_ti[k], &H, &unc);
            if (H.n) {
                out->xkind = T.skind[k];
                out->x_delta = H.off[0] - at;
                break;
            }
        }
    }
    out->uncertain = unc;
    return 1;
}

// The host side: memory safety checks and RTTI. The recorder implements it over the live image; the bench with
// fakes.
struct Env {
    // address range of the main image (vtables, typeinfo, strings live inside it)
    uintptr_t img_lo = 0, img_hi = 0;
    // > 0 when p is the start of a live malloc block (malloc_size)
    size_t (*block_size)(const void* p) = nullptr;
    // fill `out` for the object at `obj` whose first qword is `vptr` (vptr already inside the image). Returns 1 = a
    // C++ object of the image (cached), 0 = `vptr` is not a vtable address point (cached as such), -1 = the vtable
    // is one but this object does not look like a complete instance (nothing cached; the next object decides).
    int (*classify)(uintptr_t obj, uintptr_t vptr, ClassInfo* out) = nullptr;
    uint64_t (*now_ns)() = nullptr;
    // the value of a CCryptVar<unsigned int> at p (the recorder's crypt_u32); null = not decoded (xval 0)
    uint32_t (*crypt_u32)(uintptr_t p) = nullptr;
};

// The segment writer + walker. One instance per process; all on the game thread except the geometry block.
class Walker {
  public:
    Env env;
    uint8_t* seg = nullptr;  // the mapped segment (kSegBytes, zero-filled)
    uint64_t snapshots = 0;
    uint64_t stat_uncertain = 0;  // records walked with kFUncertain (cumulative)
    uint64_t stat_rejected = 0;   // children not walked (not an object of the image; the parent got kFBad)
    // last snapshot (kept for the trace-file record)
    UiSlotHdr last_hdr{};
    UiScreen last_scr[kMaxScreens];
    UiRec last_recs[kMaxRecs];
    UiLongText last_long[kMaxLong];

    void init(uint8_t* mem) {
        seg = mem;
        UiSegHdr* h = hdr();
        h->version = kVersion;
        h->size = kSegBytes;
        h->n_slots = kSlots;
        h->slot_bytes = kSlotBytes;
        h->max_recs = kMaxRecs;
        h->rec_size = sizeof(UiRec);
        h->max_screens = kMaxScreens;
        h->screen_size = sizeof(UiScreen);
        h->max_classes = kMaxClasses;
        h->class_size = kClassLen;
        h->classes_off = kClassesOff;
        h->slots_off = kSlotsOff;
        h->flags = kHdrActive;
        uint64_t magic;
        memcpy(&magic, kMagic, 8);
        __atomic_store_n(reinterpret_cast<uint64_t*>(h->magic), magic, __ATOMIC_RELEASE);  // last
    }
    UiSegHdr* hdr() { return reinterpret_cast<UiSegHdr*>(seg); }

    void mark(uint32_t set, uint32_t clear) {
        if (!seg) return;
        uint32_t f = __atomic_load_n(&hdr()->flags, __ATOMIC_ACQUIRE);
        __atomic_store_n(&hdr()->flags, (f & ~clear) | set, __ATOMIC_RELEASE);
    }

    void heartbeat(uint64_t now) {
        if (!seg) return;
        __atomic_store_n(&hdr()->frame_wall_ns, now, __ATOMIC_RELEASE);
        __atomic_store_n(&hdr()->frames, hdr()->frames + 1, __ATOMIC_RELEASE);
    }

    // One frame: the screen tree under `mgr` (the CScreenManager, itself a CBaseScreen) -> a snapshot.
    void frame(uintptr_t mgr) {
        if (!seg) return;
        uint64_t t0 = env.now_ns ? env.now_ns() : 0;
        UiSlotHdr sh{};
        n_rec_ = 0;
        n_scr_ = 0;
        n_root_ = 0;
        n_cut_ = 0;
        n_long_ = 0;
        long_dropped_ = 0;
        dropped_ = 0;
        slot_flags_ = 0;
        walked_ = cut_button_ = cut_text_ = cut_sprite_ = cut_other_ = cut_unwalked_ = folded_recs_ = folded_ = 0;
        sh.top_screen = 0xffffffffu;
        if (!mgr) {
            slot_flags_ |= kSlotNoManager;
        } else {
            collect_screens(mgr, 0, 0xffff);
            uintptr_t last = top_of(mgr);
            for (uint32_t i = 0; i < n_scr_; ++i)
                if (scr_[i].depth == 0 && scr_[i].ptr == last) {
                    sh.top_screen = i;
                    scr_[i].flags |= kSTop;
                }
            // pass 1: roots embedded in their screen (definitive owner); pass 2: pointer members (the lobby's current
            // module is scanned as part of its screen)
            for (int pass = 0; pass < 2; ++pass)
                for (uint32_t i = 0; i < n_scr_; ++i) {
                    scan_screen(i, scr_[i].ptr, pass == 1, true);
                    if (aux_[i]) scan_screen(i, aux_[i], pass == 1, false);
                }
            // walk order: popups first (the last one in tree order first), then every other screen from the last one
            // in tree order to the first (children before parents), so the record cap drops the bottom of the stack
            uint32_t order[kMaxScreens];
            uint32_t n_order = 0;
            for (int pass = 0; pass < 2; ++pass)
                for (uint32_t k = n_scr_; k-- > 0;)
                    if (((scr_[k].flags & kSPopup) != 0) == (pass == 0)) order[n_order++] = k;
            for (uint32_t o = 0; o < n_order; ++o) {
                uint32_t i = order[o];
                scr_[i].order = o;
                scr_[i].first_rec = static_cast<uint16_t>(n_rec_);
                bool drawn = (scr_[i].flags & kSDrawn) != 0;
                uint32_t dropped_before = dropped_;
                for (uint32_t r = 0; r < n_root_; ++r) {
                    if (root_scr_[r] != i) continue;
                    ++scr_[i].n_roots;
                    Mat id = Mat::identity();
                    walk(roots_[r], 0, kNoParent, static_cast<uint8_t>(i), drawn, id, root_flags_[r]);
                }
                if (dropped_ != dropped_before) scr_[i].flags |= kSCut;
                scr_[i].n_recs = static_cast<uint16_t>(n_rec_ - scr_[i].first_rec);
            }
            // the record cap: buttons, then texts, then the rest (ui-walk-text)
            apply_cap();
            // whole texts of the cut text records, in walk order (popups first)
            for (uint32_t c = 0; c < n_cut_; ++c) {
                if (n_long_ >= kMaxLong) {
                    long_dropped_ = n_cut_ - c;
                    break;
                }
                UiLongText& L = long_[n_long_];
                bool bad = false;
                size_t full = 0;
                bool cut = copy_string(cut_str_[c], L.text, kLongLen, &bad, &full);
                if (bad || !L.text[0]) continue;
                L.rec = static_cast<uint16_t>(cut_rec_[c]);
                L.len = static_cast<uint16_t>(full > 0xffff ? 0xffff : full);
                L.cut = cut ? 1u : 0u;
                rec_[cut_rec_[c]].vflags |= kVLong;
                ++n_long_;
            }
        }
        sh.n_recs = n_rec_;
        sh.n_screens = n_scr_;
        sh.n_roots = n_root_;
        sh.dropped = dropped_;
        sh.flags = slot_flags_;
        sh.n_classes = n_classes_;
        sh.n_long = n_long_;
        sh.long_dropped = long_dropped_;
        sh.walked = walked_ ? walked_ : n_rec_;
        sh.cut_button = cut_button_;
        sh.cut_text = cut_text_;
        sh.cut_sprite = cut_sprite_;
        sh.cut_other = cut_other_;
        sh.cut_unwalked = cut_unwalked_;
        sh.folded_recs = folded_recs_;
        sh.folded = folded_;
        uint64_t t1 = env.now_ns ? env.now_ns() : 0;
        sh.wall_ns = t1;
        sh.walk_ns = static_cast<uint32_t>(t1 > t0 ? (t1 - t0 > 0xffffffffull ? 0xffffffffull : t1 - t0) : 0);
        sh.frame = hdr()->frames;
        publish(sh);
        UiSegHdr* h = hdr();
        h->walk_ns_last = sh.walk_ns;
        if (sh.walk_ns > h->walk_ns_max) h->walk_ns_max = sh.walk_ns;
        __atomic_store_n(&h->walks, h->walks + 1, __ATOMIC_RELEASE);
    }

    uint32_t n_classes() const { return n_classes_; }
    const char* class_name(uint32_t i) const {
        return i < n_classes_ ? reinterpret_cast<const char*>(seg + kClassesOff + i * kClassLen) : "";
    }

    // the per-vtable cache (also used by the recorder for the screen classes)
    const ClassInfo* info(uintptr_t obj, uintptr_t vptr) {
        if (vptr < env.img_lo + 16 || vptr >= env.img_hi || (vptr & 7)) return nullptr;
        uint32_t h = static_cast<uint32_t>((vptr >> 3) * 2654435761u) & (kCache - 1);
        for (uint32_t k = 0; k < kCache; ++k) {
            Slot& s = cache_[(h + k) & (kCache - 1)];
            if (s.used && s.ci.vptr == vptr) return s.ci.valid ? &s.ci : nullptr;
            if (!s.used) {
                if (n_cache_ >= kCache * 3 / 4) return nullptr;  // full: no new classes this session
                ClassInfo ci;
                ci.vptr = vptr;
                int res = env.classify ? env.classify(obj, vptr, &ci) : 0;
                if (res < 0) return nullptr;  // undecided: not cached
                ci.valid = res > 0;
                if (ci.valid) ci.cls = class_id(ci.ti, ci.name);
                s.ci = ci;
                s.used = true;
                ++n_cache_;
                return s.ci.valid ? &s.ci : nullptr;
            }
        }
        return nullptr;
    }

  private:
    struct Mat {
        float a, b, c, d, tx, ty;  // x' = a x + c y + tx, y' = b x + d y + ty
        static Mat identity() { return Mat{1, 0, 0, 1, 0, 0}; }
        Mat mul(const Mat& m) const {  // this * m
            return Mat{a * m.a + c * m.b, b * m.a + d * m.b, a * m.c + c * m.d, b * m.c + d * m.d,
                       a * m.tx + c * m.ty + tx, b * m.tx + d * m.ty + ty};
        }
        void apply(float x, float y, float* ox, float* oy) const {
            *ox = a * x + c * y + tx;
            *oy = b * x + d * y + ty;
        }
    };
    static constexpr uint32_t kCache = 2048;
    struct Slot {
        bool used = false;
        ClassInfo ci;
    };
    Slot cache_[kCache];
    uint32_t n_cache_ = 0;
    // class table (typeinfo -> id)
    uintptr_t class_ti_[kMaxClasses] = {};
    uint32_t n_classes_ = 0;
    // frame scratch
    UiScreen scr_[kMaxScreens];
    UiRec rec_[kMaxWalk];               // the walk's scratch: apply_cap keeps at most kMaxRecs of them, compacted
    uintptr_t roots_[kMaxRoots];
    uint16_t root_flags_[kMaxRoots];
    uint32_t root_scr_[kMaxRoots];
    uintptr_t aux_[kMaxScreens];        // a second block scanned for the screen's roots (the lobby's module), 0 none
    uintptr_t cut_str_[kMaxWalk];       // the std::string of each cut text record (walk order)
    uint32_t cut_rec_[kMaxWalk];
    UiLongText long_[kMaxLong];
    // apply_cap scratch
    uint8_t tier_[kMaxWalk];            // 0 button-like, 1 text / inside a button, 2 the rest
    uint8_t inbtn_[kMaxWalk];           // inside a button-like record's subtree
    uint8_t keep_[kMaxWalk];
    uint16_t pre_[kMaxWalk + 1];        // kept records before index i (= the new index of a kept record)
    uint32_t n_rec_ = 0, n_scr_ = 0, n_root_ = 0, dropped_ = 0, slot_flags_ = 0, n_cut_ = 0, n_long_ = 0,
             long_dropped_ = 0;
    uint32_t walked_ = 0, cut_button_ = 0, cut_text_ = 0, cut_sprite_ = 0, cut_other_ = 0, cut_unwalked_ = 0,
             folded_recs_ = 0, folded_ = 0;
    static constexpr uint32_t kMaxFold = 4096;  // nodes counted under one folded record

    uint16_t class_id(uintptr_t ti, const char* name) {
        for (uint32_t i = 0; i < n_classes_; ++i)
            if (class_ti_[i] == ti) return static_cast<uint16_t>(i);
        if (n_classes_ >= kMaxClasses) {
            mark(kHdrClassesFull, 0);
            return kNoClass;
        }
        uint32_t i = n_classes_;
        char* dst = reinterpret_cast<char*>(seg + kClassesOff + i * kClassLen);
        size_t n = name ? strnlen(name, kClassLen - 1) : 0;
        memcpy(dst, name ? name : "", n);
        dst[n] = 0;
        class_ti_[i] = ti;
        n_classes_ = i + 1;
        __atomic_store_n(&hdr()->n_classes, n_classes_, __ATOMIC_RELEASE);
        return static_cast<uint16_t>(i);
    }

    // libc++ std::string (non-alternate layout: bit 0 of byte 0 = long) -> a NUL-terminated cut copy; true = cut.
    // *full = the string's own length.
    bool copy_string(uintptr_t s, char* dst, size_t cap, bool* bad, size_t* full = nullptr) {
        dst[0] = 0;
        if (full) *full = 0;
        uint8_t b0 = rd<uint8_t>(s);
        const char* src;
        size_t n;
        if (b0 & 1) {
            n = rd<uint64_t>(s, 8);
            uintptr_t data = rd<uintptr_t>(s, 0x10);
            if (!n) return false;
            if (n > (1u << 20) || !in_range(data)) {
                *bad = true;
                return false;
            }
            src = reinterpret_cast<const char*>(data);
        } else {
            n = b0 >> 1;
            if (n > 22) {
                *bad = true;
                return false;
            }
            src = reinterpret_cast<const char*>(s + 1);
        }
        if (full) *full = n;
        bool cut = n > cap - 1;
        if (cut) n = cap - 1;
        memcpy(dst, src, n);
        dst[n] = 0;
        return cut;
    }

    uintptr_t top_of(uintptr_t mgr) {
        uintptr_t last = rd<uintptr_t>(mgr, SCR_CHILDREN);  // end node .prev = the last child's node
        if (!last || !in_range(last)) return 0;
        uintptr_t v = rd<uintptr_t>(last, SCR_LNODE_VALUE);
        return in_range(v) ? v : 0;
    }

    void collect_screens(uintptr_t parent, uint32_t depth, uint16_t parent_idx) {
        uintptr_t end = parent + SCR_CHILDREN;
        uintptr_t node = rd<uintptr_t>(parent, SCR_CHILDREN_NEXT);
        for (int guard = 0; node && node != end && guard < 64; ++guard) {
            if (!in_range(node) || (node & 7)) return;
            uintptr_t s = rd<uintptr_t>(node, SCR_LNODE_VALUE);
            if (s && in_range(s) && !(s & 7)) {
                if (n_scr_ >= kMaxScreens) {
                    slot_flags_ |= kSlotScreensCut;
                    return;
                }
                uint32_t i = n_scr_++;
                UiScreen& e = scr_[i];
                memset(&e, 0, sizeof e);
                aux_[i] = 0;
                e.ptr = s;
                e.depth = static_cast<uint8_t>(depth);
                e.parent = parent_idx;
                const ClassInfo* ci = info(s, rd<uintptr_t>(s));
                e.cls = ci ? ci->cls : kNoClass;
                bool bad = false;
                if (copy_string(s + SCR_NAME, e.name, sizeof e.name, &bad)) e.flags |= kSNameCut;
                e.state = rd<uint32_t>(s, SCR_STATE);
                e.raw_flags = rd<uint32_t>(s, SCR_FLAGS);
                e.fade = rd<float>(s, SCR_FADE);
                if (e.state == SCR_DRAWN_STATE && !(e.raw_flags & SCR_FLAG_NODRAW)) e.flags |= kSDrawn;
                if (ci && ci->popup) e.flags |= kSPopup;
                uintptr_t xo = s + static_cast<intptr_t>(ci ? ci->x_delta : 0);
                if (ci && ci->xkind == kXTowerPanel) {  // the selected tower (a live block of a tower's size)
                    e.xkind = kXTowerPanel;
                    uintptr_t t = rd<uintptr_t>(xo, PANEL_TOWER);
                    if (tower_ok(t)) {
                        e.xid = rd<uint32_t>(t, TWR_ID);
                        e.xval = rd<uint64_t>(t, TWR_TYPE);
                    }
                } else if (ci && ci->xkind == kXPlacement) {  // the ghost tower and its can-place colour
                    e.xkind = kXPlacement;
                    uintptr_t t = rd<uintptr_t>(xo, PLC_GHOST);
                    if (tower_ok(t)) {
                        e.xid = rd<uint32_t>(t, TWR_ID);
                        e.xval = rd<uint64_t>(t, TWR_TYPE);
                        e.xaux = rd<uint32_t>(t, TWR_RANGE_RGBA);
                        e.xf0 = rd<float>(t, TWR_POS);
                        e.xf1 = rd<float>(t, TWR_POS + 4);
                        e.xstate = e.xaux == RGBA_PLACE_OK ? kPlaceOk : e.xaux == RGBA_PLACE_BAD ? kPlaceBad
                                                                                                 : kPlaceUnknown;
                    }
                } else if (ci && ci->xkind == kXLobby) {  // the current lobby module (its class = the stage)
                    e.xkind = kXLobby;
                    uintptr_t m = rd<uintptr_t>(xo, LOBBY_MODULE);
                    if (m && in_range(m) && !(m & 7) &&
                        (!env.block_size || env.block_size(reinterpret_cast<const void*>(m)) >= LMOD_NEXT + 4)) {
                        const ClassInfo* mi = info(m, rd<uintptr_t>(m));
                        e.xval = (mi && mi->cls != kNoClass) ? mi->cls + 1u : 0u;
                        uint32_t ph = rd<uint32_t>(m, LMOD_PHASE);
                        e.xstate = static_cast<uint8_t>(ph > 255 ? 255 : ph);
                        e.xid = rd<uint32_t>(m, LMOD_STATE);
                        e.xaux = rd<uint32_t>(m, LMOD_NEXT);
                        if (mi) aux_[i] = m;
                    }
                }
                if (depth + 1 < kMaxScreenDepth) collect_screens(s, depth + 1, static_cast<uint16_t>(i));
            }
            node = rd<uintptr_t>(node, SCR_LNODE_NEXT);
        }
    }

    // a CBaseTower pointer whose block holds every field read from it
    bool tower_ok(uintptr_t t) {
        if (!t || !in_range(t) || (t & 7)) return false;
        if (!env.block_size) return true;
        size_t need = TWR_TYPE + 8 > TWR_RANGE_RGBA + 4 ? TWR_TYPE + 8 : TWR_RANGE_RGBA + 4;
        return env.block_size(reinterpret_cast<const void*>(t)) >= need;
    }

    // a CBasePositionableObject P (its vtable says so and P is its positionable subobject)
    bool is_pos(uintptr_t p) {
        if (!in_range(p) || (p & 7)) return false;
        const ClassInfo* ci = info(p, rd<uintptr_t>(p));
        return ci && ci->pos && ci->pos_delta == 0;
    }

    uintptr_t climb(uintptr_t p, uint16_t* flags) {
        for (int i = 0; i < 32; ++i) {
            uintptr_t up = rd<uintptr_t>(p, PO_PARENT);
            if (!up) return p;
            if (!is_pos(up)) {
                *flags |= kFBad;
                return p;
            }
            p = up;
        }
        *flags |= kFBad;
        return p;
    }

    void add_root(uintptr_t root, uint32_t screen, uint16_t flags) {
        for (uint32_t r = 0; r < n_root_; ++r)
            if (roots_[r] == root) {
                if (root_scr_[r] == screen) root_flags_[r] |= flags & (kFHeld | kFEmbedded);
                return;
            }
        if (n_root_ >= kMaxRoots) {
            slot_flags_ |= kSlotRootsCut;
            return;
        }
        roots_[n_root_] = root;
        root_flags_[n_root_] = flags;
        root_scr_[n_root_] = screen;
        ++n_root_;
    }

    // the block at s (screen i's object, or its auxiliary block) -> roots of screen i
    void scan_screen(uint32_t i, uintptr_t s, bool pointers, bool own) {
        size_t bs = env.block_size ? env.block_size(reinterpret_cast<const void*>(s)) : 0;
        if (!bs) {
            if (own) scr_[i].flags |= kSNoBlock;
            return;
        }
        size_t lim = bs < kMaxScanBytes ? bs : kMaxScanBytes;
        for (size_t off = 8; off + 8 <= lim; off += 8) {
            uintptr_t v = rd<uintptr_t>(s + off);
            if (!pointers) {
                if (v < env.img_lo + 16 || v >= env.img_hi || (v & 7)) continue;
                // the containing complete object (offset to top, vtable[-2]) must start inside the screen block
                int64_t ott = rd<int64_t>(v - 16);
                if (ott > 0 || static_cast<int64_t>(off) + ott < 0) continue;
                const ClassInfo* ci = info(s + off, v);
                if (!ci || !ci->pos) continue;
                int64_t at = static_cast<int64_t>(off) + ci->pos_delta;
                if (at < 0 || static_cast<size_t>(at) + PO_SIZE > bs) continue;  // the object must lie inside
                uint16_t f = kFHeld;
                uintptr_t p = s + static_cast<uintptr_t>(at);
                uintptr_t r = climb(p, &f);
                if (r == p) f |= kFEmbedded;
                add_root(r, i, f);
            } else {
                if ((v & 0xf) || !in_range(v) || (v >= env.img_lo && v < env.img_hi)) continue;
                if (v >= s && v < s + bs) continue;  // points into the screen itself (pass 1 has it)
                size_t vb = env.block_size(reinterpret_cast<const void*>(v));
                if (vb < PO_SIZE) continue;
                uintptr_t w = rd<uintptr_t>(v);
                if (w < env.img_lo + 16 || w >= env.img_hi || (w & 7)) continue;
                if (rd<int64_t>(w - 16) != 0) continue;  // a block start is a complete object: offset to top 0
                const ClassInfo* ci = info(v, w);
                if (!ci || !ci->pos) continue;
                if (ci->pos_delta < 0 || static_cast<size_t>(ci->pos_delta) + PO_SIZE > vb) continue;
                uint16_t f = kFHeld;
                uintptr_t p = v + static_cast<uintptr_t>(ci->pos_delta);
                uintptr_t r = climb(p, &f);
                add_root(r, i, f);
            }
        }
    }

    static bool finite(float v) { return std::isfinite(v); }

    Mat local_of(uintptr_t p) {
        float x = rd<float>(p, PO_POS), y = rd<float>(p, PO_POS + 4);
        float ang = rd<float>(p, PO_ANGLE) * 3.14159265f / 180.0f;
        float sx = rd<float>(p, PO_SCALE), sy = rd<float>(p, PO_SCALE + 4);
        float cs = std::cos(ang), sn = std::sin(ang);
        return Mat{cs * sx, sn * sx, -sn * sy, cs * sy, x, y};
    }

    // pre-order walk of one widget; returns its record index or -1
    int walk(uintptr_t p, uint32_t depth, uint16_t parent, uint8_t screen, bool parent_shown, const Mat& parent_world,
             uint16_t extra_flags) {
        if (n_rec_ >= kMaxWalk) {
            ++dropped_;
            ++cut_unwalked_;
            slot_flags_ |= kSlotTruncated;
            return -1;
        }
        uintptr_t vp = in_range(p) && !(p & 7) ? rd<uintptr_t>(p) : 0;
        const ClassInfo* ci = vp ? info(p, vp) : nullptr;
        // proven: the RTTI puts a CBasePositionableObject exactly at p. A child the game's list holds that is not
        // proven is still walked (kFUncertain, only its positionable fields) when it is a readable object whose first
        // qword points into the image; anything else is rejected (the parent gets kFBad, stat_rejected counts it)
        const bool sure = ci && ci->pos && ci->pos_delta == 0;
        if (!sure && (!vp || vp < env.img_lo + 16 || vp >= env.img_hi || (vp & 7))) {
            if (parent != kNoParent) rec_[parent].flags |= kFBad;
            ++stat_rejected;
            return -1;
        }
        uint32_t idx = n_rec_++;
        UiRec& r = rec_[idx];
        memset(&r, 0, sizeof r);
        r.parent = parent;
        r.depth = static_cast<uint8_t>(depth > 255 ? 255 : depth);
        r.screen = screen;
        r.cls = ci ? ci->cls : kNoClass;
        r.obj = p;
        uint16_t fl = extra_flags;
        if (!sure || ci->uncertain) {
            fl |= kFUncertain;
            ++stat_uncertain;
        }
        // the class-specific fields only through a proven P (an unproven object's deltas mean nothing)
        static const ClassInfo kPlain{};
        if (!sure) ci = &kPlain;
        // transform: the game's world matrix when it is up to date, else parent * local
        Mat world;
        bool dirty = rd<uint8_t>(p, PO_DIRTY) != 0;
        if (!dirty) {
            float m[16];
            memcpy(m, reinterpret_cast<const void*>(p + PO_WORLD), sizeof m);
            world = Mat{m[0], m[1], m[4], m[5], m[12], m[13]};
        } else {
            world = (parent == kNoParent ? Mat::identity() : parent_world).mul(local_of(p));
            fl |= kFStale;
        }
        float lw = rd<float>(p, PO_W), lh = rd<float>(p, PO_H);
        uint32_t ax = rd<uint32_t>(p, PO_ALIGN_X), ay = rd<uint32_t>(p, PO_ALIGN_Y);
        r.align_x = static_cast<uint8_t>(ax > 255 ? 255 : ax);
        r.align_y = static_cast<uint8_t>(ay > 255 ? 255 : ay);
        r.lw = lw;
        r.lh = lh;
        float hw = lw * 0.5f, hh = lh * 0.5f;
        float cx = 0, cy = 0;
        if (ax == 1) cx = hw;
        else if (ax == 2) cx = -hw;
        else if (ax == 5) cx = rd<float>(p, PO_ANCHOR);
        if (ay == 3) cy = hh;
        else if (ay == 4) cy = -hh;
        else if (ay == 5) cy = rd<float>(p, PO_ANCHOR + 4);
        float xs[4], ys[4];
        world.apply(cx - hw, cy - hh, &xs[0], &ys[0]);
        world.apply(cx + hw, cy - hh, &xs[1], &ys[1]);
        world.apply(cx - hw, cy + hh, &xs[2], &ys[2]);
        world.apply(cx + hw, cy + hh, &xs[3], &ys[3]);
        float x0 = xs[0], x1 = xs[0], y0 = ys[0], y1 = ys[0];
        for (int k = 1; k < 4; ++k) {
            x0 = xs[k] < x0 ? xs[k] : x0;
            x1 = xs[k] > x1 ? xs[k] : x1;
            y0 = ys[k] < y0 ? ys[k] : y0;
            y1 = ys[k] > y1 ? ys[k] : y1;
        }
        r.ox = world.tx;
        r.oy = world.ty;
        r.sx = std::sqrt(world.a * world.a + world.b * world.b);
        r.sy = std::sqrt(world.c * world.c + world.d * world.d);
        if (finite(x0) && finite(x1) && finite(y0) && finite(y1) && finite(r.ox) && finite(r.oy)) {
            r.x = x0;
            r.y = y0;
            r.w = x1 - x0;
            r.h = y1 - y0;
        } else {
            r.x = r.y = r.w = r.h = r.ox = r.oy = 0;
            fl |= kFBad;
        }
        uint8_t shown = rd<uint8_t>(p, PO_VISIBLE);
        r.shown_raw = shown;
        if (shown) fl |= kFVisible;
        bool now_shown = parent_shown && shown;
        if (now_shown) fl |= kFShown;
        fl |= kFEnabled;
        if (ci->input) fl |= kFTouch;
        bool bad = false;
        if (ci->button) {
            uintptr_t b = p + static_cast<intptr_t>(ci->btn_delta);
            fl |= kFButton;
            r.btn_flags = rd<uint8_t>(b, BTN_FLAGS);
            r.btn_pressed = rd<uint8_t>(b, BTN_PRESSED);
            r.btn_state2 = rd<uint8_t>(b, BTN_STATE2);
            if (r.btn_flags & 1) fl &= ~kFEnabled;
            if (r.btn_pressed) fl |= kFPressed;
            if (copy_string(b + BTN_NAME, r.name, sizeof r.name, &bad)) fl |= kFNameCut;
        }
        if (ci->text) {
            uintptr_t t = p + static_cast<intptr_t>(ci->txt_delta);
            fl |= kFText;
            if (copy_string(t + TXT_TEXT, r.text, sizeof r.text, &bad)) {
                fl |= kFTextCut;
                if (n_cut_ < kMaxWalk) {  // copied whole after the walk (the long-text table)
                    cut_str_[n_cut_] = t + TXT_TEXT;
                    cut_rec_[n_cut_] = idx;
                    ++n_cut_;
                }
            }
        }
        if (ci->sprite) {  // the sprite's name (SSpriteInfo +0xb8) and vertex 0's colour
            uintptr_t sp = p + static_cast<intptr_t>(ci->spr_delta);
            r.vflags |= kVSprite;
            uintptr_t si = rd<uintptr_t>(sp, SPR_INFO);
            if (si && in_range(si) && !(si & 7)) {
                bool sbad = false;
                if (copy_string(si + SINFO_NAME, r.sprite, sizeof r.sprite, &sbad)) r.vflags |= kVSpriteCut;
            }
            uint32_t nv = rd<uint32_t>(sp, SPR_NVERTS);
            uintptr_t vs = rd<uintptr_t>(sp, SPR_VERTS);
            if (nv > 0 && nv < 4096 && vs && in_range(vs) && !(vs & 3)) {
                r.colour = rd<uint32_t>(vs, SPR_VCOLOUR);
                r.vflags |= kVColour;
            }
        }
        uintptr_t xo = p + static_cast<intptr_t>(ci->x_delta);
        r.xkind = ci->xkind;
        switch (ci->xkind) {
            case kXTowerButton: {
                r.xval = rd<uint64_t>(xo, TWB_FLAG);
                uintptr_t info_p = rd<uintptr_t>(xo, TWB_INFO);
                uintptr_t s = (r.xval && in_range(info_p) && !(info_p & 7)) ? info_p + TINFO_ICON : xo + TWB_DEFAULT;
                copy_string(s, r.extra2, sizeof r.extra2, &bad);
                r.xstate = rd<uint8_t>(xo, TWB_DISABLED) ? 1 : 0;
                if (r.xstate) fl &= ~kFEnabled;  // the card's own disabled flag (CTowerButton::SetDisabled)
                break;
            }
            case kXShopCard: {
                r.xval = rd<uint64_t>(xo, SHP_FLAG);
                copy_string(xo + SHP_TYPE, r.extra, sizeof r.extra, &bad);
                copy_string(xo + SHP_ICON, r.extra2, sizeof r.extra2, &bad);
                uint32_t av = rd<uint32_t>(xo, SHP_AVAIL);
                r.xstate = static_cast<uint8_t>(av > 255 ? 255 : av);
                break;
            }
            case kXBloonButton: {
                uintptr_t set = rd<uintptr_t>(xo, BLB_SET);
                if (env.crypt_u32 && in_range(set) && !(set & 7)) r.xval = env.crypt_u32(set + BSET_TYPE);
                uintptr_t lk = rd<uintptr_t>(xo, BLB_LOCK);
                if (lk && in_range(lk) && !(lk & 7)) r.xstate = rd<uint8_t>(lk, PO_VISIBLE) ? 1 : 0;
                break;
            }
            case kXToggle: {  // bit 0 on, bit 1 locked: the shown byte of the on / lock sprites
                uintptr_t on = rd<uintptr_t>(xo, TGL_ON), lk = rd<uintptr_t>(xo, TGL_LOCK);
                if (in_range(on) && !(on & 7)) r.xval |= rd<uint8_t>(on, PO_VISIBLE) ? 1u : 0u;
                if (in_range(lk) && !(lk & 7)) r.xval |= rd<uint8_t>(lk, PO_VISIBLE) ? 2u : 0u;
                break;
            }
            case kXIncomeBoost:  // cost | boost << 32
                if (env.crypt_u32)
                    r.xval = env.crypt_u32(xo + IBB_COST) | (static_cast<uint64_t>(env.crypt_u32(xo + IBB_BOOST)) << 32);
                break;
            case kXPower:
                r.xval = rd<uint64_t>(xo, PWR_TYPE);
                break;
            case kXAbility: {  // the icon CSprite's SSpriteInfo name, the ready count, the cooldown icon's shown byte
                uintptr_t ic = rd<uintptr_t>(xo, ABL_ICON);
                if (ic && in_range(ic) && !(ic & 7)) {
                    uintptr_t si = rd<uintptr_t>(ic, SPR_INFO);
                    if (si && in_range(si) && !(si & 7)) copy_string(si + SINFO_NAME, r.extra2, sizeof r.extra2, &bad);
                }
                uint32_t n = rd<uint32_t>(xo, ABL_COUNT);
                r.xstate = n ? 1 : 0;
                uint64_t cool = 0;
                uintptr_t cd = rd<uintptr_t>(xo, ABL_COOL);
                if (cd && in_range(cd) && !(cd & 7)) cool = rd<uint8_t>(cd, PO_VISIBLE) ? 1 : 0;
                r.xval = n | (cool << 32);
                break;
            }
            default:
                break;
        }
        if (bad) fl |= kFBad;
        if (ci->exploded) {  // a per-glyph text: one record (its own text is the whole string), the subtree counted
            uint32_t nodes = 0, glyphs = 0;
            bool fbad = false;
            uint32_t direct = count_folded(p, depth, &nodes, &glyphs, &fbad);
            r.xkind = kXExplodedText;
            r.xval = nodes | (static_cast<uint64_t>(glyphs) << 32);
            fl |= kFFolded;
            if (nodes) fl |= kFChildrenCut;
            if (fbad) fl |= kFBad;
            r.flags = fl;
            r.n_children = static_cast<uint16_t>(direct > 0xffff ? 0xffff : direct);
            ++folded_recs_;
            folded_ += nodes;
            return static_cast<int>(idx);
        }
        // children (in the game's list order = draw order)
        // (the lists do not change during the walk: it runs between frames on the game thread, so the nodes are
        // followed directly, nothing is buffered on the stack)
        uintptr_t head = p + PO_CHILDREN;
        uintptr_t node = rd<uintptr_t>(head);
        uint32_t total = 0, listed = 0;
        r.flags = fl;
        bool deep = depth + 1 >= kMaxDepth;
        for (uint32_t guard = 0; node && node != head && guard < 4096; ++guard) {
            if (!in_range(node) || (node & 7)) {
                rec_[idx].flags |= kFBad;
                break;
            }
            ++total;
            if (deep || listed >= kMaxChildren) {
                rec_[idx].flags |= kFChildrenCut;
            } else if (n_rec_ >= kMaxWalk) {
                ++dropped_;
                ++cut_unwalked_;
                slot_flags_ |= kSlotTruncated;
                rec_[idx].flags |= kFChildrenCut;
            } else {
                ++listed;
                walk(node - PO_NODE, depth + 1, static_cast<uint16_t>(idx), screen, now_shown, world, 0);
            }
            node = rd<uintptr_t>(node);
        }
        rec_[idx].n_children = static_cast<uint16_t>(total > 0xffff ? 0xffff : total);
        return static_cast<int>(idx);
    }

    // the subtree of a folded record (ui-walk-text): every node counted (*glyphs: the proven CTextObjects among them),
    // nothing recorded; only proven CBasePositionableObjects are descended into. Returns the direct children.
    uint32_t count_folded(uintptr_t p, uint32_t depth, uint32_t* nodes, uint32_t* glyphs, bool* bad) {
        uintptr_t head = p + PO_CHILDREN;
        uintptr_t node = rd<uintptr_t>(head);
        uint32_t direct = 0;
        for (uint32_t guard = 0; node && node != head && guard < 4096; ++guard) {
            if (!in_range(node) || (node & 7)) {
                *bad = true;
                break;
            }
            if (*nodes >= kMaxFold) break;
            ++direct;
            ++*nodes;
            uintptr_t c = node - PO_NODE;
            uintptr_t vp = rd<uintptr_t>(c);
            const ClassInfo* ci = vp ? info(c, vp) : nullptr;
            if (ci && ci->pos && ci->pos_delta == 0) {
                if (ci->text) ++*glyphs;
                if (depth + 1 < kMaxDepth) count_folded(c, depth + 1, nodes, glyphs, bad);
            }
            node = rd<uintptr_t>(node);
        }
        return direct;
    }

    // the record cap (ui-walk-text): the walk produced n_rec_ records (at most kMaxWalk) in walk order (popups first,
    // then the screens bottom-up). When they exceed kMaxRecs, keep by tier, each tier in walk order, a record with
    // every ancestor it needs: 0 button-like (kFButton / kFTouch / a class-specific widget), 1 texts and the subtrees
    // of buttons (a button's label / sprite), 2 the rest. Then compact (order kept: a screen's records stay
    // contiguous), remap parents, the screens' record ranges and the cut-text list; count the cut ones per class.
    void apply_cap() {
        const uint32_t n = n_rec_;
        walked_ = n;
        if (n <= kMaxRecs) return;
        for (uint32_t i = 0; i < n; ++i) {
            const UiRec& r = rec_[i];
            bool btn = (r.flags & (kFButton | kFTouch)) || (r.xkind != kXNone && r.xkind != kXExplodedText);
            bool in_btn = r.parent != kNoParent && r.parent < i && (tier_[r.parent] == 0 || inbtn_[r.parent]);
            inbtn_[i] = in_btn ? 1 : 0;
            tier_[i] = btn ? 0 : ((r.flags & kFText) || in_btn) ? 1 : 2;
            keep_[i] = 0;
        }
        uint32_t budget = kMaxRecs;
        for (uint8_t t = 0; t < 3 && budget; ++t)
            for (uint32_t i = 0; i < n && budget; ++i) {
                if (tier_[i] != t || keep_[i]) continue;
                uint32_t need = 0;
                bool ok = true;
                for (uint32_t j = i; j != kNoParent && !keep_[j];) {
                    ++need;
                    uint32_t up = rec_[j].parent;
                    if (up != kNoParent && up >= j) {  // not pre-order: never happens (a parent is walked first)
                        ok = false;
                        break;
                    }
                    j = up;
                }
                if (!ok || need > budget) continue;
                for (uint32_t j = i; j != kNoParent && !keep_[j]; j = rec_[j].parent) keep_[j] = 1;
                budget -= need;
            }
        uint32_t m = 0;
        for (uint32_t i = 0; i < n; ++i) {
            pre_[i] = static_cast<uint16_t>(m);
            const uint16_t par = rec_[i].parent;
            if (keep_[i]) {
                if (par != kNoParent) rec_[i].parent = pre_[par];  // a kept record's ancestors are kept
                if (m != i) rec_[m] = rec_[i];
                ++m;
                continue;
            }
            const UiRec& r = rec_[i];
            if (tier_[i] == 0) ++cut_button_;
            else if (r.flags & kFText) ++cut_text_;
            else if (r.vflags & kVSprite) ++cut_sprite_;
            else ++cut_other_;
            if (par != kNoParent && keep_[par]) rec_[pre_[par]].flags |= kFChildrenCut;
            if (r.screen < n_scr_) scr_[r.screen].flags |= kSCut;
        }
        pre_[n] = static_cast<uint16_t>(m);
        for (uint32_t s = 0; s < n_scr_; ++s) {
            uint32_t f = scr_[s].first_rec, e = f + scr_[s].n_recs;
            if (f > n) f = n;
            if (e > n) e = n;
            scr_[s].first_rec = pre_[f];
            scr_[s].n_recs = static_cast<uint16_t>(pre_[e] - pre_[f]);
        }
        uint32_t k = 0;
        for (uint32_t c = 0; c < n_cut_; ++c)
            if (cut_rec_[c] < n && keep_[cut_rec_[c]]) {
                cut_str_[k] = cut_str_[c];
                cut_rec_[k] = pre_[cut_rec_[c]];
                ++k;
            }
        n_cut_ = k;
        dropped_ += n - m;
        n_rec_ = m;
        slot_flags_ |= kSlotTruncated;
    }

    void publish(const UiSlotHdr& sh) {
        uint64_t k = snapshots;
        uint8_t* slot = seg + kSlotsOff + (k % kSlots) * kSlotBytes;
        UiSlotHdr* d = reinterpret_cast<UiSlotHdr*>(slot);
        __atomic_store_n(&d->seq, 2 * k + 1, __ATOMIC_RELEASE);
        __atomic_thread_fence(__ATOMIC_RELEASE);
        memcpy(slot + 8, reinterpret_cast<const uint8_t*>(&sh) + 8, sizeof sh - 8);
        memcpy(slot + kScreensOff, scr_, n_scr_ * sizeof(UiScreen));
        memcpy(slot + kRecsOff, rec_, n_rec_ * sizeof(UiRec));
        memcpy(slot + kLongOff, long_, n_long_ * sizeof(UiLongText));
        __atomic_thread_fence(__ATOMIC_RELEASE);
        __atomic_store_n(&d->seq, 2 * k + 2, __ATOMIC_RELEASE);
        snapshots = k + 1;
        __atomic_store_n(&hdr()->write_seq, snapshots, __ATOMIC_RELEASE);
        last_hdr = sh;
        last_hdr.seq = 2 * k + 2;
        memcpy(last_scr, scr_, n_scr_ * sizeof(UiScreen));
        memcpy(last_recs, rec_, n_rec_ * sizeof(UiRec));
        memcpy(last_long, long_, n_long_ * sizeof(UiLongText));
    }
};

}  // namespace btdb_ui
