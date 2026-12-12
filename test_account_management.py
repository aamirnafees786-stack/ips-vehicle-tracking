import ast
import unittest
from pathlib import Path

SOURCE = Path("app_postgres.py").read_text()
TREE = ast.parse(SOURCE)


class AccountManagementTests(unittest.TestCase):
    def test_public_registration_routes_exist(self):
        for route in ("/register", "/forgot_password"):
            self.assertIn(route, SOURCE)

    def test_approval_routes_exist(self):
        for route in ("/account_approvals",):
            self.assertIn(route, SOURCE)
        self.assertIn("approve_account_registration", SOURCE)
        self.assertIn("reject_account_registration", SOURCE)

    def test_public_roles_exclude_admin_and_gm(self):
        node = next(
            n for n in TREE.body
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "PUBLIC_REGISTRATION_ROLES"
                    for t in n.targets)
        )
        roles = ast.literal_eval(node.value)
        self.assertEqual(set(roles), {
            "IPS Area Manager", "Supervisor / Team Leader",
            "Security Staff", "Valet Staff"
        })
        self.assertNotIn("GM", roles)
        self.assertNotIn("admin", roles)

    def test_registration_is_pending_until_approval(self):
        self.assertIn("VALUES (?, ?, ?, ?, ?, 'pending')", SOURCE)
        self.assertIn("WHERE id=? AND status='pending'", SOURCE)
        self.assertIn("active", SOURCE)

    def test_passwords_are_hashed(self):
        self.assertIn("generate_password_hash(password)", SOURCE)
        self.assertIn("application[\"password_hash\"]", SOURCE)

    def test_csrf_is_not_bypassed(self):
        self.assertNotIn("csrf_exempt", SOURCE.lower())


if __name__ == "__main__":
    unittest.main()
