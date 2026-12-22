# DTS3 · Cách chấm điểm, trọng số và ánh xạ metadata

Đối chiếu mã Python và cấu hình JSON trong `DTS3_scoring.zip`. Chế độ General dùng engine `1.2`, còn năm chế độ chuyên ngành dùng engine `domain-1.1.0`. Các bảng phụ lục trích trực tiếp từ cấu hình trong ZIP. Phần ánh xạ DTS8 mô tả cách nối dữ liệu giữa hai dự án.

## 1. Luồng tính điểm

1. Hàm `calculate_score(root, metadata, domain, reference_date=None, submission=None)` chọn General hoặc một hồ sơ chuyên ngành.
2. Engine kiểm tra mỗi tiêu chí bằng metadata có sẵn, dữ liệu gốc khi đã lưu trong kho DTS3, hoặc bằng chứng được khai báo phù hợp với quy tắc. Các kiểm tra tỷ lệ thông thường tính `100 × số đạt / số được kiểm tra`. Một số quy tắc dùng điều kiện đúng/sai, thang tuổi dữ liệu, tỷ lệ so với ngưỡng hoặc điểm rà soát thủ công.
3. Engine tổng hợp điểm theo nhóm rồi theo trọng số nhóm. Lớp `publish_score` quyết định điểm nào được công bố dựa trên phạm vi áp dụng, độ bao phủ và loại đầu vào.

| Trường kết quả | Ý nghĩa |
| --- | --- |
| `assessed_score` | Điểm 0–100 trên phần đã đánh giá, sau khi phân bổ lại trọng số cho phần có điểm. Khi chưa chấm được tiêu chí nào, giá trị là `null`. |
| `assessment_coverage` | Phần trăm trọng số có điểm trên tổng trọng số của các tiêu chí áp dụng. |
| `score_bounds.min`, `score_bounds.max` | Khoảng điểm trên phạm vi áp dụng khi phần thiếu lần lượt được giả định bằng 0 và 100. Khi không có phần áp dụng, kết quả là `null`. |
| `trust_score`, `final_trust_score` | Chỉ có giá trị khi đầu vào theo chế độ dataset, có ít nhất một tiêu chí được chấm và tất cả tiêu chí áp dụng đều có điểm. Với `score_file` đọc JSON khai báo, hai trường này luôn là `null`. |
| `assessment_status` | `INSUFFICIENT_EVIDENCE` khi chưa có điểm nào. `METADATA_DECLARED` khi JSON khai báo có điểm. `PARTIAL` khi dataset còn phần áp dụng chưa chấm. Khi phạm vi áp dụng đã được chấm đầy đủ, `PASS` nếu mọi tiêu chí đạt 100 và `FAIL` nếu có điểm thấp hơn 100. |

### Công thức tổng hợp

Ký hiệu `W_d` là trọng số nhóm và `w_i` là trọng số tiêu chí. General dùng `w_i = 1`. Các hồ sơ chuyên ngành lấy `weight` của từng tiêu chí hoặc mặc định bằng 1.

- **Điểm nhóm** `S_d = Σ(w_i × s_i) / Σ(w_i)` trên các tiêu chí có điểm trong nhóm. Với General, các trạng thái được tính là `PASS`, `FAIL` và `MANUAL` có điểm khác `null`.
- **Điểm đã đánh giá** `assessed_score = Σ(W_d × S_d) / Σ(W_d)` trên các nhóm có điểm. Nhóm thiếu điểm được loại khỏi mẫu số của phép tính này.
- **Trọng số khi công bố** của tiêu chí áp dụng là `q_i = [W_d / Σ(W nhóm có tiêu chí áp dụng)] × [w_i / Σ(w tiêu chí áp dụng trong nhóm d)]`. Khi đó `assessment_coverage = 100 × Σ(q_i có điểm)`, `min = Σ(q_i × s_i đã chấm)` và `max = min + 100 × Σ(q_i chưa chấm)`, với `max` giới hạn ở 100.
- **Mức trừ điểm** của một tiêu chí đã chấm là `trọng số hiệu dụng × (100 − điểm tiêu chí)`. Trọng số hiệu dụng được tính lại từ các nhóm và tiêu chí có điểm. Nó có thể khác `q_i` khi còn phần chưa chấm.

`NOT_APPLICABLE` được loại khỏi phép tính độ bao phủ. `UNKNOWN` và `ERROR` vẫn thuộc phạm vi áp dụng nếu tiêu chí thiếu bằng chứng hoặc gặp lỗi. Điểm 0 là kết quả đánh giá có căn cứ. Ở General, một phép kiểm tra có vi phạm có thể mang trạng thái `FAIL` dù điểm lớn hơn 0. Ở chế độ chuyên ngành, điểm 100, 0 và khoảng giữa lần lượt có trạng thái `PASS`, `FAIL` và `PARTIAL` trước khi áp dụng rà soát thủ công.

Ở hồ sơ chuyên ngành, độ bao phủ còn được chia theo `DIRECT`, `PROXY`, `DECLARED` và `MANUAL`. Tiêu chí được đánh dấu `audit_only` hoặc bị tắt sẽ mang trạng thái `NOT_APPLICABLE`. Với các tiêu chí trùng nhóm bằng chứng `overlap_group`, engine thử theo thứ tự `priority` và bỏ các phép kiểm tra trùng sau khi một phép đã có điểm. Ví dụ, Healthcare ưu tiên độ đầy đủ trường bắt buộc, sau đó đến độ đầy đủ ô và độ đầy đủ bản ghi. E-commerce ưu tiên thuộc tính bắt buộc, bản ghi sản phẩm rồi độ đầy đủ ô.

Rà soát thủ công áp dụng cho dữ liệu nội bộ và các tiêu chí đủ điều kiện ở trạng thái `UNKNOWN`. Thang chọn là 0, 25, 50, 75 hoặc 100. Với General, `CP4` và `CP5` có thể được xác nhận đủ, hoặc tính lại từ danh sách cột bắt buộc và số bản ghi kỳ vọng do người rà soát cung cấp.

## 2. Trọng số

### General

| Nhóm | Trọng số | Tiêu chí |
| --- | --- | --- |
| Độ tin cậy của nguồn `credibility` | 31,1% | `CR1`, `CR2`, `CR3`, `CR4`, `CR5` |
| Tính nhất quán `consistency` | 23,3% | `CS1`, `CS2`, `CS3`, `CS4`, `CS5`, `CS6` |
| Tính hợp lệ kỹ thuật `accuracy` | 20,8% | `A1`, `A2`, `A3` |
| Tính kịp thời `timeliness` | 13,7% | `T1`, `T2`, `T3` |
| Tính đầy đủ `completeness` | 11,1% | `CP1`, `CP2`, `CP3`, `CP4`, `CP5` |

Các tiêu chí trong mỗi nhóm General chia đều trọng số tại thời điểm tính, theo phần tiêu chí có điểm. Tổng trọng số gốc cấu hình là 100.

### Năm hồ sơ chuyên ngành

