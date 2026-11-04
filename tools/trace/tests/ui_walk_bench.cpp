// Offline bench + layout test of the UI walker (tools/trace/ui_walk.h): builds a fake screen tree in malloc'ed
// memory with the game's layout (CScreenManager child list, CBaseScreen name / draw state, CBasePositionableObject
// trees with buttons and text objects), runs Walker::frame on it and
//   * checks the records against what was planted (exit code 1 on a mismatch),
//   * measures the walk (p50 / p95 / max over the iterations),
//   * writes the segment bytes to argv[1] (tests/live/test_ui_tree.py parses them with bloonsim/live/ui_tree.py).
// Build (tests/live/test_ui_tree.py does this into a temp dir):
//   xcrun clang++ -arch x86_64 -std=c++17 -O2 -I tools/trace tools/trace/tests/ui_walk_bench.cpp -o ui_walk_bench
// Usage: ui_walk_bench OUT.bin [iterations] [extra_widgets]
#include "ui_walk.h"

#include <malloc/malloc.h>
#include <time.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace btdb_ui;

namespace {

alignas(16) uint8_t g_image[65536];  // the fake main image: vtables + typeinfo names live here
int g_fail = 0;

void check(bool ok, const char* what) {
    if (!ok) {
        fprintf(stderr, "FAIL %s\n", what);
        ++g_fail;
    }
}

struct FakeClass {
    uintptr_t vptr;
    ClassInfo ci;
};
std::vector<FakeClass> g_classes;
size_t g_next_vt = 256;

uintptr_t def_class(const char* name, bool pos, int32_t pos_delta, bool button, int32_t btn_delta, bool text,
                    bool input, int64_t ott = 0) {
    uintptr_t vptr = reinterpret_cast<uintptr_t>(g_image) + g_next_vt;
    int64_t* slots = reinterpret_cast<int64_t*>(vptr);
    slots[-2] = ott;  // offset to top
    size_t nlen = strlen(name) + 1;
    char* nm = reinterpret_cast<char*>(g_image) + 40000 + g_next_vt;  // name storage
    memcpy(nm, name, nlen);
    g_next_vt += 64;
    FakeClass c;
    c.vptr = vptr;
    c.ci.vptr = vptr;
    c.ci.ti = vptr;  // one fake typeinfo per class
    c.ci.name = nm;
    c.ci.pos = pos;
    c.ci.pos_delta = pos_delta;
    c.ci.button = button;
    c.ci.btn_delta = btn_delta;
    c.ci.text = text;
    c.ci.txt_delta = 0;
    c.ci.input = input;
    g_classes.push_back(c);
    return vptr;
}

int fake_classify(uintptr_t obj, uintptr_t vptr, ClassInfo* out) {
    for (const FakeClass& c : g_classes)
        if (c.vptr == vptr) {
            ClassInfo keep = *out;
            *out = c.ci;
            out->vptr = keep.vptr;
            return 1;
        }
    return 0;
}

size_t fake_block_size(const void* p) { return malloc_size(p); }
uint64_t now_ns() { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }

template <class T>
void wr(uintptr_t p, uint32_t off, T v) {
    memcpy(reinterpret_cast<void*>(p + off), &v, sizeof v);
}

// libc++ std::string (short <= 22, else long with a heap buffer)
void put_string(uintptr_t s, const std::string& v) {
    memset(reinterpret_cast<void*>(s), 0, 24);
    if (v.size() <= 22) {
        wr<uint8_t>(s, 0, static_cast<uint8_t>(v.size() << 1));
        memcpy(reinterpret_cast<void*>(s + 1), v.data(), v.size());
    } else {
        char* buf = static_cast<char*>(malloc(v.size() + 1));
        memcpy(buf, v.c_str(), v.size() + 1);
        wr<uint64_t>(s, 0, (v.size() + 16) | 1);  // capacity | long flag
        wr<uint64_t>(s, 8, v.size());
        wr<uintptr_t>(s, 0x10, reinterpret_cast<uintptr_t>(buf));
    }
}

uintptr_t alloc(size_t n) {
    void* p = calloc(1, n);
    return reinterpret_cast<uintptr_t>(p);
}

// a CBasePositionableObject at p: empty child list, shown, scale 1, local position (x, y), size (w, h)
void init_pos(uintptr_t p, uintptr_t vptr, float x, float y, float w, float h, uint32_t ax = 0, uint32_t ay = 0) {
    wr<uintptr_t>(p, 0, vptr);
    wr<uint8_t>(p, PO_VISIBLE, 1);
    wr<uintptr_t>(p, PO_CHILDREN, p + PO_CHILDREN);
    wr<uintptr_t>(p, PO_CHILDREN + 8, p + PO_CHILDREN);
    wr<float>(p, PO_W, w);
    wr<float>(p, PO_H, h);
    wr<float>(p, PO_POS, x);
    wr<float>(p, PO_POS + 4, y);
    wr<float>(p, PO_SCALE, 1.0f);
    wr<float>(p, PO_SCALE + 4, 1.0f);
    wr<uint32_t>(p, PO_ALIGN_X, ax);
    wr<uint32_t>(p, PO_ALIGN_Y, ay);
    wr<uint8_t>(p, PO_DIRTY, 1);  // world filled by update_world()
}

void add_child(uintptr_t parent, uintptr_t child) {
    uintptr_t head = parent + PO_CHILDREN;
    uintptr_t node = child + PO_NODE;
    uintptr_t last = *reinterpret_cast<uintptr_t*>(head + 8);
    wr<uintptr_t>(node, 0, head);   // next
    wr<uintptr_t>(node, 8, last);   // prev
    wr<uintptr_t>(last, 0, node);   // last.next
    wr<uintptr_t>(head, 8, node);   // head.prev
    wr<uintptr_t>(child, PO_PARENT, parent);
}

// world = parent world * T(x, y) (no rotation / scale in the planted trees except where noted), written to +0x54
void update_world(uintptr_t p, float ptx, float pty, float sx = 1, float sy = 1) {
    float x = *reinterpret_cast<float*>(p + PO_POS), y = *reinterpret_cast<float*>(p + PO_POS + 4);
    float m[16] = {sx, 0, 0, 0, 0, sy, 0, 0, 0, 0, 1, 0, ptx + x, pty + y, 0, 1};
    memcpy(reinterpret_cast<void*>(p + PO_WORLD), m, sizeof m);
    wr<uint8_t>(p, PO_DIRTY, 0);
    uintptr_t head = p + PO_CHILDREN;
    for (uintptr_t n = *reinterpret_cast<uintptr_t*>(head); n != head; n = *reinterpret_cast<uintptr_t*>(n))
        update_world(n - PO_NODE, ptx + x, pty + y);
}

// a screen: std::list end node at +0xe0 (empty), name +0x118, state +0x138 = 2 (drawn)
uintptr_t make_screen(uintptr_t vptr, const char* name, size_t size) {
    uintptr_t s = alloc(size);
    wr<uintptr_t>(s, 0, vptr);
    wr<uintptr_t>(s, SCR_CHILDREN, s + SCR_CHILDREN);       // prev
    wr<uintptr_t>(s, SCR_CHILDREN_NEXT, s + SCR_CHILDREN);  // next
    put_string(s + SCR_NAME, name);
    wr<uint32_t>(s, SCR_STATE, SCR_DRAWN_STATE);
    return s;
}

void add_screen(uintptr_t parent, uintptr_t s) {
    uintptr_t end = parent + SCR_CHILDREN;
    uintptr_t node = alloc(0x18);  // {prev, next, value}
    uintptr_t last = *reinterpret_cast<uintptr_t*>(end);  // end.prev
    wr<uintptr_t>(node, 0, last);
    wr<uintptr_t>(node, 8, end);
    wr<uintptr_t>(node, 0x10, s);
    wr<uintptr_t>(last, 8, node);  // last.next (the end node itself when empty: its +0x8 = mgr+0xe8)
    wr<uintptr_t>(end, 0, node);   // end.prev
}

}  // namespace

