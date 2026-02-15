from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ENGINE_PATH = Path(__file__).resolve().parents[2] / "src" / "py" / "engine.py"
spec = importlib.util.spec_from_file_location("puck_engine", ENGINE_PATH)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


def setup_engine(rows):
    engine = mod.PuckEngine()
    engine.load_json(json.dumps(rows))
    return engine


def test_schema_includes_nested_paths():
    engine = setup_engine(
        [{"user": {"id": 1, "region": "na"}, "amount": 10.5, "tags": [1, 2]}, {"user": {"id": 2, "region": "eu"}, "amount": 12.5, "tags": [3]}]
    )
    schema = engine.infer_schema()
    child_paths = {node["path"] for node in schema["children"]}
    assert "user" in child_paths
    user_node = next(node for node in schema["children"] if node["path"] == "user")
    nested = {node["path"] for node in user_node["children"]}
    assert "user.id" in nested
    assert "user.region" in nested


def test_group_by_and_aggregate():
    engine = setup_engine(
        [
            {"user": {"region": "na"}, "amount": 10},
            {"user": {"region": "na"}, "amount": 30},
            {"user": {"region": "eu"}, "amount": 20},
        ]
    )
    q = "SELECT json_get('user.region') AS region, AVG(amount) AS avg_amount FROM data GROUP BY json_get('user.region') ORDER BY region ASC"
    out = engine.execute_sql(q)
    rows = engine.fetch_chunk(out["handle"], 0, 10)["rows"]
    assert rows == [
        {"region": "eu", "avg_amount": 20.0},
        {"region": "na", "avg_amount": 20.0},
    ]


def test_where_sort_limit_and_export():
    engine = setup_engine(
        [
            {"id": 1, "amount": 15, "tags": [3, 7]},
            {"id": 2, "amount": 9, "tags": [1, 2]},
            {"id": 3, "amount": 25, "tags": [2, 4]},
        ]
    )
    out = engine.execute_sql("SELECT id, amount FROM data WHERE amount > 10 ORDER BY amount DESC LIMIT 1")
    rows = engine.fetch_chunk(out["handle"], 0, 5)["rows"]
    assert rows == [{"id": 3, "amount": 25}]

    csv = engine.export_csv(out["handle"])
    assert "id,amount" in csv
    assert "3,25" in csv


def test_array_get_and_is_null():
    engine = setup_engine(
        [
            {"id": 1, "tags": [4, 5], "meta": None},
            {"id": 2, "tags": [], "meta": {"a": 1}},
        ]
    )
    out = engine.execute_sql(
        "SELECT id, array_get('tags', 0) AS first_tag, is_null(meta) AS meta_null FROM data ORDER BY id ASC"
    )
    rows = engine.fetch_chunk(out["handle"], 0, 5)["rows"]
    assert rows == [
        {"id": 1, "first_tag": 4, "meta_null": True},
        {"id": 2, "first_tag": None, "meta_null": False},
    ]
