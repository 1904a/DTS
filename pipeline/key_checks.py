"""Immutable, explicit post-profiling key checks against original Bronze bytes.

The caller selects column tuples; observed uniqueness does not establish a
business primary key or foreign key, and this action does not change scores,
cleaning, quarantine, source files, or the original collection report.
"""
import json
import re
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .inputs import stage_inputs
from .storage import analytical_db, file_hash, fingerprint, scan, sql_name, timestamp, write_json

MAX_KEY_COLUMNS = 8
MAX_HISTORY = 100
SCHEMA = "key-check-v1"


def _scope(report):
    collection = report.get("collection_id")
    run = report.get("run_id")
    if not isinstance(collection, str) or not re.fullmatch(r"[a-f0-9]{16}", collection):
        raise ValueError("Mã lượt nhập không hợp lệ")
    if not isinstance(run, str) or not re.fullmatch(r"[a-f0-9]{32}", run):
        raise ValueError("Mã lần chạy không hợp lệ")
    if report.get("status") not in {"SUCCESS", "PARTIAL_SUCCESS", "CACHED"}:
        raise ValueError("Chưa có hồ sơ hoàn tất để kiểm tra khóa")
    return collection, run


def _table(report, identifier, columns):
    matches = [t for t in report.get("tables", []) if t.get("id") == identifier and t.get("status") == "SUCCESS"]
    if len(matches) != 1:
        raise ValueError("Bảng không thuộc lượt nhập hoặc chưa xử lý thành công")
    table = matches[0]
    if (not isinstance(columns, list) or not 1 <= len(columns) <= MAX_KEY_COLUMNS
            or any(not isinstance(c, str) or not c for c in columns)
            or len(set(columns)) != len(columns)):
        raise ValueError("Chọn từ 1 đến 8 cột khác nhau để kiểm tra khóa")
    fields = {f["normalized_column_name"]: f for f in table["schema"]}
    if set(columns) - fields.keys():
        raise ValueError("Cột khóa không thuộc bảng")
    for col in columns:
        field = fields[col]
        # Nested objects/arrays or binary payloads are not scalar identifiers.
        kinds = str(field.get("original_dtype", "")).lower()
        staged = str(field.get("staged_dtype", "")).lower()
        if any(k in kinds or k in staged for k in ("object", "array", "list", "struct", "binary")):
            raise ValueError("Khóa chỉ hỗ trợ các cột vô hướng; không dùng object, array hoặc binary")
    return table


def _bound_path(root, report, relative, directory, digest=None):
    if not isinstance(relative, str):
        raise ValueError("Thiếu đường dẫn hồ sơ nguồn")
    path = (root / relative).resolve()
    if not path.is_relative_to(root / directory) or not path.is_file():
        raise ValueError("Không tìm thấy tệp Bronze/hồ sơ trong lượt nhập")
    manifest = [m for m in report.get("manifest", []) if m.get("path") == relative]
    if len(manifest) != 1:
        raise ValueError("Tệp không gắn duy nhất với manifest đã lưu")
    expected = manifest[0].get("sha256")
    if (not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)
            or digest is not None and digest != expected
            or path.stat().st_size != manifest[0].get("size") or file_hash(path) != expected):
        raise ValueError("Tệp đã thay đổi hoặc không khớp SHA-256 trong manifest")
    return path, expected


