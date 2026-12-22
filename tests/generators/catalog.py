"""Schema and relationship contracts for the synthetic fixtures."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    kind: str = "String"
    semantic: str = "Unknown"
    target: str | None = None


def field(name, kind="String", semantic="Unknown"):
    return Field(name, kind, semantic)


def ref(name, target):
    return Field(name, "String", "Identifier", target)


def identifier(name):
    return field(name, "String", "Identifier")


EMAIL = field("email", semantic="Email")
PHONE = field("phone", semantic="Phone Number")
NAME = field("full_name", semantic="Full Name")
AGE = field("age", "Integer", "Age")
DATE = field("event_date", "Date")
TIMESTAMP = field("created_at", "Datetime", "Timestamp")
AMOUNT = field("amount", "Decimal", "Price")
QUANTITY = field("quantity", "Integer", "Quantity")
ACTIVE = field("active", "Boolean", "Boolean")
URL = field("url", semantic="URL")


def table(key, *fields):
    return (identifier(key), *fields, EMAIL, PHONE, DATE, TIMESTAMP, AMOUNT, QUANTITY, ACTIVE, URL,
            field("group_key", "Integer"), field("sequence_key", "Integer"))


DOMAINS = {
    "general": {"general": (
        identifier("id"), NAME, AGE, EMAIL, PHONE, field("gender", semantic="Gender"), field("city"),
        TIMESTAMP, field("revenue", "Decimal", "Price"), field("status", "Categorical", "Categorical"),
        DATE, QUANTITY, ACTIVE, URL, field("group_key", "Integer"), field("sequence_key", "Integer"),
    )},
    "healthcare": {
        "patients": table("patient_id", NAME, AGE, field("city")),
        "doctors": table("doctor_id", NAME, field("department", "Categorical", "Categorical")),
        "appointments": table("appointment_id", ref("patient_id", "patients"), ref("doctor_id", "doctors")),
        "treatments": table("treatment_id", ref("appointment_id", "appointments"),
                            field("admitted_on", "Date"), field("discharged_on", "Date")),
        "prescriptions": table("prescription_id", ref("treatment_id", "treatments")),
    },
    "finance": {
        "customers": table("customer_id", NAME, AGE),
        "branches": table("branch_id", field("city"), field("branch_name")),
        "accounts": table("account_id", ref("customer_id", "customers"), ref("branch_id", "branches")),
        "transactions": table("transaction_id", ref("account_id", "accounts")),
        "loans": table("loan_id", ref("account_id", "accounts"), ref("customer_id", "customers")),
    },
    "e-commerce": {
        "customers": table("customer_id", NAME, AGE),
        "products": table("product_id", field("product_name"), field("price", "Decimal", "Price")),
        "orders": table("order_id", ref("customer_id", "customers"), field("ordered_on", "Date")),
        "order_items": table("item_id", ref("order_id", "orders"), ref("product_id", "products")),
        "payments": table("payment_id", ref("order_id", "orders")),
        "shipments": table("shipment_id", ref("order_id", "orders"),
                           field("ordered_on", "Date"), field("shipped_on", "Date")),
    },
    "education": {
        "students": table("student_id", NAME, AGE),
        "teachers": table("teacher_id", NAME),
        "courses": table("course_id", ref("teacher_id", "teachers"), field("title")),
        "enrollments": table("enrollment_id", ref("student_id", "students"), ref("course_id", "courses")),
        "grades": table("grade_id", ref("enrollment_id", "enrollments"), field("grade", "Integer")),
    },
}


def field_specs(domain, tables=None, columns=None, ambiguous=False, payload=False):
    baseline = DOMAINS[domain]
    names = list(baseline)
    count = len(names) if tables is None else tables
    if count < 1:
        raise ValueError("The dataset must have at least one table")
    selected = {name: baseline[name] for name in names[:count]}
    for index in range(len(selected) + 1, count + 1):
        name = f"extension_{index:03}"
        selected[name] = table(identifier(f"{name}_id").name, ref(baseline[names[0]][0].name, names[0]))
    result = {}
    for name, fields in selected.items():
        extras = []
        if ambiguous:
            extras.extend([field("null_sample", "Unknown"), field("constant_sample", "Categorical", "Categorical"),
                           field("high_cardinality"), field("duplicate_header"), field("duplicate_header_2"),
                           field("ten_tieng_viet"), field("col_001"), field("valid_unusual", "Integer")])
        if payload:
            extras.append(field("synthetic_payload", semantic="Free Text"))
        fields = tuple(Field(f.name, f.kind, f.semantic, f.target if f.target in selected else None)
                       for f in fields) + tuple(extras)
        width = columns if columns is not None else len(fields)
        if width < len(fields):
            raise ValueError(f"{name} needs at least {len(fields)} columns to keep its contract")
        fields += tuple(field(f"extra_{index:03}") for index in range(1, width - len(fields) + 1))
        result[name] = fields
    return result


def business_rule_fields(fields):
    names = {field.name for field in fields}
    if "discharged_on" in names:
        return "discharged_on", "admitted_on", None, None
    if "shipped_on" in names:
        return "shipped_on", "ordered_on", None, None
    if "grade" in names:
        return "grade", None, 0, 100
    if "age" in names:
        return "age", None, 0, None
    return "quantity", None, 0, None

