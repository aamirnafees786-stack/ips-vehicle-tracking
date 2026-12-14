from pathlib import Path
ROOT=Path(__file__).parent

def test_bootstrap_exposes_staff_report_permission():
    s=(ROOT/'app_postgres.py').read_text()
    assert '"view_staff_reports": has_permission("view_staff_reports")' in s

def test_dashboard_is_part_of_offline_workspace():
    s=(ROOT/'static/offline-work.html').read_text()
    for item in ('offlineTotal','offlineParked','offlineDelivered','offlinePending','offlineStaffReport'):
        assert item in s

def test_staff_report_requires_both_permissions_and_uses_text_nodes():
    s=(ROOT/'static/offline-work.js').read_text()
    assert 'permission("view_staff_reports") && permission("view_all_vehicles")' in s
    assert 'td.textContent = String(value)' in s
    assert 'rows.appendChild(table)' in s

def test_dashboard_uses_existing_encrypted_vault_records():
    s=(ROOT/'static/offline-work.js').read_text()
    assert 'const vehicles = vaultData.vehicles || [];' in s
    assert 'renderOfflineDashboard();' in s
