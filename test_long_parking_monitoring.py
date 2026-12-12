import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class LongParkingMonitoringTests(unittest.TestCase):
    def test_setup_creates_deduplicated_7_and_15_day_alerts(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS parking_alerts', setup)
        self.assertIn("CHECK (alert_type IN ('7_day', '15_day'))", setup)
        self.assertIn('UNIQUE (vehicle_id, alert_type)', setup)
        self.assertIn('idx_parking_alerts_created', setup)

    def test_setup_creates_manual_observation_table_separate_from_vehicles(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS parking_observations', setup)
        self.assertIn("CHECK (observation_type IN ('without_ticket', 'wrong_parking'))", setup)
        self.assertIn("CHECK (status IN ('active', 'resolved'))", setup)
        self.assertIn('created_by TEXT NOT NULL', setup)
        self.assertIn('created_role TEXT NOT NULL', setup)
        self.assertNotIn('INSERT INTO vehicles', setup)

    def test_age_calculation_handles_iso_receive_time(self):
        parser = function_source('_parse_received_datetime')
        self.assertIn('datetime.fromisoformat', parser)
        self.assertIn('return None', parser)
        refresh = function_source('refresh_long_parking_alerts')
        self.assertIn('(7, "7_day")', refresh)
        self.assertIn('(15, "15_day")', refresh)
        self.assertIn('age_days < threshold', refresh)

    def test_alert_refresh_ignores_delivered_and_archived_vehicles(self):
        refresh = function_source('refresh_long_parking_alerts')
        self.assertIn('COALESCE(archived,0)=0', refresh)
        self.assertIn("delivery_time IS NULL OR delivery_time=''", refresh)

    def test_alert_creation_is_idempotent_and_audited(self):
        refresh = function_source('refresh_long_parking_alerts')
        self.assertIn('SELECT id FROM parking_alerts', refresh)
        self.assertIn('ON CONFLICT (vehicle_id, alert_type) DO NOTHING', refresh)
        self.assertIn('RETURNING id', refresh)
        self.assertIn('if not inserted', refresh)
        self.assertIn('long_parking_alert_created', refresh)

    def test_refresh_runs_automatically_during_active_authenticated_use(self):
        verify = function_source('verify_logged_in_account')
        self.assertIn('_parking_alert_refresh_epoch', verify)
        self.assertIn('now_epoch - last_refresh >= 300', verify)
        self.assertIn('refresh_long_parking_alerts(alert_con)', verify)

    def test_monitoring_page_is_permission_gated(self):
        route = function_source('parking_monitoring')
        self.assertIn('view_long_parking', route)
        self.assertIn('view_without_ticket', route)
        self.assertIn('view_wrong_parking', route)

    def test_verified_without_ticket_records_are_separate_from_manual_observations(self):
        route = function_source('parking_monitoring')
        self.assertIn('row.get("received_ticket_type") == "without_ticket"', route)
        self.assertIn('FROM parking_observations', route)
        self.assertIn("observation_type='wrong_parking'", route)
        self.assertIn("observation_type='without_ticket'", route)
        self.assertIn('wrong_observations=wrong_observations', route)
        self.assertIn('manual_without_ticket=manual_without_ticket', route)

    def test_manual_observation_records_actor_and_does_not_create_vehicle(self):
        route = function_source('parking_monitoring')
        self.assertIn('INSERT INTO parking_observations', route)
        self.assertIn('session.get("user", "")', route)
        self.assertIn('session.get("role", "")', route)
        self.assertIn('parking_observation_created', route)
        self.assertNotIn('INSERT INTO vehicles', route)

    def test_observation_type_and_plate_are_required(self):
        route = function_source('parking_monitoring')
        self.assertIn('observation_type not in ("without_ticket", "wrong_parking")', route)
        self.assertIn('or not plate', route)

    def test_resolution_is_limited_to_authorized_roles_and_requires_note(self):
        route = function_source('resolve_parking_observation')
        self.assertIn('resolve_parking_observation', route)
        self.assertIn('len(note) < 3', route)
        self.assertIn("status='active'", route)
        self.assertIn("status='resolved'", route)
        self.assertIn('parking_observation_resolved', route)

    def test_dashboard_link_is_permission_controlled(self):
        self.assertIn('href="/parking_monitoring"', SOURCE)
        self.assertIn("has_permission('view_long_parking')", SOURCE)

    def test_security_staff_cannot_create_or_resolve_manual_observations(self):
        start = SOURCE.index('ROLE_PERMISSION_DEFAULTS = {')
        end = SOURCE.index('def is_gm():', start)
        matrix = SOURCE[start:end]
        security = matrix.split('"Security Staff": {', 1)[1].split('"Valet Staff": {', 1)[0]
        self.assertIn('"record_parking_observation": False', security)
        self.assertIn('"resolve_parking_observation": False', security)

    def test_supervisor_manager_can_resolve_and_valet_can_record(self):
        start = SOURCE.index('ROLE_PERMISSION_DEFAULTS = {')
        end = SOURCE.index('def is_gm():', start)
        matrix = SOURCE[start:end]
        manager = matrix.split('"IPS Area Manager": {', 1)[1].split('"Supervisor / Team Leader": {', 1)[0]
        supervisor = matrix.split('"Supervisor / Team Leader": {', 1)[1].split('"Security Staff": {', 1)[0]
        valet = matrix.split('"Valet Staff": {', 1)[1]
        for role in (manager, supervisor):
            self.assertIn('"resolve_parking_observation": True', role)
        self.assertIn('"record_parking_observation": True', valet)
        self.assertIn('"resolve_parking_observation": False', valet)

    def test_alert_history_is_retained_for_review(self):
        route = function_source('parking_monitoring')
        self.assertIn('FROM parking_alerts a', route)
        self.assertIn('ORDER BY a.created_at DESC LIMIT 200', route)


if __name__ == '__main__':
    unittest.main()
