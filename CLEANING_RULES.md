# Quy tắc làm sạch

Khai báo ở `configs/cleaning_rules.yaml`. Điều kiện, tham số, hành động, ngưỡng tin cậy, độ ưu tiên và phiên bản là cấu hình YAML.

| Rule | Mặc định | Hành vi |
| --- | --- | --- |
| `normalize_columns` | NORMALIZE | Tạo tên snake_case, giải quyết tên rỗng hoặc trùng và ghi ánh xạ cột. |
| `missing_marker` | NORMALIZE | Đổi chuỗi rỗng và chuỗi chỉ có khoảng trắng thành null. Có thể khai báo marker bổ sung. |
| `safe_cast` | CAST | Thử kiểu suy luận trên toàn cột rồi mới ép kiểu. Giữ cột gốc khi có giá trị không ép an toàn. |
| `exact_duplicate` | FLAG | Phát hiện bản ghi trùng và lưu ID nhóm. Có thể khai báo tổ hợp cột hoặc cách ly bản ghi thứ hai trở đi. |
| `statistical_outlier` | FLAG | IQR với hệ số 1,5 mặc định. Hỗ trợ z-score, modified z-score và ngưỡng miền đã cấu hình. |

ID có số 0 đầu, số thập phân vượt precision và ngày mơ hồ được bảo toàn. Quy tắc thiếu dữ liệu hiện có giữ nguyên null và không bù giá trị. Việc loại khỏi Silver xảy ra khi điều kiện có cấu hình `QUARANTINE` và ở pha được áp dụng. Giá trị ngoại lai thống kê được giữ cùng ghi nhận.

Trong đánh giá có cấu hình, YAML riêng thêm marker `N/A` và quy tắc trùng khóa ghép từ hợp đồng dữ liệu giả lập. Tệp mặc định vẫn dùng các tham số trong bảng.

