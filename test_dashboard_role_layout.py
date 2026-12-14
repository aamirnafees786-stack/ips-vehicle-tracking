from pathlib import Path
import ast
import unittest

from jinja2 import Environment

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")


def dashboard_template():
    tree = ast.parse(APP)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "PAGE"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("PAGE template not found")


class DashboardRoleLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = dashboard_template()

    def test_dashboard_template_parses(self):
        Environment().parse(self.page)

    def test_secondary_sections_are_hidden_until_opened_from_corner_menu(self):
        self.assertIn('id="ips-secondary-dashboard-admin" hidden data-ips-secondary-section', self.page)
        self.assertIn('id="ips-secondary-dashboard-quicklinks" hidden data-ips-secondary-section', self.page)
        self.assertIn("function ipsOpenDashboardSection(sectionId)", self.page)
        self.assertIn("ipsOpenDashboardSection('ips-quick-links')", self.page)
        self.assertIn("ipsOpenDashboardSection('ips-ticket-settings')", self.page)

    def test_all_primary_roles_keep_the_three_dashboard_vehicle_totals(self):
        self.assertIn("Total Received Cars<strong>{{total_received}}</strong>", self.page)
        self.assertIn("Currently Parked<strong>{{parked_count}}</strong>", self.page)
        self.assertIn("Total Delivered<strong>{{delivered_count}}</strong>", self.page)

    def test_search_is_main_dashboard_for_area_security_and_team_leader(self):
        self.assertIn("session.get('role') in ['IPS Area Manager', 'Security Staff', 'Supervisor / Team Leader']", self.page)
        self.assertIn('href="/vehicle_search">VEHICLE SEARCH</a>', self.page)

    def test_staff_report_uses_its_dedicated_permission(self):
        self.assertIn("has_permission('view_staff_reports') and has_permission('view_all_vehicles')", self.page)
        self.assertIn('if has_permission("view_staff_reports") and has_permission("view_all_vehicles"):', APP)

    def test_security_staff_gets_staff_report_only_not_general_reports(self):
        start = APP.index('    "Security Staff": {')
        end = APP.index('    "Valet Staff": {', start)
        security = APP[start:end]
        self.assertIn('"view_reports": False', security)
        self.assertIn('"view_staff_reports": True', security)
        self.assertNotIn('"view_staff_reports": False', security)

    def test_valet_dashboard_has_requested_actions_and_no_pending_keys_tile(self):
        for label in (
            "CENTRAL BARCODE SCANNER", "SMART NUMBER PLATE SCANNER",
            "PAYMENT STATUS", "VEHICLE CONDITIONS", "Recently Parked Cars",
            "Vehicle Receiving", "READ PLATE PHOTO",
            "SCAN FULL PHOTO & AUTO-FILL DETAILS",
        ):
            self.assertIn(label, self.page)
        self.assertNotIn("Pending Keys", self.page)

    def test_valet_payment_status_and_condition_links_are_permission_gated(self):
        self.assertIn("session.get('role') == 'Valet Staff' and has_permission('edit_payments')", self.page)
        self.assertIn("has_permission('view_condition_reports')", self.page)
        self.assertIn("/vehicle_condition/{{v['id']}}", self.page)

    def test_vehicle_records_are_kept_for_requested_roles(self):
        self.assertIn("session.get('role') in ['admin', 'GM', 'IPS Area Manager', 'Security Staff', 'Valet Staff']", self.page)
        self.assertIn('id="ips-vehicle-records"', self.page)

    def test_secondary_quick_links_respect_guest_checkout_permission(self):
        self.assertIn("{% if has_permission('guest_checkout') %}", self.page)
        self.assertIn("{% if has_permission('view_reports') %}", self.page)

    def test_admin_account_is_reachable_from_menu_for_admin_and_gm(self):
        self.assertIn("{% if is_gm() %}\n<a href=\"#ips-admin-account\"", self.page)

    def test_short_waiting_and_vehicle_observation_are_menu_features(self):
        self.assertIn('href="/short_time_waiting">SHORT-TIME WAITING</a>', self.page)
        self.assertIn('href="/vehicle_observation">VEHICLE OBSERVATION</a>', self.page)
        self.assertNotIn('<div class="ips-dashboard-shortcuts">', self.page)


if __name__ == "__main__":
    unittest.main()
