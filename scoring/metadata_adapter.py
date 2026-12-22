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


BASIS_ORDER = {"direct": 0, "conditional": 1, "attested": 2, "user": 3}


def weakest_basis(bases):
    return max(bases, key=BASIS_ORDER.__getitem__, default="direct")


def record_basis(record):
    """Conservative provenance for evidence; source references alone do not authenticate."""
    basis = record.get("evidence_basis")
    if basis in BASIS_ORDER:
        return basis
    if record.get("is_estimated"):
        return "conditional"
    source = record.get("source") or ""
    method = record.get("extraction_method")
    if method in {"declared_documentation", "verified_record"}:
        return "attested"
    if method in {"confirmed_contract", "verified_checksum_comparison", "declared_source_update_proxy",
                  "source_date_to_days", "confirmed_sla"}:
        return "conditional"
    if source in {"profile", "snapshot.full_scan", "snapshot.format_reader:entire_accepted_table",
                  "snapshot.format_reader", "snapshot.full_text_read", "pipeline.sha256",
                  "pipeline.lineage", "source.full_delimited_validation"}:
        return "direct"
    if isinstance(source, str) and source.startswith(("snapshot.full_scan+", "snapshot.full_temporal_scan",
                          "snapshot.confirmed_business_timestamp", "pipeline.confirmed_validation")):
        return "conditional"
    return "attested"


class Evidence:
    def __init__(self, snapshot_id, scope):
        self.snapshot_id = snapshot_id
        self.scope = scope
        self.records = {}

    def put(self, name, value=None, *, path=None, source="profile", method="direct", state=None,
            original=None, reason=None, estimated=False, verified_absence=False, basis=None):
        original_path = path or name
        identifier = sha256(f"{self.snapshot_id}:{self.scope}:{name}".encode()).hexdigest()[:24]
        self.records[name] = {
            "metadata_id": identifier, "metadata_name": name, "original_name": original_path,
            "original_value": value if original is None else original, "normalized_value": value,
            "source": source, "extraction_method": method, "scope": self.scope,
            "snapshot_id": self.snapshot_id, "evidence_state": state or (
                "AVAILABLE" if value is not None or verified_absence else "UNKNOWN"),
            "is_estimated": estimated, "reason": reason, "verified_absence": verified_absence,
            "evidence_basis": basis,
        }

        self.records[name]["evidence_basis"] = record_basis(self.records[name])

    def value(self, name):
        return self.records.get(name, {}).get("normalized_value")

    def count(self, name, numerator, denominator, *, source="profile", path=None, basis=None, **details):
        value = None if numerator is None or not denominator else {
            "numerator": numerator, "denominator": denominator, **details,
        }
        self.put(name, value, path=path, source=source, method="counts", basis=basis,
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