int main(int argc, char** argv) {
    const char* out = argc > 1 ? argv[1] : nullptr;
    int iters = argc > 2 ? atoi(argv[2]) : 2000;
    int extra = argc > 3 ? atoi(argv[3]) : 300;

    uintptr_t vt_mgr = def_class("14CScreenManager", false, 0, false, 0, false, false);
    uintptr_t vt_menu = def_class("15CMainMenuScreen", false, 0, false, 0, false, false);
    uintptr_t vt_lobby = def_class("12CLobbyScreen", false, 0, false, 0, false, false);
    uintptr_t vt_popup = def_class("13CRuleSetPopup", false, 0, false, 0, false, false);
    uintptr_t vt_pos = def_class("23CBasePositionableObject", true, 0, false, 0, false, false);
    uintptr_t vt_sprite = def_class("7CSprite", true, 0, false, 0, false, false);
    uintptr_t vt_text = def_class("11CTextObject", true, 0, false, 0, true, false);
    // CSpriteButton: CBaseButton at +0 (primary vtable), CSprite at +0x108 (secondary vtable, offset to top -0x108)
    uintptr_t vt_btn = def_class("13CSpriteButton", true, 0x108, true, -0x108, false, true);
    uintptr_t vt_btn2 = def_class("13CSpriteButton", true, 0, true, -0x108, false, true, -0x108);
    // the secondary vtable shares the class: same fake typeinfo as the primary
    g_classes.back().ci.ti = vt_btn;
    uintptr_t vt_tower = def_class("12CTowerButton", true, 0, false, 0, false, false);
    g_classes.back().ci.xkind = kXTowerButton;
    uintptr_t vt_shop = def_class("22CTowerSelectionButtons", true, 0, false, 0, false, false);
    g_classes.back().ci.xkind = kXShopCard;
    // CToggleButton (a CSpriteButton): CSprite part at +0x108, the toggle fields relative to the object start
    uintptr_t vt_toggle2 = def_class("13CToggleButton", true, 0, true, -0x108, false, true, -0x108);
    g_classes.back().ci.xkind = kXToggle;
    g_classes.back().ci.x_delta = -0x108;
    // CPowerButton (a CSpriteButton): the power type at +0x370 of the object start
    uintptr_t vt_power2 = def_class("12CPowerButton", true, 0, true, -0x108, false, true, -0x108);
    g_classes.back().ci.xkind = kXPower;
    g_classes.back().ci.x_delta = -0x108;
    // the tower panel screen (its selected tower at +0x4f8)
    uintptr_t vt_panel = def_class("26CTowerUpgradeScreen_Tablet", false, 0, false, 0, false, false);
    g_classes.back().ci.xkind = kXTowerPanel;

    // manager -> [main menu -> [lobby], rules popup -> [tower panel]]
    uintptr_t mgr = make_screen(vt_mgr, "ScreenManager", 0x170);
    uintptr_t menu = make_screen(vt_menu, "MainMenuScreen", 0x900);
    uintptr_t lobby = make_screen(vt_lobby, "LobbyScreen", 0x600);
    uintptr_t popup = make_screen(vt_popup, "RuleSetPopup", 0x400);
    uintptr_t tpanel = make_screen(vt_panel, "TowerUpgradeScreen", 0x600);
    uintptr_t tower = alloc(0x340);
    wr<uint32_t>(tower, TWR_ID, 7);
    wr<uint64_t>(tower, TWR_TYPE, 1ull << 5);
    wr<uintptr_t>(tpanel, PANEL_TOWER, tower);
    add_screen(mgr, menu);
    add_screen(menu, lobby);
    add_screen(mgr, popup);
    add_screen(popup, tpanel);

    // main menu: embedded root at +0x7c8 (like CMainMenuScreen::Draw), a PLAY button, a title text, a pointer
    // member (+0x300) to the button (found again through the parent chain: deduplicated)
    uintptr_t root = menu + 0x7c8;
    init_pos(root, vt_pos, 0, 0, 0, 0);
    uintptr_t btn = alloc(0x240);
    wr<uintptr_t>(btn, 0, vt_btn);
    put_string(btn + BTN_NAME, "PlayButton");
    uintptr_t btn_sprite = btn + 0x108;
    init_pos(btn_sprite, vt_btn2, 512, 600, 200, 80);  // centre aligned: box (412, 560) .. (612, 640)
    add_child(root, btn_sprite);
    wr<uintptr_t>(menu, 0x300, btn);
    uintptr_t title = alloc(0x1a8);
    init_pos(title, vt_text, 512, 100, 300, 40, 1, 3);  // left / top aligned: box (512, 100) .. (812, 140)
    put_string(title + TXT_TEXT, "Bloons TD Battles");
    add_child(root, title);
    // a disabled, pressed button with a long name (heap string) that is cut at 47 bytes
    uintptr_t btn_b = alloc(0x240);
    wr<uintptr_t>(btn_b, 0, vt_btn);
    put_string(btn_b + BTN_NAME, "AVeryLongButtonNameThatIsLongerThanFortySevenBytes_XYZ");
    wr<uint32_t>(btn_b, BTN_FLAGS, 1);
    wr<uint8_t>(btn_b, BTN_PRESSED, 1);
    init_pos(btn_b + 0x108, vt_btn2, 100, 700, 50, 50);
    add_child(root, btn_b + 0x108);
    update_world(root, 0, 0);

    // lobby: a heap root held by a pointer member (+0x200); a hidden panel with a button below it; a stale child
    uintptr_t lroot = alloc(0xc8);
    init_pos(lroot, vt_pos, 0, 0, 1024, 768);
    wr<uintptr_t>(lobby, 0x200, lroot);
    uintptr_t panel = alloc(0x138);
    init_pos(panel, vt_sprite, 300, 300, 400, 200);
    wr<uint8_t>(panel, PO_VISIBLE, 0);
    add_child(lroot, panel);
    uintptr_t ready = alloc(0x240);
    wr<uintptr_t>(ready, 0, vt_btn);
    put_string(ready + BTN_NAME, "ReadyButton");
    init_pos(ready + 0x108, vt_btn2, 10, 20, 60, 30);
    add_child(panel, ready + 0x108);
    uintptr_t stale = alloc(0x138);
    init_pos(stale, vt_sprite, 50, 60, 10, 10);
    add_child(lroot, stale);
    // a picker card (CTowerButton with a tower: icon from STowerInfo+0x8) and an empty loadout slot (+0x150 sprite)
    uintptr_t card = alloc(0x1a0);
    init_pos(card, vt_tower, 150, 420, 70, 90);
    uintptr_t tinfo = alloc(0x40);
    put_string(tinfo + TINFO_ICON, "banana_farm");
    wr<uint64_t>(card, TWB_FLAG, 1ull << 13);
    wr<uintptr_t>(card, TWB_INFO, tinfo);
    put_string(card + TWB_DEFAULT, "white_bg_box");
    add_child(lroot, card);
    uintptr_t slot = alloc(0x1a0);
    init_pos(slot, vt_tower, 860, 410, 95, 95);
    put_string(slot + TWB_DEFAULT, "bonus_tower_question_mark");
    add_child(lroot, slot);
    // an in-match shop card (CTowerSelectionButtons: tower type name + icon)
    uintptr_t shop = alloc(0x1f8);
    init_pos(shop, vt_shop, 960, 200, 60, 60);
    wr<uint64_t>(shop, SHP_FLAG, 1ull << 2);
    put_string(shop + SHP_TYPE, "DartlingGun");
    put_string(shop + SHP_ICON, "dartling_gun");
    add_child(lroot, shop);
    // a Camo toggle that is on (its "on" sprite shown) and not locked
    uintptr_t camo = alloc(0x260);
    put_string(camo + BTN_NAME, "Camo");
    uintptr_t on_sprite = alloc(0x138), lock_sprite = alloc(0x138);
    wr<uint8_t>(on_sprite, PO_VISIBLE, 1);
    wr<uintptr_t>(camo, TGL_ON, on_sprite);
    wr<uintptr_t>(camo, TGL_LOCK, lock_sprite);
    init_pos(camo + 0x108, vt_toggle2, 700, 300, 40, 40);
    add_child(lroot, camo + 0x108);
    // a power button (power type 77)
    uintptr_t power = alloc(0x380);
    put_string(power + BTN_NAME, "Power");
    wr<uint64_t>(power, PWR_TYPE, 77);
    init_pos(power + 0x108, vt_power2, 40, 700, 48, 48);
    add_child(lroot, power + 0x108);
    // `extra` widgets for the cost measurement: a grid of sprites with a text child each
    std::vector<uintptr_t> grid;
    for (int i = 0; i < extra / 2; ++i) {
        uintptr_t s = alloc(0x138);
        init_pos(s, vt_sprite, static_cast<float>(i % 20) * 40, static_cast<float>(i / 20) * 40, 32, 32);
        add_child(lroot, s);
        uintptr_t t = alloc(0x1a8);
        init_pos(t, vt_text, 0, 0, 30, 10);
        put_string(t + TXT_TEXT, "$" + std::to_string(100 + i));
        add_child(s, t);
    }
    update_world(lroot, 0, 0);
    wr<uint8_t>(stale, PO_DIRTY, 1);  // the walker composes parent * local for it: (50, 60) centre

    // the popup: not drawn (state 1), an embedded root with a close button
    wr<uint32_t>(popup, SCR_STATE, 1);
    uintptr_t proot = popup + 0x150;
    init_pos(proot, vt_pos, 0, 0, 0, 0);
    uintptr_t close = alloc(0x240);
    wr<uintptr_t>(close, 0, vt_btn);
    put_string(close + BTN_NAME, "CloseButton");
    init_pos(close + 0x108, vt_btn2, 900, 50, 40, 40);
    add_child(proot, close + 0x108);
    update_world(proot, 0, 0);

    uint8_t* seg = static_cast<uint8_t*>(calloc(1, kSegBytes));
    Walker* w = new Walker();
    w->env.img_lo = reinterpret_cast<uintptr_t>(g_image);
    w->env.img_hi = reinterpret_cast<uintptr_t>(g_image) + sizeof g_image;
    w->env.block_size = &fake_block_size;
    w->env.classify = &fake_classify;
    w->env.now_ns = &now_ns;
    w->init(seg);

    std::vector<uint32_t> cost;
    for (int i = 0; i < iters; ++i) {
        w->heartbeat(now_ns());
        w->frame(mgr);
        cost.push_back(w->last_hdr.walk_ns);
    }
    std::sort(cost.begin(), cost.end());
    const UiSlotHdr& sh = w->last_hdr;

    // checks against the planted tree
    int expect = 3 /* menu root + 2 buttons */ + 1 /* title */ +
                 9 /* lobby root, panel, ready, stale, card, slot, shop, camo, power */ + 2 * (extra / 2) + 2 /* popup */;
    if (expect > static_cast<int>(kMaxRecs)) expect = kMaxRecs;
    check(sh.n_screens == 4, "4 screens");
    check(w->last_scr[3].xkind == kXTowerPanel && w->last_scr[3].xid == 7 && w->last_scr[3].xval == (1ull << 5) &&
              w->last_scr[3].parent == 2 && w->last_scr[3].depth == 1,
          "tower panel: the selected tower's id + type");
    check(sh.n_recs == static_cast<uint32_t>(expect), "record count");
    check(sh.top_screen == 2, "top screen = the popup (last child of the manager)");
    auto find = [&](const char* name, const char* text) -> const UiRec* {
        for (uint32_t i = 0; i < sh.n_recs; ++i) {
            const UiRec& r = w->last_recs[i];
            if (name && strcmp(r.name, name) == 0) return &r;
            if (text && strcmp(r.text, text) == 0) return &r;
        }
        return nullptr;
    };
    const UiRec* play = find("PlayButton", nullptr);
    check(play && play->x == 412 && play->y == 560 && play->w == 200 && play->h == 80, "PlayButton rect");
    check(play && (play->flags & kFButton) && (play->flags & kFTouch) && (play->flags & kFEnabled) &&
              (play->flags & kFShown) && !(play->flags & kFPressed),
          "PlayButton flags");
    const UiRec* tt = find(nullptr, "Bloons TD Battles");
    check(tt && tt->x == 512 && tt->y == 100 && tt->w == 300 && tt->h == 40 && (tt->flags & kFText), "title rect");
    const UiRec* lb = nullptr;
    for (uint32_t i = 0; i < sh.n_recs; ++i)
        if (strncmp(w->last_recs[i].name, "AVeryLong", 9) == 0) lb = &w->last_recs[i];
    check(lb && strlen(lb->name) == kStrLen - 1 && (lb->flags & kFNameCut), "long name cut");
    check(lb && !(lb->flags & kFEnabled) && (lb->flags & kFPressed), "disabled + pressed");
    const UiRec* rd_ = find("ReadyButton", nullptr);
    check(rd_ && (rd_->flags & kFVisible) && !(rd_->flags & kFShown), "ReadyButton under a hidden panel");
    check(rd_ && rd_->x == 280 && rd_->y == 305, "ReadyButton rect");
    bool stale_ok = false;
    for (uint32_t i = 0; i < sh.n_recs; ++i) {
        const UiRec& r = w->last_recs[i];
        if (r.obj == stale) stale_ok = (r.flags & kFStale) && r.x == 45 && r.y == 55 && r.w == 10;
    }
    check(stale_ok, "stale transform composed from the local fields");
    bool card_ok = false, slot_ok = false, shop_ok = false;
    for (uint32_t i = 0; i < sh.n_recs; ++i) {
        const UiRec& r = w->last_recs[i];
        if (r.obj == card)
            card_ok = r.xkind == kXTowerButton && r.xval == (1ull << 13) && !strcmp(r.extra2, "banana_farm");
        if (r.obj == slot)
            slot_ok = r.xkind == kXTowerButton && r.xval == 0 && !strcmp(r.extra2, "bonus_tower_question_mark");
        if (r.obj == shop)
            shop_ok = r.xkind == kXShopCard && r.xval == 4 && !strcmp(r.extra, "DartlingGun") &&
                      !strcmp(r.extra2, "dartling_gun");
    }
    check(card_ok, "tower card: icon + flag");
    check(slot_ok, "empty slot: default sprite");
    check(shop_ok, "shop card: tower type + icon + flag");
    const UiRec* cm = find("Camo", nullptr);
    check(cm && cm->xkind == kXToggle && cm->xval == 1 && (cm->flags & kFButton), "Camo toggle on, not locked");
    const UiRec* pw = find("Power", nullptr);
    check(pw && pw->xkind == kXPower && pw->xval == 77, "power button: power type");
    const UiRec* cl = find("CloseButton", nullptr);
    if (sh.n_recs < kMaxRecs)
        check(cl && !(cl->flags & kFShown) && cl->screen == 2, "popup not drawn: not shown");
    else
        check(sh.dropped > 0 && (sh.flags & kSlotTruncated), "record cap: dropped counted, slot truncated");
    // roots: the menu root embedded (held + embedded), the lobby root held by pointer
    check(w->last_recs[0].parent == kNoParent && (w->last_recs[0].flags & kFEmbedded), "menu root embedded");
    check(sh.n_roots == 3, "3 roots (the button pointer member deduplicated)");
    check(strcmp(w->class_name(w->last_recs[0].cls), "23CBasePositionableObject") == 0, "class table");

    if (out) {
        FILE* f = fopen(out, "wb");
        if (!f || fwrite(seg, 1, kSegBytes, f) != kSegBytes) {
            fprintf(stderr, "cannot write %s\n", out);
            return 2;
        }
        fclose(f);
    }
    auto pct = [&](double q) { return cost.empty() ? 0.0 : cost[static_cast<size_t>(q * (cost.size() - 1))] / 1000.0; };
    printf("{\"widgets\": %u, \"screens\": %u, \"roots\": %u, \"iterations\": %d, \"p50_us\": %.1f, "
           "\"p95_us\": %.1f, \"max_us\": %.1f, \"failures\": %d}\n",
           sh.n_recs, sh.n_screens, sh.n_roots, iters, pct(0.5), pct(0.95), pct(1.0), g_fail);
    return g_fail ? 1 : 0;
}
