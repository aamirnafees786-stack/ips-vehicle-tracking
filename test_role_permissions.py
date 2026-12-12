import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


class MockSession:
    data = {}

    @classmethod
    def get(cls, key):
        return cls.data.get(key)


def load_permission_helpers():
    names = {
        'ADMIN_ROLES', 'LINKED_STAFF_ROLES', 'COMMON_MONITORING_PERMISSIONS', 'ROLE_PERMISSION_DEFAULTS',
        'is_gm', 'is_linked_staff_role', 'has_permission'
    }
    nodes = [node for node in TREE.body if
             (isinstance(node, ast.Assign) and any(
                 isinstance(target, ast.Name) and target.id in names
                 for target in node.targets)) or
             (isinstance(node, ast.FunctionDef) and node.name in names)]
    module = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {'session': MockSession}
    exec(compile(module, '<role-permission-test>', 'exec'), namespace)
    return namespace


class RolePermissionTests(unittest.TestCase):
    def setUp(self):
        self.helpers = load_permission_helpers()
        MockSession.data = {'permissions': {}}

    def set_role(self, role, permissions=None):
        MockSession.data = {'role': role, 'permissions': permissions or {}}

    def test_admin_has_all_permissions(self):
        for role in ('admin', 'GM'):
            self.set_role(role)
            for permission in ('operate', 'guest_checkout', 'view_reports',
                               'view_all_vehicles', 'manage_staff'):
                self.assertTrue(self.helpers['has_permission'](permission))

    def test_area_manager_has_all_except_vehicle_operations(self):
        self.set_role('IPS Area Manager', {'operate': True})
        self.assertFalse(self.helpers['has_permission']('operate'))
        for permission in ('guest_checkout', 'view_reports',
                           'view_all_vehicles', 'manage_staff',
                           'manage_accounts', 'manage_ticket_settings',
                           'clear_old_data', 'use_barcode_scanner',
                           'use_qr_scanner', 'use_photo_plate_scanner',
                           'edit_payments', 'archive_vehicle_records',
                           'police_fine_check', 'approve_second_vehicle'):
            self.assertTrue(self.helpers['has_permission'](permission))

    def test_supervisor_cannot_receive_or_deliver(self):
        self.set_role('Supervisor / Team Leader', {'operate': True})
        self.assertFalse(self.helpers['has_permission']('operate'))
        self.assertFalse(self.helpers['has_permission']('guest_checkout'))
        self.assertTrue(self.helpers['has_permission']('view_all_vehicles'))
        self.assertTrue(self.helpers['has_permission']('view_reports'))
        self.assertFalse(self.helpers['has_permission']('manage_staff'))
        self.assertFalse(self.helpers['has_permission']('use_barcode_scanner'))
        self.assertFalse(self.helpers['has_permission']('use_qr_scanner'))
        self.assertTrue(self.helpers['has_permission']('use_photo_plate_scanner'))
        self.assertTrue(self.helpers['has_permission']('archive_vehicle_records'))
        self.assertTrue(self.helpers['has_permission']('archive_payments'))
        self.assertTrue(self.helpers['has_permission']('approve_second_vehicle'))

    def test_security_staff_is_read_only(self):
        self.set_role('Security Staff', {'operate': True, 'guest_checkout': True})
        self.assertFalse(self.helpers['has_permission']('operate'))
        self.assertFalse(self.helpers['has_permission']('guest_checkout'))
        self.assertTrue(self.helpers['has_permission']('view_all_vehicles'))
        self.assertFalse(self.helpers['has_permission']('manage_staff'))
        self.assertTrue(self.helpers['has_permission']('use_barcode_scanner'))
        self.assertTrue(self.helpers['has_permission']('use_qr_scanner'))
        self.assertFalse(self.helpers['has_permission']('use_photo_plate_scanner'))
        self.assertFalse(self.helpers['has_permission']('edit_vehicle_records'))
        self.assertFalse(self.helpers['has_permission']('edit_payments'))

    def test_valet_staff_can_receive_deliver_and_view_all_vehicles(self):
        self.set_role('Valet Staff')
        self.assertTrue(self.helpers['has_permission']('operate'))
        self.assertTrue(self.helpers['has_permission']('guest_checkout'))
        self.assertTrue(self.helpers['has_permission']('view_all_vehicles'))
        self.assertFalse(self.helpers['has_permission']('manage_staff'))
        self.assertTrue(self.helpers['has_permission']('manage_ticket_settings'))
        self.assertTrue(self.helpers['has_permission']('use_barcode_scanner'))
        self.assertTrue(self.helpers['has_permission']('use_qr_scanner'))
        self.assertTrue(self.helpers['has_permission']('use_photo_plate_scanner'))
        self.assertTrue(self.helpers['has_permission']('edit_other_staff_guest_payment_details'))

    def test_legacy_and_unknown_roles_are_denied_even_with_old_custom_grants(self):
        for role in ('staff', 'Operation Manager', 'Security Manager',
                     'Valet Parking Area Manager', 'unknown'):
            self.set_role(role, {'operate': True, 'view_all_vehicles': True})
            self.assertFalse(self.helpers['has_permission']('operate'))
            self.assertFalse(self.helpers['has_permission']('view_all_vehicles'))
            self.assertFalse(self.helpers['has_permission']('guest_checkout'))

    def test_linked_staff_roles_are_recognized_for_staff_attribution(self):
        for role in ('staff', 'Security Staff', 'Valet Staff'):
            self.set_role(role)
            self.assertTrue(self.helpers['is_linked_staff_role']())
        self.set_role('Supervisor / Team Leader')
        self.assertFalse(self.helpers['is_linked_staff_role']())

    def test_online_and_offline_guest_checkout_are_permission_gated(self):
        guest_route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                          and n.name == 'guest_checkout')
        offline_route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                            and n.name == 'offline_sync_api')
        self.assertIn('has_permission("guest_checkout")', ast.get_source_segment(SOURCE, guest_route))
        self.assertIn('has_permission("guest_checkout")', ast.get_source_segment(SOURCE, offline_route))

    def test_offline_bootstrap_uses_real_guest_checkout_permission(self):
        route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'offline_bootstrap_api')
        source = ast.get_source_segment(SOURCE, route)
        self.assertIn('"guest_checkout": has_permission("guest_checkout")', source)
        self.assertNotIn('"guest_checkout": True', source)

    def test_staff_creation_requires_explicit_role_and_fixed_role_limits(self):
        route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'add_staff')
        source = ast.get_source_segment(SOURCE, route)
        self.assertIn('request.form.get("staff_role"', source)
        self.assertIn('"Security Staff", "Valet Staff"', source)
        self.assertIn('role_limit = 2 if staff_role == "Security Staff" else 4', source)

    def test_existing_staff_accounts_can_be_assigned_security_or_valet_role(self):
        route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'update_staff_role')
        source = ast.get_source_segment(SOURCE, route)
        self.assertIn('"Security Staff", "Valet Staff"', source)
        self.assertIn('role_limit = 2 if new_role == "Security Staff" else 4', source)
        self.assertIn('"old_role": staff["old_role"], "new_role": new_role', source)

    def test_manager_account_creation_is_limited_to_one_per_role(self):
        route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'add_manager')
        source = ast.get_source_segment(SOURCE, route)
        self.assertIn('role_limit = 1', source)
        self.assertIn('role_account_limit_reached', source)
        self.assertIn('"IPS Area Manager",', SOURCE)
        self.assertIn('"Supervisor / Team Leader",', SOURCE)

    def test_area_manager_can_manage_accounts_and_ticket_settings(self):
        for name in ('add_manager', 'reset_manager_password', 'toggle_manager',
                     'toggle_manager_staff', 'toggle_manager_permission'):
            route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                         and n.name == name)
            self.assertIn('session.get("role") == "IPS Area Manager"',
                          ast.get_source_segment(SOURCE, route))
        ticket_route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                            and n.name == 'ticket_setting')
        self.assertIn('has_permission("manage_ticket_settings")',
                      ast.get_source_segment(SOURCE, ticket_route))
        self.assertIn('"manage_ticket_settings": True', SOURCE)

    def test_scanner_routes_enforce_role_permissions(self):
        for function_name, permission in (
            ('scan', 'use_barcode_scanner'),
            ('scan_lookup', 'use_barcode_scanner'),
            ('plate_scanner', 'use_photo_plate_scanner'),
        ):
            route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                         and n.name == function_name)
            self.assertIn(f'has_permission("{permission}")',
                          ast.get_source_segment(SOURCE, route))

    def test_old_staff_search_bypass_removed_from_offline_vehicle_cache(self):
        route = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                     and n.name == 'offline_vehicle_cache_api')
        source = ast.get_source_segment(SOURCE, route)
        self.assertNotIn('role") != "staff"', source)
        self.assertIn('if not has_permission("view_all_vehicles")', source)


if __name__ == '__main__':
    unittest.main()
