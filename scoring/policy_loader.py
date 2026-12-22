"""Load versioned policies and their supporting configuration."""

import json
from hashlib import sha256
from pathlib import Path

import yaml

DOMAIN_NAMES = {
    "general": "General", "healthcare": "Y tế", "finance": "Tài chính",
}
CONFIG = Path(__file__).resolve().parents[1] / "configs/scoring"


def load_policies(directory=None):
    directory = Path(directory) if directory else CONFIG
    contents = {}

    def read(name):
        path = directory / name
        if not path.is_file():
            path = CONFIG / name
        raw = path.read_text(encoding="utf-8")
        contents[name] = raw
        return json.loads(raw) if path.suffix == ".json" else yaml.safe_load(raw)

    policies = {domain: read(f"{domain}.json") for domain in DOMAIN_NAMES}
    domain_packs = {domain: read(f"{domain}.rules.yaml") for domain in DOMAIN_NAMES}
    rules_file = read("scoring_rules.yaml")
    thresholds = read("thresholds.yaml")
    mapping = read("metadata_mapping.yaml")
    evidence = read("evidence.json") if (directory / "evidence.json").is_file() else {}
    from .rule_engine import METHODS
    rules = {rule["rule_id"]: rule for rule in rules_file["rules"]}
    if len(rules) != len(rules_file["rules"]):
        raise ValueError("Duplicate scoring rule ID")
    for domain, policy in policies.items():
        if domain_packs[domain]["domain"] != domain:
            raise ValueError(f"Invalid technical rule pack for {domain}")
        seen = set()
        if policy["domain"] != domain or not policy["dimensions"]:
            raise ValueError(f"Invalid scoring policy {domain}")
        for dim in policy["dimensions"]:
            code = dim["criterion_id"]
            if code in seen or not 0 < dim["source_weight"] < float("inf") or not dim["rules"]:
                raise ValueError(f"Invalid scoring dimension {code}")
            seen.add(code)
            for rule_id in dim["rules"]:
                rule = rules[rule_id]
                if rule["criterion_id"] != code or rule["method"] not in METHODS or not rule["metadata_required"]:
                    raise ValueError(f"Invalid scoring rule {rule_id}")
            if len(set(dim["rules"])) != len(dim["rules"]):
                raise ValueError(f"Repeated rules in {code}")
    fingerprint = sha256(json.dumps(contents, sort_keys=True).encode()).hexdigest()
    return {"policies": policies, "rules": rules, "rules_version": rules_file["version"],
            "mapping": mapping, "thresholds": thresholds, "evidence": evidence,
            "domain_packs": domain_packs, "fingerprint": fingerprint}
