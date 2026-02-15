from __future__ import annotations

import csv
import io
import json
import math
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass
class Condition:
    left: str
    op: str
    right: Any


@dataclass
class SelectExpr:
    expr: str
    alias: str
    agg: Optional[str] = None
    agg_arg: Optional[str] = None


@dataclass
class ParsedQuery:
    select: List[SelectExpr]
    where: List[Condition]
    group_by: List[str]
    order_by: List[Tuple[str, str]]
    limit: Optional[int]


def _split_top_level_csv(text: str) -> List[str]:
    parts: List[str] = []
    depth = 0
    start = 0
    in_quote = False
    quote_char = ""
    for idx, ch in enumerate(text):
        if in_quote:
            if ch == quote_char and (idx == 0 or text[idx - 1] != "\\"):
                in_quote = False
            continue
        if ch in ("'", '"'):
            in_quote = True
            quote_char = ch
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif ch == "," and depth == 0:
            parts.append(text[start:idx].strip())
            start = idx + 1
    parts.append(text[start:].strip())
    return [p for p in parts if p]


def _split_top_level_and(text: str) -> List[str]:
    pieces: List[str] = []
    depth = 0
    in_quote = False
    quote_char = ""
    token_start = 0
    i = 0
    lower = text.lower()
    while i < len(text):
        ch = text[i]
        if in_quote:
            if ch == quote_char and text[i - 1] != "\\":
                in_quote = False
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = True
            quote_char = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif depth == 0 and lower.startswith(" and ", i):
            pieces.append(text[token_start:i].strip())
            i += 5
            token_start = i
            continue
        i += 1
    pieces.append(text[token_start:].strip())
    return [p for p in pieces if p]


def _split_alias(text: str) -> Tuple[str, str]:
    m = re.match(r"(?is)^(.*?)(?:\s+as\s+|\s+)([A-Za-z_][A-Za-z0-9_]*)$", text.strip())
    if not m:
        expr = text.strip()
        return expr, expr
    expr, alias = m.group(1).strip(), m.group(2).strip()
    if expr.endswith(")"):
        return expr, alias
    if re.search(r"\s", expr):
        return text.strip(), text.strip()
    return expr, alias


def _infer_type(values: Iterable[Any]) -> str:
    seen = set()
    for v in values:
        if v is None:
            continue
        if isinstance(v, bool):
            seen.add("boolean")
        elif isinstance(v, int) and not isinstance(v, bool):
            seen.add("integer")
        elif isinstance(v, float):
            seen.add("number")
        elif isinstance(v, str):
            seen.add("string")
        elif isinstance(v, list):
            seen.add("array")
        elif isinstance(v, dict):
            seen.add("object")
        else:
            seen.add("unknown")
    if not seen:
        return "null"
    if seen == {"integer"}:
        return "integer"
    if seen <= {"integer", "number"}:
        return "number"
    if len(seen) == 1:
        return next(iter(seen))
    return "mixed"


def _path_get(value: Any, path: str) -> Any:
    if path == "*":
        return value
    current = value
    for token in path.split("."):
        if token == "":
            continue
        if isinstance(current, dict):
            current = current.get(token)
        elif isinstance(current, list) and token.isdigit():
            idx = int(token)
            current = current[idx] if 0 <= idx < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def _flatten_paths(value: Any, prefix: str = "") -> List[Tuple[str, Any]]:
    out: List[Tuple[str, Any]] = []
    if isinstance(value, dict):
        if prefix:
            out.append((prefix, value))
        for key, val in value.items():
            next_prefix = f"{prefix}.{key}" if prefix else str(key)
            out.extend(_flatten_paths(val, next_prefix))
        return out
    out.append((prefix, value))
    return out


def _parse_literal(raw: str) -> Any:
    text = raw.strip()
    lower = text.lower()
    if lower == "null":
        return None
    if lower == "true":
        return True
    if lower == "false":
        return False
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("\\'", "'")
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('\\"', '"')
    if re.match(r"^-?\d+$", text):
        return int(text)
    if re.match(r"^-?\d+\.\d+$", text):
        return float(text)
    return text


