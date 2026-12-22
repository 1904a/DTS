# Ánh xạ 94 tiêu chí DTS3 sang metadata hiện có của DTS8

Phạm vi gồm Healthcare, Finance, E-commerce, Public Data và Research. Bảng đối chiếu dựa trên cấu hình và mã chấm trong `DTS3_scoring.zip`, cùng tệp metadata cấp bảng Bronze và Silver mà DTS8 đã xuất cho hai ZIP thực tế. Mỗi ánh xạ áp dụng cho **một bảng, một tầng, một lần chạy**.

Xem [ánh xạ chỉ dùng dataset](DTS8_DTS3_CHI_DUNG_DATASET.md) để lấy danh sách tiêu chí có thể tính từ bảng hoặc hồ sơ kỹ thuật của bảng trong cả sáu chế độ, bao gồm General.

## Cách đọc trạng thái

| Ký hiệu | Ý nghĩa |
| --- | --- |
| **M** | Metadata cấp bảng của DTS8 đủ để ánh xạ hoặc tính đại lượng đầu vào tương đương. Việc đạt rule còn phụ thuộc giá trị thực tế và đường nhận metadata của DTS3. |
| **Q** | Có nguồn để quét lại dữ liệu hoặc chạy phép kiểm tra bổ sung. Metadata JSON hiện tại chỉ cung cấp một phần đầu vào. |
| **B** | Cần bằng chứng hoặc cấu hình được xác nhận, chẳng hạn chuẩn tham chiếu, lịch nghiệp vụ hoặc tài liệu nguồn. Một số tiêu chí còn cần quét dữ liệu sau khi có bằng chứng. |
| **A** | Tiêu chí kiểm toán. Hồ sơ chuyên ngành loại tiêu chí này khỏi phép tính điểm. |

**Tổng đối chiếu:** 18 tiêu chí có đường ánh xạ từ metadata hiện có, 6 cần quét hoặc kiểm tra bổ sung, 65 cần bằng chứng, 5 chỉ dùng để kiểm toán. Đây là số lượng tiêu chí theo loại đầu vào, độc lập với trọng số và điểm chấm thực tế.

## Đường dẫn chuyển đổi dùng chung

| Trường DTS3 | Nguồn DTS8 và phép chuyển đổi |
| --- | --- |
| `dataset_metadata.row_count`, `column_count` | `row_count`, `column_count` từ JSON metadata cấp bảng của đúng tầng. |
| `dataset_metadata.missing_values` | `quality.null_count.value + quality.empty_string_count.value` khi cả hai có trạng thái `exact`. DTS8 `quality.missing_count` còn gồm khoảng trắng và marker. |
| `column_metadata[].missing_values` | `schema[i].null_count + quality.columns[normalized_column_name].empty_string_count.value`. Ghép cột theo thứ tự vật lý. |
| `dataset_metadata.duplicate_row_count` | `quality.duplicate_row_count.value` với `status = exact` và `count_scope = full_dataset`. Đây là trùng toàn dòng, có mẫu số khác phép trùng khóa giao dịch. |
| `schema_metadata.column_names`, `schema_metadata.schema.fields` | Bronze dùng `schema[].original_column_name`. Silver dùng `schema[].normalized_column_name`. Giữ thứ tự; `column_names` của DTS8 được dùng để đối chiếu khóa chuẩn hoá. |
| `column_metadata[].schema_type`, `data_type` | `schema[].inferred_dtype` cung cấp kiểu kỳ vọng suy luận. `schema[].staged_dtype` cung cấp kiểu lưu trữ. Adapter dùng bảng quy đổi kiểu và để trống khi không xác định. |
| `column_metadata[].semantic_data_label` | `schema[].semantic_type` nếu có nhãn có nghĩa. Giữ `semantic_confidence` trong thông tin nguồn ánh xạ. Đây là nhãn suy luận và chỉ hỗ trợ kiểm tra độ phủ nhãn. |
| `file_metadata.file_format`, `encoding`, `file_size_bytes` | `file.file_format`, `file.encoding`, `file.file_size`. Với Excel, dùng đuôi tệp vật lý để xác định `xlsx` hoặc `xls` nếu có. Bronze trong ZIP dùng thông tin của thành phần. Với workbook nhiều sheet, số byte là kích thước workbook. |
| `file_metadata.sha256` | Bronze trong ZIP dùng `file.component_file_hash`, Bronze tệp đơn dùng `file.file_hash`, Silver dùng `file.file_hash` của Parquet đầu ra. Checksum chính thức để đối chiếu vẫn là bằng chứng riêng. |
| Quan hệ, kiểu diễn giải và ràng buộc nghiệp vụ | DTS8 `candidate_foreign_key` và `report.relationships` giữ `confirmed: false`. Nhãn ngữ nghĩa, khoá ứng viên và khoảng min/max thống kê có thể gợi ý kiểm tra. Các trường khai báo như `constraints`, `rdfType`, `foreignKeys` và `quality_evidence.relationships` cần nguồn xác nhận riêng. |