| Hồ sơ | Tổng trọng số gốc | Nhóm · trọng số gốc (phần trăm chuẩn hóa) | Số tiêu chí |
| --- | --- | --- | --- |
| `healthcare` | 100 | `correctness` 26,4 (26,4%)<br>`completeness` 25,4 (25,4%)<br>`operability` 25,1 (25,1%)<br>`timeliness` 23,1 (23,1%) | 17 |
| `finance` | 100 | `relevance` 25 (25%)<br>`faithful_representation` 25 (25%)<br>`comparability` 12,5 (12,5%)<br>`verifiability` 12,5 (12,5%)<br>`timeliness` 12,5 (12,5%)<br>`understandability` 12,5 (12,5%) | 23 |
| `ecommerce` | 100 | `completeness` 50 (50%)<br>`accuracy` 40 (40%)<br>`conformity` 10 (10%) | 12 |
| `public_data` | 405 | `findability` 100 (24,6914%)<br>`accessibility` 100 (24,6914%)<br>`interoperability` 110 (27,1605%)<br>`reusability` 75 (18,5185%)<br>`contextuality` 20 (4,93827%) | 24 |
| `research` | 24 | `findable` 7 (29,1667%)<br>`accessible` 3 (12,5%)<br>`interoperable` 4 (16,6667%)<br>`reusable` 10 (41,6667%) | 18 |

Tất cả tiêu chí trong năm hồ sơ chuyên ngành của bản ZIP này dùng trọng số mặc định 1 trong nhóm. Public Data có tổng gốc 405 điểm và Research có tổng gốc 24 điểm. Phần trăm ở bảng trên lấy trọng số gốc chia cho tổng của hồ sơ. Điểm đã đánh giá tiếp tục phân bổ lại trọng số nếu một nhóm thiếu điểm.

## 3. Hợp đồng đầu vào DTS3

| Khối | Đường dẫn và dữ liệu chính |
| --- | --- |
| `dataset_metadata` | `row_count`, `column_count`, `missing_values`, `null_count`, `duplicate_row_count`, `count_scope`. Engine chỉ dùng số dòng trùng khai báo cho CS1 nếu `count_scope = "full_dataset"`. |
| `column_metadata[]` | `column_name`, `column_index` nếu có, `schema_type`, `field_format`, `constraints`, `missing_values`, `null_count`, `unique_count`, `unique_ratio`, `data_type_representation`, `sample_size`, `profiler_null_count` tùy phép kiểm tra. |
| `schema_metadata` | `column_names`, `schema.fields[]`, `schema.primaryKey`, `schema.foreignKeys` ở chế độ nội bộ, `resource_descriptor`. Khi thiếu thuộc tính cấp cột, adapter có thể lấy `type`, `format`, `constraints` từ field theo vị trí rồi thử các mảng song song `column_types`, `field_formats`, `constraints`. |
| `file_metadata` | `file_format`, `file_size_bytes`, `encoding`, `sha256` của đúng tệp đang xét. |
| `validation_metadata` và `raw_metadata` | Phân loại lỗi cấu trúc và schema, giới hạn lỗi, báo cáo Frictionless trong `raw_metadata.frictionless.validation_report` và thống kê DataProfiler trong `raw_metadata.dataprofiler.global_stats`. |
| `quality_evidence` | Số bản ghi kỳ vọng, cột bắt buộc, lịch dữ liệu, khóa và bảng tham chiếu, kết quả xác minh nguồn, giấy phép, checksum đối chiếu và các bằng chứng nghiệp vụ. |
| `temporal_metadata` | Với hồ sơ chuyên ngành, có thể khai báo `min_timestamp`, `max_timestamp` và phạm vi thời gian theo nguồn. Các phép kiểm tra kỳ liên tiếp còn có thể cần các ngày quan sát thực tế. |

### Thứ tự tìm bằng chứng

- **General.** Với khóa bằng chứng linh hoạt, adapter tìm giá trị khác `null` theo thứ tự: cấu hình riêng dataset → `quality_evidence` → cấp gốc → `dataset_metadata` → `file_metadata`.
- **Chuyên ngành.** Với khóa `evidence.x`, thứ tự là `quality_evidence.x` → cấp gốc → `dataset_metadata.x` → `file_metadata.x` → cấu hình chuyên ngành → dữ kiện rà soát thủ công. Rule `descriptor.x` ưu tiên `schema_metadata.resource_descriptor.x` và có thể tra descriptor Frictionless. Rule `global_stats.x` có thể tra DataProfiler. Rule `temporal_metadata.x` ưu tiên giá trị được cung cấp rồi mới lấy thống kê suy ra từ dữ liệu gốc.
- Danh sách `required_metadata` trong cấu hình thể hiện nhu cầu bằng chứng theo rule. Mã của từng phép kiểm tra quyết định trường nào đủ, trường nào có thể thay thế và khi nào cần đọc dữ liệu gốc. Chế độ chuyên ngành ghi nguồn đã dùng trong `metadata_used`.

### Hai chế độ nhận metadata

- **JSON khai báo.** `score_file(path, domain, root, reference_date)` đọc JSON UTF-8 tối đa 16 MiB và chuẩn hóa thành `input_kind = "metadata"`. Nó nhận `dataset_metadata`, các trường đếm cấp gốc hoặc `profile.rowCount` và `profile.columnCount`. Danh sách cột có thể đến từ `column_metadata`, `columns` hoặc `schema.fields`. Parser bỏ bộ đếm ngoài giới hạn và bỏ bộ đếm mẫu nếu `count_scope = "sample"`. Nó chuyển một số alias kiểu như `bigint` → `integer`, `decimal` → `number` và `timestamp` → `datetime`. Parser dựng lại schema và giữ `primaryKey`, không chuyển tiếp `schema.foreignKeys` hoặc `raw_metadata`. Bằng chứng khóa ngoại có thể khai báo tường minh trong `quality_evidence`.
- **Metadata nội bộ.** `calculate_score` nhận metadata đã chuẩn hóa của DTS3. Khi cần quét trực tiếp, nó tìm một tệp `raw/<dataset_id>.<ext>` dưới `storage_root`. ID mà DTS3 dùng cho lưu trữ có dạng 64 ký tự hex thường. Bộ đọc gốc hỗ trợ `.csv`, `.xlsx`, `.json` và `.parquet`. Phép kiểm tra đọc lại toàn bộ dữ liệu khi cần `ctx.frame`. Một ZIP nhiều bảng cần được tách thành đúng bảng trước khi nối với phép chấm ở cấp bảng.

## 4. Ánh xạ đề xuất từ metadata DTS8 sang DTS3

Ánh xạ theo **từng bảng và từng tầng Bronze hoặc Silver**. Dùng JSON metadata đầy đủ của bảng làm nguồn. Với các mục của DTS8 có dạng `{value, status}` hoặc `metadata_value`, lấy đúng giá trị và xác minh trạng thái trước khi đưa vào phép chấm.

