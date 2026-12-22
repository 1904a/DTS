# Ánh xạ DTS8 → DTS3 chỉ dùng bằng chứng từ dataset

Phạm vi gồm General và năm hồ sơ chuyên ngành gốc. Nguồn là bảng Bronze hoặc Silver và metadata DTS8 được tạo từ chính bảng đó. Sử dụng đúng tệp, tên cột, định dạng và phạm vi kiểm tra của tầng được chọn.

**Danh sách chọn gồm 32 tiêu chí trên 6 chế độ.** Trong đó 22 tiêu chí có đường ánh xạ từ metadata bảng và 10 cần phép kiểm tra trên dữ liệu. Healthcare có hai lựa chọn chấm độ đầy đủ dùng cùng đầu vào, nên engine chỉ chọn một trong mỗi lượt nếu có điểm.

| Ký hiệu | Nguồn dùng để chấm |
| --- | --- |
| **M** | Metadata bảng DTS8 có trường tương ứng. Kiểm tra điều kiện riêng của tiêu chí trước khi tính điểm. |
| **Q** | Quét bảng hoặc kiểm tra tệp để tạo số liệu đúng định nghĩa. Một trường hợp đặc biệt là số ô thiếu bằng 0: có thể suy ra tất cả dòng đầy đủ. |

## Trường dữ liệu dùng chung

| Đích trong DTS3 | Nguồn từ hồ sơ DTS8 |
| --- | --- |
| `dataset_metadata.row_count`, `column_count` | Số dòng và cột của cùng bảng, cùng tầng. |
| `dataset_metadata.missing_values` | `quality.null_count.value + quality.empty_string_count.value` nếu cả hai ở trạng thái `exact`. |
| `column_metadata[].missing_values` | `schema[i].null_count + quality.columns[tên_cột_chuẩn].empty_string_count.value`. DTS3 định nghĩa thiếu là null hoặc chuỗi rỗng. |
| `dataset_metadata.duplicate_row_count`, `count_scope` | `quality.duplicate_row_count.value` ở trạng thái `exact`, kèm `count_scope = full_dataset`. |
| `schema_metadata.column_names`, `schema_metadata.schema.fields` | Dựng từ `schema[]` theo thứ tự cột. Bronze dùng tên gốc. Silver dùng tên trường lưu trong Parquet. |
| `column_metadata[].schema_type`, `data_type`, `semantic_data_label` | Từ `inferred_dtype`, `staged_dtype`, `semantic_type`. Bỏ nhãn `Unknown` và `Mixed`. |
| `file_metadata.file_format`, `encoding`, `file_size_bytes` | `file.file_format`, `file.encoding`, `file.file_size`. Khi đánh giá bản phân phối của nguồn, lấy từ Bronze. |
| `quality_evidence.complete_row_count` | Bằng `row_count` nếu số ô thiếu chính xác bằng 0. Trường hợp khác, đếm dòng đầy đủ từ bảng rồi ghi `complete_row_missing_definition = "null_or_empty_string"`. |
| `validation_metadata`, `temporal_metadata` | Kiểm tra cấu trúc trên toàn bảng khi cần. Với độ phủ thời gian, tính min/max từ cột thời gian nghiệp vụ có thể nhận diện trong dữ liệu. |

Giữ trạng thái `UNKNOWN` hoặc `NOT_APPLICABLE` khi thiếu điều kiện chấm. Ví dụ, Parquet không có encoding văn bản cấp tệp. Với Bronze, tên do pipeline sinh cho tệp không header không chứng minh chất lượng header nguồn.

