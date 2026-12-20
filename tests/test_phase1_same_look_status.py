from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "static/offline-work-v2.html").read_text()
JS = (ROOT / "static/offline-work-v2.js").read_text()
SHELL = (ROOT / "static/offline-work-v2-shell.js").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
APP = (ROOT / "app_postgres.py").read_text()


def test_same_look_shell_mirrors_online_dashboard():
    # Same brand header, title, welcome bar, Dubai clock, corner menu and
    # stat cards as the online application.
    assert "<title>IPS Vehicle Tracking System</title>" in HTML
    assert 'id="ipsOfflineBrand"' in HTML
    assert "Vehicle Tracking System" in HTML
    assert "INTEGRATED PARKING SERVICES" in HTML
    assert 'class="user-welcome"' in HTML
    assert 'id="ipsWelcomeRole"' in HTML
    assert 'id="ipsDubaiClockTime"' in HTML
    assert 'id="offlineCornerMenu"' in HTML
    for card in ("offlineTotal", "offlineParked", "offlineDelivered", "offlinePending"):
        assert f'id="{card}"' in HTML
    # Brand header is no longer hidden after unlock.
    assert "main:has(#lockSection.hidden) #ipsOfflineBrand{display:flex" in HTML


def test_only_status_badge_changes_online_offline():
    assert 'id="ipsConnectionBadge"' in HTML
    assert "🟢 ONLINE" in JS
    assert "🔴 OFFLINE" in JS
    assert "Pending sync: " in JS
    assert 'badge.className = online ? "is-online" : "is-offline"' in JS
    # The same badge is injected on authenticated online pages.
    assert 'id="ipsConnectionBadge"' in APP
    assert "setBadge(true)" in APP
    assert "setBadge(false)" in APP


def test_dashboard_search_receive_deliver_present_with_online_labels():
    for element_id in ("offlineSummary", "searchSection", "searchButton",
                       "searchResults", "receiveSection", "deliverySection",
                       "receiveButton", "deliveryButton"):
        assert f'id="{element_id}"' in HTML
    assert ">Search Vehicles</button>" in HTML
    assert ">Save Vehicle</button>" in HTML
    assert ">Save Delivery</button>" in HTML
    assert "OFFLINE MODE</span>" not in HTML
    assert 'label:"Vehicles"' in SHELL
    assert 'label:"Operations"' in SHELL


def test_service_worker_caches_sanitized_shell_and_falls_back_to_it():
    assert "ips-offline-v2-shell-20261219-same-look-v12" in SW
    assert "cacheV2Shell" in SW
    # Sanitized shell only: CSRF material is stripped before caching.
    assert "csrf-token" in SW
    assert "_csrf_token" in SW
    # Any IPS navigation offline lands in the same-look shell first.
    assert 'const shell = await v2Cache.match("/offline-work-v2")' in SW
    # Never cache API responses.
    assert '"/api/"' not in SW
    assert 'if (req.method !== "GET") return;' in SW


def test_phase1_asset_versions_bumped_together():
    assert "offline-work-v2.js?v=20261219-same-look-v12" in HTML
    assert "offline-work-v2-shell.js?v=20261219-same-look-v12" in HTML
    assert "v=20261219-same-look-v12" in SW
