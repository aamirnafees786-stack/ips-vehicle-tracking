from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SW = (ROOT / "static" / "service-worker.js").read_text()


def test_v2_worker_preserves_existing_legacy_offline_assets():
    assert 'const CACHE_NAME = "ips-pwa-v8-offline-phase7"' in SW
    assert '"/static/offline-work.html"' in SW
    assert '"/static/offline-work.js"' in SW
    assert '"/static/ips-confirmations.js"' in SW
    assert '"/static/ips-damage-marking.js"' in SW
    assert '"/static/ips-notifications.js"' in SW
    assert 'caches.match(OFFLINE_PAGE' in SW


def test_v2_worker_has_separate_sanitized_shell_cache():
    assert 'const V2_CACHE_NAME = "ips-offline-v2-shell-20261219-same-look-v10"' in SW
    assert 'CACHE_IPS_OFFLINE_V2' in SW
    assert 'cache.put("/offline-work-v2"' in SW
    assert 'csrf-token' in SW
    assert 'url.pathname === "/offline-work-v2"' in SW


def test_v2_worker_never_caches_api_or_authenticated_navigation_html():
    assert 'if (req.method !== "GET") return;' in SW
    assert 'const shell = await cache.match("/offline-work-v2")' in SW
    assert 'Cache-first: the sanitized shell paints instantly' in SW  # v10: no blank-page network wait
    assert '"/api/"' not in SW