## General · 8 tiêu chí

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `A1` · Kiểu dữ liệu | Q | Kiểu suy luận từ DTS8 là kiểu kỳ vọng kỹ thuật. Quét các giá trị không thiếu để kiểm tra tương thích. General kiểm tra ngày, ngày giờ và boolean ở A2. |
| `A2` · Định dạng | Q | Quét cột có kiểu hoặc tên mà DTS3 nhận diện được định dạng. Nhãn ngữ nghĩa chỉ gợi ý cột cần xem. |
| `CP1` · Đầy đủ ô | M | Số ô có giá trị chia tổng số ô. |
| `CP2` · Đầy đủ dòng | Q | Số dòng không có null hay chuỗi rỗng chia tổng số dòng. |
| `CP3` · Cột có dữ liệu | M | Tỷ lệ cột có số ô thiếu nhỏ hơn số dòng. |
| `CS1` · Trùng toàn dòng | M | Dùng số dòng trùng chính xác trên toàn bảng. |
| `CS2` · Nhất quán cấu trúc | Q | Quét cấu trúc tệp hoặc dùng báo cáo Frictionless toàn bảng hợp lệ. DTS8 hiện lưu báo cáo header lấy mẫu. |
| `CS3` · Nhất quán header | M | Kiểm tra tên trống và tên trùng trên header gốc hoặc tên trường được lưu trong tầng đang chấm. |

## Y tế · 8 tiêu chí lập ánh xạ

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `correctness.data_type_validity` | Q | Kiểm tra giá trị không thiếu theo kiểu kỳ vọng suy luận. |
| `completeness.cell_completeness` | M | Dùng số ô thiếu, số dòng và số cột. |
| `completeness.record_completeness` | Q | Dùng số dòng đầy đủ. Xếp sau `cell_completeness` trong nhóm trùng bằng chứng. |
| `operability.file_readability` | M | Định dạng, số hàng và số cột của bảng đã đọc thành công. |
| `operability.schema_availability` | M | Danh sách cột và định nghĩa trường thu được từ `schema[]`. |
| `operability.column_structure_validity` | M | Kiểm tra header có thật ở Bronze hoặc tên trường của Silver. |
| `operability.data_type_recognizability` | M | Quy đổi `staged_dtype` sang `column_metadata[].data_type` cho đường metadata nội bộ. |
| `operability.structural_integrity` | Q | Đếm hàng sai cấu trúc bằng phép quét toàn bảng hoặc báo cáo kiểm tra toàn bảng tương đương. |

## Tài chính · 2 tiêu chí

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `understandability.column_naming_quality` | M | Kiểm tra tên cột của đúng tầng. Rule đếm tên có ít nhất một ký tự chữ. |
| `understandability.semantic_label_coverage` | M | Dùng nhãn ngữ nghĩa có giá trị do DTS8 suy luận. Dùng đường metadata nội bộ để giữ `semantic_data_label`; parser JSON của DTS3 bỏ trường này. |

## Thương mại điện tử · 2 tiêu chí

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `completeness.cell_completeness` | M | Số ô có giá trị chia tổng số ô. |
| `conformity.data_type_conformity` | Q | Kiểm tra từng giá trị không thiếu theo kiểu kỹ thuật suy luận. |

## Dữ liệu công · 8 tiêu chí

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `accessibility.local_file_readability` | M | Định dạng và kích thước bảng đã đọc được. |
| `accessibility.distribution_format_availability` | M | Định dạng thật của bản phân phối. Dùng Bronze khi đánh giá bản nguồn. |
| `interoperability.machine_readable_format` | M | So định dạng vật lý với danh sách `csv`, `xlsx`, `json`, `parquet` của DTS3. |
| `interoperability.schema_availability` | M | Dựng danh sách cột và schema field. |
| `interoperability.encoding_compatibility` | M | Dùng encoding thật của tệp văn bản. XLSX và Parquet không áp dụng theo rule này. |
| `interoperability.standard_data_type_coverage` | M | Quy đổi `inferred_dtype` theo bộ kiểu DTS3. |
| `contextuality.distribution_size_availability` | M | Dùng byte của đúng bản phân phối. Với Excel nhiều sheet, byte mô tả workbook. |
| `contextuality.temporal_coverage_availability` | Q | Tính min/max trên cột thời gian nghiệp vụ phù hợp trong bảng. Tiêu chí kiểm tra sự hiện diện của khoảng thời gian. |

## Nghiên cứu · 4 tiêu chí