Adapter xuất hồ sơ khai báo cho DTS3. Đường `score_file` của DTS3 nhận bộ đếm, tên, kiểu kỳ vọng và thông tin tệp, nhưng lọc `column_metadata[].data_type`, `column_metadata[].semantic_data_label` và các trường mở rộng như `schema.fields[].rdfType`. Vì vậy các tiêu chí đọc kiểu lưu trữ hoặc nhãn ngữ nghĩa cần đường metadata nội bộ giữ đúng trường. Mức **M** mô tả khả năng ánh xạ nguồn, không cam kết có điểm qua API JSON.

## Y tế · 17 tiêu chí

| Mã tiêu chí DTS3 | Trạng thái | Nguồn DTS8 và bước còn thiếu |
| --- | --- | --- |
| `correctness.data_type_validity` | Q | `schema[].inferred_dtype` → `schema_type`. Quét các ô không thiếu của cùng bảng và tầng để kiểm tra từng giá trị. `quality.inconsistent_type_count` là số lỗi, thiếu mẫu số và phạm vi rule tương đương. |
| `correctness.schema_constraint_compliance` | B | `schema[]` có tên và kiểu. Bổ sung `column_metadata[].constraints` được xác nhận cho min/max, độ dài hoặc mẫu, rồi quét giá trị. |
| `correctness.domain_range_validity` | B | `statistics.*.min/max` là quan sát. Cần `healthcare_ranges` đã xác nhận theo tên cột và kiểm tra từng giá trị trong phạm vi áp dụng. |
| `correctness.categorical_value_validity` | B | Schema và `statistics.*.value_frequency` giúp tìm cột. Cần danh mục `constraints.enum` do nguồn hoặc nghiệp vụ xác nhận. |
| `correctness.logical_value_validity` | B | `column_names` là căn chỉnh cột. Bổ sung `cross_field_rules` có phạm vi rõ ràng, rồi quét dữ liệu. |
| `completeness.cell_completeness` | M | Dùng `row_count × column_count` và số null cộng chuỗi rỗng toàn bảng. |
| `completeness.required_field_completeness` | B | Đã có tên, số dòng và số thiếu theo cột. Cần `required_columns` hoặc `constraints.required` đã xác nhận cho đúng bảng. |
| `completeness.record_completeness` | Q | Có số dòng và tổng số ô thiếu. Nếu số ô thiếu bằng 0 thì tất cả dòng đều đầy đủ. Trường hợp khác, đếm dòng có ít nhất một null hoặc chuỗi rỗng từ dữ liệu gốc; tổng số ô thiếu không xác định được số dòng thiếu. |
| `completeness.expected_record_coverage` | B | `row_count` là số thực tế. Cần `expected_row_count` từ phạm vi nghiệp vụ. |
| `operability.file_readability` | M | `file.file_format`, `row_count`, `column_count` của bảng đã đọc thành công. |
| `operability.schema_availability` | M | Dựng `schema_metadata.schema.fields` và `column_names` từ `schema[]`. Đây là schema do DTS8 thu được. |
| `operability.column_structure_validity` | M | Dùng tên header gốc của Bronze có header, hoặc tên trường Parquet của Silver. `structural_validation.header_issues` bổ trợ nếu khớp mã lỗi và vị trí. Với tệp được đọc ở chế độ không header, tên do hệ thống cấp không chứng minh chất lượng header nguồn. |
| `operability.data_type_recognizability` | M | `staged_dtype` → `column_metadata[].data_type` cho đầu vào nội bộ. Đây là kiểu lưu trữ nhận diện được. |
| `operability.structural_integrity` | Q | `structural_validation.header_issues` chỉ phản ánh kiểm tra header trên mẫu. Cần phép đếm hàng sai cấu trúc toàn bảng hoặc báo cáo Frictionless thu đủ số hàng và lỗi. |
| `timeliness.data_freshness` | B | Ngày trong `schema[].semantic_type` có thể gợi ý cột. Cần yêu cầu freshness và timestamp nghiệp vụ trước khi lấy ngày cuối và áp dụng ngưỡng tuổi hoặc dải điểm của rule. |
| `timeliness.temporal_continuity` | B | Metadata thống kê hiện tại thiếu các thời điểm riêng biệt. Cần xác nhận dữ liệu theo kỳ, `frequency_days` và nguồn thời gian rồi quét các kỳ có quan sát. |
| `timeliness.update_frequency_compliance` | B | Đầu vào như trên, sau đó kiểm tra khoảng cách giữa các quan sát kế tiếp theo quy tắc cadence. |

