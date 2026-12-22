# Công thức Data Trust Score

DTS áp dụng trọng số một lần, sau khi chọn bằng chứng cho từng quy tắc từ Bronze và Silver. Các phép đo của cùng một đầu vào được chọn theo phạm vi của metadata. Mẫu số chỉ dùng lớp đã chọn để mỗi dòng không bị đếm hai lần.

Với General, Y tế và Tài chính, các tiêu chí còn thiếu có thể được người dùng đánh giá theo mức 0, 0,5 hoặc 1 sau khi pipeline chạy. Điểm đóng góp của tiêu chí đánh giá bổ sung bằng mức đã chọn nhân trọng số hiệu lực. Báo cáo ghi rõ nguồn là đánh giá của người dùng, không phải xác minh độc lập. Có thể bỏ qua; null hoặc văn bản trống là chưa biết, khác với 0 được chọn rõ ràng.

Với nhóm có điểm nguồn s và n tiêu chí con, trọng số gốc mỗi tiêu chí con là 100 × s / tổng điểm nguồn / n. Chỉ NOT_APPLICABLE có trọng số hiệu lực bằng 0. Trọng số hiệu lực của phần áp dụng là 100 × trọng số gốc / tổng trọng số gốc của phần áp dụng, gồm cả UNKNOWN.

| Chỉ số | Công thức |
| --- | --- |
| Điểm đóng góp | Trọng số hiệu lực × điểm tiêu chí con / 100 |
| Supported Points | Tổng điểm đóng góp đã có kết luận (gồm cả giả định được phân loại) |
| Coverage | Tổng trọng số hiệu lực của các tiêu chí đã có kết luận |
| Điểm nhóm | 100 × điểm đóng góp đã có kết luận / trọng số có kết luận trong nhóm |
| Độ bao phủ nhóm | 100 × trọng số có kết luận / trọng số hiệu lực của nhóm |
| Assessed Score | 100 × Supported Points / Coverage, khi Coverage dương |
| Khoảng điểm | Supported Points đến min(100, Supported Points + 100 − Coverage) |
| Final Trust Score | Supported Points khi toàn bộ tiêu chí áp dụng được đánh giá bằng quan sát trực tiếp và không có blocker |
| Conditional Score | Supported Points khi đủ kết luận và không có blocker, nhưng có ít nhất một phần có điều kiện, khai báo hoặc tự đánh giá |

Với Coverage 80% và điểm phần đã đánh giá 90, báo cáo JSON ghi 72 điểm có bằng chứng và khoảng 72–92. Khoảng điểm mô tả phần chưa biết dưới các căn cứ và giả định hiện có, không phải khoảng tin cậy thống kê. Dashboard giữ tổng trực tiếp chưa công bố nếu có điều kiện hoặc tự đánh giá; nếu toàn bộ tiêu chí có kết luận, chỉ công bố điểm theo giả định. Khi có blocker, giữ cả hai tổng chưa công bố. Việc công bố điểm dựa trên trạng thái và loại bằng chứng của từng rule. Trọng số và đóng góp được giữ nguyên độ chính xác khi tính toán.

Nhóm bảng xác nhận cộng tử số và mẫu số trước khi tính tỷ lệ. Nếu một thành phần còn thiếu phép đo cần thiết, tiêu chí tương ứng ở cấp nhóm vẫn thiếu bằng chứng.

Hợp đồng JSON 2.1 ghi `rule.evidence_basis` và `evidence_coverage` theo
trọng số: direct (quan sát trực tiếp, không đồng nghĩa kiểm toán bên ngoài),
conditional (phụ thuộc hợp đồng, tham chiếu hoặc suy luận), attested (khai báo
bên ngoài chưa được xác minh độc lập), user (tự đánh giá), unknown (chưa biết).
NOT_APPLICABLE loại khỏi mẫu số. Điểm 0 có căn cứ vẫn là ASSESSED;
thiếu bằng chứng không chuyển thành 0. Các báo cáo 2.0 được giữ nguyên,
không coi điểm cùng tên của hai hợp đồng là tương đương. Chạy lại dataset
để dùng cơ chế đánh giá bổ sung mới.
