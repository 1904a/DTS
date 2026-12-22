"""Map profile values without turning missing or estimated evidence into facts."""

from datetime import datetime, timezone
from hashlib import sha256


def lookup(obj, path):
    for name in path.split("."):
        if not isinstance(obj, dict) or name not in obj:
            return None
        obj = obj[name]
    return obj


def date_value(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except ValueError:
        return None


class Evidence:
    def __init__(self, snapshot_id, scope):
        self.snapshot_id = snapshot_id
        self.scope = scope
        self.records = {}

    def put(self, name, value=None, *, path=None, source="profile", method="direct", state=None,
            original=None, reason=None, estimated=False, verified_absence=False):
        original_path = path or name
        identifier = sha256(f"{self.snapshot_id}:{self.scope}:{name}".encode()).hexdigest()[:24]
        self.records[name] = {
            "metadata_id": identifier, "metadata_name": name, "original_name": original_path,
            "original_value": value if original is None else original, "normalized_value": value,
            "source": source, "extraction_method": method, "scope": self.scope,
            "snapshot_id": self.snapshot_id, "evidence_state": state or (
                "AVAILABLE" if value is not None or verified_absence else "UNKNOWN"),
            "is_estimated": estimated, "reason": reason, "verified_absence": verified_absence,
        }

    def value(self, name):
        return self.records.get(name, {}).get("normalized_value")

    def count(self, name, numerator, denominator, *, source="profile", path=None, **details):
        value = None if numerator is None or not denominator else {
            "numerator": numerator, "denominator": denominator, **details,
        }
        self.put(name, value, path=path, source=source, method="counts",
                 reason=None if value is not None else "Thiếu số đếm hoặc mẫu số bằng 0.")


def adapt(profile, mapping, snapshot_id, scope):
    evidence = Evidence(snapshot_id, scope)
    for name, aliases in mapping["aliases"].items():
        for path in aliases:
            value = lookup(profile, path)
            if value is None:
                continue
            parent = lookup(profile, path.rsplit(".", 1)[0]) if path.endswith(".value") else None
            estimate = isinstance(parent, dict) and parent.get("status") == "sample_estimate"
            evidence.put(name, value, path=path, estimated=estimate)
            break
    if evidence.value("reported_missing_ratio") is None and isinstance(profile.get("missing_percent"), (int, float)):
        evidence.put("reported_missing_ratio", profile["missing_percent"] / 100, path="missing_percent",
                     original=profile["missing_percent"], method="percent_to_ratio")
    for field in profile.get("schema", []):
        name = field["normalized_column_name"]
        evidence.put(f"column.{name}.inferred_type", field["inferred_dtype"], path="schema[].inferred_dtype",
                     estimated=field.get("inference_confidence", 0) < 1)
        for original, mapped in (("min", "minimum"), ("max", "maximum"), ("value_frequency", "observed_frequency")):
            metric = profile.get("statistics", {}).get(name, {}).get(original, {})
            if metric.get("value") is not None:
                evidence.put(f"column.{name}.{mapped}", metric["value"], path=f"statistics.{name}.{original}",
                             estimated=metric.get("status") == "sample_estimate")
        evidence.put(f"column.{name}.unique_ratio", field.get("distinct_ratio"),
                     path="schema[].distinct_ratio_on_all_rows")
    return evidence