## Tài chính · 23 tiêu chí

| Mã tiêu chí DTS3 | Trạng thái | Nguồn DTS8 và bước còn thiếu |
| --- | --- | --- |
| `relevance.required_financial_field_coverage` | B | `column_names` phục vụ đối chiếu với `financial_required_columns` đã xác nhận. |
| `relevance.semantic_field_identification` | B | `schema[].semantic_type` là nhãn suy luận. Rule cần `financial_semantic_review` có xác minh và số kiểm tra, số đạt. |
| `relevance.temporal_scope_relevance` | B | Cần cột thời gian nghiệp vụ, khoảng thực tế lấy từ dữ liệu và khoảng `expected_start` / `expected_end` theo phạm vi báo cáo. |
| `faithful_representation.financial_data_completeness` | B | Đã có số dòng và số thiếu theo cột. Cần `financial_required_columns` để chọn mẫu số các ô bắt buộc. |
| `faithful_representation.duplicate_transaction_detection` | B | `candidate_keys` gợi ý cột; `quality.duplicate_row_count` đếm trùng toàn dòng. Cần `transaction_key` xác nhận rồi đếm trùng trên khoá giao dịch đầy đủ. |
| `faithful_representation.financial_constraint_compliance` | B | Tên, kiểu và thống kê hỗ trợ chọn cột. Cần `financial_constraints` hoặc schema nguồn khai báo giới hạn độ dài, mẫu hoặc danh mục. |
| `faithful_representation.numeric_precision_compliance` | B | `staged_dtype` có thể cho biết kiểu Decimal lưu ở một tầng. Cần `decimal_places_by_field` xác nhận rồi kiểm tra số chữ số thập phân trên giá trị. |
| `faithful_representation.financial_value_plausibility` | B | `statistics.*.min/max` mô tả dữ liệu quan sát. Cần `financial_ranges` hoặc giới hạn schema và phép kiểm tra từng giá trị. |
| `comparability.data_type_consistency` | B | Kiểu từ `schema[].inferred_dtype` là vế hiện tại. Cần `reference_schema.fields[].type` cho so sánh theo tên. |
| `comparability.format_consistency` | B | Cần định dạng khai báo cho các cột hiện tại và `reference_schema.fields[].format`. Encoding hoặc kiểu lưu trữ không thay thế định dạng trường. |
| `comparability.numeric_precision_consistency` | B | Cần `precision_comparison` đã xác minh với `verified`, `checked_count` và `passed_count`. |
| `comparability.schema_compatibility` | B | `column_names` là vế hiện tại. Cần `reference_schema.fields[].name` làm danh mục đối chiếu. |
| `verifiability.file_integrity_verification` | B | Có SHA-256 đúng tệp đang xét. Bổ sung `reference_checksum` từ nguồn tin cậy của cùng tệp. |
| `verifiability.source_traceability` | B | `file.source_path`, hash và lineage truy vết xử lý tại DTS8. Cần `descriptor.sources` hoặc `source_citation` cho xuất xứ dữ liệu. |
| `verifiability.processing_reproducibility` | A | Báo cáo DTS8 có `run_id`, `versions` và lineage. Chúng là thông tin truy vết cục bộ. |
| `verifiability.extraction_configuration_availability` | A | `report.configuration_fingerprint` là dấu vân tay cấu hình DTS8, có thể ghi cùng hồ sơ kiểm toán. |
| `timeliness.financial_data_freshness` | B | Cần dấu thời gian nghiệp vụ hoặc `source_updated_at` xác nhận và yêu cầu freshness. `file.ingestion_timestamp` ghi thời điểm tiếp nhận. |
| `timeliness.reporting_period_continuity` | B | Cần lịch báo cáo và các kỳ quan sát thực tế sau khi đọc cột thời gian đã xác nhận. |
| `timeliness.reporting_frequency_compliance` | B | Cần lịch báo cáo và khoảng cách thời gian giữa các quan sát đủ điều kiện. |
| `understandability.column_naming_quality` | M | Ánh xạ tên cột của đúng tầng. Rule DTS3 đếm tên có ít nhất một ký tự chữ cái. |
| `understandability.field_description_coverage` | B | Metadata DTS8 có tên, kiểu và thống kê. Cần mô tả từng trường trong tài liệu nguồn. |
| `understandability.data_type_documentation` | B | Cần `documented_schema` từ nguồn; kiểu suy luận hoặc kiểu lưu trữ phục vụ các kiểm tra kỹ thuật khác. |
| `understandability.semantic_label_coverage` | M | Dùng `schema[].semantic_type` có nhãn, bỏ `Unknown`, giữ confidence và đánh dấu là suy luận DTS8. Dùng đường metadata nội bộ bảo toàn `semantic_data_label`. |

