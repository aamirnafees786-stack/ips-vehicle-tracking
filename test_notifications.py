import ast
from pathlib import Path
import unittest

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)
JS = Path('static/ips-notifications.js').read_text()


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class NotificationSystemTests(unittest.TestCase):
    def test_setup_creates_durable_notification_and_read_tables(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS app_notifications', setup)
        self.assertIn('target_roles JSONB', setup)
        self.assertIn('CREATE TABLE IF NOT EXISTS app_notification_reads', setup)
        self.assertIn('UNIQUE (notification_id, username)', setup)

    def test_notification_insert_is_transactional_and_limits_input_lengths(self):
        helper = function_source('create_notification')
        self.assertIn('INSERT INTO app_notifications', helper)
        self.assertIn('RETURNING id', helper)
        self.assertIn('title[:160]', helper)
        self.assertIn('message[:500]', helper)
        self.assertIn('json.dumps(allowed_roles', helper)

    def test_role_scopes_are_derived_from_permission_matrix(self):
        helper = function_source('notification_roles_for_permission')
        self.assertIn('ROLE_PERMISSION_DEFAULTS.items()', helper)
        self.assertIn('permissions.get(permission) is True', helper)
        self.assertIn('ADMIN_ROLES', helper)

    def test_receiving_creates_vehicle_received_notification(self):
        source = function_source('receive')
        self.assertIn('"vehicle_received"', source)
        self.assertIn('"Vehicle received"', source)
        self.assertIn('create_notification', source)

    def test_delivery_creates_vehicle_delivered_notification(self):
        source = function_source('deliver')
        self.assertIn('"vehicle_delivered"', source)
        self.assertIn('"Vehicle delivered"', source)
        self.assertIn('create_notification', source)

    def test_guest_checkout_creates_notification(self):
        source = function_source('guest_checkout')
        self.assertIn('"guest_checkout"', source)
        self.assertIn('create_notification', source)

    def test_long_parking_alert_generates_permission_scoped_notification(self):
        source = function_source('refresh_long_parking_alerts')
        self.assertIn('create_notification', source)
        self.assertIn('notification_roles_for_permission("view_long_parking")', source)
        self.assertIn('long_parking_', source)

    def test_notification_feed_requires_login_and_filters_by_role(self):
        source = function_source('api_notifications')
        self.assertIn('authentication_required', source)
        self.assertIn('target_roles @> ?::jsonb', source)
        self.assertIn('session.get("role"', source)
        self.assertIn('LIMIT 40', source)

    def test_mark_read_checks_visibility_and_is_idempotent(self):
        source = function_source('api_notification_read')
        self.assertIn('target_roles @> ?::jsonb', source)
        self.assertIn('ON CONFLICT (notification_id, username) DO NOTHING', source)
        self.assertIn('not_found', source)

    def test_read_all_is_limited_to_current_user_and_role(self):
        source = function_source('api_notifications_read_all')
        self.assertIn('SELECT n.id, ?', source)
        self.assertIn('target_roles @> ?::jsonb', source)
        self.assertIn('session.get("user")', source)

    def test_authenticated_html_gets_notification_bell(self):
        source = function_source('automatic_daily_backup')
        self.assertIn('ips-notification-root', source)
        self.assertIn('/static/ips-notifications.js', source)
        self.assertIn('session.get("user")', source)

    def test_frontend_polls_and_uses_safe_text_rendering(self):
        self.assertIn('window.setInterval(load, 30000)', JS)
        self.assertIn('textContent', JS)
        self.assertIn('X-CSRF-Token', JS)
        self.assertIn('credentials: "same-origin"', JS)

    def test_frontend_only_navigates_to_local_paths(self):
        self.assertIn('n.action_url.startsWith("/")', JS)


if __name__ == '__main__':
    unittest.main()
