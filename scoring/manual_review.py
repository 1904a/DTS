"""Complete missing General rules with recorded user assessments."""

import json
from collections import Counter
from copy import deepcopy
from uuid import uuid4

from pipeline.storage import timestamp, write_json

from .policy_loader import DOMAIN_NAMES
from .scoring_engine import SCORE_CONTRACT_VERSION, summarize


REVIEW_DEFINITIONS = {
    "G.owner_name": ["Chủ sở hữu", "Tên cá nhân hoặc tổ chức chịu trách nhiệm về bộ dữ liệu."],
    "G.ownership_confirmation": ["Xác nhận sở hữu", "Mức độ xác nhận vai trò của chủ sở hữu bộ dữ liệu."],
    "G.dataset_title": ["Tiêu đề", "Tiêu đề mô tả đúng nội dung bộ dữ liệu."],
    "G.data_dictionary": ["Từ điển dữ liệu", "Tài liệu giải thích ý nghĩa, đơn vị hoặc cách dùng các cột."],
    "L.upstream_source": ["Nguồn đầu vào", "Có thể xác định bộ dữ liệu ban đầu đến từ đâu."],
    "L.source_verified": ["Xác minh nguồn", "Có thông tin xác nhận rằng nguồn được ghi là đúng."],
    "L.dataset_version": ["Phiên bản dữ liệu", "Có mã để nhận diện phiên bản bộ dữ liệu đang dùng."],
    "L.transformation_history": ["Lịch sử biến đổi", "Có ghi nhận các bước đã thay đổi bộ dữ liệu."],
    "L.input_output_mapping": ["Ánh xạ đầu vào và đầu ra", "Có thể đối chiếu bảng hoặc cột sau xử lý với dữ liệu gốc."],
    "Q.missing_ratio": ["Độ đầy đủ", "Các ô cần dữ liệu có được điền đầy đủ hay không."],
    "Q.duplicate_ratio": ["Bản ghi trùng", "Bộ dữ liệu có tránh được các bản ghi trùng ngoài dự kiến hay không."],
    "Q.schema_error_ratio": ["Tuân thủ lược đồ", "Các cột, kiểu dữ liệu và quy định bắt buộc có đúng lược đồ kỳ vọng hay không."],
    "Q.type_consistency_ratio": ["Tính nhất quán kiểu", "Các giá trị có tuân theo kiểu kỳ vọng của từng cột hay không."],
    "Q.structural_error_ratio": ["Cấu trúc dòng", "Các dòng có đọc được và có số trường phù hợp hay không."],
    "C.pii_protection": ["Bảo vệ dữ liệu cá nhân", "Các biện pháp bảo vệ dữ liệu cá nhân có được áp dụng hay không."],
    "C.security_audit_evidence": ["Kiểm toán bảo mật", "Có kết quả kiểm tra bảo mật áp dụng cho bộ dữ liệu hay không."],
    "C.access_policy": ["Chính sách truy cập", "Có quy định rõ ai được xem, sửa hoặc sử dụng bộ dữ liệu hay không."],
    "C.authorization_evidence": ["Bằng chứng cấp quyền", "Quyền được cấp có căn cứ và phù hợp chính sách truy cập hay không."],
    "C.usage_license": ["Giấy phép sử dụng", "Có điều khoản xác định người dùng được làm gì với bộ dữ liệu hay không."],
    "H1.schema_errors": ["Đúng lược đồ khai báo", "Cột và trường bắt buộc có phù hợp với lược đồ đã công bố hay không."],
    "H1.data_type_representation": ["Đúng kiểu dữ liệu", "Giá trị có dùng đúng kiểu kỳ vọng, chẳng hạn số hoặc ngày hay không."],
    "H1.minimum": ["Giới hạn dưới", "Giá trị có đạt ngưỡng tối thiểu được khai báo cho trường hay không."],
    "H1.maximum": ["Giới hạn trên", "Giá trị có nằm trong ngưỡng tối đa được khai báo cho trường hay không."],
    "H1.categorical_distribution": ["Giá trị phân loại", "Mã và nhãn có thuộc tập giá trị hoặc phù hợp phân phối tham chiếu hay không."],
    "H1.precision": ["Độ chính xác số", "Các số có đủ chữ số thập phân hoặc độ chính xác được quy định hay không."],
    "H2.dataset_metadata.missing_values": ["Độ đầy đủ của bảng", "Các ô cần dữ liệu trong toàn bảng có được điền hay không."],
    "H2.column_metadata[].missing_values": ["Độ đầy đủ theo cột", "Mức độ các cột nghiệp vụ được điền đủ giá trị."],
    "H2.row_is_null_ratio": ["Dòng rỗng", "Các dòng có chứa thông tin nghiệp vụ thay vì bỏ trống toàn bộ hay không."],
    "H2.expected_row_count": ["Số dòng so với kỳ vọng", "Số bản ghi thực tế gần với số lượng đã được xác nhận đến mức nào."],
    "H3.file_format": ["Định dạng tệp", "Tệp có đúng định dạng dự kiến và mở được hay không."],
    "H3.encoding": ["Mã hóa ký tự", "Văn bản có được đọc đúng ký tự theo bảng mã của tệp hay không."],
    "H3.column_names": ["Tên cột", "Tên cột có rõ ràng, đầy đủ và tuân theo quy ước hay không."],
    "H3.column_types": ["Kiểu cột", "Kiểu của các cột có thể nhận diện rõ và phù hợp mục đích sử dụng hay không."],
    "H3.structural_errors": ["Cấu trúc dòng", "Dòng có đọc được và có đủ số trường theo cấu trúc hay không."],
    "H4.data_age_days": ["Tuổi dữ liệu", "Dữ liệu có đủ mới so với thời điểm cập nhật và hạn yêu cầu hay không."],
    "H4.time_gap_count": ["Khoảng gián đoạn", "Chuỗi dữ liệu có bị bỏ sót các kỳ dự kiến hay không."],
    "H4.inferred_frequency": ["Tần suất cập nhật", "Khoảng cách giữa các lần cập nhật có phù hợp lịch dự kiến hay không."],
    "B1.missing_values": ["Độ đầy đủ", "Các trường cần cho giao dịch hoặc báo cáo có được điền hay không."],
    "B1.primary_key_integrity": ["Khóa chính", "Khóa chính đã xác nhận có đầy đủ và nhận diện được từng bản ghi hay không."],
    "B1.referential_integrity": ["Khóa ngoại", "Giá trị tham chiếu có tìm được bản ghi tương ứng trong bảng liên quan hay không."],
    "B2.minimum": ["Giới hạn dưới", "Giá trị tài chính có đạt ngưỡng tối thiểu đã khai báo hay không."],
    "B2.maximum": ["Giới hạn trên", "Giá trị tài chính có nằm trong ngưỡng tối đa đã khai báo hay không."],
    "B2.precision": ["Độ chính xác số", "Số tiền và chỉ số có tuân thủ số chữ số thập phân được quy định hay không."],
    "B2.categorical_distribution": ["Giá trị phân loại", "Mã hoặc nhãn tài chính có phù hợp tập giá trị hay phân phối tham chiếu hay không."],
    "B3.data_age_days": ["Tuổi dữ liệu", "Dữ liệu có được cập nhật đủ gần với hạn yêu cầu hay không."],
    "B3.time_gap_count": ["Kỳ dữ liệu bị thiếu", "Chuỗi dữ liệu có đủ các kỳ giao dịch hoặc kỳ báo cáo dự kiến hay không."],
    "B3.expected_update_frequency": ["Tần suất cập nhật", "Dữ liệu có được cập nhật theo chu kỳ đã hẹn hay không."],
    "B4.schema_errors": ["Nhất quán lược đồ", "Các cột và quy định bắt buộc có khớp lược đồ tài chính dự kiến hay không."],
    "B4.type_consistency_ratio": ["Nhất quán kiểu dữ liệu", "Giá trị cùng cột có dùng thống nhất kiểu kỳ vọng hay không."],
    "B5.duplicate_row_count": ["Bản ghi trùng", "Bộ dữ liệu có tránh được các giao dịch hoặc dòng trùng ngoài dự kiến hay không."],
    "B5.unique_ratio": ["Độ duy nhất của trường", "Trường được yêu cầu duy nhất có tránh được giá trị trùng hay không."],
    "B6.field_formats": ["Định dạng giá trị", "Giá trị có đúng mẫu ngày, mã hoặc định dạng trường được yêu cầu hay không."],
    "B6.structural_errors": ["Cấu trúc dòng", "Mỗi dòng có đọc được và có đúng cấu trúc trường dự kiến hay không."],
    "B6.encoding": ["Mã hóa ký tự", "Ký tự trong tệp có được đọc đúng theo bảng mã hay không."],
}
GENERAL_TEXT_FIELDS = {
    "G.owner_name": "Nhập tên cá nhân hoặc tổ chức",
    "L.upstream_source": "Nhập tên nguồn hoặc đường dẫn nguồn",
    "C.usage_license": "Nhập tên giấy phép hoặc đường dẫn điều khoản",
}
TEXT_LIMIT = 500


