# Báo cáo kiểm thử Data Trust Score

## Kiểm thử tự động

- Bộ pytest của dự án chạy thành công **53 bài kiểm thử**. Bao gồm đánh giá đủ bằng chứng, thiếu một phần, thiếu hoàn toàn, tiêu chí không áp dụng, lỗi chặn, công thức missing và duplicate, TVD, phân bổ trọng số của sáu lĩnh vực và phân loại theo tín hiệu.
- Kiểm thử tích hợp kiểm tra áp dụng chính sách riêng cho từng bảng trong ZIP, gom nhóm với khóa ngoại xác nhận, snapshot Bronze/Silver, bằng chứng file descriptor, data contract xác nhận, cache tách theo lĩnh vực, lịch sử SQLite và tải báo cáo qua dashboard.
- Sau thay đổi dọn dẹp kết quả khi pipeline thất bại, chạy lại hai bài kiểm thử xử lý một phần và ZIP bị từ chối. Cả hai đều đạt.
- Kiểm tra cú pháp JavaScript của dashboard bằng Node.js. Dashboard phản hồi HTTP 200 và API settings trả tùy chọn Tự động cùng sáu lĩnh vực.

## Chạy thử trên dữ liệu

| Đầu vào | Kết quả |
| --- | --- |
| archive (2).zip | Pipeline thành công với 9 bảng, 1.550.922 dòng Bronze. Nhận diện 1 bảng Thương mại điện tử và 8 bảng General. |
| Hai snapshot của archive (2).zip | Tất cả bảng đều PROVISIONAL ở cả Bronze và Silver. Coverage Bronze từ 22,75% đến 48%. Coverage Silver từ 27,2959% đến 46,9388%. Điểm cuối để trống cho tất cả bảng. |
| CSV có một dòng dư trường trong 101 dòng | Bảng bị chặn do bộ đọc từ chối cấu trúc. Kiểm tra nguồn đo được 1/101 dòng lỗi, tiêu chí cấu trúc đạt khoảng 99,0099 điểm và điểm tin cậy cuối để trống. |

Lệnh chạy bộ kiểm thử từ thư mục dự án là `..\Scripts\python.exe -B -m pytest -q -p no:cacheprovider`. Lệnh kiểm tra dashboard là `node --check web/app.js`.