| Mục ở DTS3 | Nguồn tương ứng trong DTS8 | Điều kiện ánh xạ |
| --- | --- | --- |
| `dataset_metadata.row_count`, `column_count` | `row_count`, `column_count` trong JSON metadata của bảng | Lấy cùng tầng và cùng bảng. Không cộng các bảng độc lập để dùng làm mẫu số của một metric cấp bảng. |
| `dataset_metadata.duplicate_row_count`, `unique_row_count` | `quality.duplicate_row_count.value`, `quality.distinct_count.value` | Cùng nghĩa với số lần xuất hiện dư của dòng trùng toàn bộ và chỉ ánh xạ số đếm toàn bảng. |
| `dataset_metadata.count_scope` | Phạm vi của phép đếm trong profiler | Dùng `full_dataset` cho các số đếm chính xác trên toàn bảng. Thống kê lấy mẫu và số đếm toàn bảng có thể cùng tồn tại trong một báo cáo DTS8. |
| `dataset_metadata.null_count`, `missing_values` | `quality.null_count.value` và `quality.empty_string_count.value` | DTS3 tính thiếu bằng **null + chuỗi rỗng**. DTS8 `quality.missing_count` còn tính chuỗi chỉ có khoảng trắng và marker. Vì vậy lấy `null_count + empty_string_count` khi cả hai số đều chính xác, và tính lại trên đúng tầng nếu dữ liệu đã được chuẩn hóa. |
| `column_metadata[].null_count`, `missing_values` | `schema[].null_count` + `quality.columns[tên_cột].empty_string_count.value` cho số thiếu | Ghép theo cột và giữ thứ tự cột. Số null đứng riêng trong `null_count`. Không đưa null và chuỗi rỗng vào cùng một trường hai lần. |
| `column_metadata[].unique_count`, `unique_ratio` | `schema[].unique_count` và số liệu distinct theo cột | DTS3 đếm distinct trên giá trị không thiếu và chia cho số giá trị không thiếu. DTS8 dùng `COUNT(DISTINCT cột)` loại null nhưng có thể tính chuỗi rỗng, còn `distinct_ratio` chia cho toàn bộ số dòng. Cần tính lại hoặc chứng minh hai định nghĩa trùng nhau trước khi ánh xạ. |
| `schema_metadata.column_names`, `column_metadata[].column_name` | `column_names`, `schema[].normalized_column_name` hoặc `original_column_name` | Dùng tên thật trong tệp được quét và căn cùng thứ tự. Riêng CS3, dùng header của đúng tầng đang chấm. Dùng tên đã làm sạch để chấm lại header Bronze sẽ che lỗi tên gốc. |
| `column_metadata[].schema_type` | Schema kiểu kỳ vọng đã khai báo hoặc kiểu suy luận DTS8 | Chuẩn hóa các kiểu tương thích như `Integer → integer`, `Float/Decimal → number`, `Boolean → boolean`, `Date/Datetime/Time → date/datetime/time`. Giữ trạng thái chưa rõ khi kiểu là `Mixed`, `Unknown` hoặc không có hợp đồng tương ứng. Kiểu suy luận là bằng chứng tương thích kỹ thuật. |
| `column_metadata[].field_format` | Định dạng đã xác nhận hoặc rule ứng dụng thích hợp | DTS8 `semantic_type` suy luận có thể dùng để chọn phép rà soát, nhưng A2 thực tế đọc `field_format`, kiểu hoặc tên cột được nhận diện, không dùng trực tiếp nhãn ngữ nghĩa làm kết quả kiểm tra. |
| `file_metadata.file_format`, `file_size_bytes`, `encoding`, `sha256` | `file.file_format`, `file.file_size`, `file.encoding`, `file.file_hash` hoặc `file.component_file_hash` | Dùng hash thành phần CSV nếu chấm thành phần của ZIP. Dùng hash Parquet thực tế nếu chấm Silver. Hash ZIP, hash CSV và hash Parquet mô tả các đối tượng khác nhau. |
| `validation_metadata`, `raw_metadata.frictionless.validation_report` | Báo cáo kiểm tra cấu trúc hoặc tệp để quét lại | Bản kiểm tra header lấy mẫu của DTS8 và các tổng số từ pipeline chưa phải báo cáo Frictionless toàn bảng có số dòng kiểm tra và giới hạn lỗi mà CS2 cần. Không suy số dòng sai cấu trúc từ số lỗi theo ô. |
| `column_metadata[].data_type_representation`, `sample_size`, `raw_metadata.dataprofiler.global_stats` | Không có trường tương đương trực tiếp trong profile hiện tại | A1 chỉ dùng đường tắt CSV khi DataProfiler đã xem toàn bảng, cột không thiếu và các trường mẫu khớp. Các thống kê Polars hoặc thông tin `sampling` của DTS8 không tự tạo ra bằng chứng này. Dùng quét dữ liệu gốc khi phù hợp. |
| `quality_evidence.complete_row_count` | Cần số dòng hoàn chỉnh tính đúng trên bảng | CP2 cần định nghĩa `complete_row_missing_definition = "null_or_empty_string"` để dùng bộ đếm dòng khai báo. Số ô thiếu thường không đủ để suy ra số dòng thiếu. |
| `schema.primaryKey`, khóa ngoại, cột bắt buộc, ràng buộc | Schema nghiệp vụ đã được xác nhận | `candidate_keys` và quan hệ suy luận chỉ là ứng viên. Dùng số phép đối chiếu và dòng mồ côi thật của bảng tham chiếu đã xác nhận cho CS5. Cột có giá trị đầy đủ hoặc duy nhất không tự trở thành điều kiện nghiệp vụ. |
| `temporal_metadata.*`, cấu hình kỳ và cập nhật | Timestamp nghiệp vụ xác nhận, cửa sổ yêu cầu và lịch cung cấp dữ liệu | Có thể lấy min/max từ dữ liệu gốc theo cột phù hợp nếu có đầy đủ dữ liệu. Thời điểm upload, giải nén, xử lý và xuất Silver chỉ mô tả quá trình chạy. |
| `source_verified`, `license_verified`, `reference_checksum`, audit và provenance | Hồ sơ xác minh nguồn, giấy phép, checksum công bố và tài liệu nghiệp vụ | Manifest, lineage và checksum tự tính tại DTS8 chỉ mô tả tệp và quá trình xử lý. Chúng không xác thực nhà phát hành, giấy phép hay tính chính thức của dữ liệu. |

### Những điểm ảnh hưởng khi nối hai dự án

- DTS8 hiện lưu ID nguồn ngắn và ID bảng theo lượt xử lý. Nếu dùng API nội bộ, cần một khóa DTS3 64 hex riêng, nhất quán cho **bảng, phiên bản và tầng**, đồng thời liên kết nó với tệp thực tế dưới `raw/`. ID băm JSON do `score_file` tạo là ID của bản khai metadata. Hash bản khai và hash tệp dữ liệu có vai trò riêng.
- Khi xuất bảng để chấm, cần giữ cùng thứ tự cột và phạm vi dòng với metadata. Các cột kỹ thuật của DTS8 như `__dts_row_id` phải được xử lý nhất quán giữa tệp chấm và bộ đếm. Workbook nhiều sheet và ZIP nhiều bảng cần ánh xạ đến đúng bảng.
- Bản DTS3 khai báo `pyarrow>=19,<24` trong `requirements.txt`. Tại lúc đối chiếu, môi trường DTS8 có `pyarrow 27.0.0`. Hai bộ phụ thuộc cần được kiểm tra tương thích khi triển khai tích hợp.
- Phần này là tài liệu ánh xạ. Workspace DTS8 hiện vẫn dùng trạng thái `DTS_SCORING_MODULE_UNAVAILABLE` ở bộ điều phối.

## 5. Lưu ý khi đọc công thức

