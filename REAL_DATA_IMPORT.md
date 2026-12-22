# Giai đoạn 3 · Nhập dữ liệu thực tế

Chạy dashboard từ thư mục `DTS8` rồi mở [dashboard cục bộ](http://127.0.0.1:8765/).

```powershell
.\venv\Scripts\python.exe -B .\venv\DTS\main.py serve
```

Kéo thả hoặc dùng **Browse Files**, kiểm tra hàng đợi rồi nhấn **Start Processing**. Dashboard báo trạng thái từng tệp và hiển thị tổng quan, schema và metadata Bronze khi sẵn sàng. Sau khi xử lý có thể chọn bảng, mở tám tab kết quả, tải từng tệp hoặc tải gói ZIP. Sơ đồ và bằng chứng quan hệ nằm trong tab **Schema & quan hệ**. Các cột khóa suy luận là ứng viên dành cho việc xác nhận sau này.

## Import thư mục tùy cấu hình

Khai báo một hoặc nhiều thư mục nguồn tuyệt đối trong `configs/pipeline.yaml`, rồi khởi động lại dashboard.

```yaml
import:
  allowed_folders:
    - 'C:\workspace\Import'
```

Khi đã cấu hình, ô **Import thư mục được phép** nhận thư mục gốc được phép hoặc thư mục con. Pipeline lấy các tệp dữ liệu được hỗ trợ ở cấp đầu của thư mục được chọn. Cấu hình đi kèm dùng hàng đợi tệp theo mặc định.

Có thể gọi CLI từ `venv/DTS`.

```powershell
..\Scripts\python.exe -m pipeline.run --input 'C:\workspace\archive.zip'
..\Scripts\python.exe -m pipeline.run --folder 'C:\workspace\Import'
```

## Luồng xử lý và đường dẫn

Mỗi lần nhập có một `collection_id`. Một tên tệp nguồn có `dataset_id` ổn định theo tên hiển thị và vị trí giữa các tệp trùng tên. Hash ghi phiên bản nội dung. Một lần chạy có `run_id` và các bảng có `table_id`. Các lần nhập khớp thành phần, SHA-256, cấu hình, phiên bản và độ toàn vẹn kết quả dùng chung lượt chạy. SQLite ghi cả lần nhập lại và liên kết với lượt chạy đã dùng. Khi thành phần collection thay đổi, pipeline tính lại quan hệ và chạy validation trên collection mới.

| Vị trí | Nội dung |
| --- | --- |
| `data/bronze/<collection_id>/<dataset_id>/original/` | Tệp người dùng, giữ nguyên byte. |
| `data/bronze/<collection_id>/<dataset_id>/extracted/` | Thành phần ZIP với tên đường dẫn lưu trữ an toàn. Tên thành phần gốc và hash nằm trong manifest. |
| `data/bronze/<collection_id>/<dataset_id>/manifest.json` | Thông tin tệp, định dạng, thành phần, sheet nếu có, header, bảng và trạng thái. |
| `data/silver/<collection_id>/<dataset_id>/<run_id>/` | Parquet ZSTD riêng từng bảng. |
| `data/quarantine/<collection_id>/<dataset_id>/<run_id>/` | Parquet các dòng cách ly và JSON sự kiện tương ứng. |
| `metadata/{bronze,silver}/<collection_id>/<dataset_id>/<run_id>/` | Metadata JSON cấp nguồn, bảng và cột, cùng JSON đầy đủ của từng bảng. |
| `reports/processing/<collection_id>/<run_id>/` | Báo cáo xử lý, schema, ứng viên quan hệ, đối chiếu CSV, metadata collection, cleaning và lineage. |
| `reports/validation/<collection_id>/<run_id>/` | Kiểm tra CSV và Parquet sự kiện. |
| `database/pipeline.db` | Lịch sử lượt nhập, phiên bản nguồn, lượt chạy và cache. |

Các phép đo metadata ghi thời điểm, phương pháp, trạng thái và nguồn. Giá trị thiếu bằng chứng giữ trạng thái riêng. Thời điểm tiếp nhận mô tả lúc hệ thống đọc nguồn. Tỷ lệ giữ lại lấy số dòng Silver chia cho số dòng Bronze. Chênh lệch tuyệt đối theo đơn vị gốc được trình bày có dấu theo Silver trừ Bronze, và chênh lệch tương đối lấy mức chênh đó chia giá trị Bronze khi có mẫu số.

Tệp Markdown đi kèm trong ZIP được giữ nguyên trong Bronze và đánh dấu `documentation` trong manifest. Pipeline bỏ qua chúng khi nhận diện bảng.

Quarantine chỉ phát sinh khi một quy tắc đang bật yêu cầu cách ly. Pipeline kiểm tra tập ID và đẳng thức số dòng Bronze bằng số dòng Silver cộng Quarantine. Metadata DTS ghi trạng thái chưa đủ bằng chứng khi workspace thiếu mô-đun chấm điểm. Lineage chỉ cung cấp bằng chứng về quá trình xử lý từ khi tiếp nhận.

## Kiểm chứng trên dữ liệu người dùng

`tests.verify_real` đối chiếu hash nguồn và thành phần ZIP, đếm độc lập các bản ghi CSV và kiểm tra toàn bộ ID dòng được lưu. Có thể truyền `--report`, `--original` và `--verify-csv` để chạy lại trên kết quả lưu cục bộ.

Lượt nhập `905f5de6d665447f` xử lý `archive (2).zip` với 9 bảng CSV, 1.550.922 dòng Bronze và 1.550.922 dòng Silver. Lượt đó không có dòng cách ly theo cấu hình đã dùng. Module phân tích ghi nhận 10 quan hệ ứng viên. Đối chiếu độc lập đã kiểm tra hash, số dòng và khả năng đọc Parquet. Lượt tải lại qua HTTP dùng cache và giữ một collection mới với cùng run ID. API tải xuống trả được Silver và gói ZIP kết quả.

[Mở lượt nhập thực tế trên dashboard đang chạy](http://127.0.0.1:8766/?collection=905f5de6d665447f)

Các ứng viên quan hệ và cờ chất lượng là tín hiệu của hệ thống. Dataset được gửi không kèm ground truth đã xác minh. Giao diện lọc Quarantine đã được kiểm tra trên bảng không có dòng cách ly trong lượt nhập này.