def apply_assessments(result, choices):
    if result["domain"] not in DOMAIN_NAMES or result["status"] in {"FAILED", "BLOCKED"}:
        raise ValueError("Kết quả này không đủ điều kiện đánh giá bổ sung")
    dimensions = deepcopy(result["dimensions"])
    eligible = {
        item["rule_id"]: item for dim in dimensions for item in dim["rules"]
        if item["evidence_state"] == "UNKNOWN" or item.get("score_basis") == "manual_assessment"
    }
    if (not eligible or not isinstance(choices, dict) or choices.keys() - eligible.keys()):
        raise ValueError("Chỉ đánh giá tiêu chí thiếu hoặc đã được đánh giá thủ công")
    for rule_id, entered in choices.items():
        rule = eligible[rule_id]
        text = rule_id in GENERAL_TEXT_FIELDS
        if text and entered is not None:
            if not isinstance(entered, str) or len(entered) > TEXT_LIMIT:
                raise ValueError(f"Trường {REVIEW_DEFINITIONS[rule_id][0]} chỉ nhận văn bản tối đa {TEXT_LIMIT} ký tự")
            entered = entered.strip() or None
        if entered is None:
            if rule.get("score_basis") == "manual_assessment":
                original = deepcopy(rule["manual_original_rule"])
                rule.clear()
                rule.update(original)
            continue
        original = deepcopy(rule.get("manual_original_rule", rule))
        if text:
            value = 1
            explanation = "Nội dung do người dùng cung cấp; chỉ ghi nhận có nội dung, chưa xác minh."
            rule.update(manual_text=entered, metadata_value=entered)
        else:
            value = entered
            if type(value) not in {int, float} or value not in (0, 0.5, 1):
                raise ValueError("Mỗi tiêu chí chọn điểm chỉ nhận một trong ba mức 0, 0,5 hoặc 1, hoặc chưa biết")
            explanation = f"Người dùng tự đánh giá mức {value:g}/1; chưa xác minh độc lập."
        rule.update(
            score=100 * value, evidence_state="ASSESSED", evidence_basis="user",
            score_basis="manual_assessment", evidence_source="user_assessment",
            evidence_layer=None, affected_count=None, manual_original_rule=original,
            manual_value=value, explanation=explanation, recommendation=None,
        )
    count = sum(rule.get("score_basis") == "manual_assessment"
                for dim in dimensions for rule in dim["rules"])
    return {**result, **summarize(dimensions, result["blockers"]),
            "manual_assessment_count": count, "reviewed_at": timestamp()}


