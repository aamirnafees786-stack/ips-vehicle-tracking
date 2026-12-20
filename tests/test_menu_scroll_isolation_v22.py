"""V22: menu scroll isolation (Aamir).

Dashboard aur menu mix nazar aa rahe hain, menu par scroll karo to
dashboard upar neeche hota hai.

Root cause: the V11 rule body.ips-menu-open{overflow:visible} let
the page keep scrolling so the panel could finger-scroll, but the
dashboard behind the menu scrolled with it. V22 pins the body with
position:fixed at top:-scrollY while the menu is open (dashboard
cannot move, visual position unchanged), the panel scrolls only
internally with overscroll contained, backdrop touch/wheel is
prevented, and closing the menu restores the exact scroll position.
A section tap unlocks without restoring so V21 navigation
(activate + scroll to section) is never undone.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text(encoding="utf-8")
JS = (ROOT / "static/offline-work-v2.js").read_text(encoding="utf-8")
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text(encoding="utf-8")
SW = (ROOT / "static/service-worker.js").read_text(encoding="utf-8")

V22 = HTML[HTML.index("V22 menu scroll isolation"):]


def test_body_pinned_fixed_while_menu_open():
    assert "html.ips-menu-open,body.ips-menu-open{overflow:hidden" in V22
    assert "body.ips-menu-open{position:fixed;left:0;right:0;width:100%}" in V22
    assert "overscroll-behavior:none" in V22


def test_lock_preserves_and_restores_exact_scroll_position():
    # Save position, pin body at -scrollY, restore exactly on close.
    assert "menuSavedScrollY=window.scrollY" in SHELL
    assert 'document.body.style.top=(-menuSavedScrollY)+"px";' in SHELL
    assert 'document.documentElement.classList.add("ips-menu-open");' in SHELL
    assert 'document.body.classList.add("ips-menu-open");' in SHELL
    assert "if(restore && y!==null) window.scrollTo(0,y);" in SHELL
    assert 'document.body.style.top="";' in SHELL
    # Idempotent: a second lock must not overwrite the saved position,
    # and unlock clears it so the later toggle event cannot restore
    # over a section tap.
    assert "if(menuSavedScrollY!==null) return;" in SHELL
    assert "menuSavedScrollY=null;" in SHELL
    # syncMenu locks on open (panel starts at top) and restores on close.
    assert "lockMenuScroll();" in SHELL
    assert "unlockMenuScroll(true);" in SHELL
    assert "panel.scrollTop=0" in SHELL


def test_panel_scrolls_internally_only():
    assert "overflow-y:scroll;overflow-x:hidden;touch-action:pan-y;" in V22
    assert "overscroll-behavior:contain;-webkit-overflow-scrolling:touch;" in V22
    # Panel stays fully opaque; dashboard behind is dimmed.
    assert "background:#fff;background-color:#fff;opacity:1" in V22
    assert ".ips-menu-backdrop{z-index:1900;background:rgba(16,43,70,.45)}" in HTML
    assert ".ips-corner-menu{z-index:2100}" in HTML
    # Finger scroll inside the panel never chains to the page.
    assert 'panel.addEventListener("touchmove",event=>event.stopPropagation()' in SHELL
    # Menu still reaches the last items (PENDING SYNC ... LOCK).
    for label in ("PENDING SYNC", "DOWNLOAD / REFRESH DATA",
                  "SYNC PENDING OPERATIONS", "⏻ LOCK"):
        assert label in JS
    assert JS.index("PENDING SYNC") < JS.index("⏻ LOCK")


def test_backdrop_touch_and_wheel_cannot_scroll_dashboard():
    assert ".ips-menu-backdrop{touch-action:none;overscroll-behavior:contain}" in V22
    assert 'backdrop.addEventListener("touchmove",event=>event.preventDefault(),{passive:false});' in SHELL
    assert 'backdrop.addEventListener("wheel",event=>event.preventDefault(),{passive:false});' in SHELL
    # Outside/backdrop tap still closes the menu (and restores scroll).
    assert 'backdrop.addEventListener("click",()=>{ menu.open=false; syncMenu(); });' in SHELL


def test_section_tap_still_works_v21():
    # Shell capture handler: close, unlock WITHOUT restoring, activate
    # only that section, scroll to its top.
    assert 'closest?.("[data-jump]")' in SHELL
    assert "if(menu) menu.open=false;\n    unlockMenuScroll(false);" in SHELL
    assert 'activate(page.id.replace("ipsV2Page-",""),target);' in SHELL
    assert 'requestAnimationFrame(()=>target.scrollIntoView({block:"start"}));' in SHELL
    # JS menu handler mirrors it; Pending Sync / LOCK / fingerprint
    # closers also unlock without restoring.
    assert JS.count("unlockMenuScroll(false)") >= 4
    assert "lockMenuScroll,unlockMenuScroll" in SHELL


def test_lock_never_leaves_body_pinned_on_pin_page():
    clear = JS[JS.index("function clearUnlockedWorkspace"):]
    clear = clear[:clear.index("stopOfflineBarcodeScanner();")]
    assert "unlockMenuScroll(false)" in clear
    assert "_menu.open=false" in clear


def test_v22_cache_version():
    assert "20261219-same-look-v23" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v23" in SW
    assert "20261219-same-look-v21" not in HTML
    assert "20261219-same-look-v21" not in SW
    # Real emoji intact, no surrogate escapes.
    assert "🟢" in HTML or "🟢" in JS
    assert "🔴" in HTML
    assert "\\uD83D" not in HTML and "\\uD83D" not in JS and "\\uD83D" not in SHELL
