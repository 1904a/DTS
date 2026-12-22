# Từ điển metadata DTS8

Danh mục metadata pipeline DTS8 hiện có thể xuất. Bronze và Silver có JSON riêng cho từng bảng. Các mục theo định dạng tệp, kiểu cột hoặc rule có thể vắng mặt hoặc có trạng thái thiếu bằng chứng.

## 1. Metadata nguồn và bảng

| Phạm vi | Trường |
| --- | --- |
| Định danh của hồ sơ bảng | `collection_id`, `dataset_id`, `run_id`, `table_name`. Mã `table_id` có trong báo cáo xử lý, các bản xuất cấp bảng và lineage. |
| Kích thước và schema bảng | `row_count`, `column_count`, `column_names`, `schema`, `data_types`, `inferred_types`, `semantic_types`, `candidate_keys`. |
| Các khối của hồ sơ bảng | `file`, `quality`, `statistics`, `sampling`, `outlier_thresholds`. Bronze có thêm `structural_validation`. |
| Tệp | `file_name`, `file_format`, `file_size` tính bằng byte, `file_hash` SHA-256, `dataset_id`. Các trường này có trong mô tả tệp Silver. |
| Nguồn Bronze | `source_path`, `bronze_path`, `ingestion_timestamp`, `processing_status`, `table_origin`, `issues`, `table_list`. |
| Cách đọc dữ liệu | `encoding`, `delimiter`, `has_header`, `header_evidence`, `header_row`, `sheet`, `number_of_sheets` khi có. |
| Thành phần ZIP | `component_path`, `component_file_hash`, `archive_structure[]`, `extracted_files[]`. |

Chi tiết manifest Bronze và các danh sách lồng nhau:

- Manifest bổ sung `original_file_name`, `original_file_path`, `number_of_tables` và `collection_id`. Báo cáo lượt nhập có thể lưu `manifest_path`.
- `archive_structure[]` gồm `path`, `directory`, `bytes`, `compressed_bytes`.
- `extracted_files[]` gồm `member`, `parent`, `file_size`, `file_hash`, `role`, `path`. Các vai trò hiện có là `input` và `documentation`.
- `table_list[]` gồm `table_id`, `table_name`, `rows`, `columns`, `file_format`, `status` và các tùy chọn đọc của bảng như header, sheet hoặc delimiter. Bảng lỗi có thể chỉ mang tên và trạng thái.
- `issues[]` có `location`, `error_type`, `message` khi có. Lỗi ở cấp báo cáo có thể kèm `file_name`.

`file.file_hash` ở Bronze mô tả tệp gốc. Khi tệp gốc là ZIP, `file.component_file_hash` mô tả thành phần được dùng để tạo bảng. `file.file_size` trong hồ sơ bảng có thể là dung lượng thành phần, còn manifest nguồn ghi dung lượng ZIP. Với Excel nhiều sheet, hash và số byte mô tả workbook. `ingestion_timestamp` là lúc DTS8 tiếp nhận.

## 2. Metadata cấp cột

| Nhóm | Trường |
| --- | --- |
| Tên | `schema[].original_column_name`, `schema[].normalized_column_name`. |
| Kiểu | `original_dtype`, `staged_dtype`, `inferred_dtype`, `inference_confidence`, `inference_evidence`. |
| Ngữ nghĩa | `semantic_type`, `semantic_confidence`, `semantic_evidence`. |
| Null và phân biệt | `nullable`, `null_count`, `unique_count`, `distinct_ratio`. |
| Khóa ứng viên | `candidate_primary_key`, `candidate_foreign_key[]` gồm `target_table`, `target_column`, `confidence_score`. |
| Chất lượng từng cột | `quality.columns[tên_cột].empty_string_count`, `whitespace_only_count`, `missing_marker_count`, `missing_count`, `missing_ratio`. |

Kiểu suy luận hiện có là `String`, `Integer`, `Float`, `Decimal`, `Boolean`, `Date`, `Datetime`, `Time`, `Categorical`, `Mixed` và `Unknown`. Nhãn ngữ nghĩa được cấu hình trong [semantic_rules.yaml](configs/semantic_rules.yaml), gồm Identifier, Email, URL, Phone Number, Full Name, Address, Age, Gender, Date of Birth, Timestamp, Currency, Price, Quantity, Percentage, Latitude, Longitude, Postal Code, Country, Boolean, Categorical, Free Text và giá trị dự phòng Unknown.

