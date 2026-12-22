# Kiến trúc Data Trust Score

Pipeline DTS8 tiếp tục đọc dữ liệu, tạo profile, làm sạch và xuất Bronze, Silver, Quarantine. Điểm tích hợp nằm trong pipeline/scoring_integration.py. Package scoring đọc hai snapshot và chọn một phép đo cho mỗi đầu vào của quy tắc trước khi tính điểm chung.

Metadata thuộc tệp nguồn như định dạng, mã hóa, checksum và cấu trúc dòng lấy từ Bronze. Chỉ số dữ liệu ưu tiên bằng chứng hợp lệ ở Silver và dùng Bronze khi Silver thiếu phép đo. Hồ sơ nguồn và bằng chứng sau xử lý đều được lưu trong metadata_mapping.json để đối chiếu với phép đo đã chọn.

Bộ nhận diện dùng từ điển Anh–Việt cấu hình được. Các tín hiệu gồm tên dataset, bảng, cột, kiểu ngữ nghĩa, mô tả, mẫu kiểu dữ liệu và quan hệ. Chọn chính sách chuyên ngành khi đủ tín hiệu phân biệt. Trường hợp còn lại dùng General. Người dùng có thể ghi đè lĩnh vực trên dashboard hoặc qua tùy chọn CLI --domain.

Ba chính sách General, Y tế và Tài chính nằm trong configs/scoring cùng registry quy tắc, bảng ánh xạ và ngưỡng. Đặt thư mục scoring cạnh pipeline.yaml khi dùng cấu hình riêng. Bản ghi điểm cuối của mỗi bảng hoặc nhóm nằm tại scores/{collection_id}/{dataset_id}/{run_id}/{table_id}/final_score.json. SQLite lưu scoring_runs, scoring_policies, criterion_scores, rule_scores, scoring_evidence, scoring_blockers và scoring_history.

Quan hệ được xác nhận trong cấu hình validation tạo nhóm khi các bảng cùng lĩnh vực. Quan hệ gợi ý chỉ làm tín hiệu nhận diện. Với các bảng độc lập, collection hiển thị phân bố và trạng thái từng bảng. Cache kiểm tra hash dữ liệu, cấu hình pipeline, lĩnh vực, fingerprint của chính sách và bằng chứng, ngày tham chiếu và các artifact hiện còn trên đĩa.
