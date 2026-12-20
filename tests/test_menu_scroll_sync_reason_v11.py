from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text()
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def test_menu_panel_touch_scrolls_on_phone():
    # Fixed viewport panel with explicit finger scrolling; the v9 body
    # scroll-lock must not freeze it (video: menu stuck at MANAGER
    # MANAGEMENT, lower items unreachable).
    panel = HTML[HTML.index("V11: menu touch-scroll"):]
    assert ".ips-corner-menu-panel{position:fixed;top:64px;right:12px" in panel
    assert "max-height:calc(100dvh - 84px);overflow-y:scroll" in panel
    assert "touch-action:pan-y" in panel
    assert "overscroll-behavior:contain" in panel
    assert "-webkit-overflow-scrolling:touch" in panel
    # V22 supersedes the V11 overflow:visible body rule: the body is
    # pinned position:fixed so the dashboard cannot scroll behind
    # the menu, while the fixed panel still finger-scrolls.
    assert "body.ips-menu-open{position:fixed;left:0;right:0;width:100%}" in panel
    # Visible scroll hint + scrollbar so staff know more items exist below.
    assert 'content:"⌄  scroll for more"' in panel
    assert ".ips-corner-menu-panel::-webkit-scrollbar" in panel
    # Touch inside panel never chains to backdrop/page; opens at top.
    assert 'panel.addEventListener("touchmove"' in SHELL
    assert "panel.scrollTop=0" in SHELL
    # Last items exist in the menu and are reachable by scrolling.
    for label in ("PENDING SYNC", "DOWNLOAD / REFRESH DATA",
                  "SYNC PENDING OPERATIONS", "⏻ LOCK", "VEHICLE SEARCH"):
        assert label in JS


def test_sync_reason_is_exact_not_generic():
    # Server exception surfaces sanitized exact detail, not the old generic.
    assert "Sync failed. Operation can be retried." not in APP
    assert "Server error syncing {operation_type}" in APP
    assert "type(exc).__name__" in APP
    assert "[hidden]" in APP  # secrets scrubbed from detail
    # Banner names the operation + plate/ticket + verbatim reason.
    assert "function syncItemReason(item)" in JS
    assert '"plate "+item.data.plate_number' in JS
    assert '"ticket "+item.data.ticket_number' in JS
    assert "syncItemReason(first)" in JS
    # Pending item still shows the verbatim stored reason.
    assert '"Reason it could not sync: "+String(lastError)' in JS
    # Server-error items back off instead of retrying every 2 seconds.
    assert "async function syncQueueCore(manual=false)" in JS
    assert "Date.now()-Date.parse(item.last_attempt_at) < 30000" in JS
    assert "syncQueueCore(manual)" in JS


def test_badge_and_banner_open_pending_sync():
    assert '<button type="button" id="ipsConnectionBadge"' in HTML
    assert "function openPendingSync()" in JS
    assert '$("ipsConnectionBadge")?.addEventListener("click"' in JS
    assert '$("message")?.addEventListener("click"' in JS
    assert '"Tap to open Pending Sync"' in JS
    assert "ips-message-pending" in HTML and "ips-message-pending" in JS
    # Opens the Pending Sync section through the shell page system.
    helper = JS[JS.index("function openPendingSync()"):JS.index("function uid()")]
    assert '$("queueSection")' in helper
    assert "activateFor(target)" in helper


def test_v11_version_bump():
    assert "20261219-same-look-v23" in HTML
    assert "ips-offline-v2-shell-20261219-same-look-v23" in SW
    assert "same-look-v10" not in HTML
    assert "same-look-v10" not in SW
