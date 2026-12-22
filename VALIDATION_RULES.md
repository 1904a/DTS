# Quy tắc kiểm tra

| Rule hoặc nhóm | Điều kiện |
| --- | --- |
| `completeness` | Null, chuỗi rỗng, khoảng trắng hoặc marker được cấu hình. |
| `schema_conformity`, `mixed_values` | Giá trị không phù hợp kiểu suy luận hoặc kiểu chiếm ưu thế trong một cột pha trộn. |
| `confirmed_key`, `confirmed_reference` | Khóa và tham chiếu được khai báo qua YAML. Khi không có cấu hình, các khóa suy luận vẫn là ứng viên. |
| Email, điện thoại, URL | Regex với ngưỡng ngữ nghĩa. Có thể cấu hình mẫu số điện thoại theo bảng. |
| Tuổi, tọa độ, phần trăm, định danh | Kiểm tra miền hoặc định dạng theo `domain_rules.yaml`. |
| `confirmed_business` | Ràng buộc số `min`/`max` hoặc ngày `not_before` đối chiếu hai cột ngày ISO đã xác nhận. |

Quy tắc `confirmed_business` dùng điều kiện tổng quát. Ví dụ dưới đây khai báo một kiểm tra trong mục `rules` của tệp validation YAML.

```yaml
- rule_id: shipment_date
  condition: confirmed_business
  enabled: true
  severity: ERROR
  action: FLAG
  parameters:
    checks:
      - table: shipments.csv
        column: shipped_on
        not_before: ordered_on
```

Pipeline lưu vi phạm theo pha cùng ID dòng, cột, rule, mức độ, tham chiếu giá trị và hành động. Cấu hình `QUARANTINE` thực thi ở pha chuyển đổi và kiểm tra trước tách. Các phép audit Bronze và Silver ghi lại trạng thái quan sát.