| Tiêu chí DTS3 | Nguồn | Cách ánh xạ |
| --- | --- | --- |
| `accessible.file_readability` | M | Định dạng, số dòng và số cột của bảng đã đọc. |
| `interoperable.machine_readability` | M | Đối chiếu định dạng vật lý với danh sách định dạng hỗ trợ. |
| `interoperable.structured_schema_availability` | M | Dựng schema field từ metadata từng cột. |
| `interoperable.standard_format_compliance` | Q | Dùng định dạng do bộ đọc nhận diện, kết quả đọc toàn bảng và kiểm tra cấu trúc dòng, tên cột. Đối chiếu với danh sách định dạng trao đổi của DTS3. |

## Trọng số của phạm vi chỉ dùng dataset

Giữ trọng số nhóm gốc của DTS3. Khi tính điểm theo phạm vi dataset, chuẩn hóa giữa các nhóm có điểm, rồi tính trung bình theo trọng số nội nhóm của các tiêu chí có điểm. Bảng là tỷ trọng tham chiếu khi mỗi nhóm giữ lại có ít nhất một điểm. Tổng trọng số nhóm còn lại khác với độ bao phủ bằng chứng thực tế của từng bảng.

| Chế độ | Trọng số nhóm giữ lại / tổng gốc | Tỷ trọng tham chiếu sau chuẩn hóa |
| --- | ---: | --- |
| General | 55,2 / 100 | Kiểu và định dạng 37,6812%; đầy đủ 20,1087%; nhất quán 42,2101%. |
| Y tế | 76,9 / 100 | Đúng đắn 34,3303%; đầy đủ 33,0299%; khả năng sử dụng 32,6398%. |
| Tài chính | 12,5 / 100 | Khả năng hiểu 100%, gồm tên cột và độ phủ nhãn. |
| Thương mại điện tử | 60 / 100 | Đầy đủ 83,3333%; tuân thủ 16,6667%. |
| Dữ liệu công | 230 / 405 | Truy cập 43,4783%; liên thông 47,8261%; bối cảnh 8,6957%. |
| Nghiên cứu | 7 / 24 | Truy cập 42,8571%; liên thông 57,1429%. |

Ví dụ, điểm Tài chính trong phạm vi này chỉ mô tả **khả năng hiểu bảng**. Giấy phép, xác minh nguồn, checksum tham chiếu, khóa xác nhận, ràng buộc nghiệp vụ, chuẩn đối chiếu, số bản ghi kỳ vọng và lịch dữ liệu nằm ngoài phạm vi dataset-only. Tiêu chí kiểm toán tiếp tục đứng ngoài phép tính.

## Áp dụng trong DTS8

- Sau khi thêm dataset vào hàng đợi trên dashboard, chọn **Lĩnh vực chấm điểm** rồi bấm **Start Processing**. Xem điểm của bộ dữ liệu và từng bảng trong **Data Trust Score** hoặc tải báo cáo JSON tại tab này.
- [Mô-đun chấm theo lĩnh vực](pipeline/domain_scoring.py) áp dụng trọng số DTS3 theo lĩnh vực đã chọn. Tiêu chí không áp dụng được bỏ qua khi chuẩn hóa trọng số. Biến thể dòng lệnh dùng `main.py process --domain <lĩnh-vực> <dataset>`.
- [Danh sách trắng cho 6 chế độ](configs/dts3_dataset_only.json) ghi mã tiêu chí được giữ và đường đầu vào `profile` hoặc `scan`.
- [Bộ xuất metadata DTS3](pipeline/dts3_metadata.py) chuyển phần metadata đã có. Tiêu chí **Q** cần bước quét bổ sung hoặc dữ liệu gốc đúng tầng. Mục kiểu lưu trữ của Healthcare và nhãn ngữ nghĩa của Finance cần đường metadata nội bộ vì parser JSON của DTS3 bỏ các trường này.
- Danh sách trắng mô tả phạm vi ánh xạ riêng và giữ cấu hình DTS3 gốc để đối chiếu. Đầu vào JSON khai báo có thể cho `assessed_score` trên phần có bằng chứng. `final_trust_score` của đường JSON khai báo vẫn là `null`.
