# Kết quả thực nghiệm bản DTS cải tiến

## Phạm vi

Nền là [1904a/DTS](https://github.com/1904a/DTS/tree/75cb51d8272a557694838f9e22d12c64e2e27970); giữ quy trình lưu Bronze, chuẩn hóa Silver, Quarantine, metadata, lineage và SQLite. Bản cải tiến bổ sung hợp đồng điểm 2.1, danh mục đề xuất theo bằng chứng, phép kiểm khóa do người dùng chọn. Không tự xác minh quyền sử dụng, ý nghĩa nghiệp vụ hoặc hiệu quả huấn luyện. Không triển khai cloud, không thử trên Windows/Docker; thực nghiệm trên Linux x86_64, Python 3.12, Polars 2.2.0, DuckDB 2.0.1, PyArrow 27.0.0.

## 1. Điểm và độ bao phủ

Tách phần đã đo khỏi phần chưa biết. Điểm trên phần đã đánh giá = 100 × điểm đóng góp / độ bao phủ. Khoảng điểm tổng là [điểm đóng góp, min(100, điểm đóng góp + 100 − độ bao phủ)], không phải khoảng tin cậy thống kê. Chỉ khi đủ trọng số bằng chứng trực tiếp, không bị chặn, mới có điểm tổng trực tiếp. Nếu đủ theo khai báo thì có điểm có điều kiện, không quảng bá như điểm xác minh độc lập.

Đối chứng giả lập: hai tiêu chí đo đạt, trọng số 12%, 17 tiêu chí chưa biết. Điểm tạm tính 100/100 trong 12%, khoảng [12,100], chưa có tổng. Khi tự kê khai toàn bộ phần còn thiếu là đạt bằng dữ liệu giả lập, coverage 100%, điểm có điều kiện 100; tổng trực tiếp vẫn trống, 88% trọng số thuộc khai báo của người dùng. Không phải điểm Olist. Giữ lựa chọn 0 nếu biết tiêu chí không đạt; để trống/bỏ qua hoặc xóa lựa chọn nếu chưa biết.

## 2. Olist nguyên gốc và bản đối chứng Clean

Nguồn: [Olist Brazilian E-Commerce Public Dataset v2](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce/versions/2), CC BY-NC-SA 4.0 do tác giả khai báo. Bản Clean loại dòng trùng hoàn toàn ở bảng địa lý theo giả định thực nghiệm, giữ nguyên tám CSV còn lại; không điền bình luận thiếu. Không đóng gói dữ liệu gốc. Hai lượt CLI chạy **đồng thời** trên cùng máy, mỗi lượt một lần, không dùng để kết luận tăng tốc.

| Chỉ số | Gốc | Clean |
|---|---:|---:|
| Bảng | 9 | 9 |
| Bronze / Silver (dòng) | 1.550.922 / 1.550.922 | 1.289.091 / 1.289.091 |
| Dòng trùng dư sau pipeline | 261.831 | 0 |
| Ô thiếu sau pipeline (định nghĩa whitespace DTS) | 153.288 | 153.288 |
| Quarantine | 0 | 0 |
| Tổng CSV giải nén (byte) | 126.186.995 | 108.670.734 |
| Tổng Silver Parquet (byte) | 43.403.804 | 41.045.746 |
| Thời gian báo cáo (s) | 47,393 | 39,052 |
| RSS đỉnh lấy mẫu (byte) | 398.929.920 | 362.487.808 |
| Bao phủ General mỗi bảng | 36% | 36% |
| Điểm tạm thời riêng geolocation | 95,64 | 100 |
| Trust Score tổng (độc lập) | Chưa công bố | Chưa công bố |

Trên hồ sơ General, 30% trọng số trực tiếp, 6% điều kiện, 64% chưa biết. Điểm tạm tính 100 không chứng minh dữ liệu hoàn hảo. Bronze/Silver giữ số dòng đúng vì rule trùng mặc định FLAG, không xóa dữ liệu. Bản Clean được tạo riêng bên ngoài pipeline để đối chứng. Quarantine 0 không có nghĩa tất cả dữ liệu đúng.

Khuyến nghị dựa trên metadata đã đo: 8 nhóm khảo sát gồm thống kê mô tả, phân loại, hồi quy, thời gian, văn bản, phân cụm, đề xuất theo tương tác, nối bảng. ML cần xác nhận nhãn, phân chia tập, leakage, độ đại diện; quan hệ Bronze cần kiểm lại trên Silver. Không suy kết quả mô hình.

## 3. Kiểm tra khóa và hậu quả phép nối

Trên Bronze Olist gốc:

| Bảng và khóa chọn | Dòng thiếu/trùng | Kết quả |
|---|---:|---|
| items: order_id | 23.787 dòng thuộc nhóm trùng | Không đạt |
| items: order_id + order_item_id | 0/112.650 | Đạt phép đo |
| payments: order_id | 7.407 dòng thuộc nhóm trùng | Không đạt |
| payments: order_id + payment_sequential | 0/103.886 | Đạt phép đo |

Phép đo toàn snapshot không tự xác nhận khóa nghiệp vụ; có thể áp dụng cấu hình cho lượt xử lý mới sau khi xác nhận. Kiểm tra khóa ngoại ghép cũng chỉ là bằng chứng quan sát, không tự ghi cấu hình hoặc sửa điểm. Config foreign-key dùng trong pipeline vẫn chỉ hỗ trợ một cột.

Trên 96.478 đơn đã giao, truy vấn độc lập tổng tiền thanh toán quan sát: 15.422.461,77 BRL. Nối thô orders→items→payments cho 19.776.160,44 BRL, cao hơn 28,23%, sai 9.634 đơn có khớp. Gom từng bảng về cùng mức đơn rồi nối trái cho 0 sai lệch cấp đơn so với số tham chiếu từ payment. Cả gốc và Clean cho cùng kết quả vì các bảng đó giữ nguyên. Không phải số doanh thu quyết toán, không đối soát với sổ kế toán độc lập. Phần đo SQL này chạy trong thí nghiệm riêng, không phải chức năng tự động của dashboard.

## 4. Thử nghiệm lỗi có ground truth

Dùng fixture y tế tổng hợp 1.000 dòng / 5 bảng, seed 42, 202 thay đổi được chèn, đối chiếu theo ledger độc lập. Cấu hình biết trước quy tắc nghiệp vụ, không đưa nhãn lỗi từng dòng cho pipeline.

| Nhóm lỗi | Tự động (TP/số lỗi thật) | Có quy tắc xác nhận |
|---|---:|---:|
| Thiếu | 80/90 | 90/90 |
| Khóa ghép trùng | 0/50 | 50/50 |
| Khóa chính | 0/55 | 55/55 |
| Khóa ngoại | 0/60 | 60/60 |
| Quy tắc nghiệp vụ | 4/20 | 20/20 |

Các nhóm trên không có false positive trong fixture này. Kiểu sai còn 15 TP, 10 FP, 5 FN; nhận diện quan hệ 4 TP/13 FP (precision 23,5%), nên quan hệ suy luận không tự xác nhận. Các tử số, mẫu số theo từng đơn vị kiểm tra, không cộng tất cả để suy số hàng lỗi. Đối chứng không chứng minh tốt hơn SOTA hay sự cố production.

Mã tái lập: [README.md](README.md); JSON tổng hợp [enhanced_validation.json](enhanced_validation.json) và baseline [targeted_baseline.json](targeted_baseline.json). Các lần đo có thể thay đổi theo máy.

## 5. Kiểm thử tích hợp

- 72/72 kiểm thử Python (pytest với dependencies đã khóa), bao gồm HTTP, xử lý pipeline và quy tắc điểm/khóa/bằng chứng.
- Kiểm tra cú pháp JavaScript và bộ kiểm thử DOM chức năng. Chromium thật: mở kết quả Olist, xem danh mục 8 hướng sử dụng, kiểm tra khóa ghép payment và khôi phục lịch sử khi tải lại; mở tệp giả lập riêng, bỏ qua tiêu chí, khai báo 0 rõ ràng và xóa khai báo, hiện đúng tổng có điều kiện giả lập.
- Kiểm tra khóa ngoại trên Chromium, chọn payment.order_id → orders.order_id trên Olist gốc: 103.886/103.886 dòng khớp, không có orphan; không xác nhận ý nghĩa nghiệp vụ hoặc tự ghi config.
- Không lỗi JavaScript trong các luồng kiểm thử kể trên. Chưa kiểm thử trực tiếp trên Windows, chưa triển khai production.
