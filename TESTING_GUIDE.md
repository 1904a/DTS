# Kiểm thử và đối chiếu

Từ thư mục `venv/DTS` chạy các lệnh dưới đây. Môi trường mới cần các thư viện trong `requirements-dev.txt`.

```powershell
..\Scripts\python.exe -m pytest tests/ -v
..\Scripts\python.exe -m tests.run_all
```

`tests.run_all` chạy unit test và integration test, sinh năm fixture nhỏ, chạy đối chiếu hai chế độ và chạy benchmark 100.000 dòng theo mặc định. Dùng `--reuse-benchmark` để đọc lần đo đã lưu, và `--reuse-fixtures` để dùng lại những fixture khớp cấu hình. `--rows`, `--seed`, `--fixtures`, `--output` và `--benchmark-rows` điều chỉnh kích thước và đầu ra.

Bộ đối chiếu dùng sự kiện thực tế ở Bronze. Mode tự động chỉ dùng cấu hình mặc định. Mode có xác nhận dùng YAML riêng khai báo khóa, khóa ghép, marker và quy tắc nghiệp vụ. Các trường hợp phát sinh thêm do thay khóa, trùng toàn dòng hoặc tham chiếu được đối chiếu trên dữ liệu fixture. TN và accuracy chỉ tính khi tập điều kiện biết được. Precision, Recall và F1 có giá trị null khi mẫu số bằng 0. Độ chính xác schema và ngữ nghĩa được tính riêng với độ chính xác phát hiện lỗi.

Báo cáo gồm test summary JSON/Markdown, CSV lỗi/schema/quan hệ/benchmark/so sánh Bronze–Silver, JSON ca lỗi và báo cáo xác thực. [Chỉ mục báo cáo](reports/test_summary.md)