## Thương mại điện tử · 12 tiêu chí

| Mã tiêu chí DTS3 | Trạng thái | Nguồn DTS8 và bước còn thiếu |
| --- | --- | --- |
| `completeness.mandatory_attribute_completeness` | B | Đã có tên và số thiếu theo cột. Cần danh mục thuộc tính bắt buộc hoặc schema có `required`. |
| `completeness.product_record_completeness` | B | Cần `product_record_scope_confirmed` để xác định một dòng là bản ghi sản phẩm. Sau đó dùng số dòng hoàn chỉnh, quét lại nếu số ô thiếu lớn hơn 0. |
| `completeness.cell_completeness` | M | Dùng số dòng, số cột và số ô thiếu theo định nghĩa DTS3. Đây là lựa chọn dự phòng trong nhóm trùng bằng chứng về thiếu dữ liệu. |
| `accuracy.product_price_plausibility` | B | Min/max và ngoại lai trong DTS8 hỗ trợ xem xét. Cần `product_price_rules` để gán cột giá và khoảng được phép. |
| `accuracy.quantity_validity` | B | Cần `product_quantity_rules` xác nhận cột số lượng và cận hợp lệ, riêng với vai trò giá. |
| `accuracy.product_attribute_range_validity` | B | Cần `product_attribute_ranges` xác nhận thuộc tính và cận, riêng với vai trò giá và số lượng. |
| `accuracy.categorical_value_validity` | B | Phân bố quan sát hỗ trợ xem xét. Cần tập giá trị hợp lệ khai báo trong `constraints.enum`. |
| `accuracy.reference_accuracy` | B | Cần `verified_reference_comparison` với số được kiểm tra, số đạt và trạng thái xác minh. |
| `conformity.data_type_conformity` | Q | Kiểu kỳ vọng suy ra từ schema DTS8. DTS3 cần quét lại giá trị ở đúng tầng. |
| `conformity.format_conformity` | B | Nhãn ngữ nghĩa gợi ý cột cần kiểm tra. Cần `field_format` được xác nhận cho kiểu chuỗi và phép kiểm tra các giá trị. |
| `conformity.allowed_value_compliance` | B | Cần danh mục `constraints.enum` được công bố, sau đó quét giá trị. |
| `conformity.schema_compliance` | B | Dùng DTS8 schema để căn cột. Cần `product_schema_rules` hoặc ràng buộc schema như cận, độ dài hay regex. |

## Dữ liệu công · 24 tiêu chí