Bằng chứng kiểu có thể chứa `sample_type_counts` hoặc `leading_zero_count`. Bằng chứng ngữ nghĩa có thể chứa `sample_values`, `name_match`, `value_match_ratio`, `inferred_dtype`, `sample_distinct_ratio`, hoặc bằng chứng kiểu trong trường hợp phát hiện định danh có số 0 ở đầu. `nullable` phản ánh đã quan sát thấy null. `schema[].distinct_ratio` lấy số giá trị khác nhau chia cho tổng số dòng. `unique_count` cấp cột loại null nhưng có thể tính chuỗi rỗng. Các khóa ứng viên là kết quả suy luận.

## 3. Metadata chất lượng cấp bảng

| Nhóm | Trường trong `quality` |
| --- | --- |
| Kích thước | `total_cells`. |
| Null | `null_count`, `null_ratio`. |
| Rỗng và thiếu | `empty_string_count`, `whitespace_only_count`, `missing_marker_count`, `missing_count`, `missing_ratio`. |
| Trùng toàn dòng | `duplicate_row_count`, `duplicate_row_ratio`. |
| Dòng khác nhau | `distinct_count`, `distinct_ratio`. |
| Lỗi dữ liệu | `invalid_count`, `invalid_ratio`, `inconsistent_type_count`, `format_violation_count`, `schema_violation_count`. |
| Ngoại lai thống kê | `outlier_count`, `outlier_ratio`. |
| Ràng buộc khóa đã áp dụng | `primary_key_violation_count`, `foreign_key_violation_count`. |
| Bộ đếm theo cột | `columns`, nhóm trường liệt kê ở mục cấp cột. |

- `missing_count` cộng null, chuỗi rỗng, chuỗi chỉ chứa khoảng trắng và marker cấu hình. Khi ánh xạ sang định nghĩa thiếu của DTS3, dùng **`null_count + empty_string_count`**.
- `duplicate_row_count` đếm số lần xuất hiện dư của các dòng giống nhau toàn bộ. `distinct_count` cấp bảng bằng số dòng trừ số dòng trùng dư.
- Tỷ lệ trùng và tỷ lệ dòng khác nhau dùng số dòng làm mẫu số. Tỷ lệ null, thiếu, vi phạm và ngoại lai ở cấp bảng dùng tổng số ô. Tỷ lệ thiếu cấp cột dùng số dòng.
- Nhóm bộ đếm vi phạm đếm cặp nguồn `(source_row_id, column_name)` khác nhau theo loại sự kiện và pha. `validation_issue_count` trong báo cáo là số sự kiện được ghi, có thể bao gồm nhiều pha. Hai số này có phạm vi đo khác nhau.
- Vi phạm khóa chính và khóa ngoại dựa trên rule đã cấu hình. Khi chưa có bằng chứng hoặc rule tương ứng, metric có thể là `insufficient_information`.

## 4. Metadata thống kê và lấy mẫu

| Nhóm | Trường |
| --- | --- |
| Số học | `statistics[tên_cột].min`, `max`, `mean`, `median`, `standard_deviation`, `variance`, `quantile_25`, `quantile_75`, `iqr`, `skewness`, `kurtosis`. |
| Độ dài chuỗi | `minimum_length`, `maximum_length`, `average_length`. |
| Phân bố giá trị | `mode`, `value_frequency[]` với `count` và `value` khi được phép hiển thị. |
| Lấy mẫu | `sampling.method`, `sampling.sample_rows`, `sampling.population`. |
| Ngưỡng ngoại lai | `outlier_thresholds[rule_id].method`, `fit_layer`, `columns[tên_cột]` gồm cận dưới và cận trên. |
| Kiểm tra header Bronze | `structural_validation.engine`, `sample_rows`, `header_issues[]` gồm `type`, `field_number`. |

