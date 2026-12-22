"""Write row-level rule events without embedding source cell values."""

import polars as pl

from .inputs import ROW_ID
from .storage import copy_result, scan, sql_string, timestamp

EVENT_SCHEMA = {
    "dataset_id": pl.String, "run_id": pl.String, "table_name": pl.String,
    "source_row_id": pl.UInt64, "column_name": pl.String, "rule_id": pl.String,
    "rule_version": pl.String, "error_type": pl.String, "severity": pl.String,
    "original_ref": pl.String, "transformed_ref": pl.String, "action_taken": pl.String,
    "timestamp": pl.String, "phase": pl.String, "duplicate_group": pl.UInt64,
}


class Events:
    def __init__(self, db, directory, dataset_id, run_id, table_id, table_name):
        self.db = db
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.dataset_id = dataset_id
        self.run_id = run_id
        self.table_id = table_id
        self.table_name = table_name
        self.files = []

    def emit(self, frame, predicate, rule, phase, column=None, *, action=None, kind=None):
        row = pl.col(ROW_ID).cast(pl.UInt64)
        ref = pl.concat_str([pl.lit(f"{self.table_id}/"), row, pl.lit(f"/{column or ''}")])
        action = action or rule["action"]
        fields = {
            "dataset_id": pl.lit(self.dataset_id), "run_id": pl.lit(self.run_id),
            "table_name": pl.lit(self.table_name), "source_row_id": row,
            "column_name": pl.lit(column, dtype=pl.String), "rule_id": pl.lit(rule["rule_id"]),
            "rule_version": pl.lit(str(rule.get("version", "1"))),
            "error_type": pl.lit(kind or rule["condition"]), "severity": pl.lit(rule["severity"]),
            "original_ref": pl.concat_str([pl.lit("bronze/"), ref]),
            "transformed_ref": pl.concat_str([pl.lit("silver/"), ref]),
            "action_taken": pl.lit(action), "timestamp": pl.lit(timestamp()),
            "phase": pl.lit(phase), "duplicate_group": pl.lit(None, dtype=pl.UInt64),
        }
        target = self.directory / f"{len(self.files):06d}.parquet"
        frame.filter(predicate.fill_null(False)).select(
            [expr.alias(name) for name, expr in fields.items()]
        ).sink_parquet(target, engine="streaming")
        self.files.append(target)

    def emit_sql(self, query, rule, phase, column=None, *, kind=None):
        def literal(value):
            return sql_string(value) if value is not None else "NULL::VARCHAR"
        cref = column or ""
        prefix = self.table_id + "/"
        target = self.directory / f"{len(self.files):06d}.parquet"
        values = [
            literal(self.dataset_id), literal(self.run_id), literal(self.table_name), "id::UBIGINT",
            literal(column), literal(rule["rule_id"]), literal(str(rule.get("version", "1"))),
            literal(kind or rule["condition"]), literal(rule["severity"]),
            f"{literal('bronze/' + prefix)} || id || {literal('/' + cref)}",
            f"{literal('silver/' + prefix)} || id || {literal('/' + cref)}",
            literal(rule["action"]), literal(timestamp()), literal(phase), "group_id::UBIGINT",
        ]
        columns = ", ".join(f"{value} AS {name}" for name, value in zip(EVENT_SCHEMA, values, strict=True))
        copy_result(self.db, f"SELECT {columns} FROM ({query})", target)
        self.files.append(target)

    def finish(self):
        if not self.files:
            target = self.directory / "empty.parquet"
            pl.DataFrame(schema=EVENT_SCHEMA).write_parquet(target)
        return scan(self.directory / "*.parquet")