| Mã tiêu chí DTS3 | Trạng thái | Nguồn DTS8 và bước còn thiếu |
| --- | --- | --- |
| `findability.dataset_identifier_availability` | A | `dataset_id`, `collection_id` và `table_id` là định danh nội bộ. |
| `findability.title_availability` | B | `file.file_name` và `table_name` dùng để truy vết. Cần tiêu đề chính thức cho `descriptor.title`. |
| `findability.description_availability` | B | Cần mô tả dataset cho `descriptor.description`. |
| `findability.searchable_metadata_coverage` | B | Cần bộ từ khóa nguồn hoặc catalog cho `descriptor.keywords` hoặc `keywords`. |
| `findability.public_identifier_availability` | B | Cần DOI, Handle, URL hoặc URN công khai của dataset. |
| `accessibility.local_file_readability` | M | Định dạng, số hàng và số cột của bảng đã đọc thành công. |
| `accessibility.access_url_availability` | B | Cần URL nguồn phân phối. `file.source_path` là đường dẫn nội bộ. |
| `accessibility.distribution_format_availability` | M | Ánh xạ `file.file_format` của đúng tầng và đối tượng được đánh giá. Khi đánh giá bản phân phối của nguồn, dùng định dạng nguồn Bronze. |
| `accessibility.public_access_verification` | B | Cần bằng chứng kiểm tra truy cập công khai và kết quả `public_access_verified`. |
| `interoperability.machine_readable_format` | M | Định dạng rõ ràng từ DTS8. Rule DTS3 so với danh sách `csv`, `xlsx`, `json`, `parquet`. Giữ tên định dạng thật nếu nằm ngoài danh sách. |
| `interoperability.schema_availability` | M | Dựng schema fields từ `schema[]` và `column_names`. |
| `interoperability.encoding_compatibility` | M | Dùng `file.encoding` hoặc encoding của schema. Rule chấp nhận UTF-8, UTF-8-SIG và ASCII. XLSX và Parquet được đánh dấu không áp dụng. |
| `interoperability.standard_data_type_coverage` | M | Chuẩn hóa `schema[].inferred_dtype` sang `column_metadata[].schema_type` theo bộ kiểu DTS3. Kiểu không tương đương giữ trống. |
| `interoperability.semantic_interoperability` | B | `semantic_type` là nhãn suy luận. Cần URI/ngữ nghĩa tiêu chuẩn như `rdfType` được liên kết với cột. |
| `interoperability.relationship_metadata_availability` | B | Có ứng viên trong `report.relationships` với `confirmed: false`. Giữ trạng thái đó trong hồ sơ khám phá. Với ánh xạ này, chỉ điền `schema.foreignKeys` hoặc `evidence.relationships` khi có mô tả quan hệ được xác nhận. |
| `reusability.license_availability` | B | Cần giấy phép công bố cho `descriptor.licenses` hoặc `license`. |
| `reusability.source_availability` | B | Cần thông tin nguồn công bố cho `descriptor.sources` hoặc `source`. |
| `reusability.documentation_coverage` | B | Manifest có thể liệt kê tài liệu trong ZIP. Cần liên kết tài liệu với dataset bằng `documentation_url` hoặc `descriptor.documentation`. |
| `reusability.schema_documentation` | B | Schema hiện tại mô tả cấu trúc. Cần trường `example` từ hồ sơ schema nguồn cho kiểm tra tài liệu; bản xem trước chỉ là dữ liệu quan sát. |
| `reusability.reuse_information_availability` | B | Cần hướng dẫn hoặc điều kiện tái sử dụng được công bố. |
| `contextuality.distribution_size_availability` | M | `file.file_size` → `file_metadata.file_size_bytes` cho đúng đối tượng phân phối được đánh giá. |
| `contextuality.source_context_availability` | B | Cần bối cảnh nguồn hoặc phương pháp thu thập được ghi nhận. |
| `contextuality.temporal_coverage_availability` | Q | Có nhãn và kiểu cột thời gian. Cần chọn cột thời gian nghiệp vụ và tính min/max từ nguồn; thời điểm xử lý chỉ ghi bối cảnh tiếp nhận. |
| `contextuality.context_description_availability` | B | Cần mô tả bối cảnh hoặc mục đích sử dụng từ nguồn. |

## Nghiên cứu · 18 tiêu chí

