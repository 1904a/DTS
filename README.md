# DTS · Pipeline dữ liệu và đánh giá độ tin cậy

DTS tiếp nhận dữ liệu bảng, giữ nguyên nguồn trong Bronze, kiểm tra và chuẩn hóa thành Silver Parquet nén ZSTD, lưu sự kiện kiểm tra, Quarantine và lineage. Dashboard chạy cục bộ ở địa chỉ loopback; không cần Docker hay tài khoản cloud.

## Bắt đầu nhanh trên Windows

1. Cài Python 3.12 nếu chưa có, giải nén toàn bộ gói nguồn vào một thư mục riêng.
2. Mở `RUN-DTS.cmd` (lần đầu cần Internet để cài đúng thư viện).
3. Khi terminal báo dashboard sẵn sàng, mở [http://127.0.0.1:8765](http://127.0.0.1:8765).
4. Chọn dữ liệu và lĩnh vực, chạy xử lý. Xem kết quả, chọn bảng và mở Data Trust Score.
5. Tải Silver Parquet hoặc báo cáo khi cần. Không xóa thư mục dữ liệu, metadata, database nếu muốn giữ lịch sử.

Nếu cổng 8765 đã bận, dùng hướng dẫn chạy thủ công bên dưới với `--port 8766`.

Dashboard hỗ trợ nhập nhiều tệp, xem metadata, xuất kết quả và tính Data Trust Score cho General, Y tế và Tài chính. Xem [quy trình nhập dữ liệu](REAL_DATA_IMPORT.md) và [hướng dẫn bằng chứng và rule](EVIDENCE_REQUIREMENTS.md).

## Chạy bằng Docker

Cần Docker Desktop (hoặc Docker Engine) có hỗ trợ Docker Compose. Từ thư mục gốc của dự án, build image và chạy dashboard:

```powershell
docker compose up --build -d
```

Mở [http://127.0.0.1:8765](http://127.0.0.1:8765). Dashboard cho phép tải tệp lên để xử lý. Dữ liệu tải lên và kết quả được lưu trong volume Docker `dts-workspace`, nên vẫn còn sau khi container được tạo lại.

Xem log hoặc dừng dịch vụ:

```powershell
docker compose logs -f dts
docker compose down
```

Compose chỉ publish dashboard trên loopback của máy host. Nếu đổi cổng host, sửa vế trái của mapping `127.0.0.1:8765:8765` trong `compose.yaml`; giữ cổng container ở `8765`. Không mount thư mục dữ liệu nhạy cảm vào máy khác hoặc mở cổng ra mạng công cộng.

Để dùng thư mục workspace trên máy host thay cho volume Docker, thay phần `volumes` của service bằng bind mount, ví dụ `- ./workspace:/workspace`. Docker cần quyền ghi vào thư mục đó. Có thể build image riêng bằng `docker build -t dts .`.

## Sử dụng

Tạo môi trường Python 3.12 và cài thư viện từ thư mục gốc.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Mở dashboard, rồi truy cập [http://127.0.0.1:8765](http://127.0.0.1:8765) để chọn hoặc kéo thả tệp.

```powershell
.\.venv\Scripts\python.exe -B .\main.py serve
```

Xử lý một hoặc nhiều tệp bằng CLI. CLI trả kết quả JSON và trả mã thoát 1 khi lượt xử lý thất bại.

```powershell
.\.venv\Scripts\python.exe -B .\main.py process .\customers.csv .\orders.xlsx
```

Xem nhanh năm dòng từ một tệp bằng lệnh có sẵn. Với Excel, thêm `--sheet` để chọn sheet.

```powershell
.\.venv\Scripts\python.exe -B .\main.py .\orders.xlsx --sheet Orders
```

Hàm Python `pipeline.orchestrator.process_dataset(file_path, config_path=None)` nhận đường dẫn hoặc danh sách đường dẫn. Có thể dùng `--root` trên CLI để lưu kết quả và SQLite ở một thư mục khác.

## Bản cải tiến

- **Trust Score:** còn tiêu chí chưa biết vẫn thấy điểm trên phần đã đánh giá, độ bao phủ và khoảng điểm. Điểm có điều kiện không được gọi là xác minh độc lập; khai báo là tùy chọn. Kết quả cũ được giữ để tham khảo, cần xử lý lại để có hợp đồng điểm 2.1.
- **Đề xuất:** dashboard tổng hợp các nhóm mục đích có bằng chứng, chi tiết theo bảng Silver đang xem.
- **Khóa ghép:** mở Schema, chọn nhiều cột để kiểm tra khóa chính, hoặc chọn các cặp cột để kiểm tra khóa ngoại. Phép đo không tự thay đổi điểm. Nếu xác nhận khóa nghiệp vụ, xem cấu hình để áp dụng vào lượt mới theo [KEY_CHECKS.md](KEY_CHECKS.md).
- **Thực nghiệm:** [kết quả đo và cách diễn giải](experiments/FINAL_RESULTS.md), [mã tái lập](experiments/README.md). Dữ liệu gốc không nằm trong gói mã nguồn.

## Đầu ra

| Vị trí trong workspace xử lý | Nội dung |
| --- | --- |
| `data/bronze` | Tệp nguồn nguyên bản theo định danh dữ liệu và phiên bản nội dung. |
| `data/silver` | Parquet riêng từng bảng và lượt xử lý. |
| `data/quarantine` | Bản ghi gốc đã cách ly và danh sách quy tắc, lý do, mức độ. |
| `metadata/bronze`, `metadata/silver` | Schema, thống kê, chất lượng và nguồn gốc theo từng bảng. |
| `reports/processing` | Báo cáo tổng hợp, lineage và tệp xem trước dành cho dashboard. |
| `reports/validation` | Báo cáo CSV và sự kiện cấp dòng ở định dạng Parquet. |
| `database/pipeline.db` | Danh mục dataset, lượt xử lý, metadata và đường dẫn đầu ra. |

Kết quả Giai đoạn 3 dùng đường dẫn theo collection, nguồn và lượt chạy. [Cấu trúc chi tiết](REAL_DATA_IMPORT.md#luồng-xử-lý-và-đường-dẫn)

Cột `__dts_row_id` là thứ tự 1-based của bản ghi trong bảng đã đọc. Cặp định danh bảng và số dòng trong lineage liên kết một bản ghi Silver hoặc Quarantine với tệp, sheet hoặc mục tương ứng trong Bronze. Các báo cáo vi phạm dùng tham chiếu thay cho giá trị ô. Bản xem trước được lưu riêng để dashboard đọc theo yêu cầu.

Cache dùng SHA-256 của đầu vào, phiên bản pipeline, phiên bản bộ trích xuất metadata và nội dung YAML. Một lần chạy thành công được phục vụ từ cache khi các tệp đầu ra vẫn còn tồn tại với kích thước đã ghi nhận. Khi ứng dụng khởi động lại và xử lý công việc mới, SQLite đánh dấu các lượt bị gián đoạn từ tiến trình cũ là thất bại.

Quyền truy cập dashboard giới hạn ở loopback. Dữ liệu Bronze, Silver, Quarantine và tệp xem trước có thể chứa dữ liệu cá nhân. Chúng nằm trong thư mục xử lý cục bộ.

## Cấu hình

- `configs/pipeline.yaml` chứa phiên bản, giới hạn đầu vào, ngân sách DuckDB, lấy mẫu, nhận diện header và ngưỡng suy luận quan hệ.
- `configs/cleaning_rules.yaml` chứa quy tắc làm sạch, giữ lại, gắn cờ và cách ly. Có thể chọn cột ghép cho phát hiện trùng qua `parameters.columns`.
- `configs/validation_rules.yaml` chứa xác nhận khóa chính qua `confirmed_key.parameters.tables` và khóa ngoại qua `confirmed_reference.parameters.references`. Dùng tên bảng trong báo cáo và tên cột đã chuẩn hóa.
- `configs/semantic_rules.yaml` và `configs/domain_rules.yaml` chứa bằng chứng nhận diện ngữ nghĩa và điều kiện kiểm tra miền giá trị. Có thể đặt regex số điện thoại theo bảng trong `phone_format.parameters.by_table`.

Có thể truyền `--config C:\workspace\rules\pipeline.yaml`. Bộ YAML theo nhóm nằm cạnh tệp cấu hình chính khi dùng cấu hình riêng. Nhóm thiếu tệp sẽ dùng cấu hình đi kèm dự án.

CSV và TSV giữ giá trị văn bản khi đọc lần đầu để bảo toàn mã định danh và số 0 ở đầu. Pipeline suy luận header từ mẫu trên tệp phân cách và từng sheet Excel. Khi mẫu mơ hồ, `ambiguous_header` quyết định cách đọc và metadata ghi nhận việc dùng quy ước dự phòng. JSON hỗ trợ một object hoặc mảng object, NDJSON hỗ trợ một object mỗi dòng. Trường JSON lồng nhau được biểu diễn dưới dạng văn bản JSON. Cột được suy luận từ mẫu rồi kiểm tra trên toàn bảng trước khi ép kiểu. Ngày có nhiều cách diễn giải và giá trị không ép kiểu an toàn được giữ lại. Ngoại lai thống kê và bản ghi trùng được gắn cờ theo mặc định.

Metadata phân biệt số liệu chính xác, ước lượng từ mẫu, không áp dụng, lỗi và không đủ thông tin. Silver dùng cùng cấu hình và ngưỡng ngoại lai đã tính trên Bronze để đối chiếu. Quan hệ suy luận chỉ là ứng viên. Data Trust Score tổng hợp bằng chứng từ Bronze và Silver thành một điểm cuối theo trọng số. Tiêu chí chưa đủ bằng chứng có thể được đánh giá bổ sung trên dashboard.

## Kiểm thử và hiệu năng

Cài thêm thư viện sinh dữ liệu và kiểm thử với `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`.

```powershell
.\.venv\Scripts\python.exe -m pipeline.run --input dataset.csv
.\.venv\Scripts\python.exe -m tests.generators.generate --rows 10000 --seed 42
.\.venv\Scripts\python.exe -m tests.generators.generate --domain healthcare --rows 10000
.\.venv\Scripts\python.exe -m pytest tests/ -v
.\.venv\Scripts\python.exe -m tests.benchmark --rows 100000
.\.venv\Scripts\python.exe -m tests.run_all
```

Giới hạn đầu vào mặc định là 5 GiB tính tổng các tệp nguồn. Định dạng Excel và nội dung giải nén có giới hạn riêng. XLS cần Calamine, còn XLSX được đọc tuần tự bằng openpyxl. Arrow ghi dữ liệu đầu vào theo lô, Polars xử lý ép kiểu và DuckDB thực hiện truy vấn kiểm tra với thư mục spill trên đĩa. Thời gian, bộ nhớ và dung lượng đĩa phụ thuộc số cột, độ rộng dòng, số giá trị khác nhau, số sự kiện và dữ liệu phải giải nén. Báo cáo benchmark ghi mức RSS quan sát tại các mốc xử lý.

Xem [kiến trúc](PIPELINE_ARCHITECTURE.md), [quy tắc làm sạch](CLEANING_RULES.md), [quy tắc kiểm tra](VALIDATION_RULES.md) và [từ điển metadata](METADATA_DICTIONARY.md).

Hướng dẫn [sinh dữ liệu](SYNTHETIC_DATA_GUIDE.md), [kiểm thử](TESTING_GUIDE.md) và [benchmark](BENCHMARK_GUIDE.md).

Lần đo Giai đoạn 1 dùng hai CSV giả lập, tổng cộng 5.211.532.211 byte và 1.616.001 dòng Bronze. Lượt này hoàn tất trong 71,6 giây và xác minh toàn bộ tập ID đầu ra.

## Tệp bàn giao Giai đoạn 2

- Điểm vào mới `pipeline/run.py`.
- Danh mục schema và bộ chèn lỗi `tests/generators/catalog.py` và `tests/generators/inject.py`.
- Điểm vào kiểm thử, đánh giá và benchmark `tests/run_all.py`, `tests/evaluate.py` và `tests/benchmark.py`.
- Ca mới `tests/unit/test_generator.py`, `tests/unit/test_pipeline_components.py` và `tests/integration/test_synthetic.py`. Gói lệnh Python có thêm `tests/__init__.py` và `tests/generators/__init__.py`.
- Bảy tài liệu chuyên đề liên kết ở trên, bộ fixture `data/synthetic/stage2/` và bộ báo cáo Giai đoạn 2 trong `reports/`.
- Tệp cập nhật `pipeline/orchestrator.py`, `pipeline/validation.py`, `configs/pipeline.yaml`, `tests/generators/generate.py`, `tests/generators/benchmark.py`, `requirements-dev.txt` và `README.md`.

## Tệp bàn giao Giai đoạn 3

- Tệp mới `pipeline/collection.py`, `tests/verify_real.py` và `REAL_DATA_IMPORT.md`.
- Tệp cập nhật `pipeline/orchestrator.py`, `pipeline/inputs.py`, `pipeline/relationships.py`, `pipeline/transformation.py`, `pipeline/storage.py`, `pipeline/run.py` và `configs/pipeline.yaml`.
- Dashboard cập nhật `dashboard.py`, `web/index.html`, `web/style.css` và `web/app.js`.

