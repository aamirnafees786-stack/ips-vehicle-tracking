import ast
import unittest
from pathlib import Path

SOURCE = Path('app_postgres.py').read_text()
TREE = ast.parse(SOURCE)


def function_source(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SOURCE, node)


class VehicleRecordControlTests(unittest.TestCase):
    def test_setup_adds_payment_and_recoverable_archive_columns(self):
        setup = function_source('setup')
        for column in ('archived', 'archived_at', 'archived_by', 'archive_reason',
                       'payment_amount', 'payment_method', 'payment_reference',
                       'payment_status', 'payment_archived', 'payment_archived_at',
                       'payment_archived_by', 'payment_archive_reason',
                       'delivery_operator_staff_id', 'delivery_operator_staff_name'):
            self.assertIn(f'ADD COLUMN IF NOT EXISTS {column}', setup)

    def test_vehicle_edit_requires_role_specific_permission_and_reason(self):
        source = function_source('edit_vehicle')
        self.assertIn('edit_vehicle_records', source)
        self.assertIn('edit_other_staff_guest_payment_details', source)
        self.assertIn('len(reason) < 3', source)
        self.assertIn('FOR UPDATE', source)
        self.assertIn('vehicle_record_corrected', source)
        self.assertIn('old', source)
        self.assertIn('new', source)

    def test_valet_edit_whitelist_is_limited_to_guest_and_payment_fields(self):
        source = function_source('edit_vehicle')
        self.assertIn('("guest_name", "room_number", "guest_contact_country", "guest_contact_country_code",', source)
        self.assertIn('"payment_reference", "payment_status")', source)

    def test_archive_is_soft_delete_and_audited(self):
        source = function_source('archive_vehicle')
        self.assertIn('SET archived=1', source)
        self.assertIn('vehicle_record_archived', source)
        self.assertIn('recoverable', source)
        self.assertNotIn('DELETE FROM vehicles', source)

    def test_restore_route_is_audited(self):
        source = function_source('restore_vehicle')
        self.assertIn('SET archived=0', source)
        self.assertIn('vehicle_record_restored', source)

    def test_archived_vehicle_list_is_permission_gated(self):
        source = function_source('archived_vehicles')
        self.assertIn('archive_vehicle_records', source)
        self.assertIn('COALESCE(archived,0)=1', source)
        self.assertIn('/restore_vehicle/', source)

    def test_receive_and_delivery_accept_payment_fields(self):
        receive = function_source('receive')
        deliver = function_source('deliver')
        for field in ('payment_amount', 'payment_method', 'payment_reference', 'payment_status'):
            self.assertIn(field, receive)
            self.assertIn(field, deliver)
        self.assertIn('vehicle_receive', receive)
        self.assertIn('vehicle_deliver', deliver)

    def test_payment_methods_and_statuses_are_allowlisted(self):
        receive = function_source('receive')
        deliver = function_source('deliver')
        for source in (receive, deliver):
            self.assertIn('"Card", "Cash", "Online", "Bank"', source)
            self.assertIn('"unpaid", "paid", "partial", "refunded"', source)

    def test_dashboard_and_search_hide_archived_records(self):
        dashboard = function_source('home')
        search = function_source('vehicle_search')
        self.assertIn('COALESCE(archived,0)=0', dashboard)
        self.assertIn('COALESCE(archived,0)=0', search)

    def test_offline_cache_and_sync_exclude_archived_vehicles(self):
        cache = function_source('offline_vehicle_cache_api')
        sync = function_source('offline_sync_api')
        self.assertIn('COALESCE(archived,0)=0', cache)
        self.assertIn('COALESCE(archived,0)=0', sync)
        self.assertIn('payment_amount', sync)
        self.assertIn('payment_reference', sync)


    def test_payment_archive_and_restore_are_separate_recoverable_actions(self):
        archive = function_source('archive_payment')
        listing = function_source('archived_payments')
        restore = function_source('restore_payment')
        self.assertIn('archive_payments', archive)
        self.assertIn('SET payment_archived=1', archive)
        self.assertIn('payment_record_archived', archive)
        self.assertIn('COALESCE(payment_archived,0)=1', listing)
        self.assertIn('SET payment_archived=0', restore)
        self.assertIn('payment_record_restored', restore)

    def test_payment_archive_is_not_available_to_valet(self):
        for name in ('archive_payment', 'archived_payments', 'restore_payment'):
            source = function_source(name)
            self.assertIn("session.get(\"role\") == \"Valet Staff\"", source)
            self.assertIn('archive_payments', source)

    def test_offline_work_payment_controls_are_connected(self):
        html = Path('static/offline-work.html').read_text()
        js = Path('static/offline-work.js').read_text()
        for field in ('payment_amount', 'payment_method', 'payment_reference', 'payment_status'):
            self.assertIn(f'id=\"{field}\"', html)
            self.assertIn(f'$(\"{field}\")', js)
        self.assertIn('delivery_payment_amount', html)
        self.assertIn('delivery_payment_amount', js)


    def test_payment_archive_and_restore_are_separate_recoverable_actions(self):
        archive = function_source('archive_payment')
        listing = function_source('archived_payments')
        restore = function_source('restore_payment')
        self.assertIn('archive_payments', archive)
        self.assertIn('SET payment_archived=1', archive)
        self.assertIn('payment_record_archived', archive)
        self.assertIn('COALESCE(payment_archived,0)=1', listing)
        self.assertIn('SET payment_archived=0', restore)
        self.assertIn('payment_record_restored', restore)

    def test_payment_archive_is_not_available_to_valet(self):
        for name in ('archive_payment', 'archived_payments', 'restore_payment'):
            source = function_source(name)
            self.assertIn('Valet Staff', source)
            self.assertIn('archive_payments', source)

    def test_offline_work_payment_controls_are_connected(self):
        html = Path('static/offline-work.html').read_text()
        js = Path('static/offline-work.js').read_text()
        for field in ('payment_amount', 'payment_method', 'payment_reference', 'payment_status'):
            self.assertIn(f'id=\"{field}\"', html)
            self.assertIn(f'$(\"{field}\")', js)
        self.assertIn('delivery_payment_amount', html)
        self.assertIn('delivery_payment_amount', js)


    def test_actual_delivery_operator_is_separate_from_vehicle_receiver(self):
        deliver = function_source('deliver')
        offline = function_source('offline_sync_api')
        home = function_source('home')
        for source in (deliver, offline):
            self.assertIn('delivery_operator_staff_id', source)
            self.assertIn('delivery_operator_staff_name', source)
            self.assertIn('get_current_staff_id(con)', source)
        self.assertIn('v.delivery_operator_staff_id=s.id', home)
        self.assertIn("Actual Delivered By", SOURCE)
        self.assertIn("v['delivery_operator_staff_name']", SOURCE)
        edit = function_source('edit_vehicle')
        self.assertNotIn('delivery_operator_staff_id', edit)
        self.assertNotIn('delivery_operator_staff_name', edit)

    def test_original_receiver_and_delivery_attribution_are_not_overwritten_by_edit_route(self):
        source = function_source('edit_vehicle')
        for field in ('received_staff_id', 'received_staff_name', 'delivery_staff_id', 'delivery_staff_name'):
            self.assertNotIn(f'"{field}"', source)


if __name__ == '__main__':
    unittest.main()
