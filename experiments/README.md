# Thực nghiệm Data Trust Score có thể tái lập

Kết quả trong `targeted_baseline.json` được đo trên bản gốc 1904a/DTS
(`75cb51d8272a557694838f9e22d12c64e2e27970`), không phải kết quả kiểm thử
của bản cải tiến sau đó. Mã chạy lại sử dụng pipeline của checkout hiện tại.
Không cần tài khoản, mạng Internet hoặc dữ liệu riêng. Kết quả được lưu ở
mức tổng hợp; không xuất bản giá trị thô, dữ liệu cá nhân hoặc ledger từng dòng.

## Câu hỏi nghiên cứu

1. Profiling và kiểm tra có cấu hình nhận diện sai sót dữ liệu ở mức nào?
2. Pipeline Bronze → Silver có bảo toàn dữ liệu nguồn và số lượng bản ghi?
   Chuyển sang Parquet giúp thay đổi kích thước lưu trữ bao nhiêu?
3. Điểm chất lượng cấu trúc tốt có đủ để đảm bảo dữ liệu sử dụng đúng mục
   đích không? Ví dụ: nối nhiều bảng và tính tổng tiền ở mức đơn hàng.

## Cách chạy

Từ thư mục gốc repository, với môi trường Python và thư viện đã cài theo
README (gồm dependencies cho bộ kiểm thử):

```sh
python -m tests.targeted_experiments --output experiments/run.json --rows 1000 --seed 42
python -m pytest -q tests/unit/test_targeted_experiments.py
```

Để đối chiếu báo cáo pipeline Olist thô/sau xử lý do người dùng cung cấp,
thêm các tùy chọn tương ứng (đường dẫn chỉ là ví dụ, không tải dữ liệu):

```sh
python -m tests.targeted_experiments --output experiments/run_olist.json \
  --original-report path/to/original_report.json \
  --clean-report path/to/clean_report.json \
  --olist-original-dir path/to/olist-original-csv \
  --olist-clean-dir path/to/olist-clean-csv
```

Từng tùy chọn Olist là độc lập. Các thư mục CSV cần 3 file tên tiêu chuẩn
Olist orders, items, payments; file order_reviews là tùy chọn. Mã dùng
DuckDB và số tiền kiểu DECIMAL(18,2), không ép NULL thành 0 ở từng đơn.
Kiểm tra tính duy nhất và không NULL của order_id trong bảng orders,
cùng tính hợp lệ của payment_value trước khi đưa kết quả. Báo cáo pipeline
chỉ cộng chỉ số chính xác; chỉ số chưa đủ bằng chứng được lưu null, không
biến thành 0. Dữ liệu tổng hợp sinh trong thư mục tạm và tự xóa sau khi chạy.

## Kết quả baseline đã đo

Môi trường: Linux x86_64, 9 CPU logic, Python 3.12.16, Polars 2.2.0,
DuckDB 2.0.1, PyArrow 27.0.0, Faker 40.83.0. Mỗi cấu hình chạy một lần,
không diễn giải là benchmark thống kê hay tải đồng thời.

### 1. Nhận diện lỗi với ground truth

Sinh 1.000 dòng chia thành 5 bảng y tế, seed 42, cùng một fixture sạch và
fixture có 202 thay đổi do generator ghi nhận. Đối chứng tự động (không khai
báo quy tắc) và cấu hình (khai báo khóa/quy tắc từ schema ground truth).
Bộ `tests.evaluate` đối chiếu bản ghi lỗi ở cấp cell/row với ground truth
riêng, không dùng chính điểm trust score làm nhãn. Các loại lỗi có đơn vị
khác nhau; không cộng TP/FN các dòng để tạo một accuracy toàn hệ thống.

| Loại lỗi | Tự động TP / tổng lỗi | Có cấu hình TP / tổng lỗi | FP tự động / cấu hình |
|---|---:|---:|---:|
| Ô thiếu | 80 / 90 | 90 / 90 | 0 / 0 |
| Dòng trùng toàn bộ | 30 / 30 | 30 / 30 | 0 / 0 |
| Trùng khóa ghép | 0 / 50 | 50 / 50 | 0 / 0 |
| Kiểu dữ liệu sai | 15 / 20 | 15 / 20 | 10 / 10 |
| Vi phạm khóa chính | 0 / 55 | 55 / 55 | 0 / 0 |
| Vi phạm khóa ngoại | 0 / 60 | 60 / 60 | 0 / 0 |
| Vi phạm nghiệp vụ | 4 / 20 | 20 / 20 | 0 / 0 |

Chi tiết precision/recall/F1 từng nhóm có trong JSON, null khi mẫu số
không cho phép tính. Dự đoán quan hệ bảng: 4 TP, 13 FP, 0 FN ở hai mode
(precision 23,53%, recall 100% trên fixture). Đây là ứng viên quan hệ,
không nên coi là khóa ngoại đã xác minh. Lỗi kiểu còn có cả FP và FN.
Thời gian hai mode 3,458 s / 5,435 s; RSS lấy mẫu khoảng 309 / 312 MB.