def _is_aggregate(expr: str) -> Tuple[Optional[str], Optional[str]]:
    m = re.match(r"(?is)^(count|sum|avg|min|max)\((.*)\)$", expr.strip())
    if not m:
        return None, None
    return m.group(1).lower(), m.group(2).strip()


def _parse_condition(piece: str) -> Condition:
    for op in [">=", "<=", "!=", "=", ">", "<"]:
        idx = piece.find(op)
        if idx != -1:
            left = piece[:idx].strip()
            right = piece[idx + len(op):].strip()
            return Condition(left=left, op=op, right=_parse_literal(right))
    is_null = re.match(r"(?is)^is_null\((.*)\)$", piece.strip())
    if is_null:
        return Condition(left=is_null.group(1).strip(), op="is_null", right=None)
    raise ValueError(f"Unsupported WHERE condition: {piece}")


def parse_sql(sql: str) -> ParsedQuery:
    text = sql.strip().rstrip(";")
    pattern = re.compile(
        r"(?is)^select\s+(?P<select>.*?)\s+from\s+data(?:\s+where\s+(?P<where>.*?))?(?:\s+group\s+by\s+(?P<group>.*?))?(?:\s+order\s+by\s+(?P<order>.*?))?(?:\s+limit\s+(?P<limit>\d+))?$"
    )
    m = pattern.match(text)
    if not m:
        raise ValueError("Unsupported SQL. Expected SELECT ... FROM data ...")

    select_raw = _split_top_level_csv(m.group("select"))
    select: List[SelectExpr] = []
    for item in select_raw:
        expr, alias = _split_alias(item)
        agg, agg_arg = _is_aggregate(expr)
        select.append(SelectExpr(expr=expr, alias=alias, agg=agg, agg_arg=agg_arg))

    where: List[Condition] = []
    if m.group("where"):
        where = [_parse_condition(p) for p in _split_top_level_and(m.group("where"))]

    group_by = _split_top_level_csv(m.group("group")) if m.group("group") else []

    order_by: List[Tuple[str, str]] = []
    if m.group("order"):
        for part in _split_top_level_csv(m.group("order")):
            om = re.match(r"(?is)^(.*?)(?:\s+(asc|desc))?$", part.strip())
            assert om is not None
            order_by.append((om.group(1).strip(), (om.group(2) or "asc").lower()))

    limit = int(m.group("limit")) if m.group("limit") else None
    return ParsedQuery(select=select, where=where, group_by=group_by, order_by=order_by, limit=limit)


