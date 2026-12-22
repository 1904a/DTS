"""Export a DTS3 metadata declaration for one existing DTS8 table profile."""

import argparse
import json
import re
import sys
from pathlib import Path


TYPE_NAMES = {
    "string": "string", "integer": "integer", "float": "number", "decimal": "number",
    "boolean": "boolean", "date": "date", "datetime": "datetime", "time": "time",
    "struct": "object", "list": "array", "array": "array",
}


def exact_count(metric, limit):
    if metric.get("status") != "exact":
        return None
    value = metric.get("value")
    return value if type(value) is int and 0 <= value <= limit else None


def dtype(value):
    if not isinstance(value, str):
        return None
    name = value.split("(", 1)[0].casefold()
    if re.fullmatch(r"u?int(8|16|32|64|128)", name):
        return "integer"
    if name in {"float32", "float64"}:
        return "number"
    return TYPE_NAMES.get(name)


def file_metadata(profile, layer):
    source = profile["file"]
    file_format = source.get("file_format")
    component = source.get("component_path")
    path = component or source.get("bronze_path", "")
    if file_format == "excel":
        suffix = Path(path).suffix.casefold()
        if suffix in {".xls", ".xlsx", ".xlsm", ".xlsb"}:
            file_format = suffix[1:]
    sha = source.get("component_file_hash") if component else source.get("file_hash")
    # A container hash describes the archive, not its staged table.
    if layer == "bronze" and not component and Path(path).suffix.casefold() == ".zip":
        sha = None
    result = {"file_format": file_format, "file_size_bytes": source.get("file_size"),
              "encoding": source.get("encoding")}
    if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        result["sha256"] = sha.lower()
    return {key: value for key, value in result.items() if value is not None}


def map_profile(profile, layer):
    """Use only table-level information recorded for the requested layer."""
    if layer not in {"bronze", "silver"}:
        raise ValueError("Expected the Bronze or Silver layer.")
    rows, width = profile["row_count"], profile["column_count"]
    fields = profile["schema"]
    if (type(rows) is not int or rows < 0 or type(width) is not int or
            width != len(fields) or width != len(profile["column_names"])):
        raise ValueError("The table shape and schema in the DTS8 profile disagree.")
    if [field["normalized_column_name"] for field in fields] != profile["column_names"]:
        raise ValueError("The DTS8 profile does not preserve the physical column order.")

    quality = profile["quality"]
    dataset = {"row_count": rows, "column_count": width, "count_scope": "full_dataset"}
    nulls = exact_count(quality.get("null_count", {}), rows * width)
    empties = exact_count(quality.get("empty_string_count", {}), rows * width)
    if nulls is not None:
        dataset["null_count"] = nulls
    if nulls is not None and empties is not None and nulls + empties <= rows * width:
        dataset["missing_values"] = nulls + empties
    for source, target in [("duplicate_row_count", "duplicate_row_count"), ("distinct_count", "unique_row_count")]:
        value = exact_count(quality.get(source, {}), rows)
        if value is not None:
            dataset[target] = value

    columns, schema_fields, evidence = [], [], []
    column_quality = quality.get("columns", {})
    for index, field in enumerate(fields):
        normalized_name = field["normalized_column_name"]
        name = field["original_column_name"] if layer == "bronze" else normalized_name
        if not isinstance(name, str):
            raise ValueError(f"Invalid column name at position {index}.")
        column = {"column_index": index, "column_name": name}
        schema_field = {"name": name}
        expected = dtype(field.get("inferred_dtype"))
        stored = dtype(field.get("staged_dtype"))
        if expected is not None:
            column["schema_type"] = expected
            schema_field["type"] = expected
        if stored is not None:
            column["data_type"] = stored
        nulls = field.get("null_count")
        empties = exact_count(column_quality.get(normalized_name, {}).get("empty_string_count", {}), rows)
        if type(nulls) is int and 0 <= nulls <= rows:
            column["null_count"] = nulls
            if empties is not None and nulls + empties <= rows:
                column["missing_values"] = nulls + empties
        label = field.get("semantic_type")
        if isinstance(label, str) and label.strip() and label.casefold() not in {"unknown", "mixed"}:
            column["semantic_data_label"] = label
        evidence.append({"column_index": index, "inference_confidence": field.get("inference_confidence"),
                         "semantic_confidence": field.get("semantic_confidence"),
                         "original_column_name": field["original_column_name"],
                         "normalized_column_name": normalized_name})
        columns.append(column)
        schema_fields.append(schema_field)

    return {
        "input_kind": "metadata",
        "dataset_metadata": dataset,
        "file_metadata": file_metadata(profile, layer),
        "schema_metadata": {"column_names": [column["column_name"] for column in columns],
                            "schema": {"fields": schema_fields}},
        "column_metadata": columns,
        "dts8_provenance": {
            "collection_id": profile.get("collection_id"), "run_id": profile.get("run_id"),
            "dataset_id": profile.get("dataset_id"), "table_name": profile.get("table_name"),
            "layer": layer, "header_from_source": profile["file"].get("has_header"),
            "columns": evidence,
        },
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path, help="DTS8 table metadata JSON")
    parser.add_argument("--layer", choices=("bronze", "silver"), required=True)
    args = parser.parse_args(argv)
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        result = map_profile(profile, args.layer)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
