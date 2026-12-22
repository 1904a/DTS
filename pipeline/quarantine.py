"""Split Silver and Quarantine and verify the entire input row-ID set."""

import shutil

from .inputs import ROW_ID
from .storage import copy_result, scan, sql_name, sql_string, timestamp


def split(db, table, events, silver, quarantine, dataset_id, run_id):
    row = sql_name(ROW_ID)
    bronze, transformed = scan(table["bronze"]), scan(table["transformed"])
    dropped = (
        f"SELECT source_row_id, list(DISTINCT rule_id ORDER BY rule_id) rules, "
        f"list(DISTINCT error_type ORDER BY error_type) reasons, "
        f"list(DISTINCT severity ORDER BY severity) severities "
        f"FROM {events} WHERE action_taken='QUARANTINE' AND phase IN ('cleaning','transformed') "
        f"GROUP BY source_row_id"
    )
    has_dropped = db.execute(f"SELECT EXISTS ({dropped})").fetchall()[0][0]
    if has_dropped:
        copy_result(db, f"SELECT t.* FROM {transformed} t ANTI JOIN ({dropped}) q ON t.{row}=q.source_row_id", silver)
    else:
        silver.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(table["transformed"], silver)
    # Package original columns as a struct so metadata keys cannot collide with user-authored headers.
    cols = table["profile"]["column_names"]
    original = ", ".join(f"{sql_name(col)} := b.{sql_name(col)}" for col in cols)
    copy_result(
        db, f"SELECT b.{row}, struct_pack({original}) original_record, q.rules, q.reasons, q.severities, "
        f"{sql_string(timestamp())} processed_at, {sql_string(dataset_id)} dataset_id, "
        f"{sql_string(run_id)} run_id FROM {bronze} b JOIN ({dropped}) q ON b.{row}=q.source_row_id",
        quarantine,
    )
    output = f"(SELECT {row} FROM {scan(silver)} UNION ALL SELECT {row} FROM {scan(quarantine)})"
    total, unique = db.execute(f"SELECT count(*), count(DISTINCT {row}) FROM {output}").fetchall()[0]
    difference = db.execute(
        f"SELECT count(*) FROM ((SELECT {row} FROM {bronze} EXCEPT SELECT {row} FROM {output}) UNION ALL "
        f"(SELECT {row} FROM {output} EXCEPT SELECT {row} FROM {bronze}))"
    ).fetchall()[0][0]
    if total != table["profile"]["row_count"] or unique != total or difference:
        raise RuntimeError("Bronze row identities do not match Silver and Quarantine")
    return db.execute(f"SELECT count(*) FROM {scan(quarantine)}").fetchall()[0][0]

