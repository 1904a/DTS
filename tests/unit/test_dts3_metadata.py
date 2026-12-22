from pipeline.dts3_metadata import map_profile


def metric(value, status="exact"):
    return {"value": value, "status": status}


def test_bronze_uses_component_hash_and_dts3_missing_definition():
    profile = {
        "row_count": 5,
        "column_count": 1,
        "column_names": ["amount"],
        "file": {
            "file_format": "csv", "bronze_path": "original/source.zip",
            "file_hash": "a" * 64, "component_path": "extracted/member_0000.csv",
            "component_file_hash": "b" * 64, "file_size": 72, "has_header": True,
        },
        "schema": [{
            "original_column_name": "Amount", "normalized_column_name": "amount",
            "inferred_dtype": "Decimal", "staged_dtype": "String", "null_count": 1,
            "semantic_type": "Unknown", "candidate_primary_key": True,
        }],
        "quality": {
            "null_count": metric(1), "empty_string_count": metric(1),
            "missing_count": metric(4), "duplicate_row_count": metric(0),
            "columns": {"amount": {"empty_string_count": metric(1)}},
        },
    }
    result = map_profile(profile, "bronze")
    assert result["file_metadata"]["sha256"] == "b" * 64
    assert result["dataset_metadata"]["missing_values"] == 2
    assert result["dataset_metadata"]["duplicate_row_count"] == 0
    assert result["schema_metadata"]["column_names"] == ["Amount"]
    assert result["column_metadata"] == [{
        "column_index": 0, "column_name": "Amount", "schema_type": "number",
        "data_type": "string", "null_count": 1, "missing_values": 2,
    }]
    assert "primaryKey" not in result["schema_metadata"]["schema"]


def test_silver_keeps_unknown_counts_and_uses_its_own_column_names():
    profile = {
        "row_count": 2,
        "column_count": 1,
        "column_names": ["amount"],
        "file": {"file_format": "parquet", "file_hash": "c" * 64},
        "schema": [{
            "original_column_name": "Amount", "normalized_column_name": "amount",
            "inferred_dtype": "Mixed", "staged_dtype": "Decimal(38, 4)", "null_count": 0,
        }],
        "quality": {
            "null_count": metric(0), "empty_string_count": metric(0, "sample_estimate"),
            "columns": {"amount": {"empty_string_count": metric(0, "sample_estimate")}},
        },
    }
    result = map_profile(profile, "silver")
    assert result["file_metadata"]["sha256"] == "c" * 64
    assert result["schema_metadata"]["column_names"] == ["amount"]
    assert result["dataset_metadata"]["null_count"] == 0
    assert "missing_values" not in result["dataset_metadata"]
    assert result["column_metadata"] == [{
        "column_index": 0, "column_name": "amount", "data_type": "number", "null_count": 0,
    }]
