import ast
import json
import unittest
from pathlib import Path


SOURCE = Path("app_postgres.py").read_text()
TREE = ast.parse(SOURCE)


class MockSession:
    data = {"user": "test-gm", "role": "GM"}

    @staticmethod
    def get(key):
        return MockSession.data.get(key)


class MockDatabase:
    def __init__(self):
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))


def load_audit_helper():
    node = next(
        n for n in TREE.body
        if isinstance(n, ast.FunctionDef)
        and n.name == "write_audit_log"
    )
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)

    namespace = {
        "session": MockSession,
        "json": json,
        "_AUDIT_SESSION_ACTOR": object(),
    }
    exec(compile(module, "<offline-audit-helper>", "exec"), namespace)
    return namespace["write_audit_log"]


class AdminAuditOfflineTests(unittest.TestCase):

    def setUp(self):
        self.audit = load_audit_helper()
        self.db = MockDatabase()

    def test_success_event(self):
        self.audit(
            self.db, "admin_create", "success",
            target_type="admin_account",
            target_id=25,
            details={"username": "test-admin"}
        )
        self.assertEqual(len(self.db.calls), 1)
        params = self.db.calls[0][1]
        self.assertEqual(params[0], "test-gm")
        self.assertEqual(params[1], "GM")
        self.assertEqual(params[2], "admin_create")
        self.assertEqual(params[4], "25")
        self.assertEqual(params[5], "success")
        self.assertEqual(json.loads(params[6])["username"], "test-admin")

    def test_failed_event(self):
        self.audit(
            self.db, "admin_password_reset", "failed",
            target_type="admin_account",
            target_id=25,
            details={"reason": "invalid_gm_password"}
        )
        self.assertEqual(self.db.calls[0][1][5], "failed")

    def test_blocked_event(self):
        self.audit(
            self.db, "admin_create", "blocked",
            details={"reason": "maximum_admin_limit"}
        )
        self.assertEqual(self.db.calls[0][1][5], "blocked")

    def test_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            self.audit(self.db, "test", "unknown")

    def test_password_not_in_audit_details(self):
        node = next(
            n for n in TREE.body
            if isinstance(n, ast.FunctionDef)
            and n.name == "reset_admin_account"
        )
        audit_calls = [
            n for n in ast.walk(node)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "write_audit_log"
        ]
        self.assertTrue(audit_calls, "No audit calls found in reset route")

        for call in audit_calls:
            details = next(
                (kw.value for kw in call.keywords if kw.arg == "details"),
                None
            )
            self.assertIsNotNone(details, "Audit call has no details field")
            for item in ast.walk(details):
                if isinstance(item, ast.Dict):
                    for key in item.keys:
                        if isinstance(key, ast.Constant):
                            self.assertNotIn("password", str(key.value).lower())
                if isinstance(item, ast.Name):
                    self.assertNotIn("password", item.id.lower())
    def test_admin_denials_are_audited(self):
        for name in (
            "add_admin_account",
            "reset_admin_account",
            "toggle_admin_account",
        ):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            source = ast.get_source_segment(SOURCE, node)
            self.assertIn('"unauthorized_role"', source)
            self.assertIn("write_audit_log", source)

    def test_missing_admin_targets_are_audited(self):
        for name, action in (
            ("reset_admin_account", "admin_password_reset"),
            ("toggle_admin_account", "admin_account_toggle"),
        ):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            source = ast.get_source_segment(SOURCE, node)
            self.assertIn('"admin_not_found"', source)
            self.assertIn(action, source)

    def test_admin_routes_contain_audit_events(self):
        checks = {
            "add_admin_account": "admin_create",
            "reset_admin_account": "admin_password_reset",
            "toggle_admin_account": "admin_account_toggle",
        }
        for function, action in checks.items():
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef)
                and n.name == function
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn("write_audit_log", route_source)
            self.assertIn(action, route_source)
            self.assertIn("con.commit()", route_source)
            self.assertIn("con.close()", route_source)



    def test_manager_routes_contain_audit_events(self):
        checks = {
            "add_manager": "manager_create",
            "reset_manager_password": "manager_password_reset",
            "toggle_manager": "manager_account_toggle",
            "toggle_manager_staff": "manager_staff_permission_toggle",
            "toggle_manager_permission": "manager_permission_toggle",
        }
        for function, action in checks.items():
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == function
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn("write_audit_log", route_source, function)
            self.assertIn(action, route_source, function)
            self.assertIn("con.commit()", route_source, function)
            self.assertIn("con.close()", route_source, function)

    def test_manager_denials_are_audited(self):
        for name in (
            "add_manager",
            "reset_manager_password",
            "toggle_manager",
            "toggle_manager_staff",
            "toggle_manager_permission",
        ):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn('"unauthorized_role"', route_source, name)
            self.assertIn('"blocked"', route_source, name)

    def test_missing_manager_targets_are_audited(self):
        checks = {
            "reset_manager_password": "manager_not_found",
            "toggle_manager": "manager_not_found",
            "toggle_manager_staff": "manager_not_found",
            "toggle_manager_permission": "manager_not_found",
        }
        for name, reason in checks.items():
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn(reason, route_source, name)

    def test_manager_password_not_logged(self):
        for name in ("add_manager", "reset_manager_password"):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            audit_calls = [
                call for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "write_audit_log"
            ]
            self.assertTrue(audit_calls, name)

            for call in audit_calls:
                details = next(
                    (kw.value for kw in call.keywords if kw.arg == "details"),
                    None
                )
                if isinstance(details, ast.Dict):
                    for key, value in zip(details.keys, details.values):
                        if isinstance(key, ast.Constant):
                            self.assertNotIn("password", str(key.value).lower())
                        for item in ast.walk(value):
                            if isinstance(item, ast.Name):
                                self.assertNotIn("password", item.id.lower())


    def test_staff_routes_contain_audit_events(self):
        checks = {
            "add_staff": "staff_create",
            "edit_staff": "staff_edit",
            "update_staff_username": "staff_username_update",
            "reset_staff_password": "staff_password_reset",
            "toggle_staff": "staff_account_toggle",
            "remove_staff": "staff_remove",
            "restore_staff": "staff_restore",
        }
        for function, action in checks.items():
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == function
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn("write_audit_log", route_source, function)
            self.assertIn(action, route_source, function)
            self.assertIn("con.commit()", route_source, function)
            self.assertIn("con.close()", route_source, function)

    def test_staff_denials_are_audited(self):
        helper = next(
            n for n in TREE.body
            if isinstance(n, ast.FunctionDef)
            and n.name == "audit_staff_access_denial"
        )
        helper_source = ast.get_source_segment(SOURCE, helper)
        self.assertIn('"blocked"', helper_source)
        self.assertIn('"unauthorized_role"', helper_source)

        for name in (
            "add_staff", "edit_staff", "update_staff_username",
            "reset_staff_password", "toggle_staff",
            "remove_staff", "restore_staff",
        ):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn("audit_staff_access_denial", route_source, name)

    def test_missing_staff_targets_are_audited(self):
        checks = {
            "edit_staff": "staff_not_found",
            "update_staff_username": "staff_account_not_found",
            "reset_staff_password": "staff_account_not_found",
            "toggle_staff": "staff_not_found",
            "remove_staff": "staff_not_found",
            "restore_staff": "archived_staff_not_found",
        }
        for name, reason in checks.items():
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            route_source = ast.get_source_segment(SOURCE, node)
            self.assertIn(reason, route_source, name)

    def test_staff_password_not_logged(self):
        for name in (
            "add_staff", "reset_staff_password",
        ):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            audit_calls = [
                call for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "write_audit_log"
            ]
            self.assertTrue(audit_calls, name)

            for call in audit_calls:
                details = next(
                    (kw.value for kw in call.keywords if kw.arg == "details"),
                    None
                )
                if isinstance(details, ast.Dict):
                    for key, value in zip(details.keys, details.values):
                        if isinstance(key, ast.Constant):
                            self.assertNotIn(
                                "password", str(key.value).lower()
                            )
                        for item in ast.walk(value):
                            if isinstance(item, ast.Name):
                                self.assertNotIn(
                                    "password", item.id.lower()
                                )


    def test_staff_linked_accounts_are_verified(self):
        for name in ("toggle_staff", "remove_staff", "restore_staff"):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            source = ast.get_source_segment(SOURCE, node)
            self.assertIn("RETURNING id", source, name)
            self.assertIn("linked_user_account_missing", source, name)
            self.assertIn("linked_user_account_not_found", source, name)
            self.assertIn("user_cur.fetchone()", source, name)

    def test_staff_link_verification_precedes_success_audit(self):
        for name in ("toggle_staff", "remove_staff", "restore_staff"):
            node = next(
                n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == name
            )
            source = ast.get_source_segment(SOURCE, node)
            self.assertLess(
                source.index("user_cur.fetchone()"),
                source.index('"success"'),
                name
            )

if __name__ == "__main__":
    unittest.main(verbosity=2)
