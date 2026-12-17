from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
JS=(ROOT/'static/offline-work-v2.js').read_text()
HTML=(ROOT/'static/offline-work-v2.html').read_text()

def test_daily_and_monthly_report_exports_are_separate_and_permission_gated():
    assert 'exportOfflineReportCsv("daily")' in JS
    assert 'exportOfflineReportCsv("monthly")' in JS
    assert 'if(!permission("view_reports") || !permission("view_all_vehicles"))' in JS
    assert 'exportOfflineMonthlyReportButton' in HTML

def test_csv_export_includes_online_report_fields_and_formula_injection_protection():
    assert 'Vehicle Collected By' in JS and 'Actual Delivered By' in JS
    assert 'function csvSafeCell(value)' in JS
    assert "[=+@-]" in JS
    assert 'text.replace(/"/g' in JS

def test_monthly_export_includes_received_or_delivered_during_selected_month():
    block=JS.split('function reportRowsForPeriod',1)[1].split('function reportMetrics',1)[0]
    assert 'received_time' in block and 'delivery_time' in block
    assert '===month' in block

def test_print_report_is_snapshot_labelled_and_escapes_source_values():
    assert 'function printOfflineReport()' in JS
    assert 'function escapeReportHtml(value)' in JS
    assert 'This report may be stale and is not a live server report.' in JS
    assert 'Save as PDF' in JS

def test_pdf_print_action_is_permission_gated_and_wired():
    assert 'printOfflineReportButton' in HTML
    assert 'addEventListener("click",printOfflineReport)' in JS
    assert 'window.open("","_blank")' in JS
