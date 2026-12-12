import ast
import unittest
from pathlib import Path

SOURCE = Path("app_postgres.py").read_text()
TREE = ast.parse(SOURCE)


def get_function(name):
    return next(
        node for node in TREE.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def get_source(name):
    return ast.get_source_segment(SOURCE, get_function(name))


class VehicleOperationsAuditTests(unittest.TestCase):

    def test_receive_audit_events(self):
        source = get_source("receive")
        self.assertIn('"vehicle_receive"', source)
        self.assertIn('"success"', source)
        self.assertIn('"failed"', source)
        self.assertIn('"blocked"', source)
        self.assertLess(
            source.index('write_audit_log(con, "vehicle_receive"'),
            source.index("con.commit()")
        )

    def test_deliver_audit_events(self):
        source = get_source("deliver")
        self.assertIn('"vehicle_deliver"', source)
        self.assertIn('"success"', source)
        self.assertIn('"failed"', source)
        self.assertIn('"blocked"', source)
        self.assertLess(
            source.index('write_audit_log(con, "vehicle_deliver"'),
            source.index("con.commit()")
        )

    def test_guest_checkout_audit_events(self):
        source = get_source("guest_checkout")
        self.assertIn('"guest_checkout"', source)
        self.assertIn('"success"', source)
        self.assertIn('"failed"', source)
        self.assertIn('"blocked"', source)
        self.assertLess(
            source.index('write_audit_log(con, "guest_checkout"'),
            source.index("con.commit()")
        )

    def test_receive_failure_reasons(self):
        source = get_source("receive")
        for reason in (
            "not_logged_in",
            "missing_operate_permission",
            "staff_not_linked",
            "invalid_or_inactive_staff",
            "invalid_ticket_type",
            "ticket_number_missing",
            "duplicate_ticket",
            "unexpected_error",
        ):
            self.assertIn(reason, source)

    def test_deliver_failure_reasons(self):
        source = get_source("deliver")
        for reason in (
            "not_logged_in",
            "missing_operate_permission",
            "vehicle_not_found",
            "already_delivered",
            "invalid_delivery_reason",
            "invalid_identity_type",
            "identity_missing",
            "invalid_mobile_country_code",
            "invalid_mobile_number",
            "invalid_or_inactive_receiver_staff",
            "guest_receiver_name_missing",
            "invalid_receiver_type",
            "delivery_conflict",
        ):
            self.assertIn(reason, source)

    def test_guest_checkout_failure_reasons(self):
        source = get_source("guest_checkout")
        for reason in (
            "not_logged_in",
            "guest_name_and_room_missing",
            "checkout_date_or_time_missing",
            "staff_not_linked",
        ):
            self.assertIn(reason, source)

    def test_guest_checkout_insert_precedes_audit_and_commit(self):
        source = get_source("guest_checkout")
        self.assertLess(source.index("INSERT INTO hotel_guest_checkouts"),
                        source.index('write_audit_log(con, "guest_checkout"'))
        self.assertLess(source.index('write_audit_log(con, "guest_checkout"'),
                        source.index("con.commit()"))

    def test_sensitive_fields_not_added_to_operation_audit(self):
        sensitive = {
            "identity_number",
            "mobile",
            "receiver_name",
            "remarks",
        }
        for name in ("receive", "deliver", "guest_checkout"):
            node = get_function(name)
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                if not isinstance(call.func, ast.Name):
                    continue
                if call.func.id not in (
                    "write_audit_log",
                    "audit_vehicle_operation_attempt",
                ):
                    continue
                for keyword in call.keywords:
                    if keyword.arg == "details":
                        for item in ast.walk(keyword.value):
                            if isinstance(item, ast.Dict):
                                for key in item.keys:
                                    if isinstance(key, ast.Constant):
                                        self.assertNotIn(
                                            str(key.value).lower(),
                                            sensitive,
                                            f"Sensitive audit field in {name}"
                                        )


if __name__ == "__main__":
    unittest.main()
