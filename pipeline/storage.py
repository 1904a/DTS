"""Durable input storage, Parquet helpers, and SQLite run history."""

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parents[1]
BUFFER = 4 * 1024 * 1024
OUTPUTS = ("data/silver", "data/quarantine", "metadata/bronze", "metadata/silver",
           "reports/processing", "reports/validation")

DDL = """
CREATE TABLE IF NOT EXISTS datasets (
    dataset_id TEXT PRIMARY KEY, name TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dataset_versions (
    dataset_id TEXT NOT NULL REFERENCES datasets, version TEXT NOT NULL,
    inputs TEXT NOT NULL, PRIMARY KEY (dataset_id, version)
);
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, version TEXT NOT NULL,
    cache_key TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
    finished_at TEXT, progress TEXT, report_path TEXT, error TEXT,
    FOREIGN KEY (dataset_id, version) REFERENCES dataset_versions
);
CREATE INDEX IF NOT EXISTS idx_runs_cache ON pipeline_runs(cache_key,status);
CREATE TABLE IF NOT EXISTS dataset_tables (
    run_id TEXT NOT NULL REFERENCES pipeline_runs, table_id TEXT NOT NULL,
    name TEXT NOT NULL, bronze_rows INTEGER NOT NULL, silver_rows INTEGER NOT NULL,
    PRIMARY KEY (run_id,table_id)
);
CREATE TABLE IF NOT EXISTS metadata_records (
    run_id TEXT NOT NULL, table_id TEXT NOT NULL, layer TEXT NOT NULL, path TEXT NOT NULL,
    PRIMARY KEY (run_id,table_id,layer), FOREIGN KEY (run_id,table_id) REFERENCES dataset_tables
);
CREATE TABLE IF NOT EXISTS validation_results (
    run_id TEXT NOT NULL, table_id TEXT NOT NULL, path TEXT NOT NULL, issue_count INTEGER NOT NULL,
    PRIMARY KEY (run_id,table_id), FOREIGN KEY (run_id,table_id) REFERENCES dataset_tables
);
CREATE TABLE IF NOT EXISTS cleaning_history (
    run_id TEXT NOT NULL, table_id TEXT NOT NULL, rule_id TEXT NOT NULL, action TEXT NOT NULL,
    affected_rows INTEGER NOT NULL, affected_cells INTEGER NOT NULL,
    PRIMARY KEY (run_id,table_id,rule_id,action), FOREIGN KEY (run_id,table_id) REFERENCES dataset_tables
);
CREATE TABLE IF NOT EXISTS quarantine_records (
    run_id TEXT NOT NULL, table_id TEXT NOT NULL, path TEXT NOT NULL, row_count INTEGER NOT NULL,
    PRIMARY KEY (run_id,table_id), FOREIGN KEY (run_id,table_id) REFERENCES dataset_tables
);
CREATE TABLE IF NOT EXISTS detected_relationships (
    run_id TEXT NOT NULL REFERENCES pipeline_runs, ordinal INTEGER NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY (run_id,ordinal)
);
CREATE TABLE IF NOT EXISTS lineage_records (
    run_id TEXT NOT NULL, table_id TEXT NOT NULL, path TEXT NOT NULL,
    PRIMARY KEY (run_id,table_id), FOREIGN KEY (run_id,table_id) REFERENCES dataset_tables
);
CREATE TABLE IF NOT EXISTS processing_reports (
    run_id TEXT PRIMARY KEY REFERENCES pipeline_runs, path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_collections (
    collection_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES pipeline_runs,
    title TEXT NOT NULL, received_at TEXT NOT NULL, status TEXT NOT NULL, report_path TEXT
);
CREATE TABLE IF NOT EXISTS source_versions (
    dataset_id TEXT NOT NULL, file_hash TEXT NOT NULL, first_seen TEXT NOT NULL,
    PRIMARY KEY(dataset_id,file_hash)
);
CREATE TABLE IF NOT EXISTS collection_sources (
    collection_id TEXT NOT NULL REFERENCES import_collections, dataset_id TEXT NOT NULL,
    file_hash TEXT, manifest_path TEXT, status TEXT NOT NULL,
    PRIMARY KEY(collection_id,dataset_id),
    FOREIGN KEY(dataset_id,file_hash) REFERENCES source_versions
);
CREATE INDEX IF NOT EXISTS idx_collections_received ON import_collections(received_at DESC);
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".dts-{uuid.uuid4().hex[:12]}.tmp")
    try:
        temporary.write_text(canonical(value), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_config(config_path=None):
    path = Path(config_path) if config_path else ROOT / "configs/pipeline.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    for name in ("cleaning", "validation", "semantic", "domain"):
        override = path.with_name(f"{name}_rules.yaml")
        if not override.is_file():
            override = ROOT / "configs" / override.name
        config[name] = yaml.safe_load(override.read_text(encoding="utf-8"))
    rule_ids = set()
    for group in ("cleaning", "validation", "domain"):
        for rule in config[group]["rules"]:
            rule_id = rule["rule_id"]
            if rule_id in rule_ids:
                raise ValueError(f"Duplicate rule ID: {rule_id}")
            rule_ids.add(rule_id)
            if rule["action"] not in {"NORMALIZE", "CAST", "FLAG", "KEEP", "QUARANTINE"}:
                raise ValueError(f"Unknown action for rule {rule_id}")
            if rule["severity"] not in {"INFO", "WARNING", "ERROR", "CRITICAL"}:
                raise ValueError(f"Unknown severity for rule {rule_id}")
            if rule["condition"] == "outlier" and rule["action"] not in {"FLAG", "KEEP"}:
                raise ValueError("Statistical outliers can only be flagged or kept")
    return config


@contextmanager
def database(root):
    path = root / "database/pipeline.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(DDL)
        with db:
            yield db
    finally:
        db.close()


def initialize_workspace(root):
    for directory in (*OUTPUTS, "data/bronze", "data/synthetic", "data/temporary",
                      "reports/benchmark", "logs"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    with database(root):
        pass


def analytical_db(path, limits):
    db = duckdb.connect()
    try:
        db.execute("SET memory_limit = ?", [limits["memory"]]).complete()
        db.execute("SET temp_directory = ?", [str(path / "spill")]).complete()
        db.execute("SET max_temp_directory_size = ?", [limits["spill"]]).complete()
        db.execute("SET threads = ?", [limits["threads"]]).complete()
        db.execute("SET preserve_insertion_order = false").complete()
    except Exception:
        db.close()
        raise
    return db


def sql_string(value):
    return "'" + str(value).replace("'", "''") + "'"


def sql_name(value):
    return '"' + value.replace('"', '""') + '"'


def scan(path):
    return f"read_parquet({sql_string(path)})"


def copy_result(db, query, target, csv=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    options = "FORMAT CSV, HEADER TRUE" if csv else "FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 8192"
    db.execute(f"COPY ({query}) TO {sql_string(target)} ({options})").complete()


def store_bronze(source, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if file_hash(destination) != expected:
            raise ValueError("Existing Bronze object failed checksum verification")
        return
    temporary = destination.with_name(f".upload-{uuid.uuid4().hex}")
    try:
        with source.open("rb") as origin, temporary.open("xb") as target:
            shutil.copyfileobj(origin, target, BUFFER)
        if file_hash(temporary) != expected:
            raise ValueError("Source changed while ingesting")
        try:
            os.link(temporary, destination)
        except FileExistsError:
            if file_hash(destination) != expected:
                raise ValueError("Concurrent Bronze object failed checksum verification")
    finally:
        temporary.unlink(missing_ok=True)

