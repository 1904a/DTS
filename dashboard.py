"""Loopback-only dashboard and streamed local uploads."""

import json
import mimetypes
import shutil
import tempfile
import threading
import uuid
from copy import deepcopy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, unquote, urlsplit
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import polars as pl

from pipeline.collection import RESERVE, folder_inputs
from pipeline.inputs import ROW_ID
from pipeline.key_checks import history as key_check_history, verify as verify_key_check
from pipeline.orchestrator import process_dataset
from scoring.policy_loader import DOMAIN_NAMES
from scoring.manual_review import GENERAL_TEXT_FIELDS, REVIEW_DEFINITIONS, TEXT_LIMIT, report_path_with_review, save_review
from pipeline.storage import BUFFER, ROOT, database, initialize_workspace, read_config


class Dashboard(ThreadingHTTPServer):
    def __init__(self, port, root, config, host="127.0.0.1"):
        super().__init__((host, port), Handler)
        self.root = Path(root).resolve()
        self.config_path = config
        settings = read_config(config)
        self.limits = settings["limits"]
        self.allowed_folders = settings.get("import", {}).get("allowed_folders", [])
        initialize_workspace(self.root)
        self.token = uuid.uuid4().hex
        self.jobs = {}
        self.lock = threading.Lock()
        self.review_lock = threading.Lock()
        self.processor = threading.Semaphore(1)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_data(self, data, content_type, status=HTTPStatus.OK):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, value, status=HTTPStatus.OK):
        self.send_data(json.dumps(value, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8", status)

    def allowed_host(self):
        host = self.headers.get("Host", "")
        host_name, separator, host_port = host.rpartition(":")
        if not separator or host_name not in {"127.0.0.1", "localhost"} or host_port != str(self.server.server_port):
            self.send_json({"error": "Invalid dashboard host"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def report_for(self, identifier, *, reviewed=True):
        with database(self.server.root) as db:
            row = db.execute("SELECT report_path,status FROM import_collections WHERE collection_id=?",
                             (identifier,)).fetchone()
            if row is None:
                row = db.execute("SELECT report_path,status FROM pipeline_runs WHERE run_id=?", (identifier,)).fetchone()
        if row is None or not row["report_path"]:
            return None
        path = self.server.root / row["report_path"]
        if reviewed:
            path = report_path_with_review(path)
        if not path.is_file():
            return None
        return path, json.loads(path.read_text(encoding="utf-8"))

    def assess_score(self, collection_id):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192:
            raise ValueError("Yêu cầu đánh giá vượt giới hạn hoặc không có nội dung")
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict) or not isinstance(payload.get("snapshot_id"), str):
            raise ValueError("Yêu cầu đánh giá không hợp lệ")
        with self.server.review_lock:
            baseline = self.report_for(collection_id, reviewed=False)
            if baseline is None or baseline[1]["collection_id"] != collection_id:
                self.send_json({"error": "Không tìm thấy lượt nhập"}, HTTPStatus.NOT_FOUND)
                return
            path = baseline[0]
            reviewed_path = report_path_with_review(path)
            report = baseline[1] if reviewed_path == path else json.loads(reviewed_path.read_text(encoding="utf-8"))
            if report["status"] not in {"SUCCESS", "PARTIAL_SUCCESS", "CACHED"}:
                raise ValueError("Quá trình xử lý dữ liệu chưa sẵn sàng để đánh giá")
            updated = save_review(self.server.root, path, report, payload["snapshot_id"], payload.get("choices"))
        self.send_json(updated)

    def key_checks(self, collection_id, *, submit=False):
        entry = self.report_for(collection_id, reviewed=False)
        if entry is None or entry[1].get("collection_id") != collection_id:
            self.send_json({"error": "Không tìm thấy lượt nhập"}, HTTPStatus.NOT_FOUND)
            return
        report = entry[1]
        if not submit:
            self.send_json({"checks": key_check_history(self.server.root, report)})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192:
            raise ValueError("Yêu cầu kiểm tra khóa vượt giới hạn hoặc không có nội dung")
        payload = json.loads(self.rfile.read(length))
        # Re-stage and scan within the same processing resource gate; no
        # mutation of report/history, source data, or scoring artifacts.
        try:
            with self.server.processor:
                result = verify_key_check(self.server.root, report, payload, read_config(self.server.config_path))
        except (ValueError, OSError):
            raise
        except Exception as exc:
            # Parser/engine errors must not drop the HTTP connection or expose
            # cell values. The user can retry after verifying the saved input.
            raise ValueError("Không thể đo khóa trên Bronze đã lưu; kiểm tra tệp/cấu hình hoặc nhập lại dữ liệu") from exc
        self.send_json(result, HTTPStatus.CREATED)

    def send_artifact(self, identifier, name):
        row = self.report_for(identifier)
        if row is None:
            self.send_json({"error": "Kết quả chưa sẵn sàng"}, HTTPStatus.NOT_FOUND)
            return
        report_path, report = row
        if name == "report":
            target = report_path
        elif name == "bundle" and report["status"] in {"SUCCESS", "PARTIAL_SUCCESS", "CACHED"}:
            self.send_bundle(report_path, report)
            return
        elif name in report.get("exports", {}):
            target = self.server.root / report["exports"][name]
        elif name.startswith("metadata/"):
            parts = name.split("/")
            path = report.get("metadata", {}).get(parts[1], {}).get(parts[2], {}).get(parts[3]) if len(parts) == 4 else None
            if not path:
                self.send_json({"error": "Không tìm thấy metadata"}, HTTPStatus.NOT_FOUND)
                return
            target = self.server.root / path
        elif name.startswith("manifest/"):
            dataset_id = name.split("/", 1)[1]
            item = next((item for item in report["inputs"] if item.get("dataset_id") == dataset_id), {})
            path = item.get("manifest_path")
            if not path:
                self.send_json({"error": "Không tìm thấy hồ sơ nguồn"}, HTTPStatus.NOT_FOUND)
                return
            target = self.server.root / path
        else:
            table_id, _, key = name.partition("/")
            table = next((item for item in report["tables"] if item["id"] == table_id), {})
            path = table.get("artifacts", {}).get(key)
            if path is None:
                self.send_json({"error": "Không tìm thấy tệp"}, HTTPStatus.NOT_FOUND)
                return
            target = self.server.root / path
        if not target.is_file():
            self.send_json({"error": "Tệp kết quả không còn trên đĩa"}, HTTPStatus.NOT_FOUND)
            return
        with target.open("rb") as handle:
            mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self.send_download(handle, target.name, target.stat().st_size, mime)

    def send_download(self, handle, name, size, mime):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        shutil.copyfileobj(handle, self.wfile, BUFFER)

    def send_bundle(self, report_path, report):
        root = self.server.root
        sources = {"processing_report.json": report_path}
        paths = [
            *report.get("exports", {}).values(),
            *(relative for datasets in report.get("metadata", {}).values() for levels in datasets.values()
              for relative in levels.values()),
            *(item["manifest_path"] for item in report["inputs"] if item.get("manifest_path")),
            *(relative for item in report["tables"] for relative in item["artifacts"].values()),
            *(relative for unit in [*report.get("trust_score_evaluation", {}).get("groups", []),
                                    *report.get("trust_score_evaluation", {}).get("input_results", [])]
              for relative in unit.get("score_artifacts", {}).values()),
        ]
        for relative in paths:
            path = (root / relative).resolve()
            if not path.is_relative_to(root):
                self.send_json({"error": "Đường dẫn tệp kết quả không hợp lệ"}, HTTPStatus.CONFLICT)
                return
            sources[path.relative_to(root).as_posix()] = path
        if any(not path.is_file() for path in sources.values()):
            self.send_json({"error": "Một số tệp kết quả không còn trên đĩa"}, HTTPStatus.CONFLICT)
            return
        if sum(path.stat().st_size for path in sources.values()) + RESERVE > shutil.disk_usage(root).free:
            self.send_json({"error": "Không đủ dung lượng đĩa để tạo ZIP"}, HTTPStatus.INSUFFICIENT_STORAGE)
            return
        with tempfile.TemporaryFile(dir=root / "data/temporary") as handle:
            with ZipFile(handle, mode="w", compression=ZIP_DEFLATED, compresslevel=3) as bundle:
                for name, path in sources.items():
                    bundle.write(path, name, compress_type=ZIP_STORED if path.suffix == ".parquet" else ZIP_DEFLATED)
            size = handle.tell()
            handle.seek(0)
            self.send_download(handle, f"dts-{report['collection_id']}.zip", size, "application/zip")

    def send_quarantine(self, collection_id, table_id, query):
        entry = self.report_for(collection_id)
        if entry is None:
            self.send_json({"error": "Không tìm thấy lượt nhập"}, HTTPStatus.NOT_FOUND)
            return
        item = next((table for table in entry[1]["tables"] if table["id"] == table_id), None)
        if item is None:
            self.send_json({"error": "Không tìm thấy bảng"}, HTTPStatus.NOT_FOUND)
            return
        frame = pl.scan_parquet(self.server.root / item["artifacts"]["quarantine"])
        events = pl.scan_parquet(self.server.root / item["artifacts"]["row_events"]).filter(
            (pl.col("action_taken") == "QUARANTINE") & pl.col("phase").is_in(["cleaning", "transformed"])
        )
        options = events.select(pl.col("error_type").unique().implode(),
                                pl.col("severity").unique().implode()).collect(engine="streaming").row(0)
        kind, severity = query.get("type", [""])[0], query.get("severity", [""])[0]
        if kind:
            events = events.filter(pl.col("error_type") == kind)
        if severity:
            events = events.filter(pl.col("severity") == severity)
        if kind or severity:
            frame = frame.join(events.select(pl.col("source_row_id").alias(ROW_ID)).unique(), on=ROW_ID, how="semi")
        try:
            offset = max(0, int(query.get("offset", ["0"])[0]))
        except ValueError:
            self.send_json({"error": "Số trang không hợp lệ"}, HTTPStatus.BAD_REQUEST)
            return
        rows = frame.slice(offset, 26).collect(engine="streaming").to_dicts()
        # Return a bounded string preview for original cell values.
        for row in rows:
            row["original_record"] = {key: str(value)[:300] if value is not None else None
                                      for key, value in row["original_record"].items()}
        self.send_json({"rows": rows[:25], "has_more": len(rows) > 25, "offset": offset,
                        "error_types": sorted(options[0]), "severities": sorted(options[1])})

    def do_GET(self):
        if not self.allowed_host():
            return
        request = urlsplit(self.path)
        url = request.path
        if url in {"/", "/style.css", "/app.js"}:
            path = ROOT / "web" / ("index.html" if url == "/" else url[1:])
            content = path.read_bytes()
            if url == "/":
                content = content.replace(b"__LOCAL_TOKEN__", self.server.token.encode())
            mime = {"/": "text/html", "/style.css": "text/css", "/app.js": "text/javascript"}[url]
            self.send_data(content, mime + "; charset=utf-8")
            return
        parts = url.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "jobs"]:
            with self.server.lock:
                job = self.server.jobs.get(parts[2])
                payload = {key: job.get(key) for key in
                           ("status", "step", "percent", "report", "error", "overview", "collection_id")} if job else None
                if payload is not None:
                    payload["files"] = job.get("file_status", [])
            self.send_json(payload or {"error": "Không tìm thấy lượt xử lý"},
                           HTTPStatus.OK if payload else HTTPStatus.NOT_FOUND)
        elif len(parts) >= 4 and parts[:2] == ["api", "downloads"]:
            self.send_artifact(parts[2], "/".join(parts[3:]))
        elif len(parts) == 5 and parts[:2] == ["api", "jobs"] and parts[3] == "bronze":
            with self.server.lock:
                job = self.server.jobs.get(parts[2], {})
                table = next((row for row in job.get("overview", {}).get("tables", []) if row["id"] == parts[4]), None)
            if table and (self.server.root / table["bronze_metadata"]).is_file():
                self.send_data((self.server.root / table["bronze_metadata"]).read_bytes(),
                               "application/json; charset=utf-8")
            else:
                self.send_json({"error": "Metadata Bronze chưa sẵn sàng"}, HTTPStatus.NOT_FOUND)
        elif parts == ["api", "settings"]:
            self.send_json({"folder_import": bool(self.server.allowed_folders),
                            "scoring_domains": [["auto", "Tự động"], *DOMAIN_NAMES.items()],
                            "review_definitions": REVIEW_DEFINITIONS,
                            "review_text_fields": GENERAL_TEXT_FIELDS,
                            "review_text_limit": TEXT_LIMIT})
        elif parts == ["api", "history"]:
            with database(self.server.root) as db:
                history = db.execute("SELECT collection_id,run_id,title,status,received_at FROM import_collections "
                                     "ORDER BY received_at DESC LIMIT 100").fetchall()
            self.send_json([dict(row) for row in history])
        elif len(parts) == 4 and parts[:2] == ["api", "collections"] and parts[3] == "key-checks":
            try:
                self.key_checks(parts[2])
            except (ValueError, OSError) as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        elif len(parts) == 3 and parts[:2] == ["api", "collections"]:
            entry = self.report_for(parts[2])
            self.send_json(entry[1] if entry else {"error": "Không tìm thấy lượt nhập"},
                           HTTPStatus.OK if entry else HTTPStatus.NOT_FOUND)
        elif len(parts) == 4 and parts[:2] == ["api", "quarantine"]:
            self.send_quarantine(parts[2], parts[3], parse_qs(request.query))
        else:
            self.send_json({"error": "Không tìm thấy trang"}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.allowed_host():
            return
        if self.headers.get("X-DTS-Token") != self.server.token:
            self.send_json({"error": "Phiên tải lên không hợp lệ"}, HTTPStatus.FORBIDDEN)
            return
        parts = urlsplit(self.path).path.strip("/").split("/")
        try:
            if len(parts) == 4 and parts[:2] == ["api", "collections"] and parts[3] == "key-checks":
                self.key_checks(parts[2], submit=True)
                return
            if len(parts) == 4 and parts[:2] == ["api", "collections"] and parts[3] == "score-review":
                self.assess_score(parts[2])
                return
            if parts == ["api", "jobs"]:
                job_id = uuid.uuid4().hex
                parent = self.server.root / "data/temporary"
                parent.mkdir(parents=True, exist_ok=True)
                directory = tempfile.TemporaryDirectory(prefix=f"upload-{job_id}-", dir=parent)
                with self.server.lock:
                    self.server.jobs[job_id] = {
                        "directory": directory, "files": [], "bytes": 0, "status": "PENDING",
                        "step": "Đang tải tệp", "percent": 0, "busy": False,
                    }
                self.send_json({"job_id": job_id}, HTTPStatus.CREATED)
                return
            if len(parts) != 4 or parts[:2] != ["api", "jobs"]:
                self.send_json({"error": "Không tìm thấy trang"}, HTTPStatus.NOT_FOUND)
                return
            with self.server.lock:
                job = self.server.jobs.get(parts[2])
                if not job or job["status"] != "PENDING" or job["busy"]:
                    raise ValueError("Lượt tải lên đã đóng hoặc đang bận")
                job["busy"] = True
            try:
                if parts[3] == "upload":
                    self.upload(job)
                elif parts[3] == "folder":
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 8192:
                        raise ValueError("Đường dẫn thư mục không hợp lệ")
                    options = json.loads(self.rfile.read(length))
                    if not isinstance(options, dict) or not isinstance(options.get("path"), str):
                        raise ValueError("Đường dẫn thư mục không hợp lệ")
                    paths = folder_inputs(options["path"], self.server.allowed_folders,
                                          self.server.limits["archive_members"])
                    job["files"] = [(path, path.name) for path in paths]
                    job["local_folder"] = True
                elif parts[3] == "start" and job["files"]:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= length <= 32768:
                        raise ValueError("Yêu cầu chấm điểm vượt quá giới hạn")
                    options = json.loads(self.rfile.read(length)) if length else {}
                    domain = options.get("scoring_domain", "auto") if isinstance(options, dict) else None
                    if not isinstance(domain, str) or domain not in {"auto", *DOMAIN_NAMES}:
                        raise ValueError("Lĩnh vực chấm điểm không hợp lệ")
                    job.update(status="RUNNING", step="Đang chờ xử lý", scoring_domain=domain)
                    threading.Thread(target=self.process, args=(job,), daemon=True).start()
                elif parts[3] == "cancel":
                    job["directory"].cleanup()
                    job.update(status="FAILED", step="Đã hủy tải lên",
                               error="Lượt tải lên đã hủy", percent=100)
                else:
                    raise ValueError("Chưa có tệp để xử lý")
            finally:
                with self.server.lock:
                    job["busy"] = False
            self.send_json({"status": job["status"]})
        except (ValueError, OSError) as exc:
            self.close_connection = True
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def upload(self, job):
        filename = unquote(self.headers.get("X-Filename", ""))
        if (not filename or filename in {".", ".."} or PureWindowsPath(filename).name != filename
                or len(filename) > 240 or any(ord(char) < 32 for char in filename)):
            raise ValueError("Tên tệp không hợp lệ")
        length = int(self.headers.get("Content-Length", "-1"))
        limit = self.server.limits
        if length < 0 or job["bytes"] + length > limit["input_bytes"]:
            raise ValueError("Dung lượng tải lên vượt giới hạn")
        if shutil.disk_usage(self.server.root).free < length + RESERVE:
            raise ValueError("Không đủ dung lượng đĩa để nhận tệp")
        if len(job["files"]) >= limit["archive_members"]:
            raise ValueError("Số lượng tệp vượt giới hạn")
        target = Path(job["directory"].name) / f"file_{len(job['files'])}{Path(filename).suffix}"
        self.connection.settimeout(60)
        try:
            with target.open("xb") as output:
                remaining = length
                while remaining:
                    block = self.rfile.read(min(remaining, BUFFER))
                    if not block:
                        raise ValueError("Tải tệp bị gián đoạn")
                    remaining -= len(block)
                    output.write(block)
        except (OSError, ValueError):
            target.unlink(missing_ok=True)
            raise
        job["files"].append((target, filename))
        job["bytes"] += length

    def process(self, job):
        def progress(step, percent):
            with self.server.lock:
                job.update(step=step, percent=percent)
        def observe(value):
            with self.server.lock:
                job["collection_id"] = value["collection_id"]
                job["file_status"] = deepcopy(value["files"])
                if "overview" in value:
                    job["overview"] = deepcopy(value["overview"])
        try:
            with self.server.processor:
                paths, names = zip(*job["files"], strict=True)
                report = process_dataset(paths, self.server.config_path, root=self.server.root,
                                         source_names=None if job.get("local_folder") else names,
                                         progress=progress, observe=observe, scoring_domain=job["scoring_domain"])
            with self.server.lock:
                job.update(status=report["status"], report=report, percent=100)
        except Exception as exc:
            with self.server.lock:
                job.update(status="FAILED", error=str(exc), percent=100, step="Xử lý thất bại")
        finally:
            job["directory"].cleanup()


def serve(port=8765, root=ROOT, config=None, host="127.0.0.1"):
    with Dashboard(port, root, config, host) as server:
        print(f"Dashboard DTS: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