| Mã tiêu chí DTS3 | Trạng thái | Nguồn DTS8 và bước còn thiếu |
| --- | --- | --- |
| `findable.internal_identifier_availability` | A | Có `dataset_id` và mã bảng nội bộ. |
| `findable.persistent_identifier_availability` | B | Cần DOI hoặc Handle nguồn. ID hash cục bộ có vai trò truy vết phiên bản. |
| `findable.descriptive_metadata_coverage` | B | Cần tiêu đề và mô tả dataset được công bố. |
| `findable.dataset_discoverability` | B | Cần URL catalog hoặc trang chủ chính thức. |
| `accessible.file_readability` | M | Định dạng tệp và kích thước bảng đã đọc thành công tại DTS8. |
| `accessible.access_information_availability` | B | Cần hướng dẫn truy cập hoặc URL nguồn. |
| `accessible.access_protocol_availability` | B | Cần scheme hoặc giao thức từ thông tin truy cập chính thức. Định dạng CSV/Parquet và đường dẫn nội bộ mô tả tệp. |
| `accessible.public_access_verification` | B | Cần kiểm tra truy cập công khai có kết quả xác minh. |
| `interoperable.machine_readability` | M | Dùng định dạng vật lý ghi trong `file.file_format`, đối chiếu danh sách định dạng của rule. |
| `interoperable.structured_schema_availability` | M | Dựng fields và danh sách cột từ schema DTS8. |
| `interoperable.standard_format_compliance` | Q | Đã có định dạng. Rule còn đòi `validation_metadata.valid = true` từ báo cáo kiểm tra định dạng phù hợp. Mẫu header hoặc `processing_status = SUCCESS` riêng lẻ chưa là căn cứ cho cờ đó. |
| `interoperable.semantic_metadata_availability` | B | Có nhãn ngữ nghĩa suy luận; cần ánh xạ chuẩn `rdfType` có xác nhận. |
| `interoperable.relationship_metadata_availability` | B | Có quan hệ ứng viên. Giữ riêng chúng và dùng quan hệ được xác nhận cho chỉ tiêu này. |
| `reusable.license_availability` | B | Cần giấy phép chính thức. |
| `reusable.provenance_availability` | B | DTS8 có lineage xử lý riêng từng tầng. Cần thông tin xuất xứ và lịch sử trước khi tiếp nhận. |
| `reusable.documentation_completeness` | B | Tệp đi kèm có thể được liệt kê trong manifest. Cần khai báo tài liệu nào mô tả dataset hoặc URL tài liệu đó. |
| `reusable.schema_documentation` | B | Có cấu trúc cột; cần ví dụ được ghi nhận trong tài liệu schema gốc. |
| `reusable.processing_reproducibility` | A | Dùng lineage, `run_id`, phiên bản và fingerprint cấu hình để rà soát nội bộ. |

## Xuất JSON đã ánh xạ

Ví dụ chạy từ thư mục `venv/DTS` để xuất metadata Bronze của bảng khách hàng trong `archive (2).zip`.

```powershell
..\Scripts\python.exe -m pipeline.dts3_metadata metadata/bronze/17945325c8904ffc/874894bf8e5f4718cb7b/a07a0c4f1db248f0bbd911a0c1151faf/table_001.json --layer bronze
```

Dùng `--layer silver` với JSON metadata của Silver. Công cụ ghi JSON ra stdout và giữ thông tin truy vết trong `dts8_provenance`. Các bằng chứng nguồn chưa xác minh, danh sách khoá, giới hạn nghiệp vụ và dữ liệu tham chiếu được để ngoài bản khai.

### Đối chiếu trên dữ liệu đã có

Kiểm tra bằng JSON của bảng khách hàng thuộc collection `17945325c8904ffc` và bằng metadata của `archive (1).zip` trong collection `15cdf3923b4547c9`. Bảng khách hàng có 99.441 dòng, 5 cột, 0 giá trị thiếu theo định nghĩa DTS3 và 0 dòng trùng, ở cả hai tầng. Bản khai Bronze dùng SHA-256 riêng của CSV thành phần và encoding UTF-8; bản khai Silver dùng SHA-256 của Parquet.

Kết quả xuất là **metadata khai báo**. Với `score_file`, DTS3 có thể tính `assessed_score` cho phần có đủ bằng chứng; `final_trust_score` vẫn là `null` theo quy tắc công bố của mô-đun.
