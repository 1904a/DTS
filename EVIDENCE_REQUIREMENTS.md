# Bằng chứng và data contract

Sau khi xử lý dữ liệu, mở **Data Trust Score** để đánh giá bổ sung các tiêu chí còn thiếu của General, Y tế hoặc Tài chính. Mỗi tiêu chí có định nghĩa ngắn và ba mức 0, 0,5 hoặc 1, hoặc để chưa biết. Ba trường General **Chủ sở hữu**, **Nguồn đầu vào** và **Giấy phép sử dụng** nhận văn bản. Nội dung do người dùng cung cấp ghi nhận mức 1 theo quy ước có nội dung, chưa xác minh; văn bản trống hoặc chỉ có khoảng trắng vẫn chưa biết, không phải mức 0. Mức số đã chọn tương ứng 0, 50 hoặc 100 điểm tiêu chí trước khi nhân trọng số. Không bắt buộc điền hết; chỉ lưu những mục đã biết. Có thể xóa lựa chọn tự đánh giá để trả về chưa biết. Điểm từ tự đánh giá là giả định của người dùng, không phải kiểm chứng độc lập. Hệ thống không công bố tổng trực tiếp nếu còn căn cứ có điều kiện hoặc khai báo; tổng theo giả định chỉ có khi toàn bộ tiêu chí áp dụng có kết luận và không bị chặn. Hồ sơ cũ 2.0 được giữ nguyên; xử lý lại dữ liệu để dùng hợp đồng 2.1.

Hệ thống lưu riêng phiên bản có đánh giá bổ sung và ghi nguồn điểm là đánh giá của người dùng. Điểm được tính tự động từ metadata giữ nguyên. Nếu có lỗi chặn, quy tắc công bố điểm cuối vẫn áp dụng.

Đặt evidence.json trong configs/scoring hoặc cạnh các policy tùy chỉnh. File là registry do quản trị viên dự án quản lý, với khóa datasets rồi đến SHA-256 tệp nguồn hoặc thành phần ZIP. Có thể giới hạn theo tên bảng bằng khóa tables. Mỗi mục cần source mô tả hồ sơ có thể kiểm tra.

Trong ZIP, datapackage.json được ánh xạ theo resources[].path. Tệp có dạng tên-bảng.csv.metadata.json áp dụng cho thành phần cùng thư mục. Metadata từ các tệp này là bằng chứng khai báo cho tiêu chí tài liệu. Giá trị tự khai về xác minh hoặc data contract bắt buộc cần hồ sơ được quản trị viên xác nhận.

## File rule theo lĩnh vực

| File | Các rule có thể lấy từ lược đồ đi kèm dataset |
| --- | --- |
| [general.rules.yaml](configs/scoring/general.rules.yaml) | Kiểu, cột bắt buộc, khả năng để trống. Từ điển dữ liệu có thể lấy từ phần mô tả khi tất cả cột đều có mô tả. |
| [healthcare.rules.yaml](configs/scoring/healthcare.rules.yaml) | Kiểu, cột bắt buộc, khả năng để trống, giới hạn dưới và trên, tập giá trị cho phép, số chữ số thập phân. |
| [finance.rules.yaml](configs/scoring/finance.rules.yaml) | Các ràng buộc kỹ thuật nêu trên, định dạng giá trị được hỗ trợ và tính duy nhất của trường được khai báo. |

Hệ thống nạp file tương ứng với lĩnh vực đã chọn hoặc nhận diện được. Để chấm theo lược đồ khai báo, đặt `datapackage.json` cùng ZIP và khai báo tài nguyên theo đường dẫn CSV. Mỗi trường nằm trong `resources[].schema.fields`, có `name`, `type`, `description`, `format` hoặc `constraints` khi cần. Ví dụ, cột số tiền có thể khai báo `"type": "decimal", "constraints": {"precision": 2}` khi chuẩn của dataset yêu cầu tối đa hai chữ số thập phân.

Để khai báo một lần cho dataset xác định, thêm mục dưới `datasets` trong file rule, với khóa là SHA-256 của tệp hoặc thành phần ZIP. Mỗi mục dùng cùng cấu trúc với `evidence.json`. Nếu dataset đã có mục trong `evidence.json`, cấu hình đó được ưu tiên. Cột thuộc hợp đồng đã xác nhận dùng quy tắc trong hợp đồng.

Các ràng buộc từ descriptor dùng để đo mức tuân thủ lược đồ mà nguồn khai báo. Chúng không tự xác nhận khóa chính, nguồn, quyền truy cập hay lịch cập nhật, và không tự tạo lỗi chặn. Các ngưỡng nghiệp vụ, số dòng kỳ vọng và lịch cập nhật chỉ được chấm khi có khai báo phù hợp.

Quy tắc số chữ số thập phân đo cách biểu diễn ở Bronze. Kiểu Decimal khi chuẩn hóa sang Silver có thể thêm số 0 ở cuối, nên dùng Silver để đo tiêu chí này có thể báo sai.

| Khóa | Nội dung |
| --- | --- |
| metadata | Mô tả, tài liệu, giấy phép và các giá trị khai báo |
| complete_metadata | Danh sách trường đã kiểm tra trong phạm vi hồ sơ đầy đủ |
| column_metadata | Theo tên cột chuẩn hóa, hỗ trợ title, description, example, rdfType |
| verified_evidence | Mỗi bằng chứng chứa verified, reference và value (khai báo về việc xác minh, không tự kiểm chứng tham chiếu) |
| confirmed | Xác nhận hợp đồng do quản trị viên cung cấp |
| require_source_integrity | Yêu cầu chặn khi checksum nguồn đã xác minh không khớp |
| contract.expected_row_count | Số dòng kỳ vọng xác nhận |
| contract.timestamp_column và frequency_days | Cột thời gian nghiệp vụ và chu kỳ xác nhận |
| contract.freshness_sla_days | Hạn ngày cập nhật theo SLA |
| contract.use_timestamp_as_source_update | Cam kết ý nghĩa cột thời gian tương đương lần cập nhật nguồn |
| contract.columns | Khai báo theo cột, gồm type, required, nullable, min, max, precision, format, regex, allowed_values, reference_distribution, unique, not_before, mandatory |

Precision chỉ số chữ số thập phân tối đa. not_before chỉ tên cột ngày cần đối chiếu. verified_source_checksum được ghi trong verified_evidence. Khóa chính và khóa ngoại xác nhận dùng cấu hình validation hiện có. Mục verified cần tham chiếu đến hồ sơ xác minh thực tế, còn khai báo tài liệu chỉ tạo điểm cho sự hiện diện. Trường ngoài phạm vi tài liệu xác nhận vẫn UNKNOWN.

Các lỗi chặn gồm tệp không đọc được, bảng rỗng, khóa chính xác nhận có NULL hoặc trùng, sai checksum khi yêu cầu đối chiếu và vi phạm ràng buộc bắt buộc. Báo cáo giữ những điểm thành phần đã đo.
