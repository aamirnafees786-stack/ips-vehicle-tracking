import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class VehicleConditionReportTests(unittest.TestCase):
    def test_setup_creates_condition_report_table_and_index(self):
        setup = function_source('setup')
        self.assertIn('CREATE TABLE IF NOT EXISTS vehicle_condition_reports', setup)
        for field in ('report_stage', 'condition_label', 'damage_marks', 'remarks',
                      'photo_bytes', 'photo_mime', 'created_by', 'created_role', 'created_at'):
            self.assertIn(field, setup)
        self.assertIn('idx_vehicle_condition_reports_vehicle', setup)

    def test_condition_report_view_permission_is_required(self):
        route = function_source('vehicle_condition')
        self.assertIn('view_condition_reports', route)
        self.assertIn('COALESCE(archived,0)=0', route)

    def test_only_receiving_or_delivery_operator_can_create_stage_report(self):
        route = function_source('vehicle_condition')
        self.assertIn('receive_vehicle', route)
        self.assertIn('deliver_vehicle', route)
        self.assertIn('You cannot create this condition report.', route)

    def test_damage_markers_are_validated_and_bounded(self):
        route = function_source('vehicle_condition')
        self.assertIn('len(marks) > 100', route)
        self.assertIn('0 <= x <= 600', route)
        self.assertIn('0 <= y <= 300', route)
        self.assertIn('damage_marks', route)

    def test_photo_upload_has_size_type_and_signature_validation(self):
        route = function_source('vehicle_condition')
        self.assertIn('5 * 1024 * 1024 + 1', route)
        self.assertIn('image/jpeg', route)
        self.assertIn('image/png', route)
        self.assertIn('image/webp', route)
        self.assertIn('photo_bytes', route)

    def test_condition_report_audit_records_actor_and_reason(self):
        route = function_source('vehicle_condition')
        self.assertIn('vehicle_condition_report_created', route)
        self.assertIn('damage_mark_count', route)
        self.assertIn('photo_attached', route)
        self.assertIn('reason', route)

    def test_photo_endpoint_enforces_photo_permission_and_private_headers(self):
        route = function_source('vehicle_condition_photo')
        self.assertIn('view_vehicle_photos', route)
        self.assertIn('Cache-Control', route)
        self.assertIn('nosniff', route)

    def test_condition_route_is_linked_from_vehicle_search(self):
        route = function_source('vehicle_search')
        self.assertIn('/vehicle_condition/{{v[\'id\']}}', route)

    def test_required_damage_categories_are_available(self):
        route = function_source('vehicle_condition')
        for item in ('Neat & Clean', 'Major Scratch', 'Normal Scratch', 'Major Dent',
                     'Normal Dent', 'Major Damage', 'Normal Damage', 'Broken',
                     'Missing', 'Door Not Closing', 'Door Not Opening', 'Other'):
            self.assertIn(item, route)

    def test_delivery_form_links_to_condition_report(self):
        source = SOURCE
        self.assertIn('Open receiving / delivery condition & damage report', source)
        self.assertIn('/vehicle_condition/{{v[\'id\']}}', function_source('vehicle_search'))

    def test_role_matrix_preserves_supervisor_photo_restriction(self):
        role_start = SOURCE.index('ROLE_PERMISSION_DEFAULTS = {')
        role_end = SOURCE.index('def is_gm():', role_start)
        matrix = SOURCE[role_start:role_end]
        supervisor = matrix.split('"Supervisor / Team Leader": {', 1)[1].split('"Security Staff": {', 1)[0]
        valet = matrix.split('"Valet Staff": {', 1)[1]
        manager = matrix.split('"IPS Area Manager": {', 1)[1].split('"Supervisor / Team Leader": {', 1)[0]
        self.assertIn('"view_vehicle_photos": False', supervisor)
        self.assertIn('"view_vehicle_photos": True', valet)
        self.assertIn('"view_vehicle_photos": True', manager)


    def test_receiving_form_embeds_initial_condition_capture(self):
        self.assertIn('Vehicle Condition / Damage — Receiving', SOURCE)
        self.assertIn('name="condition_reason"', SOURCE)
        self.assertIn('receiveDamageDiagram', SOURCE)
        self.assertIn('enctype="multipart/form-data"', SOURCE)
        self.assertIn('persist_condition_report(con, vehicle["id"], "receiving"', SOURCE)

    def test_delivery_form_embeds_delivery_condition_capture(self):
        self.assertIn('Delivery Condition / Damage Check', SOURCE)
        self.assertIn('deliveryDamageDiagram', SOURCE)
        self.assertIn('persist_condition_report(con, vehicle_id, "delivery"', SOURCE)

    def test_shared_persistence_helper_validates_categories_marks_and_photo(self):
        helper = function_source('persist_condition_report')
        self.assertIn('len(raw_marks) > 100', helper)
        self.assertIn('0 <= x <= 600', helper)
        self.assertIn('0 <= y <= 300', helper)
        self.assertIn('base64.b64decode', helper)
        self.assertIn('5 * 1024 * 1024', helper)
        self.assertIn('vehicle_condition_report_created', helper)

    def test_offline_receive_and_delivery_sync_persist_condition_reports(self):
        sync = function_source('offline_sync_api')
        self.assertIn('data["condition_report"]', sync)
        self.assertIn('"receiving"', sync)
        self.assertIn('"delivery"', sync)
        js = Path('static/offline-work.js').read_text()
        html = Path('static/offline-work.html').read_text()
        self.assertIn('offlineConditionPayload("receive")', js)
        self.assertIn('offlineConditionPayload("delivery")', js)
        self.assertIn('receive_condition_photo', html)
        self.assertIn('delivery_condition_photo', html)

    def test_printable_valet_ticket_has_front_and_condition_reverse(self):
        route = function_source('print_vehicle_ticket')
        self.assertIn('TICKET REVERSE', route)
        self.assertIn('Vehicle Damage Diagram', route)
        self.assertIn('window.print()', route)
        self.assertIn('receive_report.condition_label', route)
        self.assertIn('delivery_report.condition_label', route)

    def test_print_ticket_link_is_available_from_search_and_delivery(self):
        self.assertIn('PRINT VALET TICKET (FRONT / BACK)', SOURCE)
        self.assertIn('Print Valet Ticket (Front &amp; Back)', SOURCE)



if __name__ == '__main__':
    unittest.main()
