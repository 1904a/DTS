# Ánh xạ metadata DTS8

| Trường thực tế | Phép ánh xạ và phạm vi |
| --- | --- |
| quality.missing_count | Ô thiếu theo chính sách làm sạch, gồm quy ước marker đã cấu hình |
| quality.null_count | Ô NULL, được lưu riêng |
| quality.columns[].missing_count | Độ thiếu trung bình theo cột nghiệp vụ, loại cột kỹ thuật |
| quality.duplicate_row_count | Số bản ghi trùng dư sau khi giữ dòng đầu |
| quality.invalid_count | Số tổ hợp dòng và cột được gắn cờ |
| schema[].inferred_dtype | Kiểu kỹ thuật suy luận. Hợp đồng đã xác nhận cung cấp kiểu khai báo. |
| statistics[].min, max, value_frequency | Thống kê quan sát, kèm cờ ước lượng khi dùng mẫu |
| file.component_file_hash, file.file_hash | SHA-256 của thành phần nguồn hoặc file snapshot thích hợp |
| file.file_size, file.table_origin, file.encoding | Dung lượng byte, tên thành phần nguồn và codec thực tế |
| schema[].distinct_ratio | Distinct trên mọi dòng. Rule uniqueness dùng distinct trên ô có dữ liệu của trường được khai báo unique. |

Adapter đọc aliases từ configs/scoring/metadata_mapping.yaml. Bản ghi có giá trị gốc, giá trị chuẩn hóa, nguồn, phương pháp, trạng thái, phạm vi, snapshot ID và cờ ước lượng. Metadata chuẩn hóa được lưu ở metadata_mapping.json của lần chạy.
