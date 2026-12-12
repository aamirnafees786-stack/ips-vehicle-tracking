import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class VehicleFineCheckTests(unittest.TestCase):
    def test_setup_creates_append_only_fine_check_history(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS vehicle_fine_checks', setup)
        self.assertIn('REFERENCES vehicles(id) ON DELETE CASCADE', setup)
        self.assertIn('checked_by TEXT NOT NULL', setup)
        self.assertIn('checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()', setup)
        self.assertIn('idx_vehicle_fine_checks_vehicle', setup)

    def test_fine_check_requires_permission_and_audits_blocked_attempt(self):
        route = function_source('vehicle_fine_check')
        self.assertIn('has_permission("police_fine_check")', route)
        self.assertIn('audit_vehicle_operation_attempt', route)
        self.assertIn('("Access denied", 403)', route)

    def test_uses_official_dubai_police_service_and_discloses_manual_check(self):
        route = function_source('vehicle_fine_check')
        self.assertIn('https://www.dubaipolice.gov.ae/app/services/?serv=1', route)
        self.assertIn('IPS does not connect to or retrieve fine data directly', route)
        self.assertIn('target="_blank"', route)

    def test_manual_result_validates_status_method_and_required_reason(self):
        route = function_source('vehicle_fine_check')
        for value in ('no_fines', 'fine_found', 'unable_to_check', 'review_required'):
            self.assertIn(value, route)
        for value in ('vehicle_plate', 'traffic_code', 'driving_licence', 'fine_number'):
            self.assertIn(value, route)
        self.assertIn('len(remarks) < 3', route)
        self.assertIn('Decimal(amount_text)', route)
        self.assertIn('datetime.strptime(date_text, "%Y-%m-%d")', route)

    def test_records_operator_time_and_audit_in_same_transaction(self):
        route = function_source('vehicle_fine_check')
        self.assertIn('INSERT INTO vehicle_fine_checks', route)
        self.assertIn('session.get("user"', route)
        self.assertIn('session.get("role"', route)
        self.assertIn('write_audit_log(', route)
        self.assertIn('vehicle_fine_check_recorded', route)
        self.assertIn('con.commit()', route)

    def test_history_is_vehicle_scoped_and_limited(self):
        route = function_source('vehicle_fine_check')
        self.assertIn('FROM vehicle_fine_checks WHERE vehicle_id=?', route)
        self.assertIn('ORDER BY checked_at DESC, id DESC LIMIT 30', route)

    def test_vehicle_search_exposes_permission_gated_fine_check_link(self):
        route = function_source('vehicle_search')
        self.assertIn("has_permission('police_fine_check')", route)
        self.assertIn('/vehicle_fine_check/{{v[\'id\']}}', route)

    def test_fine_check_permission_is_limited_to_authorized_management_roles(self):
        roles = SOURCE[SOURCE.index('ROLE_PERMISSION_DEFAULTS = {'):SOURCE.index('def is_gm():')]
        self.assertIn('"IPS Area Manager": {', roles)
        self.assertIn('"Supervisor / Team Leader": {', roles)
        self.assertIn('"police_fine_check": True', roles)
        valet = roles[roles.index('"Valet Staff": {'):]
        self.assertIn('"police_fine_check": False', valet)
        security = roles[roles.index('"Security Staff": {'):roles.index('"Valet Staff": {')]
        self.assertIn('"police_fine_check": False', security)

    def test_fine_check_does_not_expose_payment_or_delete_actions(self):
        route = function_source('vehicle_fine_check')
        self.assertNotIn('DELETE FROM vehicle_fine_checks', route)
        self.assertNotIn('UPDATE vehicles SET payment', route)


if __name__ == '__main__':
    unittest.main()