@contextmanager
def _staged(root, report, table, config, scratch):
    """Re-stage only the selected original component, never the cleaned Silver."""
    meta, _ = _bound_path(root, report, table["artifacts"].get("bronze_metadata"), "metadata/bronze")
    profile = json.loads(meta.read_text(encoding="utf-8"))
    names = [x["normalized_column_name"] for x in profile["schema"]]
    if (profile.get("run_id") != report["run_id"] or profile.get("table_name") != table["name"]
            or profile.get("dataset_id") != table["dataset_id"]
            or names != [x["normalized_column_name"] for x in table["schema"]]
            or profile.get("row_count") != table["bronze_rows"]):
        raise ValueError("Hồ sơ Bronze không khớp bảng đã chọn")
    file = profile["file"]
    component = file.get("component_path")
    source, digest = _bound_path(root, report, component or file.get("bronze_path"), "data/bronze",
                                 file.get("component_file_hash") if component else file.get("file_hash"))
    if component and not file.get("component_file_hash"):
        raise ValueError("Thiếu SHA-256 của tệp thành phần")
    found = None
    # For workbooks there may be multiple sheets. Match the exact saved name;
    # don't silently choose another sheet or combine tables.
    for staged in stage_inputs(source, file["table_origin"], scratch, config):
        if staged.name == table["name"] and staged.options.get("sheet") == file.get("sheet"):
            found = staged
            break
    if found is None or [x["normalized_column_name"] for x in found.columns] != names:
        raise ValueError("Không đọc lại được đúng schema Bronze đã lưu")
    with closing(analytical_db(scratch, config["limits"])) as db:
        rows = db.execute(f"SELECT count(*) FROM {scan(found.stage)}").fetchone()[0]
        if rows != table["bronze_rows"]:
            raise ValueError("Số dòng đọc lại không khớp hồ sơ Bronze")
    # Detect ordinary replacement between digest validation and staging.
    if file_hash(source) != digest:
        raise ValueError("Tệp Bronze thay đổi trong khi kiểm tra")
    yield found.stage, digest, rows


def _missing(columns, alias=""):
    expressions = [alias + sql_name(c) for c in columns]
    return " OR ".join(f"({c} IS NULL OR regexp_replace(try_cast({c} AS VARCHAR), '^\\s+|\\s+$', '', 'g')='')"
                       for c in expressions)


def primary_counts(db, path, columns, rows):
    """Count complete tuples by actual columns, without concatenating values."""
    keys = ", ".join(map(sql_name, columns))
    groups = (f"SELECT count(*) n FROM {scan(path)} WHERE NOT ({_missing(columns)}) GROUP BY {keys}")
    complete, distinct, duplicates, duplicate_groups = db.execute(
        f"SELECT coalesce(sum(n),0),count(*),coalesce(sum(n) FILTER (n>1),0),"
        f"count(*) FILTER (n>1) FROM ({groups})"
    ).fetchone()
    return dict(rows=rows, missing_rows=rows-complete, duplicate_rows=duplicates,
                duplicate_groups=duplicate_groups, distinct_complete_keys=distinct,
                passed_rows=complete-duplicates)


def foreign_counts(db, source, target, columns, target_columns, rows, target_rows):
    """Exact tuple inclusion for complete source rows against a valid target key."""
    target_key = primary_counts(db, target, target_columns, target_rows)
    equal = " AND ".join(
        f"CAST(s.{sql_name(a)} AS VARCHAR)=CAST(t.{sql_name(b)} AS VARCHAR)"
        for a, b in zip(columns, target_columns, strict=True)
    )
    total, orphan = db.execute(
        f"SELECT count(*),count(*) FILTER (NOT EXISTS (SELECT 1 FROM {scan(target)} t "
        f"WHERE NOT ({_missing(target_columns,'t.')}) AND {equal})) "
        f"FROM {scan(source)} s WHERE NOT ({_missing(columns,'s.')})"
    ).fetchone()
    valid_target = bool(target_rows and not target_key["missing_rows"] and not target_key["duplicate_rows"])
    status = "fail" if not valid_target or orphan else "insufficient" if not total or total != rows else "pass"
    return dict(rows=rows, missing_rows=rows-total, matched_complete_rows=total-orphan,
                orphan_rows=orphan, target_key=target_key, status=status)