- **Accuracy đo tính hợp lệ kỹ thuật.** A1 kiểm tra tương thích kiểu của giá trị không thiếu và nhường kiểm tra date, datetime, boolean cho A2. A2 kiểm tra cú pháp hoặc định dạng. A3 chỉ dùng các ràng buộc giá trị khai báo như giới hạn, độ dài, regex và enum.
- **Credibility cần bằng chứng thích hợp với phép kiểm.** CR1 cần nguồn nhận diện được và kết quả xác minh. CR2 so sánh trực tiếp SHA-256 của tệp với `reference_checksum`; cờ `checksum_match` đứng riêng không đủ. CR3 cần giấy phép và kết quả xác minh. CR4 có thể chấm đạt khi đủ bộ thông tin thu thập, phiên bản và rà soát hoặc có kết luận `provenance_documented`. CR5 tổng hợp các kết quả chứng nhận, audit hoặc chữ ký đã cung cấp.
- **Độ mới theo ngày nghiệp vụ.** General T1 dùng timestamp đọc từ dữ liệu gốc và giới hạn tuổi hoặc chu kỳ đã xác nhận. T2 cần bộ kỳ quan sát được và lịch dương. T3 cần khoảng kỳ vọng hợp lệ và tần suất dương. Chế độ chuyên ngành có thể dùng `source_updated_at` đã cung cấp và các dải điểm tuổi `age_bands` theo rule.
- **Khai báo thiếu khác với kiểm tra thất bại.** Trong các rule `availability` chuyên ngành, thiếu một trường mà chưa biết nó có tồn tại hay không có thể trả `UNKNOWN`. Thông tin đã được xác nhận là không có, hoặc một cờ kiểm chứng hợp lệ có giá trị false, có thể được chấm không đạt tùy điều kiện. Việc kiểm tra URL trong các rule này dùng cú pháp và bằng chứng được cung cấp.

## Phụ lục A · Toàn bộ tiêu chí General

Các cột metadata và công thức bên dưới lấy từ `dts_score/config/scoring_rules.json`. Các lưu ý ở trên giải thích các điều kiện thực thi đáng chú ý trong mã.

| ID | Chỉ số | Công thức khai báo | Metadata khai báo |
| --- | --- | --- | --- |
| `A1` | Data Type Validity | valid type values / checked nonmissing values × 100 | `column_metadata[].schema_type`, `column_metadata[].data_type`, `column_metadata[].data_type_representation`, `column_metadata[].sample_size`, `column_metadata[].missing_values` |
| `A2` | Format Validity | valid format values / checked format values × 100 | `column_metadata[].field_format`, `column_metadata[].semantic_data_label`, `column_metadata[].column_name`, `validation_metadata.schema_errors` |
| `A3` | Constraint Validity | passed constraint checks / total constraint checks × 100 | `column_metadata[].constraints`, `schema_metadata.schema`, `validation_metadata.schema_errors` |
| `CP1` | Cell Completeness | (1 − missing cells / total cells) × 100 | `dataset_metadata.row_count`, `dataset_metadata.column_count`, `dataset_metadata.missing_values` |
| `CP2` | Row Completeness | complete rows / total rows × 100 | `raw_metadata.dataprofiler.global_stats.row_has_null_ratio`, `raw_metadata.dataprofiler.global_stats.row_is_null_ratio`, `dataset_metadata.missing_values` |
| `CP3` | Non-empty Column Coverage | (1 − entirely empty columns / total columns) × 100 | `column_metadata[].missing_values`, `dataset_metadata.row_count`, `dataset_metadata.column_count` |
| `CP4` | Required Column Completeness | filled required cells / total required cells × 100 | `schema_metadata.constraints`, `column_metadata[].constraints.required` |
| `CP5` | Expected Record Coverage | min(actual rows / expected rows, 1) × 100 | `dataset_metadata.row_count`, `expected_row_count` |
| `CS1` | Duplicate Row Consistency | (1 − duplicate rows / total rows) × 100 | `dataset_metadata.row_count`, `dataset_metadata.duplicate_row_count`, `dataset_metadata.unique_row_count` |
| `CS2` | Structural Consistency | (1 − distinct structurally invalid rows / checked rows) × 100 | `validation_metadata.structural_errors`, `validation_metadata.status`, `validation_metadata.stats`, `validation_metadata.error_limit`, `raw_metadata.frictionless.validation_report.tasks` |
| `CS3` | Header Consistency | valid headers / total headers × 100 | `schema_metadata.column_names`, `validation_metadata.structural_errors`, `raw_metadata.frictionless.validation_report.tasks` |
| `CS4` | Primary Key Consistency | valid key rows / checked rows × 100 | `schema_metadata.schema`, `column_metadata[].constraints`, `column_metadata[].unique_count`, `column_metadata[].unique_ratio`, `column_metadata[].missing_values` |
| `CS5` | Referential Integrity | (1 − orphan records / checked foreign keys) × 100 | `foreign_key`, `reference_table`, `orphan_record_count`, `checked_foreign_key_count` |
| `CS6` | Cross-field Consistency | passed logical checks / total logical checks × 100 | `column_metadata[].column_name`, `cross_field_rules` |
| `T1` | Freshness | 100 within allowed age; otherwise allowed age / data age × 100 | `timestamp_column`, `max_timestamp`, `allowed_age_days` |
| `T2` | Temporal Continuity | min(observed periods / expected periods, 1) × 100 | `timestamp_column`, `min_timestamp`, `max_timestamp`, `frequency_days` |
| `T3` | Temporal Coverage | covered required periods / total required periods × 100 | `timestamp_column`, `expected_start`, `expected_end`, `frequency_days` |
| `CR1` | Source Verification | 100 if verified, otherwise 0 | `publisher`, `creator`, `source_url`, `source_verified` |
| `CR2` | Official Integrity Verification | 100 if official checksum matches, otherwise 0 | `file_metadata.sha256`, `reference_checksum`, `checksum_match` |
| `CR3` | License Verification | 100 if verified, otherwise 0 | `license`, `license_verified` |
| `CR4` | Provenance Documentation | 100 if documentation passes review, otherwise 0 | `collection_method`, `dataset_version`, `review_process` |
| `CR5` | Certification and Audit | 100 if all available outcomes passed, otherwise 0 | `certification_status`, `audit_result`, `signature_verified` |

## Phụ lục B · Tiêu chí và metadata của năm hồ sơ chuyên ngành

Bảng lấy cấu hình tiêu chí từ `dts_score/config/domains/<domain>.json` và tra rule trong `dts_score/config/rules/common_rules.json` cùng `<domain>_rules.json`. Trường bắt buộc là hợp của metadata metric và rule theo cách engine xây báo cáo. Công thức và điều kiện ở đây là cấu hình khai báo của rule. Phương thức trong registry là nơi thực thi phép kiểm tra.

### `healthcare`