def report_path_with_review(path):
    index = path.with_name("score-review.json")
    if index.is_file():
        revision = json.loads(index.read_text(encoding="utf-8"))["revision"]
        return path.parent / "reviews" / revision / path.name
    return path


def save_review(root, baseline_path, report, snapshot_id, choices):
    overall = report.get("trust_score_evaluation", {})
    if overall.get("contract_version") != SCORE_CONTRACT_VERSION:
        raise ValueError("Cần xử lý lại dataset trước khi đánh giá bổ sung")
    units = [(table, table["trust_score_evaluation"]) for table in report["tables"]]
    units.extend((None, group) for group in overall["groups"])
    matching = next(((table, unit) for table, unit in units if unit["final"]["snapshot_id"] == snapshot_id), None)
    if matching is None:
        raise ValueError("Không tìm thấy kết quả cần đánh giá")
    table, unit = matching
    result = apply_assessments(unit["final"], choices)
    unit["final"] = result
    if overall.get("final", {}).get("snapshot_id") == snapshot_id:
        overall["final"] = result
        score = result["score"]
        report["data_trust_score"] = {"value": score, "status": "exact" if score is not None else "insufficient_information"}
    finals = [item["trust_score_evaluation"]["final"] for item in report["tables"]]
    overall["status_counts"] = dict(Counter(item["status"] for item in finals))
    overall["score_distribution"] = [item["score"] for item in finals if item["score"] is not None]

    revision = uuid4().hex[:12]
    folder = baseline_path.parent / "reviews" / revision

    def save(name, body):
        path = folder / name
        write_json(path, body)
        return path.relative_to(root).as_posix()

    artifacts = unit["score_artifacts"]
    for key, name, body in (
        ("final", "final_score.json", result),
        ("missing_evidence", "missing_evidence.json", result["missing_evidence"]),
        ("scoring_explanation", "scoring_explanation.json", result["issues"]),
    ):
        artifacts[key] = save(name, body)
        if table is not None:
            table["artifacts"][f"scoring_{key}"] = artifacts[key]

    report["exports"]["trust_score"] = save("trust_score.json", {
        "collection_id": report["collection_id"], "run_id": report["run_id"], **overall,
        "tables": [{"table_id": item["id"], "dataset_id": item["dataset_id"], "name": item["name"],
                    **item["trust_score_evaluation"]} for item in report["tables"]],
    })
    report["report_path"] = (folder / baseline_path.name).relative_to(root).as_posix()
    save(baseline_path.name, report)
    write_json(baseline_path.with_name("score-review.json"), {"revision": revision})
    return report
