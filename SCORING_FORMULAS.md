# Công thức Data Trust Score

DTS áp dụng trọng số một lần, sau khi chọn bằng chứng cho từng quy tắc từ Bronze và Silver. Các phép đo của cùng một đầu vào được chọn theo phạm vi của metadata. Mẫu số chỉ dùng lớp đã chọn để mỗi dòng không bị đếm hai lần.

Với General, Y tế và Tài chính, các tiêu chí còn thiếu có thể được người dùng đánh giá theo mức 0, 0,5 hoặc 1 sau khi pipeline chạy. Điểm đóng góp của tiêu chí đánh giá bổ sung bằng mức đã chọn nhân trọng số hiệu lực. Báo cáo ghi rõ nguồn là đánh giá của người dùng.

Với nhóm có điểm nguồn s và n tiêu chí con, trọng số gốc mỗi tiêu chí con là 100 × s / tổng điểm nguồn / n. Chỉ NOT_APPLICABLE có trọng số hiệu lực bằng 0. Trọng số hiệu lực của phần áp dụng là 100 × trọng số gốc / tổng trọng số gốc của phần áp dụng, gồm cả UNKNOWN.

| Chỉ số | Công thức |
| --- | --- |
| Điểm đóng góp | Trọng số hiệu lực × điểm tiêu chí con / 100 |
| Supported Points | Tổng điểm đóng góp đã đo |
| Coverage | Tổng trọng số hiệu lực của các tiêu chí đã đo |
| Điểm nhóm | 100 × điểm đóng góp đã đo / trọng số hiệu lực của nhóm |
| Độ bao phủ nhóm | 100 × trọng số đã đo / trọng số hiệu lực của nhóm |
| Assessed Score | 100 × Supported Points / Coverage, khi Coverage dương |
| Khoảng điểm | Supported Points đến min(100, Supported Points + 100 − Coverage) |
| Final Trust Score | Supported Points khi toàn bộ tiêu chí áp dụng đã đo và không có blocker |

Với Coverage 80% và điểm phần đã đánh giá 90, báo cáo JSON ghi 72 điểm có bằng chứng và khoảng 72–92. Dashboard hiển thị điểm cuối khi đủ bằng chứng và không có lỗi chặn. Việc công bố điểm dựa trên trạng thái từng rule. Trọng số và đóng góp được giữ nguyên độ chính xác khi tính toán.

Nhóm bảng xác nhận cộng tử số và mẫu số trước khi tính tỷ lệ. Nếu một thành phần còn thiếu phép đo cần thiết, tiêu chí tương ứng ở cấp nhóm vẫn thiếu bằng chứng.