#### `correctness` · 26,4 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `correctness.data_type_validity`<br>Data Type Validity | 1<br>PROXY | `type`<br>`typed_values` | `column_metadata[].schema_type`, `column_metadata[].data_type_representation` | 100 × passed / checked<br>Điều kiện: `{"mode":"type"}` |
| `correctness.schema_constraint_compliance`<br>Schema Constraint Compliance | 1<br>DIRECT | `health_schema`<br>`constraints` | `column_metadata[].constraints` | 100 × passed / checked<br>Điều kiện: `{"superseded_by":"healthcare_ranges","setting":null,"keys":["minimum","maximum","minLength","maxLength","pattern"],"schema":true}` |
| `correctness.domain_range_validity`<br>Domain Range Validity | 1<br>DIRECT | `health_range`<br>`constraints` | `column_metadata[].constraints`, `evidence.healthcare_ranges` | 100 × passed / checked<br>Điều kiện: `{"setting":"healthcare_ranges","keys":["minimum","maximum"],"schema":false}` |
| `correctness.categorical_value_validity`<br>Categorical Value Validity | 1<br>DIRECT | `category`<br>`constraints` | `column_metadata[].constraints` | 100 × passed / checked<br>Điều kiện: `{"setting":null,"keys":["enum"],"schema":true}` |
| `correctness.logical_value_validity`<br>Logical Value Validity | 1<br>DIRECT | `logical`<br>`existing` | `evidence.cross_field_rules` | 100 × passed / checked<br>Điều kiện: `{"method":"cross_fields"}` |

#### `completeness` · 25,4 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `completeness.cell_completeness`<br>Cell Completeness | 1<br>DIRECT<br>nhóm `missingness` · ưu tiên 2 | `cell`<br>`existing` | `dataset_metadata.row_count`, `dataset_metadata.column_count`, `dataset_metadata.missing_values` | 100 × (1 − missing_values / (rows × columns))<br>Điều kiện: `{"method":"cells"}` |
| `completeness.required_field_completeness`<br>Required Field Completeness | 1<br>DIRECT<br>nhóm `missingness` · ưu tiên 1 | `required`<br>`required_fields` | `evidence.required_columns`, `schema_metadata.column_names`, `column_metadata[].missing_values` | 100 × passed / checked<br>Điều kiện: `{"setting":"required_columns","mode":"cells","schema_required":true}` |
| `completeness.record_completeness`<br>Record Completeness | 1<br>DIRECT<br>nhóm `missingness` · ưu tiên 3 | `record`<br>`existing` | `dataset_metadata.row_count`, `dataset_metadata.column_count`, `dataset_metadata.missing_values`, `global_stats.row_has_null_ratio` | 100 × passed / checked<br>Điều kiện: `{"method":"rows"}` |
| `completeness.expected_record_coverage`<br>Expected Record Coverage | 1<br>DIRECT | `expected`<br>`existing` | `evidence.expected_row_count`, `dataset_metadata.row_count` | 100 × min(actual rows, expected rows) / expected rows<br>Điều kiện: `{"method":"expected"}` |

#### `operability` · 25,1 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `operability.file_readability`<br>File Readability | 1<br>DIRECT | `read`<br>`format` | `file_metadata.file_format`, `dataset_metadata.row_count`, `dataset_metadata.column_count` | 100 × passed / checked<br>Điều kiện: `{"mode":"read"}` |
| `operability.schema_availability`<br>Schema Availability | 1<br>DIRECT | `schema`<br>`columns` | `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"schema"}` |
| `operability.column_structure_validity`<br>Column Structure Validity | 1<br>DIRECT | `headers`<br>`existing` | `schema_metadata.column_names`, `validation_metadata.structural_errors` | 100 × passed / checked<br>Điều kiện: `{"method":"headers"}` |
| `operability.data_type_recognizability`<br>Data Type Recognizability | 1<br>PROXY | `recognizable`<br>`columns` | `column_metadata[].data_type` | 100 × passed / checked<br>Điều kiện: `{"mode":"native_types"}` |
| `operability.structural_integrity`<br>Structural Integrity | 1<br>DIRECT | `structure`<br>`existing` | `validation_metadata.structural_errors`, `validation_metadata.error_limit`, `raw_metadata.frictionless.validation_report` | 100 × passed / checked<br>Điều kiện: `{"method":"structural"}` |

#### `timeliness` · 23,1 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `timeliness.data_freshness`<br>Data Freshness | 1<br>DIRECT | `freshness`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.requires_freshness`, `evidence.allowed_age_days`, `evidence.timestamp_column` | Configured limit: 100 at or below the limit, else 100 × limit / age. Otherwise 100 at ≤365 days, 50 at ≤1095 days, else 0.<br>Điều kiện: `{"mode":"freshness"}`<br>Ngưỡng: `{"age_bands":[{"max_days":365,"score":100},{"max_days":1095,"score":50}]}` |
| `timeliness.temporal_continuity`<br>Temporal Continuity | 1<br>DIRECT | `continuity`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.periodic`, `evidence.frequency_days`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"continuity"}` |
| `timeliness.update_frequency_compliance`<br>Update Frequency Compliance | 1<br>DIRECT | `cadence`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.periodic`, `evidence.frequency_days`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"cadence"}` |

### `finance`

#### `relevance` · 25 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `relevance.required_financial_field_coverage`<br>Required Financial Field Coverage | 1<br>DIRECT | `fin_fields`<br>`required_fields` | `evidence.financial_required_columns`, `schema_metadata.column_names`, `column_metadata[].missing_values` | 100 × passed / checked<br>Điều kiện: `{"setting":"financial_required_columns","mode":"presence","schema_required":false}` |
| `relevance.semantic_field_identification`<br>Semantic Field Identification | 1<br>DIRECT | `fin_semantics`<br>`explicit_counts` | `evidence.financial_semantic_review` | 100 × passed / checked<br>Điều kiện: `{"setting":"financial_semantic_review"}` |
| `relevance.temporal_scope_relevance`<br>Temporal Scope Relevance | 1<br>DIRECT | `fin_scope`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.expected_start`, `evidence.expected_end`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"scope"}` |

#### `faithful_representation` · 25 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `faithful_representation.financial_data_completeness`<br>Financial Data Completeness | 1<br>DIRECT | `fin_completeness`<br>`required_fields` | `evidence.financial_required_columns`, `schema_metadata.column_names`, `column_metadata[].missing_values` | 100 × passed / checked<br>Điều kiện: `{"setting":"financial_required_columns","mode":"cells","schema_required":false}` |
| `faithful_representation.duplicate_transaction_detection`<br>Duplicate Transaction Detection | 1<br>DIRECT | `duplicates`<br>`key_duplicates` | `evidence.transaction_key` | 100 × passed / checked |
| `faithful_representation.financial_constraint_compliance`<br>Financial Constraint Compliance | 1<br>DIRECT | `fin_constraints`<br>`constraints` | `column_metadata[].constraints`, `evidence.financial_constraints` | 100 × passed / checked<br>Điều kiện: `{"setting":"financial_constraints","keys":["minLength","maxLength","pattern","enum"],"schema":true}` |
| `faithful_representation.numeric_precision_compliance`<br>Numeric Precision Compliance | 1<br>DIRECT | `precision`<br>`precision` | `evidence.decimal_places_by_field` | 100 × passed / checked<br>Điều kiện: `{"setting":"decimal_places_by_field"}` |
| `faithful_representation.financial_value_plausibility`<br>Financial Value Plausibility | 1<br>DIRECT | `fin_range`<br>`constraints` | `column_metadata[].constraints`, `evidence.financial_ranges` | 100 × passed / checked<br>Điều kiện: `{"setting":"financial_ranges","keys":["minimum","maximum"],"schema":true}` |