### 2. Bảo toàn dữ liệu và chuyển đổi định dạng

| Dữ liệu | Số dòng Bronze → Silver | Ô thiếu trước → sau | Dòng trùng trước → sau | Byte trước → sau |
|---|---:|---:|---:|---:|
| Synthetic sạch | 1.000 → 1.000 | 0 → 0 | 0 → 0 | 166.976 → 57.474 |
| Synthetic lỗi | 1.000 → 1.000 | 80 → 80 | 30 → 30 | 166.404 → 59.486 |
| Olist gốc | 1.550.922 → 1.550.922 | 153.288 → 153.288 | 261.831 → 261.831 | 126.186.995 → 43.403.804 |

Không quarantine ở các lượt này; hash nguồn Bronze được kiểm tra trên 2
fixture synthetic. Kích thước là byte file dữ liệu (CSV nguồn và Parquet
Silver), không phải tổng storage của hệ thống; giảm khoảng 65,6% ở Olist.
Giữ nguyên ô thiếu/dòng trùng là chủ ý bảo toàn khi chưa có nghiệp vụ để
quyết định xóa/thay thế; không tuyên bố hệ thống tự làm sạch toàn bộ.
Pipeline Olist gốc mất 37,264 s, RSS peak lấy mẫu 413 MB; đây là kết quả
đo trước tích hợp, không phải bằng chứng triển khai phân tán hay cloud.

### 3. Olist: giá trị thực tiễn của việc kiểm tra khóa và grain

Đối chiếu tổng payment_value ở mức mỗi đơn trong tập delivered. Nối thẳng
orders → items → payments sai khi một đơn có nhiều item và nhiều payment;
nên tổng hợp items và payments theo order_id trước khi nối. Chỉ giữ
đơn có trạng thái delivered làm cohort. Không diễn giải tổng tiền là doanh
thu kế toán: payment_value là số tiền ghi trong chính bộ dữ liệu nên
không có ledger độc lập xác nhận.

| Thước đo | Nối thẳng | Tổng hợp từng bảng rồi nối |
|---|---:|---:|
| Tổng payment_value (BRL) | 19.776.160,44 | 15.422.461,77 |
| Đơn có thanh toán bị bỏ do join | 0 | 0 |
| Đơn đã đối chiếu nhưng sai | 9.634 | 0 |
| Tổng chênh lệch tăng (BRL) | 4.353.698,67 | 0 |

Cohort 96.478 đơn, gồm 1 đơn chưa có bản ghi thanh toán (không biến thành
thanh toán 0). Mức chênh lệch tăng là 28,23% so với tổng tham chiếu.
Kết quả trên hai bản CSV Olist thô và đã làm sạch giống nhau cho phép tính
này; dữ liệu làm sạch không nhất thiết giải quyết sai grain. 40.968 review
có văn bản, phân phối rating [1..5]: [11.424, 3.151, 8.179, 19.142, 57.328].
Comment rỗng có thể là tùy chọn; tỷ lệ thiếu không tự xác định chất lượng
nhãn hay sự phù hợp của mô hình NLP.

Toy fixture 3 đơn chứng minh còn có trường hợp sai bù trừ: nối thẳng tăng
100 ở A, làm mất 100 ở C, tổng cả hai cách vẫn là 250; kiểm tra mỗi đơn mới
phát hiện lỗi. Preaggregate loại bỏ chênh lệch so với chính bảng payments.

Nguồn dữ liệu thật: [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce).
File raw/clean và báo cáo toàn phần không được đóng gói; cung cấp chính
các file đầu vào tương ứng thì có thể tái lập. Không có báo cáo pipeline
đầy đủ của bản clean trong lần đo này: JSON chỉ ghi phép đối chiếu join.
Không tuyên bố đã xác minh nguồn gốc, quyền sử dụng hoặc hiệu quả ML.

## Giới hạn và đánh giá tiếp

Đây là so sánh thực nghiệm có đối chứng, không phải so sánh SOTA. Ground
truth y tế được sinh, không đại diện bệnh án thật. Thử thêm seed, domain,
mức lỗi, tăng bộ sinh dữ liệu tới 1.000/10.000 dòng, chạy lặp độc lập và
ghi median/p95/RSS. Với dữ liệu thật, muốn đánh giá độ chính xác nghiệp vụ
cần quy tắc hoặc audit độc lập; muốn chứng minh sự phù hợp ML cần mục tiêu,
nhãn, split chống leakage, downstream model và metric tương ứng. Không
nên tối đa hóa trust score bằng cách tự điền ownership/security giả định.
