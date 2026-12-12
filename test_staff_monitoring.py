import ast
from pathlib import Path
import unittest

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class StaffMonitoringTests(unittest.TestCase):
    def test_setup_creates_staff_activity_document_and_alert_tables(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS staff_activity', setup)
        self.assertIn('CREATE TABLE IF NOT EXISTS staff_documents', setup)
        self.assertIn('CREATE TABLE IF NOT EXISTS staff_document_alerts', setup)
        self.assertIn('UNIQUE (staff_id, document_type, alert_type, expiry_date)', setup)

    def test_login_and_logout_are_recorded(self):
        home = function_source('home')
        logout = function_source('logout')
        self.assertIn('record_staff_activity(con, user["username"], user["role"], "login")', home)
        self.assertIn('record_staff_activity(con, username, role, "logout")', logout)

    def test_session_timeout_is_logged_before_session_clear(self):
        fn = function_source('enforce_eight_hour_session_limit')
        self.assertIn('record_staff_activity(activity_con, username, role, "session_expired")', fn)
        self.assertLess(fn.index('record_staff_activity'), fn.index('session.clear()'))

    def test_activity_helper_only_accepts_known_events(self):
        fn = function_source('record_staff_activity')
        self.assertIn('("login", "logout", "session_expired")', fn)
        self.assertIn('INSERT INTO staff_activity', fn)

    def test_expiry_alerts_cover_seven_days_expiry_day_and_expired(self):
        fn = function_source('refresh_staff_document_alerts')
        for value in ('"7_day"', '"expiry_day"', '"expired"', 'ON CONFLICT', 'create_notification'):
            self.assertIn(value, fn)

    def test_expiry_notifications_are_permission_scoped(self):
        fn = function_source('refresh_staff_document_alerts')
        self.assertIn('notification_roles_for_permission("view_document_expiry")', fn)

    def test_monitoring_page_requires_explicit_permissions(self):
        fn = function_source('staff_monitoring')
        self.assertIn('has_permission("view_staff_activity")', fn)
        self.assertIn('has_permission("view_document_expiry")', fn)
        self.assertIn('if not (can_view_activity or can_view_expiry)', fn)

    def test_supervisor_scope_is_limited_to_valet_staff(self):
        page = function_source('staff_monitoring')
        alerts = function_source('refresh_staff_document_alerts')
        self.assertIn("role='Valet Staff'", page)
        self.assertIn('row.get("role") != "Valet Staff"', alerts)
        self.assertIn('row.get("role") != "Valet Staff"', alerts)

    def test_supervisor_and_area_manager_can_view_staff_monitoring(self):
        self.assertIn('"view_staff_activity": True', SOURCE)
        self.assertIn('"view_document_expiry": True', SOURCE)

    def test_only_staff_managers_can_edit_document_details(self):
        fn = function_source('staff_documents_update')
        self.assertIn('if not can_manage_staff()', fn)
        self.assertIn('write_audit_log', fn)
        self.assertIn('ON CONFLICT (staff_id) DO UPDATE', fn)

    def test_expiry_page_hides_alerts_for_superseded_document_dates(self):
        fn = function_source('staff_monitoring')
        self.assertIn('JOIN staff_documents d ON d.staff_id=a.staff_id', fn)
        self.assertIn('a.expiry_date=d.emirates_id_expiry', fn)
        self.assertIn('a.expiry_date=d.driving_licence_expiry', fn)

    def test_staff_monitoring_template_is_present_and_view_only_for_supervisor(self):
        fn = function_source('staff_monitoring')
        self.assertIn('can_manage_staff=can_manage_staff()', fn)
        self.assertIn('View only', fn)
        self.assertIn('SAVE DOCUMENT DETAILS', fn)

    def test_dashboard_link_is_permission_controlled(self):
        self.assertIn("has_permission('view_staff_activity') or has_permission('view_document_expiry')", SOURCE)
        self.assertIn('href="/staff_monitoring"', SOURCE)

    def test_no_hr_or_shift_workflows_added(self):
        fn = function_source('staff_monitoring')
        self.assertNotIn('shift_change', fn)
        self.assertNotIn('leave_approval', fn)
        self.assertIn('No shift, leave or HR management is included.', fn)


if __name__ == '__main__':
    unittest.main()
