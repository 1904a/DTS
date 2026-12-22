from pathlib import Path

import polars as pl

from pipeline.inputs import names_for, csv_options
from pipeline.schema_detection import conversion, infer_column
from pipeline.storage import read_config


def test_columns_and_headers():
    assert [col["normalized_column_name"] for col in names_for(["Order ID", "", "order_id", ""])] == [
        "order_id", "column_2", "order_id_2", "column_4"
    ]
    cfg = read_config()["inference"]
    assert csv_options("name;quantity\nphone;2\nmic;3\n", ".csv", cfg)[:2] == (";", True)
    assert csv_options("1\t2\n3\t4\n", ".tsv", cfg)[:2] == ("\t", False)


def test_identifiers_and_ambiguous_dates():
    cfg = read_config()["inference"]
    assert infer_column(["0001", "0002", "1234"], cfg)[0] == "String"
    field = {"normalized_column_name": "date", "inferred_dtype": "Date"}
    frame = pl.DataFrame({"date": ["2024-02-03", "01/02/2024", "31/02/2024", "15/02/2024"]})
    result = frame.select(conversion(field, cfg)).to_series().cast(pl.String).to_list()
    assert result == ["2024-02-03", None, None, "2024-02-15"]