class PuckEngine:
    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []
        self.schema_tree: Dict[str, Any] = {"path": "root", "kind": "null", "nullable": True, "children": []}
        self.columns: Dict[str, Dict[str, Any]] = {}
        self.results: Dict[str, List[Dict[str, Any]]] = {}

    def load_json(self, source: str | bytes) -> Dict[str, Any]:
        payload = source.decode("utf-8") if isinstance(source, bytes) else source
        parsed = json.loads(payload)
        if isinstance(parsed, list):
            rows = parsed
        elif isinstance(parsed, dict):
            rows = [parsed]
        else:
            raise ValueError("JSON root must be array or object")
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError("Root array must contain objects")
        self.rows = rows
        self.schema_tree = self._infer_schema_tree(rows)
        self.columns = self._build_columns(rows)
        self.results.clear()
        return {
            "rows": len(rows),
            "columns": len(self.columns),
            "schema": self.schema_tree,
        }

    def infer_schema(self) -> Dict[str, Any]:
        return self.schema_tree

    def execute_sql(self, sql: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        start = time.perf_counter()
        parsed = parse_sql(sql)

        filtered = [r for r in self.rows if self._matches_where(r, parsed.where)]
        has_agg = any(s.agg for s in parsed.select)

        if parsed.group_by or has_agg:
            rows = self._execute_grouped(parsed, filtered)
        else:
            rows = self._execute_projection(parsed, filtered)

        for key, direction in reversed(parsed.order_by):
            reverse = direction == "desc"
            rows.sort(key=lambda row: row.get(key), reverse=reverse)

        if parsed.limit is not None:
            rows = rows[: parsed.limit]

        handle = str(uuid.uuid4())
        self.results[handle] = rows
        duration_ms = (time.perf_counter() - start) * 1000
        return {
            "handle": handle,
            "total_rows": len(rows),
            "columns": list(rows[0].keys()) if rows else [s.alias for s in parsed.select],
            "metrics": {
                "elapsed_ms": round(duration_ms, 3),
                "scanned_rows": len(self.rows),
                "filtered_rows": len(filtered),
            },
        }

    def fetch_chunk(self, handle: str, offset: int, size: int) -> Dict[str, Any]:
        rows = self.results.get(handle)
        if rows is None:
            raise ValueError("Unknown query handle")
        start = max(offset, 0)
        end = max(start + size, start)
        chunk = rows[start:end]
        return {
            "rows": chunk,
            "offset": start,
            "size": size,
            "done": end >= len(rows),
            "total_rows": len(rows),
        }

    def export_csv(self, handle: str) -> str:
        rows = self.results.get(handle)
        if rows is None:
            raise ValueError("Unknown query handle")
        if not rows:
            return ""
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue()

    def _infer_schema_tree(self, rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        values: Dict[str, List[Any]] = {}
        for row in rows:
            for path, value in _flatten_paths(row):
                if not path:
                    continue
                values.setdefault(path, []).append(value)

        node_map: Dict[str, Dict[str, Any]] = {
            "root": {"path": "root", "kind": "object", "nullable": False, "children": []}
        }

        for path, vals in values.items():
            kind = _infer_type(vals)
            node_map[path] = {
                "path": path,
                "kind": kind,
                "nullable": any(v is None for v in vals),
                "children": [],
            }

        for path in sorted(node_map.keys(), key=lambda p: p.count(".")):
            if path == "root":
                continue
            parent = "root" if "." not in path else path.rsplit(".", 1)[0]
            if parent in node_map:
                node_map[parent]["children"].append(node_map[path])
            else:
                node_map["root"]["children"].append(node_map[path])

        return node_map["root"]

    def _build_columns(self, rows: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        paths = set()
        for row in rows:
            for path, _ in _flatten_paths(row):
                if path:
                    paths.add(path)

        out: Dict[str, Dict[str, Any]] = {}
        for path in sorted(paths):
            data = [_path_get(row, path) for row in rows]
            dtype = _infer_type(data)
            null_bitmap = [v is None for v in data]
            vector: Dict[str, Any] = {
                "dtype": dtype,
                "data": data,
                "null_bitmap": null_bitmap,
                "encoding": None,
            }
            if dtype == "string":
                distinct = {v for v in data if isinstance(v, str)}
                if data and len(distinct) <= max(8, len(data) // 4):
                    dictionary = sorted(distinct)
                    index = {v: i for i, v in enumerate(dictionary)}
                    vector["encoding"] = {
                        "type": "dictionary",
                        "dictionary": dictionary,
                        "codes": [index.get(v) if isinstance(v, str) else None for v in data],
                    }
            out[path] = vector
        return out

    def _matches_where(self, row: Dict[str, Any], conditions: Sequence[Condition]) -> bool:
        for cond in conditions:
            left = self._eval_expr(row, cond.left)
            if cond.op == "is_null":
                if left is not None:
                    return False
                continue
            right = cond.right
            if cond.op == "=":
                if left != right:
                    return False
            elif cond.op == "!=":
                if left == right:
                    return False
            elif cond.op == ">":
                if left is None or right is None or left <= right:
                    return False
            elif cond.op == "<":
                if left is None or right is None or left >= right:
                    return False
            elif cond.op == ">=":
                if left is None or right is None or left < right:
                    return False
            elif cond.op == "<=":
                if left is None or right is None or left > right:
                    return False
            else:
                raise ValueError(f"Unsupported operator: {cond.op}")
        return True

    def _execute_projection(self, parsed: ParsedQuery, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for row in rows:
            out: Dict[str, Any] = {}
            for sel in parsed.select:
                if sel.expr == "*":
                    out.update(row)
                else:
                    out[sel.alias] = self._eval_expr(row, sel.expr)
            result.append(out)
        return result

    def _execute_grouped(self, parsed: ParsedQuery, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        grouped: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
        if parsed.group_by:
            for row in rows:
                key = tuple(self._eval_expr(row, g) for g in parsed.group_by)
                grouped.setdefault(key, []).append(row)
        else:
            grouped[()] = list(rows)

        result: List[Dict[str, Any]] = []
        for _, group_rows in grouped.items():
            out: Dict[str, Any] = {}
            for sel in parsed.select:
                if sel.agg:
                    out[sel.alias] = self._eval_agg(sel.agg, sel.agg_arg or "*", group_rows)
                else:
                    out[sel.alias] = self._eval_expr(group_rows[0], sel.expr) if group_rows else None
            result.append(out)
        return result

    def _eval_agg(self, agg: str, arg: str, rows: Sequence[Dict[str, Any]]) -> Any:
        if agg == "count" and arg.strip() == "*":
            return len(rows)
        values = [self._eval_expr(row, arg) for row in rows]
        non_null = [v for v in values if v is not None]
        if agg == "count":
            return len(non_null)
        if agg == "sum":
            return sum(non_null) if non_null else 0
        if agg == "avg":
            return (sum(non_null) / len(non_null)) if non_null else None
        if agg == "min":
            return min(non_null) if non_null else None
        if agg == "max":
            return max(non_null) if non_null else None
        raise ValueError(f"Unsupported aggregate: {agg}")

    def _eval_expr(self, row: Dict[str, Any], expr: str) -> Any:
        text = expr.strip()
        if text == "*":
            return row
        literal = _parse_literal(text)
        if literal is not text:
            return literal

        cast_m = re.match(r"(?is)^cast\((.*)\s+as\s+(string|number|integer|boolean)\)$", text)
        if cast_m:
            value = self._eval_expr(row, cast_m.group(1).strip())
            target = cast_m.group(2).lower()
            if value is None:
                return None
            if target == "string":
                return str(value)
            if target == "number":
                return float(value)
            if target == "integer":
                return int(value)
            if target == "boolean":
                return bool(value)

        is_null_m = re.match(r"(?is)^is_null\((.*)\)$", text)
        if is_null_m:
            return self._eval_expr(row, is_null_m.group(1).strip()) is None

        fn_m = re.match(r"(?is)^([A-Za-z_][A-Za-z0-9_]*)\((.*)\)$", text)
        if fn_m:
            name = fn_m.group(1).lower()
            args = _split_top_level_csv(fn_m.group(2))
            if name == "json_get":
                if len(args) != 1:
                    raise ValueError("json_get expects one path arg")
                path = _parse_literal(args[0])
                if not isinstance(path, str):
                    raise ValueError("json_get path must be string")
                return _path_get(row, path)
            if name == "array_get":
                if len(args) != 2:
                    raise ValueError("array_get expects path and index")
                path = _parse_literal(args[0])
                idx = self._eval_expr(row, args[1])
                arr = _path_get(row, path if isinstance(path, str) else str(path))
                if not isinstance(arr, list):
                    return None
                if isinstance(idx, (int, float)) and not isinstance(idx, bool):
                    i = int(idx)
                    return arr[i] if 0 <= i < len(arr) else None
                return None

        return _path_get(row, text)


ENGINE = PuckEngine()


def api_load_json(source: str) -> str:
    return json.dumps(ENGINE.load_json(source))


def api_infer_schema() -> str:
    return json.dumps(ENGINE.infer_schema())


def api_execute_sql(sql: str, options: Optional[Dict[str, Any]] = None) -> str:
    return json.dumps(ENGINE.execute_sql(sql, options))


def api_fetch_chunk(handle: str, offset: int, size: int) -> str:
    return json.dumps(ENGINE.fetch_chunk(handle, offset, size))


def api_export_csv(handle: str) -> str:
    return ENGINE.export_csv(handle)
