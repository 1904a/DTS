# Sinh dữ liệu giả lập

Từ thư mục `venv/DTS`, dùng Python của môi trường ảo. Mặc định seed là 42 và tổng số dòng là 10.000.

```powershell
..\Scripts\python.exe -m tests.generators.generate --rows 10000 --seed 42
..\Scripts\python.exe -m tests.generators.generate --domain healthcare --rows 10000
..\Scripts\python.exe -m tests.generators.generate --domain e-commerce --rows 1000 --format ndjson
..\Scripts\python.exe -m tests.generators.generate --target-size 10MB --clean
```

| Lĩnh vực | Bảng mặc định |
| --- | --- |
| General | general |
| Healthcare | patients, doctors, appointments, treatments, prescriptions |
| Finance | customers, branches, accounts, transactions, loans |
| E-commerce | customers, products, orders, order_items, payments, shipments |
| Education | students, teachers, courses, enrollments, grades |

`--rows` là tổng số dòng, chia đều theo bảng. Có thể đặt 1.000, 10.000, 100.000, 1.000.000 hoặc 5.000.000, hoặc giá trị khác với tối thiểu hai dòng mỗi bảng. `--tables` thay đổi số bảng. `--columns` đặt số cột cho từng bảng và cần đủ chỗ cho hợp đồng schema. `--format` nhận CSV, TSV, JSON, NDJSON, Parquet và XLSX. `--target-size` hỗ trợ nhóm định dạng văn bản và điều chỉnh cột payload để đạt gần ngưỡng yêu cầu, chẳng hạn 10MB, 100MB, 500MB, 1GB và 5GB. Manifest lưu số byte thực tế.

`--rates` nhận một mapping YAML, ví dụ bên dưới. Khi có tệp riêng, các loại vắng mặt có tỷ lệ 0. `--clean` tạo hai bản tương đương về giá trị. `--ambiguity` thêm ca biên giá trị và header trong CSV, TSV hoặc XLSX.

```yaml
missing_values: 0.10
invalid_email: 0.02
duplicate_composite_key: 0.01
ambiguous_dates: 0.02
```

Các loại đầy đủ nằm trong `tests/generators/inject.py`. Giá trị sinh bằng NumPy và Faker với seed cố định. Địa chỉ email và URL nằm ở miền thử nghiệm, số điện thoại dùng dải mẫu. Các lỗi cấp dòng được bố trí vào các vị trí khác nhau để giữ đáp án sau khi chèn. Những biến đổi cột có chủ đích được kiểm kê theo giá trị cuối. CSV và TSV lưu giá trị thiếu theo biểu diễn văn bản. Các định dạng có null gốc có thể phân biệt null với chuỗi rỗng. XLSX giới hạn số dòng và số cột theo từng sheet.

Một thư mục chứa `clean_dataset/`, `corrupted_dataset/`, `expected_schema.json`, `expected_relationships.json`, `injected_errors.json`, `expected_results.json` và `generation_config.yaml`. Chỉ đưa các tệp trong thư mục dữ liệu vào pipeline. Các tệp JSON/YAML bên ngoài dùng để kiểm thử.

