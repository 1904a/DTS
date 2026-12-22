# Kiểm tra khóa đơn hoặc khóa ghép

Sau khi một lượt nhập hoàn tất, có thể chọn bảng và 1–8 cột để kiểm tra
khóa. Đây là kiểm tra chủ động trên **Bronze đã lưu**, không đọc Silver
sau làm sạch. Hệ thống kiểm SHA-256 của hồ sơ và tệp nguồn/thành phần,
đọc lại đúng schema, số dòng, cài đặt đã dùng. Với khóa ghép, đối chiếu
các giá trị theo từng thành phần của tuple, không nối chuỗi thành khóa.

- `missing_rows`: số dòng có ít nhất một thành phần null hoặc chỉ gồm
  khoảng trắng. `duplicate_rows`: mọi dòng trong nhóm tuple đầy đủ bị lặp,
  không chỉ số bản ghi thừa. `duplicate_groups`: số nhóm tuple bị lặp.
- `passed_rows`: số dòng có đủ thành phần và tuple duy nhất trong bảng.
  PASS nghĩa là tất cả dòng đáp ứng phép đo này trên snapshot, không
  chứng minh cột được chọn là khóa nghiệp vụ đúng hoặc ổn định.
- Kết quả ghi riêng theo lượt nhập và có lịch sử; không thay đổi raw,
  Silver, Quarantine, báo cáo, điểm số hoặc khai báo trước đó.

**Áp dụng vào lượt mới nếu đã xác nhận nghiệp vụ:** kết quả kiểm tra khóa
trả mẫu JSON `config_rule`. Gộp `parameters.tables` của mẫu vào rule
`confirmed_key` đã có trong `configs/validation_rules.yaml`; không thay
toàn bộ các bảng/thiết lập khác. Tên bảng phải khớp lượt nhập mới (kể cả
tên ZIP hoặc sheet). Ví dụ:

```yaml
  - rule_id: confirmed_key
    enabled: true
    condition: primary_key
    action: FLAG
    severity: ERROR
    parameters:
      tables:
        olist-v2.zip/olist_order_payments_dataset.csv: [order_id, payment_sequential]
```

Khi chạy pipeline lần mới với cấu hình này, validation, event và tiêu chí
liên quan nếu có trong chính sách sẽ sử dụng khai báo khóa. Ví dụ
`B1.primary_key_integrity` của tài chính. Không tự động áp dụng vào điểm
cũ và không tự tạo xác nhận nghiệp vụ.

## API thử nghiệm local

- POST `/api/collections/{collection_id}/key-checks`, JSON
  `{"run_id":"…","table_id":"table_001","columns":["order_id","sequence"]}`,
  cần header `X-DTS-Token`.
- GET cùng đường dẫn: tối đa 100 kết quả mới nhất thuộc lượt nhập.
- API cũng hỗ trợ lựa chọn khóa tham chiếu ghép: bổ sung
  `"target_table_id":"table_002","target_columns":["order_id","sequence"]`.
  Hai danh sách cột có cùng độ dài, đối chiếu theo thứ tự. Kiểm tra đích
  đủ/duy nhất, đếm dòng nguồn đầy đủ khớp và không khớp bằng giá trị văn
  bản từng cột; dòng nguồn thiếu không kết luận đạt. Chỉ là phép kiểm
  theo lựa chọn, không tự xác nhận quan hệ hay đưa vào cấu hình validation
  foreign-key. Cấu hình foreign-key hiện có vẫn chỉ hỗ trợ từng cột.

Không duyệt mọi tổ hợp cột để đoán khóa ghép: người dùng chọn cột, hệ
thống đo chính xác. Chi phí có thể gồm đọc lại toàn tệp thành phần và
tạo bản staging tạm trong giới hạn DuckDB đã cấu hình. Không đo tốc độ
production hoặc xác nhận quyền, nguồn gốc dữ liệu từ các phép kiểm này.
