"""Patch 25 tests ensuring the route inventory matches the cumulative source."""
from pathlib import Path
import ast
import csv

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_postgres.py").read_text(encoding="utf-8")
CSV_PATH = ROOT / "ROUTE_PERMISSION_DATA_MAP.csv"


def actual_routes():
    found = set()
    tree = ast.parse(APP)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "route"):
                continue
            route = ast.literal_eval(dec.args[0])
            kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in dec.keywords}
            methods = ",".join(kwargs.get("methods", ["GET"]))
            found.add((route, methods, node.name))
    return found


def inventory_routes():
    with CSV_PATH.open(newline="", encoding="utf-8") as handle:
        return {
            (row["route"], row["methods"].replace(", ", ","), row["handler"])
            for row in csv.DictReader(handle)
        }


def function_source(name):
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(APP, node)


def test_route_inventory_covers_every_route_decorator_without_stale_or_duplicate_rows():
    assert len(actual_routes()) == 88
    assert inventory_routes() == actual_routes()


def test_offline_archives_endpoint_requires_login_and_separate_archive_permissions():
    block = function_source("offline_archives_api")
    assert block.index('if not session.get("user")') < block.index("con = database()")
    assert 'has_permission("archive_vehicle_records")' in block
    assert 'has_permission("archive_payments")' in block
    assert 'session.get("role") != "Valet Staff"' in block
    assert '"Archive access denied"' in block
    assert 'response.headers["Cache-Control"] = "no-store, private"' in block


def test_offline_v2_page_requires_authenticated_session_and_no_store_cache():
    block = function_source("offline_workspace_v2_page")
    assert 'if not session.get("user")' in block
    assert '"offline-work-v2.html"' in block
    assert 'response.headers["Cache-Control"] = "no-store, private"' in block


def test_route_map_documents_84_routes_and_both_newly_added_v2_routes():
    md = (ROOT / "ROUTE_PERMISSION_DATA_MAP.md").read_text(encoding="utf-8")
    assert "88 route decorators" in md
    assert "`/offline-work-v2`" in md
    assert "`/api/offline-archives`" in md
