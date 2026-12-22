"""Disjoint, seeded row allocations prevent later injections overwriting earlier ones."""

from bisect import bisect_right
from datetime import date, timedelta
from math import gcd

from .catalog import business_rule_fields

DEFAULT_RATES = {
    "missing_values": .10, "exact_duplicates": .05, "invalid_types": .03,
    "invalid_email": .02, "invalid_dates": .02, "outliers": .03,
    "whitespace_errors": .05, "inconsistent_formats": .04, "primary_key_violations": .01,
    "foreign_key_violations": .02, "business_rule_violations": .02,
    "duplicate_composite_key": 0, "invalid_phone": 0, "invalid_timestamp": 0,
    "invalid_url": 0, "ambiguous_dates": 0, "padded_identifiers": 0,
}
CONFIRMED = {"primary_key_violations", "foreign_key_violations", "business_rule_violations",
             "duplicate_composite_key"}


class Injector:
    def __init__(self, fields, rows, rates, rng):
        self.fields, self.rows = fields, rows
        self.key = fields[0].name
        self.money = next(f.name for f in fields if f.kind == "Decimal")
        self.references = [field.name for field in fields if field.target]
        self.business = business_rule_fields(fields)
        self.boundaries, self.kinds = [], []
        self.count = rows - 1
        self.start = int(rng.integers(0, max(1, self.count)))
        self.stride = int(rng.integers(1, max(2, self.count)))
        while gcd(self.stride, max(1, self.count)) != 1:
            self.stride += 1
        total = 0
        for kind, rate in rates.items():
            if kind == "foreign_key_violations" and not self.references:
                continue
            amount = int(rows * rate)
            if amount:
                self.kinds.append(kind)
                total += amount
                self.boundaries.append(total)
        if total > self.count:
            raise ValueError("Requested error counts leave no clean reference row")

    def inject(self, table, row_id, clean, first):
        if row_id == 1 or not self.count:
            return clean, None
        rank = ((row_id - 2) * self.stride + self.start) % self.count
        index = bisect_right(self.boundaries, rank)
        if index >= len(self.kinds):
            return clean, None
        kind = self.kinds[index]
        variant = rank - (self.boundaries[index - 1] if index else 0)
        altered = dict(clean)
        col, value, action = None, None, "FLAG"
        related_rows = []
        if kind == "exact_duplicates":
            altered = dict(first)
        elif kind == "duplicate_composite_key":
            col = "group_key,sequence_key"
            for key in col.split(","):
                altered[key] = first[key]
        elif kind == "missing_values":
            col = self.money
            value = (None, "", "   ", "N/A")[variant % 4]
            action = "KEEP" if value is None or value == "N/A" else "NORMALIZE"
        elif kind == "whitespace_errors":
            col, value = self.money, "   "
            action = "NORMALIZE"
        elif kind == "invalid_types":
            col, value = [(self.money, "not_numeric"), ("active", "maybe"), ("phone", 42),
                          ("quantity", "1 item")][variant % 4]
        elif kind == "invalid_email":
            col, value = "email", "invalid-email"
        elif kind == "invalid_phone":
            col, value = "phone", "bad_phone!"
        elif kind == "invalid_dates":
            col, value = "event_date", "2024-02-30"
        elif kind == "invalid_timestamp":
            col, value = "created_at", "2024-32-41T25:00:00"
        elif kind == "invalid_url":
            col, value = "url", "broken link"
        elif kind == "inconsistent_formats":
            col, value = [("phone", "bad_phone!"), ("created_at", "2024-32-41T25:00:00"),
                          ("url", "broken link")][variant % 3]
        elif kind == "outliers":
            col, value = self.money, "999999999.99" if variant % 2 == 0 else "0.01"
        elif kind == "primary_key_violations":
            col, value = self.key, None if variant % 2 == 0 else first[self.key]
            if value is not None:
                related_rows = [1]
        elif kind == "foreign_key_violations":
            col, value = self.references[variant % len(self.references)], f"orphan-{row_id}"
        elif kind == "business_rule_violations":
            col, earlier, minimum, maximum = self.business
            if earlier:
                value = (date.fromisoformat(clean[earlier]) - timedelta(days=1)).isoformat()
            else:
                value = str(maximum + 1 if maximum is not None else minimum - 1)
        elif kind == "ambiguous_dates":
            col, value, action = "event_date", "01/02/2024", "KEEP"
        elif kind == "padded_identifiers":
            col, value, action = self.key, "000" + clean[self.key], "KEEP"
        if col and "," not in col:
            altered[col] = value
        if col is None:
            original, corrupted = clean, altered
        elif "," in col:
            original = {key: clean[key] for key in col.split(",")}
            corrupted = {key: altered[key] for key in col.split(",")}
        else:
            original, corrupted = clean[col], altered[col]
        if original == corrupted:
            return clean, None
        event = {
            "table_name": table, "source_row_id": row_id, "column_name": col,
            "original_value": original, "corrupted_value": corrupted, "error_type": kind,
            "expected_detection": kind not in {"ambiguous_dates", "padded_identifiers"},
            "expected_action": action, "requires_confirmed_rule": kind in CONFIRMED,
            "related_row_ids": related_rows,
        }
        return altered, event

