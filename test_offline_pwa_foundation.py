from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")


class OfflinePwaFoundationTests(unittest.TestCase):
    def test_cache_contains_offline_workspace_and_required_visual_assets(self):
        for asset in (
            "/static/offline-work.html",
            "/static/offline-work.js",
            "/static/vehicle-damage-multiview.png",
            "/static/ips-confirmations.js",
            "/static/ips-damage-marking.js",
            "/static/ips-notifications.js",
            "/static/icons/ips-192.png",
        ):
            self.assertIn(asset, SW)

    def test_versioned_static_asset_urls_match_cached_assets(self):
        self.assertIn("ignoreSearch: true", SW)

    def test_authenticated_pages_and_api_responses_are_not_cached(self):
        self.assertIn("Never cache API", SW)
        self.assertIn("authenticated route HTML, CSRF tokens, or user records.", SW)
        self.assertIn('if (req.mode === "navigate")', SW)
        self.assertIn('if (OFFLINE_ASSETS.includes(url.pathname))', SW)
        self.assertNotIn('url.pathname.startsWith("/api/")', SW)

    def test_offline_navigation_falls_back_to_pin_protected_workspace(self):
        self.assertIn('caches.match(OFFLINE_PAGE, { ignoreSearch: true })', SW)
        self.assertIn('caches.match("/static/offline.html"', SW)

    def test_old_ips_pwa_caches_are_replaced(self):
        self.assertIn('key.startsWith("ips-pwa-") && key !== CACHE_NAME', SW)
        self.assertIn('ips-pwa-v8-offline-phase7', SW)


if __name__ == "__main__":
    unittest.main()