#### `comparability` · 12,5 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `comparability.data_type_consistency`<br>Data Type Consistency | 1<br>DIRECT | `cmp_types`<br>`comparison` | `evidence.reference_schema`, `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"type"}` |
| `comparability.format_consistency`<br>Format Consistency | 1<br>DIRECT | `cmp_formats`<br>`comparison` | `evidence.reference_schema`, `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"format"}` |
| `comparability.numeric_precision_consistency`<br>Numeric Precision Consistency | 1<br>DIRECT | `cmp_precision`<br>`explicit_counts` | `evidence.precision_comparison` | 100 × passed / checked<br>Điều kiện: `{"setting":"precision_comparison"}` |
| `comparability.schema_compatibility`<br>Schema Compatibility | 1<br>DIRECT | `cmp_schema`<br>`comparison` | `evidence.reference_schema`, `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"names"}` |

#### `verifiability` · 12,5 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `verifiability.file_integrity_verification`<br>File Integrity Verification | 1<br>DIRECT | `integrity`<br>`checksum` | `file_metadata.sha256`, `evidence.reference_checksum` | 100 on a match, otherwise 0 |
| `verifiability.source_traceability`<br>Source Traceability | 1<br>DIRECT | `trace`<br>`availability` | `descriptor.sources`, `evidence.source_citation` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.sources","evidence.source_citation"]],"predicates":{}}` |
| `verifiability.processing_reproducibility`<br>Processing Reproducibility | 1<br>DIRECT<br>chỉ kiểm toán | `reproduce`<br>`reproduction` | `extraction_metadata.frictionless_version`, `extraction_metadata.dataprofiler_version`, `extraction_metadata.status`, `extraction_metadata.components` | 100 × passed / checked<br>Điều kiện: `{"fields":[["extraction_metadata.frictionless_version"],["extraction_metadata.dataprofiler_version"]],"predicates":{}}` |
| `verifiability.extraction_configuration_availability`<br>Extraction Configuration Availability | 1<br>DIRECT<br>chỉ kiểm toán | `configuration`<br>`availability` | `extraction_metadata.configuration_hash` | 100 × passed / checked<br>Điều kiện: `{"fields":[["extraction_metadata.configuration_hash"]],"predicates":{}}` |

#### `timeliness` · 12,5 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `timeliness.financial_data_freshness`<br>Financial Data Freshness | 1<br>DIRECT | `freshness`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.requires_freshness`, `evidence.allowed_age_days`, `evidence.timestamp_column` | Configured limit: 100 at or below the limit, else 100 × limit / age. Otherwise 100 at ≤365 days, 50 at ≤1095 days, else 0.<br>Điều kiện: `{"mode":"freshness"}`<br>Ngưỡng: `{"age_bands":[{"max_days":365,"score":100},{"max_days":1095,"score":50}]}` |
| `timeliness.reporting_period_continuity`<br>Reporting Period Continuity | 1<br>DIRECT | `continuity`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.periodic`, `evidence.frequency_days`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"continuity"}` |
| `timeliness.reporting_frequency_compliance`<br>Reporting Frequency Compliance | 1<br>DIRECT | `cadence`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.periodic`, `evidence.frequency_days`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"cadence"}` |

#### `understandability` · 12,5 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `understandability.column_naming_quality`<br>Column Naming Quality | 1<br>PROXY | `naming`<br>`columns` | `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"names"}` |
| `understandability.field_description_coverage`<br>Field Description Coverage | 1<br>DIRECT | `field_description`<br>`columns` | `schema_metadata.schema.fields[].description` | 100 × passed / checked<br>Điều kiện: `{"mode":"descriptions"}` |
| `understandability.data_type_documentation`<br>Data Type Documentation | 1<br>DIRECT | `typed_docs`<br>`columns` | `evidence.documented_schema` | 100 × passed / checked<br>Điều kiện: `{"mode":"type_documentation"}` |
| `understandability.semantic_label_coverage`<br>Semantic Label Coverage | 1<br>PROXY | `labels`<br>`columns` | `column_metadata[].semantic_data_label`, `raw_metadata.dataprofiler.data_stats[].data_label` | 100 × passed / checked<br>Điều kiện: `{"mode":"labels"}` |

### `ecommerce`

#### `completeness` · 50 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `completeness.mandatory_attribute_completeness`<br>Mandatory Attribute Completeness | 1<br>DIRECT<br>nhóm `missingness` · ưu tiên 1 | `required`<br>`required_fields` | `evidence.required_columns`, `schema_metadata.column_names`, `column_metadata[].missing_values` | 100 × passed / checked<br>Điều kiện: `{"setting":"required_columns","mode":"cells","schema_required":true}` |
| `completeness.product_record_completeness`<br>Product Record Completeness | 1<br>DIRECT<br>nhóm `missingness` · ưu tiên 2 | `product_record`<br>`existing` | `dataset_metadata.row_count`, `dataset_metadata.column_count`, `dataset_metadata.missing_values`, `evidence.product_record_scope_confirmed` | 100 × passed / checked<br>Điều kiện: `{"method":"product_rows"}` |
| `completeness.cell_completeness`<br>Cell Completeness | 1<br>PROXY<br>nhóm `missingness` · ưu tiên 3 | `cell_proxy`<br>`existing` | `dataset_metadata.row_count`, `dataset_metadata.column_count`, `dataset_metadata.missing_values` | 100 × (1 − missing_values / (rows × columns))<br>Điều kiện: `{"method":"cells"}` |

#### `accuracy` · 40 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `accuracy.product_price_plausibility`<br>Product Price Plausibility | 1<br>DIRECT | `prices`<br>`constraints` | `column_metadata[].constraints`, `evidence.product_price_rules` | 100 × passed / checked<br>Điều kiện: `{"setting":"product_price_rules","keys":["minimum","maximum"],"schema":false}` |
| `accuracy.quantity_validity`<br>Quantity Validity | 1<br>DIRECT | `quantity`<br>`constraints` | `column_metadata[].constraints`, `evidence.product_quantity_rules` | 100 × passed / checked<br>Điều kiện: `{"exclude_settings":["product_price_rules"],"setting":"product_quantity_rules","keys":["minimum","maximum"],"schema":false}` |
| `accuracy.product_attribute_range_validity`<br>Product Attribute Range Validity | 1<br>DIRECT | `product_range`<br>`constraints` | `column_metadata[].constraints`, `evidence.product_attribute_ranges` | 100 × passed / checked<br>Điều kiện: `{"exclude_settings":["product_price_rules","product_quantity_rules"],"setting":"product_attribute_ranges","keys":["minimum","maximum"],"schema":false}` |
| `accuracy.categorical_value_validity`<br>Categorical Value Validity | 1<br>DIRECT | `category`<br>`constraints` | `column_metadata[].constraints` | 100 × passed / checked<br>Điều kiện: `{"setting":null,"keys":["enum"],"schema":true}` |
| `accuracy.reference_accuracy`<br>Reference Accuracy | 1<br>DIRECT | `reference`<br>`explicit_counts` | `evidence.verified_reference_comparison` | 100 × passed / checked<br>Điều kiện: `{"setting":"verified_reference_comparison"}` |

