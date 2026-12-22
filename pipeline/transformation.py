"""Build comparable summaries for Bronze and Silver."""

from .profiling import metric

INDICATORS = (
    "missing_count", "missing_ratio", "duplicate_row_count", "duplicate_row_ratio", "invalid_count", "invalid_ratio",
    "outlier_count", "outlier_ratio", "inconsistent_type_count", "schema_violation_count",
    "primary_key_violation_count", "foreign_key_violation_count",
)


def compare(bronze, silver):
    values = {}
    for label, profile in [("bronze", bronze), ("silver", silver)]:
        values[label] = {"row_count": metric(profile["row_count"]), "column_count": metric(profile["column_count"]),
                         **{key: profile["quality"][key] for key in INDICATORS},
                         "file_size": metric(profile["file"]["file_size"])}
    return values


def differences(metrics, changed_cells, changed_rows, quarantined):
    result = {}
    bronze, silver = metrics["bronze"], metrics["silver"]
    for name in bronze:
        before, after = bronze[name], silver[name]
        method = ("Filesystem byte count per input component or output Parquet" if name == "file_size" else
                  "Exact flag counts from Bronze-fitted outlier thresholds" if name.startswith("outlier") else
                  "Same quality definition on each layer")
        result[name] = measure_difference(before, after, method)
    for key, value in (("modified_cells", changed_cells), ("modified_rows", changed_rows),
                       ("quarantined_rows", quarantined)):
        result[key] = measure_difference(metric(0), metric(value), "Distinct IDs in rules and lineage events")
    before_count, after_count = bronze["row_count"]["value"], silver["row_count"]["value"]
    result["data_retention_rate"] = measure_difference(metric(1.0 if before_count else None),
                                                        metric(after_count / before_count if before_count else None),
                                                        "Silver rows divided by Bronze rows")
    return result


def measure_difference(before, after, method):
    earlier, later = before["value"], after["value"]
    absolute = later - earlier if earlier is not None and later is not None else None
    return {"bronze": earlier, "silver": later, "absolute_difference": absolute,
            "relative_difference": absolute / earlier if absolute is not None and earlier else None,
            "measurement_method": method, "bronze_status": before["status"], "silver_status": after["status"]}

