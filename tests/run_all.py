"""Run tests, score synthetic fixtures and export the Stage 2 acceptance reports."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import yaml

from .benchmark import run_benchmark, write_csv
from .evaluate import evaluate_fixture
from .generators.catalog import DOMAINS
from .generators.generate import RUNTIME_ROOT, generate, write_json
from .generators.inject import DEFAULT_RATES


class Outcomes:
    def __init__(self):
        self.started = set()
        self.outcome = {}
        self.errors = {}

    def pytest_collection_finish(self, session):
        self.started.update(item.nodeid for item in session.items)

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors[report.nodeid] = str(report.longrepr)

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.outcome[report.nodeid] = "failed"
            self.errors[report.nodeid] = str(report.longrepr)
        elif report.skipped and self.outcome.get(report.nodeid) != "failed":
            self.outcome[report.nodeid] = "skipped"
        elif report.when == "call" and report.passed and self.outcome.get(report.nodeid) != "failed":
            self.outcome[report.nodeid] = "passed"

    def summary(self):
        passed = sum(value == "passed" for value in self.outcome.values())
        failed = sum(value == "failed" for value in self.outcome.values())
        unrun = len(self.started) - passed - failed
        return {"total": len(self.started), "passed": passed, "failed": failed, "not_run": unrun,
                "collection_errors": len(set(self.errors) - self.started)}


def nonempty_fixture(destination, domain, rows, seed, rates, reuse):
    candidate = destination / f"{domain}-{rows}-{seed}"
    manifest = candidate / "generation_config.yaml"
    if reuse and manifest.is_file():
        config = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        if (config["domain"], config["rows"], config["seed"], config["rates"]) == (domain, rows, seed, rates):
            return candidate
    index = 1
    while candidate.exists():
        index += 1
        candidate = destination / f"{domain}-{rows}-{seed}-{index}"
    return generate(candidate, rows, seed, domain=domain, rates=rates)["root"]


def aggregates(entries, mode):
    result = {}
    for label in ("tp", "fp", "fn"):
        result[label] = sum(item[label] for item in entries if item["mode"] == mode and
                            item["category"] not in {"correct_transformation", "unintended_modification", "invalid_format"})

    def ratio(a, b):
        return a / b if b else None

    tp, fp, fn = result["tp"], result["fp"], result["fn"]
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    result.update(precision=precision, recall=recall,
                  f1=ratio(2 * precision * recall, precision + recall)
                  if precision is not None and recall is not None else None)
    return result


def report_markdown(summary):
    tests = summary["tests"]
    lines = [
        "# Báo cáo kiểm thử DTS8", "",
        f"Pytest ghi nhận **{tests['total']}** ca. Có **{tests['passed']}** ca đạt, "
        f"**{tests['failed']}** ca lỗi và **{tests['not_run']}** ca chưa chạy hoặc bị bỏ qua.",
        f"Bộ kiểm thử đã tạo **{summary['injected_errors']}** thay đổi có ghi nhận trên năm nhóm dữ liệu.", "",
        "| Chế độ | TP | FP | FN | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, row in summary["detection"].items():
        ratios = [f"{row[key]:.4f}" if row[key] is not None else "Không xác định"
                  for key in ("precision", "recall", "f1")]
        lines.append(f"| {mode} | {row['tp']} | {row['fp']} | {row['fn']} | " + " | ".join(ratios) + " |")
    lines += ["", "Chỉ số tổng gộp kết quả từng loại lỗi. Chỉ số định dạng tổng hợp và hai chỉ số chuyển đổi "
              "được trình bày riêng trong CSV.", "", "## Benchmark", ""]
    for item in summary["benchmarks"]:
        first, cached = item["uncached"], item["cached"]
        lines.append(f"- {first['rows']:,} dòng và {first['dataset_bytes']:,} byte. Trung vị {item['runs']} lần "
                     f"chạy mới là {first['total_seconds']:.3f} giây, cache là {cached['total_seconds']:.3f} giây "
                     f"và đỉnh RSS lấy mẫu của lượt chạy mới là {first['sampled_peak_ram_bytes']:,} byte.")
    if not any(item["five_gb_tested"] for item in summary["benchmarks"]):
        lines.append("- Chưa có lượt benchmark Giai đoạn 2 gần 5 GB trong báo cáo này.")
    lines += ["", "## Hạn chế", "", *[f"- {item}" for item in summary["limitations"]], ""]
    return "\n".join(lines)


def validation_markdown(summary):
    lines = ["# Báo cáo xác thực pipeline", "",
             "Pipeline xử lý tệp đầu vào độc lập với hồ sơ đáp án. Chế độ có cấu hình dùng các ràng buộc "
             "được khai báo trước bằng YAML. Các ngưỡng thống kê được học từ dữ liệu đầu vào.", "",
             "| Nhóm | Chế độ | Lỗi chủ động chèn | Thời gian (giây) | RSS tại mốc (byte) |",
             "| --- | --- | ---: | ---: | ---: |"]
    for item in summary["evaluations"]:
        lines.append(f"| {item['domain']} | {item['mode']} | {item['injected_changes']} | "
                     f"{item['seconds']:.3f} | {item['rss_bytes']:,} |")
    lines += ["", "Các ca kiểm thử tích hợp đối chiếu hash Bronze, tập ID, Quarantine, lineage, Parquet "
              "trên Polars và DuckDB, cache, versioning, tệp rỗng và tệp hỏng.", "",
              "[Chỉ số lỗi](detection_metrics.csv) · [Schema](schema_accuracy.csv) · "
              "[Quan hệ](relationship_accuracy.csv) · [Bronze/Silver](bronze_silver_comparison.csv)", ""]
    return "\n".join(lines)


def benchmark_record(result):
    medians = {item["mode"]: item for item in result["medians"]}
    return {"runs": result["repetitions"], "five_gb_tested": result["five_gb_tested"],
            "uncached": medians["uncached"], "cached": medians["cached"]}


def run_all(output, fixture_root, *, rows=1000, seed=42, benchmark_rows=100000, reuse_benchmark=False,
            reuse_fixtures=False):
    output.mkdir(parents=True, exist_ok=True)
    capture = Outcomes()
    code = pytest.main([str(RUNTIME_ROOT / "tests"), "-q", "-p", "no:cacheprovider", "--disable-plugin-autoload"],
                       plugins=[capture])
    tests = capture.summary()
    write_json(output / "failed_tests.json", [{"test": name, "detail": error} for name, error in capture.errors.items()])
    detection, schemas, relations, comparisons, evaluations = [], [], [], [], []
    rates = {**DEFAULT_RATES, "duplicate_composite_key": .01, "invalid_phone": .01,
             "invalid_url": .01, "invalid_timestamp": .01, "ambiguous_dates": .01, "padded_identifiers": .01}
    fixtures, injected = {}, 0
    with TemporaryDirectory(prefix="dts-score-") as temporary:
        for domain in DOMAINS:
            fixture = nonempty_fixture(fixture_root, domain, rows, seed, rates, reuse_fixtures)
            fixtures[domain] = str(fixture)
            results = evaluate_fixture(fixture, Path(temporary) / domain, domain)
            for target, part in zip((detection, schemas, relations, comparisons, evaluations), results, strict=True):
                target.extend(part)
            injected += results[-1][0]["injected_changes"]
    write_csv(output / "detection_metrics.csv", detection)
    write_csv(output / "schema_accuracy.csv", schemas)
    write_csv(output / "relationship_accuracy.csv", relations)
    write_csv(output / "bronze_silver_comparison.csv", comparisons)
    benchmark_file = output / "benchmark_environment.json"
    if reuse_benchmark:
        benchmark = json.loads(benchmark_file.read_text(encoding="utf-8"))
    else:
        benchmark = run_benchmark(output, rows=benchmark_rows, seed=seed)
    benchmarks = [benchmark_record(benchmark)]
    measurements = [("standard", benchmark)]
    large_file = output / "benchmark/stage2-5gb/benchmark_environment.json"
    if large_file.is_file():
        large = json.loads(large_file.read_text(encoding="utf-8"))
        benchmarks.append(benchmark_record(large))
        measurements.append(("large", large))
    write_csv(output / "benchmark_results.csv",
              [{"scenario": label, **record} for label, group in measurements
               for record in group["records"] + group["medians"]])
    aggregates_schema = defaultdict(list)
    for row in schemas:
        aggregates_schema[row["mode"]].append(row)
    schema_scores = {mode: {"columns": len(items),
                            "schema_accuracy": sum(row["dtype_correct"] for row in items) / len(items),
                            "semantic_accuracy": sum(row["semantic_correct"] for row in items) / len(items)}
                     for mode, items in aggregates_schema.items()}
    summary = {
        "tests": tests, "pytest_exit_code": int(code), "seed": seed, "fixtures": fixtures,
        "injected_errors": injected, "evaluations": evaluations, "benchmarks": benchmarks,
        "schema_semantics": schema_scores,
        "detection": {mode: aggregates(detection, mode) for mode in ("automatic", "configured")},
        "limitations": [
            "Điểm DTS chưa có vì workspace chưa chứa mô-đun chấm điểm.",
            "Các ràng buộc khóa và quy tắc nghiệp vụ cần YAML xác nhận khi bằng chứng tự động chưa đủ.",
            "Phát hiện ngữ nghĩa, định dạng và ngoại lai phụ thuộc mẫu dữ liệu; FP và FN đo được nằm trong báo cáo CSV.",
            "Các ca so sánh sử dụng dữ liệu giả lập. Kết quả phản ánh bộ dữ liệu và cấu hình đã chạy.",
            "RSS benchmark lấy mẫu theo chu kỳ 25 ms. Thời gian xử lý tổng có tính kiểm tra hash đầu vào.",
        ],
    }
    write_json(output / "test_summary.json", summary)
    (output / "test_summary.md").write_text(report_markdown(summary), encoding="utf-8")
    (output / "pipeline_validation_report.md").write_text(validation_markdown(summary), encoding="utf-8")
    return int(code or tests["collection_errors"] > 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RUNTIME_ROOT / "reports")
    parser.add_argument("--fixtures", type=Path, default=RUNTIME_ROOT / "data/synthetic/stage2")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--benchmark-rows", type=int, default=100000)
    parser.add_argument("--reuse-benchmark", action="store_true")
    parser.add_argument("--reuse-fixtures", action="store_true")
    args = parser.parse_args(argv)
    return run_all(args.output, args.fixtures, rows=args.rows, seed=args.seed,
                   benchmark_rows=args.benchmark_rows, reuse_benchmark=args.reuse_benchmark,
                   reuse_fixtures=args.reuse_fixtures)


if __name__ == "__main__":
    raise SystemExit(main())

