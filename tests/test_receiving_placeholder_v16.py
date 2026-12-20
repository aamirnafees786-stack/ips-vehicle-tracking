"""V16: receiving sync insert placeholder/parameter alignment.

Aamir's valet receiving (plate 84948, ticket 1015113368) failed sync with
"the query has 33 placeholders but 24 parameters were passed": the offline
sync INSERT INTO vehicles listed 33 columns/placeholders but the parameter
tuple stopped at payment_status, dropping the 9 parsed fields after it
(guest contact, vehicle model, mulkiya, key status, vehicle issue).

The AST audit below checks every literal-SQL execute() call in
app_postgres.py: placeholder count must equal parameter tuple length, so
this whole class of bug fails tests instead of failing on a phone.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
HTML = (ROOT / "static" / "offline-work-v2.html").read_text(encoding="utf-8")
SW = (ROOT / "static" / "service-worker.js").read_text(encoding="utf-8")


def _literal_execute_calls():
    tree = ast.parse(APP)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("execute", "executemany")):
            continue
        if len(node.args) < 2:
            continue
        sql, params = node.args[0], node.args[1]
        if not (isinstance(sql, ast.Constant) and isinstance(sql.value, str)):
            continue
        if not isinstance(params, ast.Tuple):
            continue
        if any(isinstance(e, ast.Starred) for e in params.elts):
            continue
        yield node.lineno, sql.value, params


def test_every_literal_sql_placeholder_count_matches_params():
    checked = 0
    mismatches = []
    for lineno, sql, params in _literal_execute_calls():
        checked += 1
        if sql.count("?") != len(params.elts):
            mismatches.append(
                f"line {lineno}: {sql.count('?')} placeholders vs "
                f"{len(params.elts)} params :: {sql.strip().splitlines()[0]}"
            )
    assert checked > 200  # audit really covered the file
    assert mismatches == []


def test_receiving_sync_insert_passes_all_33_fields():
    receiving = [
        (lineno, sql, params)
        for lineno, sql, params in _literal_execute_calls()
        if "INSERT INTO vehicles" in sql and "RETURNING id" in sql
    ]
    assert len(receiving) == 1
    _, sql, params = receiving[0]
    assert sql.count("?") == 33
    assert len(params.elts) == 33
    names = [e.id for e in params.elts if isinstance(e, ast.Name)]
    for field in ("guest_contact_country", "guest_contact_country_code",
                  "guest_contact_number", "vehicle_model", "mulkiya_number",
                  "mulkiya_expiry_date", "key_status", "vehicle_issue",
                  "vehicle_issue_details"):
        assert field in names, field
    # Column order and parameter order agree at the tail.
    assert names[-9:] == [
        "guest_contact_country", "guest_contact_country_code",
        "guest_contact_number", "vehicle_model", "mulkiya_number",
        "mulkiya_expiry_date", "key_status", "vehicle_issue",
        "vehicle_issue_details",
    ]


def test_v16_cache_version():
    assert "20261219-same-look-v20" in HTML
    assert "20261219-same-look-v20" in SW
    assert "same-look-v15" not in HTML
    assert "same-look-v15" not in SW
