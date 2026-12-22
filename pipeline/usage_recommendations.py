"""Bounded usage hints from saved aggregate profiles, not score-based certification."""
import json
import re
from pathlib import Path

SCHEMA = "usage-recommendations-v1"
CAVEATS = [
    "Chỉ gợi ý khảo sát dữ liệu, không chứng nhận phù hợp nghiệp vụ, quyền sử dụng hoặc bảo mật.",
    "Ý nghĩa cột, biến mục tiêu, tính đại diện và thời điểm có đặc trưng chưa được xác nhận.",
    "Số đếm lấy từ Silver; các quan hệ là phép đối chiếu Bronze, cần kiểm lại trên Silver trước khi nối.",
]


def _int(value):
    return type(value) is int and value >= 0


def _exact(metric):
    if isinstance(metric, dict) and metric.get("status") == "exact" and _int(metric.get("value")):
        return metric["value"]
    return None


def _tokens(name):
    return set(re.findall(r"[a-z0-9]+", name.lower()))


def _use(id, label, verdict, reason, evidence, action, **scope):
    return dict(id=id, label=label, verdict=verdict, reason=reason,
                evidence=evidence, next_action=action, **scope)


def _blocked(table):
    final = table.get("trust_score_evaluation", {}).get("final", {})
    return final.get("status") in {"BLOCKED", "FAILED"} or bool(final.get("blockers"))


def _read_profile(root, report, table):
    """Read only the designated saved Silver metadata, never raw rows."""
    try:
        base = Path(root).resolve()
        path = (base / table["artifacts"]["silver_metadata"]).resolve()
        if not path.is_relative_to(base / "metadata" / "silver") or path.suffix != ".json":
            return {}
        if path.stat().st_size > 32 * 1024 * 1024:
            return {}
        p = json.loads(path.read_text(encoding="utf-8"))
        if (p["run_id"] != report["run_id"] or p["dataset_id"] != table["dataset_id"]
                or p["table_name"] != table["name"] or p["row_count"] != table["silver_rows"]):
            return {}
        return p
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _columns(p):
    rows = p.get("row_count")
    if not _int(rows) or rows == 0:
        return []
    quality = p.get("quality", {}).get("columns", {})
    out = []
    for c in p.get("schema", []):
        name = c.get("normalized_column_name")
        if not isinstance(name, str) or not name:
            continue
        missing, unique = _exact(quality.get(name, {}).get("missing_count")), c.get("unique_count")
        if not _int(unique) or unique > rows or missing is None or missing > rows:
            continue
        dtype, semantic, tokens = str(c.get("staged_dtype", "")), c.get("semantic_type"), _tokens(name)
        identity = semantic in {"Identifier","Postal Code","Email","Phone Number","Full Name","Address","Date of Birth","URL"} or bool(tokens & {"id","identifier","uuid"})
        numeric = not identity and dtype.startswith(("Int","UInt","Float","Decimal"))
        temporal = not identity and dtype.startswith(("Date","Datetime"))
        text = not identity and dtype in {"String","Categorical"} and (semantic == "Free Text" or bool(tokens & {"comment","comments","review","description","title","message","text","abstract","body"}))
        category = not identity and dtype in {"String","Categorical","Boolean"}
        out.append(dict(name=name, rows=rows, present=rows-missing, distinct=unique,
                        numeric=numeric, temporal=temporal, text=text, category=category,
                        identity=identity, tokens=tokens))
    return out


def _e(c):
    return f"{c['name']}: {c['present']}/{c['rows']} dòng có giá trị; {c['distinct']} giá trị phân biệt theo hồ sơ."


