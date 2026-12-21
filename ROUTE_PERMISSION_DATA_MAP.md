# IPS v0.11.0 route-to-permission data map

Source: cumulative Offline Workspace v2 Patch 24 `app_postgres.py`; AST/static scan of **92 route decorators**. This is a navigation aid, not a substitute for manual authorization review.

| Route | Methods | Handler | Explicit permission checks | Guard indicators |
|---|---|---|---|---|
| / | GET,POST | `home` | manage_staff, view_all_vehicles, view_staff_reports | permission-check, GM-check |
| /.well-known/assetlinks.json | GET | `android_assetlinks` | — | none |
| /account_approvals | GET | `account_approvals` | — | GM-check |
| /account_approvals/<int:registration_id>/approve | POST | `approve_account_registration` | — | login/session, GM-check |
| /account_approvals/<int:registration_id>/reject | POST | `reject_account_registration` | — | login/session, GM-check |
| /add_admin_account | POST | `add_admin_account` | — | GM-check |
| /add_manager | POST | `add_manager` | — | GM-check |
| /add_staff | POST | `add_staff` | — | staff-manager-check |
| /admin_accounts | GET | `admin_accounts` | — | GM-check |
| /api/guest-valuables/<int:vehicle_id> | GET | `guest_valuables_api` | guest_valuables | login/session, permission-check |
| /api/guest-valuables/<int:vehicle_id>/photo | GET | `guest_valuables_photo_api` | guest_valuables, view_vehicle_photos | login/session, permission-check |
| /api/notifications | GET | `api_notifications` | — | login/session |
| /api/notifications/<int:notification_id>/read | POST | `api_notification_read` | — | login/session |
| /api/notifications/read-all | POST | `api_notifications_read_all` | — | login/session |
| /api/offline-archives | GET | `offline_archives_api` | archive_payments, archive_vehicle_records | login/session, permission-check |
| /api/offline-bootstrap | GET | `offline_bootstrap_api` | approve_second_vehicle, edit_payments, guest_checkout, guest_valuables, operate, record_parking_observation, resolve_parking_observation, revoke_second_vehicle, use_barcode_scanner, use_photo_plate_scanner, use_qr_scanner, view_all_vehicles, view_condition_reports, view_reports, view_staff_reports, view_vehicle_photos, view_without_ticket, view_wrong_parking | login/session, permission-check, GM-check, staff-manager-check |
| /api/offline-feature-snapshot | GET | `offline_feature_snapshot_api` | approve_second_vehicle, operate, record_parking_observation, revoke_second_vehicle, view_all_vehicles, view_without_ticket, view_wrong_parking | login/session, permission-check, GM-check, staff-manager-check |
| /api/offline-ping | GET | `offline_ping_api` | — | login/session |
| /api/offline-sync | POST | `offline_sync_api` | approve_second_vehicle, edit_payments, guest_checkout, guest_valuables, manage_staff, operate, record_parking_observation, resolve_parking_observation, revoke_second_vehicle | login/session, permission-check, GM-check, staff-manager-check |
| /api/offline-vehicle-details | GET | `offline_vehicle_details_api` | guest_valuables, view_all_vehicles, view_condition_reports | login/session, permission-check |
| /api/offline-vehicles | GET | `offline_vehicle_cache_api` | edit_payments, view_all_vehicles | login/session, permission-check |
| /archive_payment/<int:vehicle_id> | POST | `archive_payment` | archive_payments | login/session, permission-check |
| /archive_vehicle/<int:vehicle_id> | POST | `archive_vehicle` | archive_vehicle_records | login/session, permission-check |
| /archived_payments | GET | `archived_payments` | archive_payments | login/session, permission-check |
| /archived_vehicles | GET | `archived_vehicles` | archive_vehicle_records | login/session, permission-check |
| /audit_logs | GET | `audit_logs` | — | login/session, GM-check |
| /clear_vehicle_data | GET,POST | `clear_vehicle_data` | clear_old_data | login/session, permission-check |
| /deliver/<int:vehicle_id> | GET,POST | `deliver` | operate | login/session, permission-check |
| /edit_staff/<int:staff_id> | POST | `edit_staff` | — | staff-manager-check |
| /edit_vehicle/<int:vehicle_id> | GET,POST | `edit_vehicle` | edit_other_staff_guest_payment_details, edit_vehicle_records | login/session, permission-check, GM-check |
| /export_excel | GET | `export_excel` | view_all_vehicles, view_reports | login/session, permission-check |
| /export_pdf | GET | `export_pdf` | view_all_vehicles, view_reports | login/session, permission-check |
| /forgot_password | GET,POST | `public_forgot_password` | — | rate-limited recovery code / reset request |
| /account/recovery-codes | POST | `generate_recovery_codes` | — | login/session, GM-check, admin password |
| /account/change-password | POST | `change_own_password` | — | login/session, current password or passkey session |
| /account_approvals/password-reset/<int:request_id> | POST | `review_password_reset_request` | — | login/session, GM-check, admin password |
| /guest_checkout | GET,POST | `guest_checkout` | guest_checkout | login/session, permission-check |
| /guest_checkout_history | GET | `guest_checkout_history` | — | login/session |
| /logout | POST | `logout` | — | login/session |
| /offline-work | GET | `offline_workspace_page` | — | login/session |
| /offline-work-v2 | GET | `offline_workspace_v2_page` | — | login/session |
| /parking_monitoring | GET,POST | `parking_monitoring` | record_parking_observation, resolve_parking_observation, view_long_parking, view_without_ticket, view_wrong_parking | login/session, permission-check |
| /plate_scanner | GET | `plate_scanner` | use_photo_plate_scanner, view_all_vehicles | login/session, permission-check |
| /print_ticket/<int:vehicle_id> | GET | `print_vehicle_ticket` | view_vehicle_records | login/session, permission-check |
| /receive | POST | `receive` | operate | login/session, permission-check |
| /register | GET,POST | `public_account_registration` | — | login/session |
| /remove_staff/<int:staff_id> | POST | `remove_staff` | — | staff-manager-check |
| /reports | GET | `reports` | view_all_vehicles, view_reports | login/session, permission-check |
| /reset_admin_account/<int:user_id> | POST | `reset_admin_account` | — | GM-check |
| /reset_manager_password/<int:user_id> | POST | `reset_manager_password` | — | GM-check |
| /reset_staff_password/<int:staff_id> | POST | `reset_staff_password` | — | staff-manager-check |
| /resolve_parking_observation/<int:observation_id> | POST | `resolve_parking_observation` | resolve_parking_observation | login/session, permission-check |
| /restore_payment/<int:vehicle_id> | POST | `restore_payment` | archive_payments | login/session, permission-check |
| /restore_staff/<int:staff_id> | POST | `restore_staff` | — | staff-manager-check |
| /restore_vehicle/<int:vehicle_id> | POST | `restore_vehicle` | archive_vehicle_records | login/session, permission-check |
| /revoke_second_vehicle_approval/<int:approval_id> | POST | `revoke_second_vehicle_approval` | revoke_second_vehicle | login/session, permission-check |
| /scan | GET | `scan` | use_barcode_scanner, use_qr_scanner | login/session, permission-check |
| /scan_lookup | POST | `scan_lookup` | operate, use_barcode_scanner, use_qr_scanner, view_all_vehicles | login/session, permission-check |
| /second_vehicle_approvals | GET,POST | `second_vehicle_approvals` | approve_second_vehicle | login/session, permission-check |
| /security/passkeys | GET | `manage_passkeys` | — | login/session |
| /security/passkeys/revoke/<int:credential_id> | POST | `revoke_passkey` | — | login/session |
| /service-worker.js | GET | `ips_service_worker` | — | none |
| /short_time_waiting | GET,POST | `short_time_waiting` | operate, view_all_vehicles | login/session, permission-check |
| /short_time_waiting/<int:waiting_id>/depart | POST | `short_time_waiting_depart` | operate | login/session, permission-check |
| /staff_documents/<int:staff_id> | POST | `staff_documents_update` | — | login/session, staff-manager-check |
| /staff_monitoring | GET | `staff_monitoring` | view_document_expiry, view_staff_activity | login/session, permission-check, staff-manager-check |
| /ticket_setting | POST | `ticket_setting` | manage_ticket_settings | permission-check |
| /toggle_admin_account/<int:user_id> | POST | `toggle_admin_account` | — | GM-check |
| /toggle_manager/<int:user_id> | POST | `toggle_manager` | — | GM-check |
| /toggle_manager_permission/<int:user_id>/<permission> | POST | `toggle_manager_permission` | — | GM-check |
| /toggle_manager_staff/<int:user_id> | POST | `toggle_manager_staff` | — | GM-check |
| /toggle_staff/<int:staff_id> | POST | `toggle_staff` | — | staff-manager-check |
| /update_staff_role/<int:staff_id> | POST | `update_staff_role` | — | staff-manager-check |
| /update_staff_username/<int:staff_id> | POST | `update_staff_username` | — | staff-manager-check |
| /vehicle_condition/<int:vehicle_id> | GET,POST | `vehicle_condition` | view_condition_reports, view_vehicle_photos | login/session, permission-check, GM-check |
| /vehicle_condition_photo/<int:report_id> | GET | `vehicle_condition_photo` | view_vehicle_photos | login/session, permission-check |
| /vehicle_fine_check/<int:vehicle_id> | GET,POST | `vehicle_fine_check` | police_fine_check | login/session, permission-check |
| /vehicle_history/<int:vehicle_id> | GET | `vehicle_history` | view_all_vehicles, view_vehicle_photos | login/session, permission-check |
| /vehicle_mulkiya/<int:vehicle_id> | GET,POST | `vehicle_mulkiya` | receive_vehicle, view_vehicle_photos, view_vehicle_records | login/session, permission-check, GM-check |
| /vehicle_mulkiya_file/<int:document_id> | GET | `vehicle_mulkiya_file` | view_vehicle_photos | login/session, permission-check, GM-check |
| /vehicle_observation | GET,POST | `vehicle_observation` | record_parking_observation, view_all_vehicles, view_vehicle_photos, view_wrong_parking | login/session, permission-check |
| /vehicle_observation_photo/<int:observation_id> | GET | `vehicle_observation_photo` | view_all_vehicles, view_vehicle_photos, view_wrong_parking | login/session, permission-check |
| /vehicle_search | GET | `vehicle_search` | archive_payments, archive_vehicle_records, edit_other_staff_guest_payment_details, edit_vehicle_records, operate, police_fine_check, view_all_vehicles, view_condition_reports, view_vehicle_records | login/session, permission-check |
| /webauthn/auth/options | POST | `webauthn_authentication_options` | — | none |
| /webauthn/auth/verify | POST | `webauthn_authentication_verify` | — | none |
| /webauthn/register/options | POST | `webauthn_registration_options` | — | login/session |
| /webauthn/register/verify | POST | `webauthn_registration_verify` | — | login/session |

## Patch 25 finding
- The prior 82-route inventory was stale: the current cumulative source contains 92 route decorators.
- Added `/offline-work-v2` (authenticated Offline Workspace v2 page) and `/api/offline-archives` (authenticated, separately permission-gated read-only archive snapshot).
- `/api/offline-archives` denies access when neither archive permission is present and excludes Valet Staff even if a permission flag is unexpectedly true.
- No application code or permissions were changed; only the route inventory and regression coverage were updated.