#### `conformity` · 10 trên 100

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `conformity.data_type_conformity`<br>Data Type Conformity | 1<br>PROXY | `type`<br>`typed_values` | `column_metadata[].schema_type`, `column_metadata[].data_type_representation` | 100 × passed / checked<br>Điều kiện: `{"mode":"type"}` |
| `conformity.format_conformity`<br>Format Conformity | 1<br>DIRECT | `format`<br>`typed_values` | `column_metadata[].field_format`, `column_metadata[].schema_type` | 100 × passed / checked<br>Điều kiện: `{"mode":"format"}` |
| `conformity.allowed_value_compliance`<br>Allowed Value Compliance | 1<br>DIRECT | `category`<br>`constraints` | `column_metadata[].constraints` | 100 × passed / checked<br>Điều kiện: `{"setting":null,"keys":["enum"],"schema":true}` |
| `conformity.schema_compliance`<br>Schema Compliance | 1<br>DIRECT | `product_schema`<br>`constraints` | `column_metadata[].constraints`, `evidence.product_schema_rules` | 100 × passed / checked<br>Điều kiện: `{"setting":"product_schema_rules","keys":["minimum","maximum","minLength","maxLength","pattern"],"schema":true}` |

### `public_data`

#### `findability` · 100 trên 405

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `findability.dataset_identifier_availability`<br>Dataset Identifier Availability | 1<br>DIRECT<br>chỉ kiểm toán | `internal`<br>`availability` | `dataset_id` | 100 × passed / checked<br>Điều kiện: `{"fields":[["dataset_id"]],"predicates":{}}` |
| `findability.title_availability`<br>Title Availability | 1<br>DIRECT | `title`<br>`availability` | `descriptor.title` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.title"]],"predicates":{}}` |
| `findability.description_availability`<br>Description Availability | 1<br>DIRECT | `description`<br>`availability` | `descriptor.description` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.description"]],"predicates":{}}` |
| `findability.searchable_metadata_coverage`<br>Searchable Metadata Coverage | 1<br>DIRECT | `keywords`<br>`availability` | `descriptor.keywords`, `evidence.keywords` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.keywords","evidence.keywords"]],"predicates":{}}` |
| `findability.public_identifier_availability`<br>Public Identifier Availability | 1<br>DIRECT | `public_id`<br>`availability` | `evidence.public_identifier`, `descriptor.identifier` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.public_identifier","descriptor.identifier"]],"predicates":{"evidence.public_identifier":"public_identifier","descriptor.identifier":"public_identifier"}}` |

#### `accessibility` · 100 trên 405

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `accessibility.local_file_readability`<br>Local File Readability | 1<br>DIRECT | `read`<br>`format` | `file_metadata.file_format`, `dataset_metadata.row_count`, `dataset_metadata.column_count` | 100 × passed / checked<br>Điều kiện: `{"mode":"read"}` |
| `accessibility.access_url_availability`<br>Access URL Availability | 1<br>DIRECT | `distribution_url`<br>`availability` | `evidence.access_url`, `descriptor.path` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.access_url","descriptor.path"]],"predicates":{"evidence.access_url":"url","descriptor.path":"url"}}` |
| `accessibility.distribution_format_availability`<br>Distribution Format Availability | 1<br>DIRECT | `distribution`<br>`availability` | `file_metadata.file_format` | 100 × passed / checked<br>Điều kiện: `{"fields":[["file_metadata.file_format"]],"predicates":{}}` |
| `accessibility.public_access_verification`<br>Public Access Verification | 1<br>DIRECT | `verified_access`<br>`availability` | `evidence.public_access_verified` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.public_access_verified"]],"predicates":{"evidence.public_access_verified":"verified"}}` |

#### `interoperability` · 110 trên 405

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `interoperability.machine_readable_format`<br>Machine Readable Format | 1<br>DIRECT | `machine`<br>`format` | `file_metadata.file_format` | 100 × passed / checked<br>Điều kiện: `{"mode":"format"}`<br>Ngưỡng: `{"formats":["csv","xlsx","json","parquet"]}` |
| `interoperability.schema_availability`<br>Schema Availability | 1<br>DIRECT | `schema`<br>`columns` | `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"schema"}` |
| `interoperability.encoding_compatibility`<br>Encoding Compatibility | 1<br>DIRECT | `encoding`<br>`format` | `file_metadata.file_format`, `file_metadata.encoding`, `schema_metadata.encoding` | 100 × passed / checked<br>Điều kiện: `{"mode":"encoding"}`<br>Ngưỡng: `{"encodings":["utf-8","utf-8-sig","ascii"]}` |
| `interoperability.standard_data_type_coverage`<br>Standard Data Type Coverage | 1<br>DIRECT | `standard_types`<br>`columns` | `column_metadata[].schema_type` | 100 × passed / checked<br>Điều kiện: `{"mode":"types"}` |
| `interoperability.semantic_interoperability`<br>Semantic Interoperability | 1<br>DIRECT | `semantics`<br>`columns` | `schema_metadata.schema.fields[].rdfType` | 100 × passed / checked<br>Điều kiện: `{"mode":"semantics"}` |
| `interoperability.relationship_metadata_availability`<br>Relationship Metadata Availability | 1<br>DIRECT | `relationships`<br>`availability` | `schema_metadata.schema.foreignKeys`, `evidence.relationships` | 100 × passed / checked<br>Điều kiện: `{"fields":[["schema_metadata.schema.foreignKeys","evidence.relationships"]],"predicates":{}}` |

#### `reusability` · 75 trên 405

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `reusability.license_availability`<br>License Availability | 1<br>DIRECT | `license`<br>`availability` | `descriptor.licenses`, `evidence.license` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.licenses","evidence.license"]],"predicates":{}}` |
| `reusability.source_availability`<br>Source Availability | 1<br>DIRECT | `source`<br>`availability` | `descriptor.sources`, `evidence.source` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.sources","evidence.source"]],"predicates":{}}` |
| `reusability.documentation_coverage`<br>Documentation Coverage | 1<br>DIRECT | `docs`<br>`availability` | `evidence.documentation_url`, `descriptor.documentation` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.documentation_url","descriptor.documentation"]],"predicates":{"evidence.documentation_url":"url"}}` |
| `reusability.schema_documentation`<br>Schema Documentation | 1<br>DIRECT | `schema_docs`<br>`columns` | `schema_metadata.schema.fields[].example` | 100 × passed / checked<br>Điều kiện: `{"mode":"schema_documentation"}` |
| `reusability.reuse_information_availability`<br>Reuse Information Availability | 1<br>DIRECT | `reuse`<br>`availability` | `evidence.reuse_instructions`, `descriptor.reuseInstructions` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.reuse_instructions","descriptor.reuseInstructions"]],"predicates":{}}` |

#### `contextuality` · 20 trên 405

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `contextuality.distribution_size_availability`<br>Distribution Size Availability | 1<br>DIRECT | `size`<br>`availability` | `file_metadata.file_size_bytes` | 100 × passed / checked<br>Điều kiện: `{"fields":[["file_metadata.file_size_bytes"]],"predicates":{"file_metadata.file_size_bytes":"count"}}` |
| `contextuality.source_context_availability`<br>Source Context Availability | 1<br>DIRECT | `source_context`<br>`availability` | `evidence.source_context`, `descriptor.collectionMethod` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.source_context","descriptor.collectionMethod"]],"predicates":{}}` |
| `contextuality.temporal_coverage_availability`<br>Temporal Coverage Availability | 1<br>PROXY | `time_coverage`<br>`temporal` | `temporal_metadata.min_timestamp`, `temporal_metadata.max_timestamp`, `evidence.timestamp_column` | 100 × passed / checked<br>Điều kiện: `{"mode":"available"}` |
| `contextuality.context_description_availability`<br>Context Description Availability | 1<br>DIRECT | `context`<br>`availability` | `evidence.context_description`, `descriptor.purpose` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.context_description","descriptor.purpose"]],"predicates":{}}` |