def _table_uses(table, p):
    if _blocked(table):
        return []
    rows = p.get("row_count")
    duplicates = _exact(p.get("quality", {}).get("duplicate_row_count"))
    if not _int(rows) or rows == 0 or duplicates is None or duplicates >= rows:
        return []
    cols = _columns(p)
    usable = [c for c in cols if c["present"] >= 2 and c["distinct"] >= 2 and not c["identity"]]
    full = [c for c in usable if c["present"] == rows]
    measures = [c for c in usable if c["numeric"] or (c["category"] and not c["text"])]
    clean = duplicates == 0
    uses = []
    if measures:
        preferred = sorted(measures, key=lambda c:(c["present"]!=rows,not c["numeric"], c["name"]))[:3]
        uses.append(_use("descriptive","Thống kê mô tả", "candidate" if clean and all(c["present"]==rows for c in preferred) else "needs_review",
                         "Có thể khảo sát phân bố các giá trị có mặt trong cột đã đo; kiểm tra thiếu riêng từng cột, không suy tổng doanh thu hay ý nghĩa đơn vị.",
                         [_e(c) for c in preferred]+[f"Silver: {duplicates}/{rows} dòng trùng toàn bộ."],
                         "Xác nhận ý nghĩa và đơn vị cột; nếu dòng lặp ảnh hưởng phép tổng hợp, xác nhận cấp độ bản ghi trước khi xử lý."))
    # A name is merely a hypothesis for a label; only varied measured candidates and
    # other present features are shown, never imply labels or supervision exist.
    labels = {"label","target","class","status","rating","score","outcome"}
    continuous = {"target","price","amount","value","cost","revenue","sales","duration","weight"}
    targets = [c for c in full if c["tokens"] & labels and 2 <= c["distinct"] <= min(20,rows)
               and (c["category"] or c["numeric"])]
    regress = [c for c in full if c["numeric"] and c["tokens"] & continuous and c["distinct"] >= 10]
    for id,title,candidates in (("classification","Phân loại (giả thuyết nhãn)",targets),("regression","Hồi quy (giả thuyết mục tiêu)",regress)):
        for target in candidates:
            features = [c for c in usable if c["name"]!=target["name"] and (c["numeric"] or c["category"] or c["temporal"] or c["text"])]
            if not features or rows < 10:
                continue
            uses.append(_use(id,title,"needs_review",
                  f"Cột {target['name']} có biến thiên và tên gợi ý một mục tiêu; đây chưa phải nhãn đã xác nhận.",
                  [_e(target)]+[_e(c) for c in features[:2]],
                  "Xác nhận bài toán, nhãn, cân bằng lớp/độ phủ, thời điểm có đặc trưng và rò rỉ; tách tập kiểm tra trước khi huấn luyện."))
            break
    dates = [c for c in usable if c["temporal"] and c["distinct"]>=3]
    if dates:
        c=max(dates,key=lambda c:(c["present"],c["distinct"]))
        uses.append(_use("time_series","Khảo sát theo thời gian / dự báo","needs_review",
                        f"Có cột thời gian {c['name']} đã được lưu dưới kiểu thời gian; chưa có số đo cadence, khoảng trống hay chu kỳ ổn định.",
                        [_e(c)],"Xác nhận ý nghĩa mốc thời gian, đo khoảng cách và thiếu kỳ theo từng chuỗi; chọn biến cần dự báo và đánh giá theo thời gian."))
    texts = [c for c in usable if c["text"]]
    if texts:
        c=max(texts,key=lambda c:c["present"])
        uses.append(_use("text_analysis","Khảo sát văn bản","needs_review",
                        f"Cột {c['name']} có tên/kiểu gợi ý văn bản và số ô không thiếu đã đo; chưa kiểm tra ngôn ngữ, nội dung hay chất lượng nhãn.",
                        [_e(c)],"Chọn các văn bản không rỗng; kiểm tra tỷ lệ thiếu và quyền dữ liệu, không suy cảm xúc từ tên cột."))
    features=[c for c in usable if c["numeric"]]
    if len(features)>=2 and rows>=20:
        uses.append(_use("clustering","Khảo sát phân cụm","candidate" if clean and all(c["present"]==rows for c in features[:3]) else "needs_review",
                        "Có nhiều cột số đã đo và biến thiên; chưa xác nhận các đặc trưng có ý nghĩa cho phân cụm.",
                        [_e(c) for c in features[:3]],"Kiểm tra đơn vị, chuẩn hóa thang đo, ngoại lệ và loại đặc trưng rò rỉ/khóa; đánh giá độ ổn định của cụm."))
    actor=[c for c in cols if c["identity"] and c["tokens"] & {"user","customer","client","buyer","member","account","viewer"} and c["present"]>=2 and c["distinct"]>=2]
    item=[c for c in cols if c["identity"] and c["tokens"] & {"product","item","movie","book","article","content","song"} and c["present"]>=2 and c["distinct"]>=2]
    if actor and item:
        uses.append(_use("recommender","Khảo sát gợi ý theo tương tác","needs_review",
                        "Hai mã định danh cùng một bảng gợi ý cặp người–đối tượng, nhưng chưa chứng minh dòng là tương tác.",
                        [_e(actor[0]),_e(item[0])],"Xác nhận sự kiện/tương tác, đo độ thưa, lặp, nhóm người dùng và chia tập theo thời gian."))
    return uses


