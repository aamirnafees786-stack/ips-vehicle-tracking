import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class SecondVehicleApprovalTests(unittest.TestCase):
    def test_setup_creates_approval_table_and_room_status_index(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS second_vehicle_approvals', setup)
        for field in ('room_number', 'reason', 'status', 'approved_by', 'approved_role',
                      'approved_at', 'used_vehicle_id', 'used_at', 'revoked_by',
                      'revoked_at', 'revoke_reason'):
            self.assertIn(field, setup)
        self.assertIn('idx_second_vehicle_approvals_room_status', setup)

    def test_room_rule_requires_approval_only_when_one_vehicle_is_already_parked(self):
        helper = function_source('check_second_vehicle_room_rule')
        self.assertIn("delivery_time IS NULL OR delivery_time=''", helper)
        self.assertIn("status='approved'", helper)
        self.assertIn('count == 0', helper)
        self.assertIn('count >= 2', helper)
        self.assertIn('FOR UPDATE', helper)

    def test_unused_approval_expires_if_room_has_no_parked_vehicle(self):
        helper = function_source('check_second_vehicle_room_rule')
        self.assertIn('second_vehicle_approval_auto_expired', helper)
        self.assertIn('no_parked_vehicle_remained', helper)
        self.assertIn("status='revoked'", helper)

    def test_approval_screen_is_permission_gated_and_reason_required(self):
        route = function_source('second_vehicle_approvals')
        self.assertIn('approve_second_vehicle', route)
        self.assertIn('len(reason) < 3', route)
        self.assertIn('exactly one vehicle is currently parked', route)
        self.assertIn('second_vehicle_approved', route)

    def test_approval_is_single_use_and_records_vehicle(self):
        route = function_source('receive')
        self.assertIn('check_second_vehicle_room_rule', route)
        self.assertIn("SET status='used', used_vehicle_id=?, used_at=NOW()", route)
        self.assertIn('second_vehicle_approval_used', route)

    def test_revoke_requires_permission_and_reason_and_only_unused_approval(self):
        route = function_source('revoke_second_vehicle_approval')
        self.assertIn('revoke_second_vehicle', route)
        self.assertIn('len(reason) < 3', route)
        self.assertIn("status='approved'", route)
        self.assertIn("status='revoked'", route)
        self.assertIn('second_vehicle_approval_revoked', route)

    def test_room_guest_requires_room_number_online_and_offline(self):
        online = function_source('receive')
        offline = function_source('offline_sync_api')
        self.assertIn('Room number is required for a Room Guest vehicle.', online)
        self.assertIn('Room number is required for a Room Guest vehicle.', offline)

    def test_online_receiving_checks_room_rule_before_insert(self):
        route = function_source('receive')
        self.assertLess(route.index('check_second_vehicle_room_rule'), route.index('INSERT INTO vehicles'))
        self.assertIn('LOCK TABLE vehicles IN SHARE ROW EXCLUSIVE MODE', route)

    def test_offline_sync_cannot_bypass_second_vehicle_approval(self):
        route = function_source('offline_sync_api')
        self.assertIn('check_second_vehicle_room_rule', route)
        self.assertIn('second_vehicle_approval_used', route)
        self.assertIn('save_conflict(room_error)', route)

    def test_dashboard_link_is_permission_controlled(self):
        self.assertIn("has_permission('approve_second_vehicle')", SOURCE)
        self.assertIn('href="/second_vehicle_approvals"', SOURCE)

    def test_role_matrix_allows_supervisor_and_manager_but_not_valet_or_security(self):
        start = SOURCE.index('ROLE_PERMISSION_DEFAULTS = {')
        end = SOURCE.index('def is_gm():', start)
        matrix = SOURCE[start:end]
        supervisor = matrix.split('"Supervisor / Team Leader": {', 1)[1].split('"Security Staff": {', 1)[0]
        security = matrix.split('"Security Staff": {', 1)[1].split('"Valet Staff": {', 1)[0]
        valet = matrix.split('"Valet Staff": {', 1)[1]
        manager = matrix.split('"IPS Area Manager": {', 1)[1].split('"Supervisor / Team Leader": {', 1)[0]
        self.assertIn('"approve_second_vehicle": True', supervisor)
        self.assertIn('"approve_second_vehicle": True', manager)
        self.assertIn('"approve_second_vehicle": False', security)
        self.assertIn('"approve_second_vehicle": False', valet)

    def test_approval_revoke_route_is_post_only(self):
        self.assertIn('@app.route("/revoke_second_vehicle_approval/<int:approval_id>", methods=["POST"])', SOURCE)


if __name__ == '__main__':
    unittest.main()
