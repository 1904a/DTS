"""DTS3 weights applied to the DTS8 dataset-only checks for each domain."""

import codecs

import polars as pl

from .general_scoring import DIMENSIONS, TYPE_CHECKS, dataset_counts, summarize
from .schema_detection import conversion


DOMAIN_NAMES = {
    "general": "General",
    "healthcare": "Y tế",
    "finance": "Tài chính",
    "ecommerce": "Thương mại điện tử",
    "public_data": "Dữ liệu công",
    "research": "Nghiên cứu",
}

# Weights are the original DTS3 dimension weights, in their original units.
# Each DTS3 criterion within these dimensions has weight 1.
# Entries map each domain criterion to a local measurement and display name.
DOMAIN_RULES = {
    "healthcare": {
        "correctness": (26.4, {
            "data_type_validity": ("A1", "Đúng kiểu dữ liệu"),
        }),
        "completeness": (25.4, {
            "cell_completeness": ("CP1", "Đầy đủ ô"),
            "record_completeness": ("CP2", "Đầy đủ dòng"),
        }),
        "operability": (25.1, {
            "file_readability": ("read", "Đọc được tệp"),
            "schema_availability": ("schema", "Độ phủ lược đồ"),
            "column_structure_validity": ("CS3", "Tên cột hợp lệ"),
            "data_type_recognizability": ("types", "Nhận dạng được kiểu dữ liệu"),
            "structural_integrity": ("CS2", "Đúng cấu trúc dòng"),
        }),
    },
    "finance": {
        "understandability": (12.5, {
            "column_naming_quality": ("names", "Tên cột chứa ký tự chữ"),
            "semantic_label_coverage": ("labels", "Độ phủ nhãn ngữ nghĩa"),
        }),
    },
    "ecommerce": {
        "completeness": (50, {
            "cell_completeness": ("CP1", "Đầy đủ ô"),
        }),
        "conformity": (10, {
            "data_type_conformity": ("A1", "Tuân thủ kiểu dữ liệu"),
        }),
    },
    "public_data": {
        "accessibility": (100, {
            "local_file_readability": ("read", "Đọc được tệp tại chỗ"),
            "distribution_format_availability": ("format", "Có thông tin định dạng phát hành"),
        }),
        "interoperability": (110, {
            "machine_readable_format": ("machine", "Định dạng máy đọc được"),
            "schema_availability": ("schema", "Độ phủ lược đồ"),
            "encoding_compatibility": ("encoding", "Mã hóa ký tự tương thích"),
            "standard_data_type_coverage": ("standard_types", "Độ phủ kiểu dữ liệu chuẩn"),
        }),
        "contextuality": (20, {
            "distribution_size_availability": ("size", "Có thông tin kích thước"),
            "temporal_coverage_availability": ("temporal", "Có khoảng thời gian quan sát được"),
        }),
    },
    "research": {
        "accessible": (3, {
            "file_readability": ("read", "Đọc được tệp"),
        }),
        "interoperable": (4, {
            "machine_readability": ("machine", "Định dạng máy đọc được"),
            "structured_schema_availability": ("schema", "Độ phủ lược đồ có cấu trúc"),
            "standard_format_compliance": ("standard", "Tuân thủ định dạng trao đổi chuẩn"),
        }),
    },
}
STANDARD_FORMATS = {"csv", "xlsx", "json", "parquet"}
STANDARD_ENCODINGS = {"utf-8", "utf-8-sig", "ascii"}
KNOWN_TYPES = TYPE_CHECKS | {"Boolean", "Date", "Datetime"}


def dimensions_for(domain):
    if domain == "general":
        return DIMENSIONS
    return {
        dimension: (weight, {f"{dimension}.{key}": name for key, (_, name) in rules.items()})
        for dimension, (weight, rules) in DOMAIN_RULES[domain].items()
    }


def measurement(passed, checked, source, **evidence):
    return {"passed": int(passed), "checked": checked, "source": source, **evidence}


