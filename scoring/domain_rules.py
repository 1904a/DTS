"""Adapt an uploaded table schema to explicitly permitted technical rules."""

from math import isfinite


def technical_columns(pack, descriptor, fields, formats):
    declared = descriptor.get("fields")
    if not isinstance(declared, list):
        return {}
    settings = pack["descriptor_checks"]
    permitted = set(settings["constraints"])
    aliases = {field["original_column_name"]: field["normalized_column_name"] for field in fields}
    columns = {}
    for field in declared:
        if not isinstance(field, dict) or not isinstance(field.get("name"), str):
            continue
        name = field["name"]
        raw_type = field.get("type")
        raw_format = field.get("format")
        constraints = field.get("constraints")
        constraints = constraints if isinstance(constraints, dict) else {}
        spec = {}
        if isinstance(raw_type, str) and raw_type.casefold() in settings["types"]:
            spec["type"] = settings["types"][raw_type.casefold()]
        if settings["use_formats"] and isinstance(raw_format, str) and raw_format.casefold() in formats:
            spec["format"] = raw_format.casefold()
        for key in ("required", "nullable", "unique"):
            if key in permitted and type(constraints.get(key)) is bool:
                spec[key] = constraints[key]
        if spec.get("required"):
            spec["nullable"] = False
        for source, target in (("minimum", "min"), ("maximum", "max")):
            value = constraints.get(source)
            if source in permitted and type(value) in (int, float) and abs(value) <= 1e100 and isfinite(value):
                spec[target] = value
        precision = constraints.get("precision")
        if "precision" in permitted and type(precision) is int and 0 <= precision <= 38:
            spec["precision"] = precision
        allowed = constraints.get("enum")
        if "enum" in permitted and isinstance(allowed, list) and 0 < len(allowed) <= 1000 and all(
                type(value) in (str, int, float) for value in allowed):
            spec["allowed_values"] = allowed
        if spec:
            columns.setdefault(aliases.get(name, name), spec)
    return columns
