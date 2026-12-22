"""Measure uncached and cached executions on one synthetic dataset at a time."""

import argparse
import csv
import json
import os
import platform
import shutil
import statistics
import threading
import time
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from pipeline.orchestrator import process_dataset
from pipeline.storage import read_config, timestamp

from .generators.generate import RUNTIME_ROOT, generate, parse_size, write_json


class ResourceSampler:
    def __enter__(self):
        self.process = psutil.Process()
        self.peak = self.process.memory_info().rss
        self.stop = threading.Event()
        self.started = time.perf_counter()
        self.cpu_started = self.cpu_time()
        self.thread = threading.Thread(target=self.sample, daemon=True)
        self.thread.start()
        return self

    def cpu_time(self):
        counts = self.process.cpu_times()
        return counts.user + counts.system

    def sample(self):
        while not self.stop.wait(.025):
            self.peak = max(self.peak, self.process.memory_info().rss)

    def __exit__(self, *exc):
        self.elapsed = time.perf_counter() - self.started
        self.cpu_seconds = self.cpu_time() - self.cpu_started
        self.stop.set()
        self.thread.join()
        self.peak = max(self.peak, self.process.memory_info().rss)


def write_csv(path, rows):
    headers = list(dict.fromkeys(key for row in rows for key in row))
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def run_benchmark(output, *, rows=None, seed=42, runs=3, target_bytes=None, allow_large=False, config_path=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if runs < 3:
        raise ValueError("Reportable benchmarks require at least three repetitions")
    if ((target_bytes or 0) >= 500_000_000 or (rows or 0) >= 1_000_000) and not allow_large:
        raise ValueError("Use --allow-large when running a large benchmark")
    if target_bytes and (shutil.disk_usage(output).free < target_bytes * 6
                         or psutil.virtual_memory().available < 1024**3):
        raise ValueError("Insufficient available memory or disk for this benchmark target")
    hardware = {"platform": platform.platform(), "machine": platform.machine(), "processor": platform.processor(),
                "logical_cpus": os.cpu_count(), "physical_cpus": psutil.cpu_count(logical=False),
                "ram_bytes": psutil.virtual_memory().total}
    configuration = read_config(config_path)
    libraries = {package: version(package) for package in
                 ("polars", "duckdb", "pyarrow", "Faker", "numpy", "psutil", "pytest")}
    records = []
    with TemporaryDirectory(prefix="dts-bench-") as folder:
        root = Path(folder)
        fixture = generate(root / "fixture", rows=rows, seed=seed, target_bytes=target_bytes, clean=True)
        files = fixture["clean"]
        expected = fixture["expected"]
        for attempt in range(1, runs + 1):
            run_root = root / f"run-{attempt}"
            for mode in ("uncached", "cached"):
                with ResourceSampler() as measurement:
                    result = process_dataset(files, config_path, root=run_root)
                if result["status"] != ("SUCCESS" if mode == "uncached" else "CACHED"):
                    raise RuntimeError(f"Benchmark {mode} #{attempt} failed: {result.get('errors')}")
                raw = result["total_bytes"]
                silver = sum((run_root / table["artifacts"]["silver"]).stat().st_size for table in result["tables"])
                processed = sum(table["bronze_rows"] for table in result["tables"])
                timings = result.get("timings_seconds", {}) if mode == "uncached" else {}
                records.append({
                    "mode": mode, "run": attempt, "seed": seed, "dataset_bytes": raw, "rows": processed,
                    "columns": sum(table["columns"] for table in expected["tables"].values()),
                    **{f"{key}_seconds": timings.get(key) for key in
                       ("ingestion", "schema_detection", "profiling", "cleaning", "validation", "silver_writing")},
                    "total_seconds": measurement.elapsed, "sampled_peak_ram_bytes": measurement.peak,
                    "cpu_seconds": measurement.cpu_seconds,
                    "cpu_percent_machine": 100 * measurement.cpu_seconds / (measurement.elapsed * (os.cpu_count() or 1)),
                    "throughput_rows_per_second": processed / measurement.elapsed if mode == "uncached" else None,
                    "bronze_bytes": raw, "silver_bytes": silver, "compression_ratio": raw / silver if silver else None,
                    "cache_response_seconds": measurement.elapsed if mode == "cached" else None,
                })
            shutil.rmtree(run_root)
    medians = []
    for mode in ("uncached", "cached"):
        samples = [row for row in records if row["mode"] == mode]
        row = {key: statistics.median([item[key] for item in samples if item[key] is not None])
               if any(item[key] is not None for item in samples) else None
               for key in samples[0] if key not in {"mode", "run"}}
        medians.append({"mode": mode, "run": "median", **row})
    write_csv(output / "benchmark_results.csv", records + medians)
    result = {"timestamp": timestamp(), "seed": seed, "hardware": hardware,
              "python": platform.python_version(), "libraries": libraries, "pipeline_config": configuration,
              "resource_sample_interval_seconds": .025, "target_bytes": target_bytes, "repetitions": runs,
              "five_gb_tested": records[0]["dataset_bytes"] >= 4_900_000_000,
              "fixture_generation_included": False, "records": records, "medians": medians}
    write_json(output / "benchmark_environment.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int)
    parser.add_argument("--target-size", type=parse_size)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--allow-large", action="store_true")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, default=RUNTIME_ROOT / "reports")
    args = parser.parse_args(argv)
    try:
        result = run_benchmark(args.output, rows=args.rows or (None if args.target_size else 100000),
                               seed=args.seed, runs=args.runs, target_bytes=args.target_size,
                               allow_large=args.allow_large, config_path=args.config)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result["medians"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