Thống kê cấp cột ghi `exact` nếu mẫu bao phủ toàn bảng, và `sample_estimate` nếu chỉ dùng một phần. `standard_deviation` và `variance` dùng công thức mẫu. `value_frequency` trả các giá trị phổ biến trong phạm vi giới hạn cấu hình. Với cột có khả năng chứa thông tin cá nhân hoặc nội dung tự do, DTS8 giữ tần suất và lược giá trị cụ thể. Ngưỡng ngoại lai được thiết lập từ Bronze rồi dùng khi đánh giá Silver.

## 5. Quan hệ giữa các bảng

Mỗi phần tử `relationships[]` chứa `source_table`, `source_column`, `target_table`, `target_column`, `source_table_id`, `target_table_id`, `source_dataset_id`, `target_dataset_id`, `relationship_type`, `confidence_score`, `matching_ratio`, `orphan_record_count`, `confirmed` và `detection_evidence`.

`detection_evidence` chứa `normalized_name_similarity`, `compatible_types`, `source_distinct_ratio`, `target_distinct_ratio`, `source_null_count`, `target_null_count`, `distinct_value_overlap` và `inclusion_dependency`. `relationship_status` tóm tắt trạng thái của collection. Báo cáo quan hệ riêng xuất `status` và `candidates`. `orphan_record_count` ở đây thuộc phép so khớp **quan hệ ứng viên**.

## 6. Metadata kiểm tra, làm sạch và cách ly

| Artifact | Trường |
| --- | --- |
| `row_events` và CSV kiểm tra | `dataset_id`, `run_id`, `table_name`, `source_row_id`, `column_name`, `rule_id`, `rule_version`, `error_type`, `severity`, `original_ref`, `transformed_ref`, `action_taken`, `timestamp`, `phase`, `duplicate_group`. |
| `applied_rules[]` | `rule_id`, `action`, `rows`, `cells`; phép đổi tên cột có thêm `columns` và `version`. |
| Quarantine Parquet | `__dts_row_id`, `original_record`, `rules`, `reasons`, `severities`, `processed_at`, `dataset_id`, `run_id`. `original_record` chứa bản ghi nguồn. |
| Quarantine errors JSON | `source_row_id`, `column_name`, `rule_id`, `error_type`, `severity`, `timestamp`. |
| Tổng hợp xử lý bảng | `bronze_rows`, `silver_rows`, `quarantine_rows`, `column_count`, `modified_rows`, `modified_cells`, `validation_issue_count`, `status`. |

## 7. Lineage, so sánh và báo cáo lượt chạy

- **Lineage.** `collection_id`, `dataset_id`, `run_id`, `table_id`, `source_table`, `source_sheet`, `source_row_id`, `source_file_hash`, `source_component_path`, `source_component_hash`, `silver_file_hash`, `quarantine_file_hash`, `input_schema`, `output_schema`, `column_mapping`, `rules`, `versions`, `row_events`, `changed_cells`, `changed_rows`, `quarantine_rows`, `started_at`, `finished_at`, `status`, `row_identity_verified`.
- **So sánh Bronze–Silver.** Có số dòng, số cột, dung lượng, số và tỷ lệ thiếu, trùng, vi phạm, ngoại lai, số vi phạm kiểu/schema/khóa, số ô và dòng sửa, số dòng cách ly, tỷ lệ dòng giữ lại và trường điểm DTS. Mỗi phép so sánh có `bronze`, `silver`, `absolute_difference`, `relative_difference`, `measurement_method`, `bronze_status`, `silver_status`. Trường `absolute_difference` lưu chênh lệch có dấu `Silver − Bronze`.
- **Thông tin chạy.** `collection_id`, `dataset_id`, `dataset_name`, `version`, `run_id`, `ingestion_timestamp`, `started_at`, `finished_at`, `status`, `total_bytes`, `duration_seconds`, `disk_free_bytes`, `rss_sample_peak_bytes`, `configuration_fingerprint`, `versions`, `stages`, `timings_seconds`. Bản dùng cache có `cached_from_collection_id`. `stages[]` chứa `name`, `percent`, `elapsed_seconds`. `timings_seconds` có thể gồm `ingestion`, `schema_detection`, `profiling`, `validation`, `cleaning`, `silver_writing`.
- **Nội dung báo cáo.** `inputs`, `tables`, `relationships`, `relationship_status`, `errors`, `manifest`, `metadata`, `exports`, `report_path`, `data_trust_score`, `trust_score_evaluation`. Manifest artifact ghi `path`, `size`, `sha256`. Mỗi bảng liên kết tới `bronze_metadata`, `silver_metadata`, `silver`, `quarantine`, `quarantine_errors`, `validation`, `row_events`, `lineage` và `preview`. Preview chứa tên cột và các bản ghi xem trước.
- **Lịch sử SQLite.** `database/pipeline.db` lưu collection, dataset và phiên bản tệp, lần chạy, khóa cache, trạng thái, đường dẫn các artifact, tổng số dòng Bronze/Silver/Cách ly, số sự kiện, kết quả quan hệ và lịch sử rule. Bảng `pipeline_runs` có `cache_key`, `progress` và `error`; `collection_sources` liên kết nguồn qua `file_hash` và `manifest_path`.