def temporal_coverage(path, fields, settings):
    temporal = [field for field in fields if field["inferred_dtype"] in {"Date", "Datetime"}]
    if not temporal:
        return measurement(0, 0, "schema.temporal_types")
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    checks = []
    for index, field in enumerate(temporal):
        name = field["normalized_column_name"]
        dtype = schema[name]
        value = (pl.col(name) if dtype.base_type() in {pl.Date, pl.Datetime}
                 else conversion(field, settings))
        if dtype == pl.String and field["inferred_dtype"] == "Datetime":
            iso = pl.col(name).str.to_datetime(format="%+", strict=False, time_unit="ns", time_zone="UTC")
            value = pl.coalesce(value, iso.dt.replace_time_zone(None))
        checks.extend([value.min().alias(f"min{index}"), value.max().alias(f"max{index}")])
    result = frame.select(checks).collect(engine="streaming").row(0, named=True)
    ranges = [
        {"column": field["normalized_column_name"], "min": result[f"min{index}"].isoformat(),
         "max": result[f"max{index}"].isoformat()}
        for index, field in enumerate(temporal) if result[f"min{index}"] is not None
    ]
    return measurement(bool(ranges), 1, "scan.temporal_range", columns=ranges)


def evaluate(path, profile, layer, settings, domain):
    dimensions = dimensions_for(domain)
    if domain == "general":
        return summarize(dataset_counts(path, profile, layer, settings), dimensions)

    fields, width, file = profile["schema"], profile["column_count"], profile["file"]
    fmt = file.get("excel_format", file["file_format"])
    measures = {}
    if domain in {"healthcare", "ecommerce", "research"}:
        measures.update(dataset_counts(path, profile, layer, settings, type_formats=True,
                                       accuracy=domain != "research"))
    if domain == "finance":
        key = "original_column_name" if layer == "bronze" else "normalized_column_name"
        has_names = layer == "silver" or file.get("has_header") is not False
        names = sum(any(char.isalpha() for char in field[key]) for field in fields) if has_names else 0
        measures["names"] = measurement(names, width if has_names else 0, "schema.column_names")
        labels = sum(field["semantic_type"] != "Unknown" and bool(field["semantic_type"]) for field in fields)
        measures["labels"] = measurement(labels, width, "schema.semantic_type")
    if domain in {"healthcare", "public_data", "research"}:
        measures["read"] = measurement(bool(fmt and width), 1, "format_reader.parsed_shape")
        measures["schema"] = measurement(min(len(fields), width), width, "schema.fields")
    if domain == "healthcare":
        recognized = sum(field["inferred_dtype"] in KNOWN_TYPES for field in fields)
        measures["types"] = measurement(recognized, width, "schema.inferred_dtype")
    if domain in {"public_data", "research"}:
        measures["machine"] = measurement(fmt in STANDARD_FORMATS, 1, "file.format", file_format=fmt)
    if domain == "public_data":
        measures["format"] = measurement(bool(fmt), 1, "file.format", file_format=fmt)
        encoding = file.get("encoding")
        codec = codecs.lookup(encoding).name if encoding else None
        measures["encoding"] = measurement(codec in STANDARD_ENCODINGS, int(codec is not None),
                                           "file.encoding", encoding=codec)
        standard = sum(field["inferred_dtype"] in KNOWN_TYPES - {"Categorical"} for field in fields)
        measures["standard_types"] = measurement(standard, width, "schema.inferred_dtype")
        measures["size"] = measurement(isinstance(file.get("file_size"), int), 1, "file.size_bytes")
        measures["temporal"] = temporal_coverage(path, fields, settings)
    if domain == "research":
        structured = all(measures[key]["passed"] == measures[key]["checked"] for key in ("CS2", "CS3"))
        measures["standard"] = measurement(fmt in STANDARD_FORMATS and structured, 1,
                                            "format_reader.full_parse_and_structure", file_format=fmt)
    counts = {
        f"{dimension}.{key}": measures[code]
        for dimension, (_, rules) in DOMAIN_RULES[domain].items()
        for key, (code, _) in rules.items()
    }
    return summarize(counts, dimensions)


def collection_scores(tables, domain):
    dimensions = dimensions_for(domain)
    layers = {}
    for layer in ("bronze", "silver"):
        counts = {}
        for table in tables:
            for item in table["trust_score_evaluation"][layer]["criteria"]:
                count = counts.setdefault(item["id"], measurement(0, 0, "sum_of_table_counts"))
                count["checked"] += item["checked"]
                count["passed"] += item["passed"]
        layers[layer] = summarize(counts, dimensions)
    return {"profile": domain, "domain_name": DOMAIN_NAMES[domain], "weight_source": "DTS3",
            "aggregation": "sum_of_table_counts", **layers}