def verify(root, report, payload, config):
    collection, run = _scope(report)
    if (not isinstance(payload, dict) or payload.get("run_id") != run
            or set(payload) - {"run_id", "table_id", "columns", "target_table_id", "target_columns"}):
        raise ValueError("Yêu cầu kiểm tra khóa không khớp lần chạy")
    if report.get("configuration_fingerprint") != fingerprint(config):
        raise ValueError("Cấu hình đọc dữ liệu đã thay đổi; nhập lại dữ liệu trước khi kiểm tra khóa")
    columns = payload.get("columns")
    table = _table(report, payload.get("table_id"), columns)
    foreign = "target_table_id" in payload or "target_columns" in payload
    target_columns = payload.get("target_columns") if foreign else None
    target = _table(report, payload.get("target_table_id"), target_columns) if foreign else None
    if foreign and len(columns) != len(target_columns):
        raise ValueError("Khóa tham chiếu phải có cùng số cột và thứ tự tương ứng")
    root = Path(root).resolve()
    with TemporaryDirectory(prefix="key-check-", dir=root / "data/temporary") as directory:
        temp = Path(directory)
        first = temp/"source"; first.mkdir()
        with _staged(root, report, table, config, first) as (source, digest, rows):
            with closing(analytical_db(temp, config["limits"])) as db:
                if foreign:
                    second = temp/"target"; second.mkdir()
                    with _staged(root, report, target, config, second) as (target_path, target_digest, target_rows):
                        result = foreign_counts(db, source, target_path, columns, target_columns, rows, target_rows)
                    result.update(target_table_id=target["id"], target_table_name=target["name"],
                                  target_columns=target_columns, target_snapshot_sha256=target_digest)
                    interpretation = ("Chỉ đo quan hệ theo bộ cột đã chọn trong Bronze: đối chiếu từng thành phần theo "
                                      "biểu diễn văn bản, dòng thiếu thành phần chưa được xác nhận. "
                                      "Không xác nhận quan hệ nghiệp vụ hoặc thay đổi điểm số.")
                else:
                    result = primary_counts(db, source, columns, rows)
                    result["status"] = ("insufficient" if not rows else
                                        "fail" if result["missing_rows"] or result["duplicate_rows"] else "pass")
                    interpretation = ("Các cột do người dùng chọn; đo toàn bộ dòng Bronze. Dòng thiếu nếu có thành "
                                      "phần null/trống, dòng trùng đếm mọi dòng trong nhóm khóa đầy đủ bị lặp. "
                                      "Kết quả không xác nhận khóa nghiệp vụ và không thay đổi điểm số.")
    result.update(schema=SCHEMA, kind="foreign" if foreign else "primary",
                  check_id=uuid.uuid4().hex, collection_id=collection, run_id=run,
                  table_id=table["id"], table_name=table["name"], columns=columns, layer="bronze",
                  verified_at=timestamp(), snapshot_sha256=digest, interpretation=interpretation)
    if not foreign:
        # Table name is stable for re-import of the same input (IDs can change
        # when upload order changes). Do not activate this declaration here.
        result["config_rule"] = dict(rule_id="confirmed_key", enabled=True, condition="primary_key",
                                     action="FLAG", severity="ERROR",
                                     parameters={"tables": {table["name"]: columns}})
        result["config_note"] = (
            "Chỉ khi thực sự xác nhận đây là khóa nghiệp vụ: gộp mục parameters.tables này vào "
            "rule confirmed_key trong configs/validation_rules.yaml, giữ các khóa đang cấu hình khác. "
            "Dùng đúng tên tệp/bảng khi nhập lại để chạy quy tắc trong lượt mới. Kết quả cũ không đổi; "
            "không tự sửa tệp cấu hình hoặc xác nhận khóa từ phép đo này.")
    write_json(root/"reports/key_checks"/collection/(result["check_id"]+".json"), result)
    return result


def history(root, report):
    collection, run = _scope(report)
    folder = Path(root).resolve()/"reports/key_checks"/collection
    if not folder.is_dir():
        return []
    paths = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)[:MAX_HISTORY]
    checks = []
    for path in paths:
        item = json.loads(path.read_text(encoding="utf-8"))
        if (item.get("schema") == SCHEMA and item.get("collection_id") == collection
                and item.get("run_id") == run and path.stem == item.get("check_id")):
            checks.append(item)
    return checks
