import csv
import json
from hashlib import sha256

import pytest

from tests.evaluate import measure
from tests.generators.catalog import DOMAINS
from tests.generators.generate import generate, parse_size


@pytest.mark.parametrize("domain", list(DOMAINS))
def test_domain_contract_and_ledger(tmp_path, domain):
    fixture = generate(tmp_path / "data", 150, domain=domain)
    root = fixture["root"]
    expected = json.loads((root / "expected_results.json").read_text(encoding="utf-8"))
    ledger = json.loads((root / "injected_errors.json").read_text(encoding="utf-8"))
    assert len(ledger) == expected["actual_injections"]
    assert len({(event["table_name"], event["source_row_id"]) for event in ledger}) == len(ledger)
    assert set(expected["tables"]) == set(DOMAINS[domain])
    clean, altered = {}, {}
    for directory, result in [("clean_dataset", clean), ("corrupted_dataset", altered)]:
        for path in (root / directory).glob("*.csv"):
            with path.open(encoding="utf-8", newline="") as stream:
                result[path.stem] = list(csv.DictReader(stream))
    assert sum(map(len, clean.values())) == sum(map(len, altered.values())) == 150
    for event in ledger:
        pos = event["source_row_id"] - 1
        column = event["column_name"]
        old, new = clean[event["table_name"]][pos], altered[event["table_name"]][pos]
        assert old != new
        if column is None:
            assert event["original_value"] == old and event["corrupted_value"] == new
        elif "," in column:
            assert event["original_value"] == {key: old[key] for key in column.split(",")}
            assert event["corrupted_value"] == {key: new[key] for key in column.split(",")}
        else:
            assert event["original_value"] == old[column] and event["corrupted_value"] == new[column]


def test_seed_options_and_target_size(tmp_path):
    def digests(fixture):
        return [sha256(path.read_bytes()).hexdigest() for path in fixture["corrupted"]]
    a = generate(tmp_path / "a", target_bytes=parse_size("10MB"), tables=2, columns=20, clean=True)
    b = generate(tmp_path / "b", target_bytes=parse_size("10MB"), tables=2, columns=20, clean=True)
    c = generate(tmp_path / "c", rows=10, seed=4)
    assert digests(a) == digests(b)
    assert a["expected"]["actual_injections"] == 0
    assert abs(a["expected"]["corrupted_bytes"] - 10_000_000) < 200_000
    assert sum(len(path.read_bytes()) for path in c["clean"]) > 0


@pytest.mark.parametrize("fmt", ["tsv", "ndjson", "json", "parquet", "xlsx"])
def test_fixture_formats(tmp_path, fmt):
    fixture = generate(tmp_path / fmt, 21, fmt=fmt, clean=True)
    assert fixture["clean"][0].suffix == "." + fmt
    assert fixture["clean"][0].stat().st_size > 0
    assert fixture["expected"]["actual_injections"] == 0


def test_metrics_undefined_and_known_universe():
    assert measure(set(), set()) == {
        "tp": 0, "fp": 0, "tn": None, "fn": 0, "precision": None, "recall": None, "f1": None, "accuracy": None,
    }
    assert measure({1, 2}, {2, 3}, {1, 2, 3, 4}) == {
        "tp": 1, "fp": 1, "tn": 1, "fn": 1, "precision": .5, "recall": .5, "f1": .5, "accuracy": .5,
    }
    assert measure({1}, set())["f1"] is None


def test_structural_ambiguity_preserves_duplicate_truth(tmp_path):
    fixture = generate(tmp_path / "ambiguous", 30, ambiguous=True, rates={"exact_duplicates": .1})
    with fixture["corrupted"][0].open(encoding="utf-8", newline="") as stream:
        headers, *rows = csv.reader(stream)
    assert headers.count("duplicate header") == 2
    assert "Tên tiếng Việt" in headers and "col_001" in headers
    assert all(row[headers.index("null_sample")] == "" for row in rows)
    ledger = json.loads((fixture["root"] / "injected_errors.json").read_text(encoding="utf-8"))
    duplicates = [event for event in ledger if event["error_type"] == "exact_duplicates"]
    assert len(duplicates) == 3
    assert all(rows[event["source_row_id"] - 1] == rows[0] for event in duplicates)


def test_ndjson_preserves_native_mixed_values(tmp_path):
    fixture = generate(tmp_path / "mixed", 50, fmt="ndjson", rates={"invalid_types": .40})
    clean = [json.loads(line) for line in fixture["clean"][0].read_text(encoding="utf-8").splitlines()]
    corrupted = [json.loads(line) for line in fixture["corrupted"][0].read_text(encoding="utf-8").splitlines()]
    ledger = json.loads((fixture["root"] / "injected_errors.json").read_text(encoding="utf-8"))
    assert isinstance(clean[0]["quantity"], int) and isinstance(clean[0]["active"], bool)
    assert any(isinstance(row["phone"], int) for row in corrupted)
    for event in ledger:
        pos = event["source_row_id"] - 1
        key = event["column_name"]
        assert event["original_value"] == clean[pos][key] and event["corrupted_value"] == corrupted[pos][key]