def build_usage_catalog(report, root):
    tables=[];multi=[];byid={};profiles={}
    for t in report.get("tables",[]):
        if _blocked(t):
            continue
        p=_read_profile(root,report,t)
        if not p:
            continue
        byid[t["id"]]=t;profiles[t["id"]]=p
        uses=_table_uses(t,p)
        if uses:
            tables.append(dict(table_id=t["id"], table_name=t["name"], uses=uses))
    seen=set();eligible=[]
    for rel in report.get("relationships",[]):
        a,b=rel.get("source_table_id"),rel.get("target_table_id")
        ratio=rel.get("matching_ratio");d=rel.get("detection_evidence",{})
        if (a not in byid or b not in byid or a==b or type(ratio) not in (float,int)
                or not 0<ratio<=1 or not _int(d.get("distinct_value_overlap")) or not d["distinct_value_overlap"]):
            continue
        ca,cb=rel.get("source_column"),rel.get("target_column")
        if (not isinstance(ca,str) or not isinstance(cb,str) or (a,b,ca,cb) in seen
                or ca not in {c["name"] for c in _columns(profiles[a])} or cb not in {c["name"] for c in _columns(profiles[b])}):
            continue
        seen.add((a,b,ca,cb))
        eligible.append((a,b,ca,cb,rel))
        if len(multi)<3:
            multi.append(_use("joining","Khảo sát nối bảng","needs_review",
                     f"Đã đo quan hệ gợi ý {rel.get('relationship_type','chưa rõ')} trên Bronze, độ khớp {ratio:.1%}; chưa xác nhận khóa nghiệp vụ.",
                     [f"{byid[a]['name']} / {ca} → {byid[b]['name']} / {cb}",f"{d['distinct_value_overlap']} giá trị phân biệt chồng lấp (Bronze)."],
                     "Kiểm lại khóa/cấp độ bản ghi trên Silver và số dòng trước/sau nối. Nếu nhiều bảng con có nhiều dòng mỗi khóa, tổng hợp riêng về cùng cấp độ trước khi nối.",table_ids=[a,b]))
    # Several child tables with repeating foreign-key values may multiply
    # one another when joined to the same parent. This is a risk, not a
    # measured inflation amount or a verified key.
    hubs={}
    for a,b,ca,cb,rel in eligible:
        d=rel.get("detection_evidence",{})
        src=d.get("source_distinct_ratio");dst=d.get("target_distinct_ratio")
        if type(src) in (int,float) and 0<src<1 and dst==1:
            hubs.setdefault((b,cb),[]).append((a,ca,rel))
    for (b,cb),children in hubs.items():
        selected=[]
        for a,ca,rel in children:
            if a not in [c[0] for c in selected]:
                selected.append((a,ca,rel))
            if len(selected)==2:
                break
        if len(selected)==2:
            multi.append(_use("joining","Nối nhiều bảng con: nguy cơ nhân dòng","needs_review",
                f"Hai bảng con có giá trị khóa lặp theo số đo Bronze và cùng nối tới {byid[b]['name']} / {cb}. Chưa đo mức nhân dòng thực tế.",
                [f"{byid[a]['name']} / {ca}: tỷ lệ giá trị phân biệt {rel['detection_evidence']['source_distinct_ratio']:.1%} (Bronze)." for a,ca,rel in selected],
                "Tổng hợp riêng từng bảng con về một dòng trên khóa đã xác nhận rồi nối, kiểm tra số dòng và tổng số liệu trước/sau.",
                table_ids=[b]+[a for a,_,_ in selected]))
            break
    # A shared event key linking two tables can suggest interactions; names
    # only propose roles and the observed overlap does not prove interactions.
    actors={"user","customer","client","buyer","member","account","viewer"}
    items={"product","item","movie","book","article","content","song"}
    for a,b,ca,cb,rel in eligible:
        left,right=_columns(profiles[a]),_columns(profiles[b])
        for l,r,lid,rid in ((left,right,a,b),(right,left,b,a)):
            actor=next((c for c in l if c["identity"] and c["tokens"]&actors and c["present"]>=2 and c["distinct"]>=2),None)
            item=next((c for c in r if c["identity"] and c["tokens"]&items and c["present"]>=2 and c["distinct"]>=2),None)
            if actor and item:
                multi.append(_use("recommender","Khảo sát gợi ý theo tương tác","needs_review",
                    "Hai mã định danh có tên gợi ý người–đối tượng, nối qua một quan hệ đã đo trên Bronze; chưa chứng minh sự kiện tương tác.",
                    [f"{byid[lid]['name']} / {actor['name']}; {byid[rid]['name']} / {item['name']}",
                     f"Khóa nối gợi ý: {ca} → {cb}; độ khớp Bronze {rel['matching_ratio']:.1%}."],
                    "Xác nhận đơn vị tương tác, thử nối Silver và đo nhân/mất dòng; kiểm tra độ thưa, lặp và chia tập theo thời gian.",table_ids=[lid,rid]))
                break
        else:
            continue
        break
    all_tables=report.get("tables",[])
    blocked=report.get("status")=="FAILED" or (bool(all_tables) and all(_blocked(t) for t in all_tables))
    status="blocked" if blocked else "candidate_with_checks" if any(u["verdict"]=="candidate" for t in tables for u in t["uses"]) else "needs_review" if tables or multi else "insufficient_evidence"
    if blocked:
        tables=[];multi=[]
    excluded=sum(bool(_blocked(t)) or t["id"] not in profiles for t in all_tables)
    summary="Chỉ gợi ý các mục đích có bằng chứng theo phạm vi bảng/cột; không có mục không có nghĩa dữ liệu vô dụng."
    if excluded:
        summary+=f" {excluded}/{len(all_tables)} bảng bị chặn hoặc thiếu hồ sơ Silver nên không đưa vào đề xuất."
    return dict(schema=SCHEMA,layer="silver",status=status,
                summary=summary,
                caveats=CAVEATS.copy(),tables=tables,multi_table=multi)