### `research`

#### `findable` · 7 trên 24

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `findable.internal_identifier_availability`<br>Internal Identifier Availability | 1<br>DIRECT<br>chỉ kiểm toán | `internal`<br>`availability` | `dataset_id` | 100 × passed / checked<br>Điều kiện: `{"fields":[["dataset_id"]],"predicates":{}}` |
| `findable.persistent_identifier_availability`<br>Persistent Identifier Availability | 1<br>DIRECT | `persistent_id`<br>`availability` | `evidence.persistent_identifier`, `descriptor.identifier` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.persistent_identifier","descriptor.identifier"]],"predicates":{"evidence.persistent_identifier":"persistent","descriptor.identifier":"persistent"}}` |
| `findable.descriptive_metadata_coverage`<br>Descriptive Metadata Coverage | 1<br>DIRECT | `descriptive`<br>`availability` | `descriptor.title`, `descriptor.description` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.title"],["descriptor.description"]],"predicates":{}}` |
| `findable.dataset_discoverability`<br>Dataset Discoverability | 1<br>DIRECT | `discover`<br>`availability` | `evidence.catalog_url`, `descriptor.homepage` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.catalog_url","descriptor.homepage"]],"predicates":{"evidence.catalog_url":"url","descriptor.homepage":"url"}}` |

#### `accessible` · 3 trên 24

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `accessible.file_readability`<br>File Readability | 1<br>DIRECT | `read`<br>`format` | `file_metadata.file_format`, `dataset_metadata.row_count`, `dataset_metadata.column_count` | 100 × passed / checked<br>Điều kiện: `{"mode":"read"}` |
| `accessible.access_information_availability`<br>Access Information Availability | 1<br>DIRECT | `access_info`<br>`availability` | `evidence.access_instructions`, `evidence.access_url`, `descriptor.path` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.access_instructions","evidence.access_url","descriptor.path"]],"predicates":{"evidence.access_url":"url","descriptor.path":"url"}}` |
| `accessible.access_protocol_availability`<br>Access Protocol Availability | 1<br>DIRECT | `protocol`<br>`availability` | `evidence.access_protocol`, `descriptor.scheme` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.access_protocol","descriptor.scheme"]],"predicates":{"evidence.access_protocol":"protocol","descriptor.scheme":"protocol"}}` |
| `accessible.public_access_verification`<br>Public Access Verification | 1<br>DIRECT | `verified_access`<br>`availability` | `evidence.public_access_verified` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.public_access_verified"]],"predicates":{"evidence.public_access_verified":"verified"}}` |

#### `interoperable` · 4 trên 24

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `interoperable.machine_readability`<br>Machine Readability | 1<br>DIRECT | `machine`<br>`format` | `file_metadata.file_format` | 100 × passed / checked<br>Điều kiện: `{"mode":"format"}`<br>Ngưỡng: `{"formats":["csv","xlsx","json","parquet"]}` |
| `interoperable.structured_schema_availability`<br>Structured Schema Availability | 1<br>DIRECT | `schema`<br>`columns` | `schema_metadata.schema`, `schema_metadata.column_names` | 100 × passed / checked<br>Điều kiện: `{"mode":"schema"}` |
| `interoperable.standard_format_compliance`<br>Standard Format Compliance | 1<br>DIRECT | `standard`<br>`format` | `file_metadata.file_format`, `validation_metadata.valid` | 100 × passed / checked<br>Điều kiện: `{"mode":"format","requires_validated_format":true}`<br>Ngưỡng: `{"formats":["csv","xlsx","json","parquet"]}` |
| `interoperable.semantic_metadata_availability`<br>Semantic Metadata Availability | 1<br>DIRECT | `semantics`<br>`columns` | `schema_metadata.schema.fields[].rdfType` | 100 × passed / checked<br>Điều kiện: `{"mode":"semantics"}` |
| `interoperable.relationship_metadata_availability`<br>Relationship Metadata Availability | 1<br>DIRECT | `relationships`<br>`availability` | `schema_metadata.schema.foreignKeys`, `evidence.relationships` | 100 × passed / checked<br>Điều kiện: `{"fields":[["schema_metadata.schema.foreignKeys","evidence.relationships"]],"predicates":{}}` |

#### `reusable` · 10 trên 24

| Tiêu chí | Trọng số nội nhóm và loại bằng chứng | Rule và phương thức | Metadata | Công thức và điều kiện |
| --- | --- | --- | --- | --- |
| `reusable.license_availability`<br>License Availability | 1<br>DIRECT | `license`<br>`availability` | `descriptor.licenses`, `evidence.license` | 100 × passed / checked<br>Điều kiện: `{"fields":[["descriptor.licenses","evidence.license"]],"predicates":{}}` |
| `reusable.provenance_availability`<br>Provenance Availability | 1<br>DIRECT | `provenance`<br>`availability` | `evidence.provenance`, `descriptor.provenance` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.provenance","descriptor.provenance"]],"predicates":{}}` |
| `reusable.documentation_completeness`<br>Documentation Completeness | 1<br>DIRECT | `docs`<br>`availability` | `evidence.documentation_url`, `descriptor.documentation` | 100 × passed / checked<br>Điều kiện: `{"fields":[["evidence.documentation_url","descriptor.documentation"]],"predicates":{"evidence.documentation_url":"url"}}` |
| `reusable.schema_documentation`<br>Schema Documentation | 1<br>DIRECT | `schema_docs`<br>`columns` | `schema_metadata.schema.fields[].example` | 100 × passed / checked<br>Điều kiện: `{"mode":"schema_documentation"}` |
| `reusable.processing_reproducibility`<br>Processing Reproducibility | 1<br>DIRECT<br>chỉ kiểm toán | `research_reproduce`<br>`reproduction` | `extraction_metadata.frictionless_version`, `extraction_metadata.dataprofiler_version`, `extraction_metadata.status`, `extraction_metadata.components`, `extraction_metadata.configuration_hash` | 100 × passed / checked<br>Điều kiện: `{"fields":[["extraction_metadata.frictionless_version"],["extraction_metadata.dataprofiler_version"],["extraction_metadata.configuration_hash"]]}` |

## Tệp nguồn trong ZIP

- Điểm vào và nhận metadata: `dts_score/__init__.py`, `services/scoring/metadata_import.py`, `services/scoring/metadata_adapter.py`, `services/scoring/domain_evidence.py` và `services/metadata_normalizer.py`.
- Logic chấm, tổng hợp và công bố: `services/scoring/scoring_engine.py`, `score_normalizer.py`, `domain_scoring.py`, `metric_registry.py`, `manual_review.py` và `publication.py`.
- Trọng số và rule: `dts_score/config/scoring_weights.json`, `scoring_rules.json`, `domains/*.json` và `rules/*.json`.