## 8. Các bản xuất metadata

| Tệp | Nội dung |
| --- | --- |
| `table_*.json` | Hồ sơ lồng nhau đầy đủ của một bảng Bronze hoặc Silver. |
| `dataset_metadata.json` | `tables`, `rows`, `input_bytes`, `file_hash` theo dataset và tầng. Byte và hash mô tả nguồn đưa vào pipeline. |
| `table_metadata.json`, `column_metadata.json` | Bản xuất theo `table_id` và `table` với các bản ghi metadata chuẩn hóa cấp bảng/cột. |
| `collection_metadata.json` | `input_files`, `table_count`, `input_bytes`, `bronze_rows`, `silver_rows`, `relationship_status`, `relationships`. |
| `schema.json`, `relationships.json`, `cleaning.json`, `bronze_silver_comparison.csv` | Bản tổng hợp schema, quan hệ ứng viên, rule làm sạch và chỉ số đối chiếu. CSV còn có số giây xử lý và đỉnh RSS lấy mẫu của collection. |

Các bản ghi đã chuẩn hóa có `metadata_name`, `metadata_value`, `data_type`, `extraction_method`, `extraction_timestamp`, `extraction_status`, `confidence`, `is_estimated`, `source_table`, `source_column`.

| Trạng thái trong hồ sơ bảng | Trạng thái trong bản chuẩn hóa |
| --- | --- |
| `exact` | `AVAILABLE` |
| `sample_estimate` | `ESTIMATED` |
| `not_applicable` | `NOT_APPLICABLE` |
| `insufficient_information` | `INSUFFICIENT_EVIDENCE` |
| `error` | `EXTRACTION_FAILED` |

## 9. Ví dụ thật và phạm vi dùng để chấm DTS

Ví dụ trên bảng đầu của `archive (1).zip`: [metadata Bronze](metadata/bronze/15cdf3923b4547c9/9fc5609871d261d8566c/1c28d7f4dd964724b653c0d8361e0e71/table_001.json), [metadata Silver](metadata/silver/15cdf3923b4547c9/9fc5609871d261d8566c/1c28d7f4dd964724b653c0d8361e0e71/table_001.json) và [báo cáo lượt xử lý](reports/processing/15cdf3923b4547c9/1c28d7f4dd964724b653c0d8361e0e71/report.json).

Hồ sơ hiện tại có dữ liệu kỹ thuật của bảng và dữ liệu vận hành của pipeline. Giấy phép nguồn, xác minh nhà phát hành, checksum tham chiếu chính thức, phạm vi ngày kỳ vọng, số dòng kỳ vọng và ràng buộc nghiệp vụ cần bằng chứng riêng. Số dòng hoàn chỉnh theo định nghĩa DTS3, kiểm tra định dạng toàn bộ giá trị và kiểm tra cấu trúc từng dòng cần xem điều kiện về phạm vi hoặc quét bổ sung. Trường `data_trust_score` đang thiếu điểm vì DTS8 chưa gọi engine DTS3 trong lượt chạy.

Xem [ánh xạ sáu chế độ chỉ dùng dataset](DTS8_DTS3_CHI_DUNG_DATASET.md) để chọn đúng phần metadata phục vụ chấm điểm.

