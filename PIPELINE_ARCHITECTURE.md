# Kiến trúc DTS

```mermaid
flowchart LR
    A[Tệp hoặc nhiều tệp] --> B[Hash và tra cache]
    B --> C[Bronze nguyên bản]
    C --> D[Tách bảng và ghi Parquet tạm]
    D --> E[Schema, ngữ nghĩa và metadata Bronze]
    E --> F[Quan hệ ứng viên và validation Bronze]
    F --> G[Cleaning theo YAML]
    G --> H[Validation sau chuyển đổi]
    H --> I[Silver Parquet ZSTD]
    H --> J[Quarantine]
    I --> K[Metadata Silver và đối chiếu ID]
    J --> K
    K --> L[Lineage, báo cáo và SQLite]
    M[Bộ sinh giả lập] --> A
    M --> N[Đáp án độc lập]
    L --> O[Bộ đánh giá]
    N --> O
```

`pipeline.orchestrator.process_dataset` là điểm vào chung của CLI và dashboard. Pipeline mở tệp đầu vào, cấu hình YAML và kho xử lý. Bộ đánh giá đọc đáp án từ thư mục fixture sau khi pipeline trả kết quả. Cấu hình kiểm thử có xác nhận khai báo khóa và điều kiện nghiệp vụ từ danh mục schema, không đưa đáp án hay nhãn lỗi theo dòng vào pipeline.

Từng bảng có ID dòng `__dts_row_id`. Quarantine giữ bản ghi nguồn, lý do và danh sách quy tắc. Pipeline đối chiếu số dòng và tập ID của Bronze với hợp Silver và Quarantine. SQLite lưu lượt chạy và đường dẫn đầu ra. Cache kiểm tra SHA-256, phiên bản và fingerprint cấu hình trước khi tái sử dụng kết quả hoàn chỉnh. Mỗi lần chạy mới có ID riêng.

Dashboard truy cập cùng API Python. Lượt chạy thất bại lưu trạng thái và nguyên nhân. Giai đoạn tính DTS đọc metadata Bronze/Silver, áp dụng chính sách theo lĩnh vực, lưu kết quả chấm, bằng chứng và lịch sử. Điểm tổng không đồng nghĩa chứng nhận chất lượng hay quyền sử dụng độc lập.

