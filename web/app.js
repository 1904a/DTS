const input = document.querySelector('#files');
const dropzone = document.querySelector('#dropzone');
const folder = document.querySelector('#folder-path');
const results = document.querySelector('#results');
const startButton = document.querySelector('#start');
const domainPicker = document.querySelector('#domain-picker');
const scoringDomain = document.querySelector('#scoring-domain');
const token = document.querySelector('meta[name=dts-token]').content;
const number = new Intl.NumberFormat('vi', {maximumFractionDigits: 3});
const percentage = new Intl.NumberFormat('vi', {style: 'percent', maximumFractionDigits: 2});
const labels = {
  row_count: 'Số dòng', column_count: 'Số cột', file_size: 'Dung lượng',
  missing_count: 'Số ô thiếu', missing_ratio: 'Tỷ lệ thiếu', duplicate_row_count: 'Số dòng trùng',
  duplicate_row_ratio: 'Tỷ lệ trùng', invalid_count: 'Số vi phạm', invalid_ratio: 'Tỷ lệ vi phạm',
  outlier_count: 'Ngoại lai', outlier_ratio: 'Tỷ lệ ngoại lai', inconsistent_type_count: 'Vi phạm kiểu dữ liệu',
  schema_violation_count: 'Vi phạm schema', primary_key_violation_count: 'Vi phạm khóa chính',
  foreign_key_violation_count: 'Vi phạm khóa ngoại', data_trust_score: 'Data Trust Score',
  modified_cells: 'Ô đã thay đổi', modified_rows: 'Dòng đã thay đổi', quarantined_rows: 'Dòng cách ly',
  data_retention_rate: 'Tỷ lệ giữ lại trong Silver'
};
const statuses = {
  PENDING: 'Đang chờ', UPLOADING: 'Đang tải', UPLOADED: 'Đã tải', STAGING: 'Đang đọc dữ liệu',
  PROFILED: 'Đã trích xuất Bronze', RUNNING: 'Đang xử lý', SUCCESS: 'Hoàn tất',
  PARTIAL_SUCCESS: 'Hoàn tất một phần', FAILED: 'Thất bại', CACHED: 'Dùng kết quả đã lưu'
};
const tabs = [
  ['overview', 'Tổng quan'], ['schema', 'Schema & quan hệ'], ['bronze', 'Metadata Bronze'],
  ['silver', 'Metadata Silver'], ['quarantine', 'Quarantine'],
  ['trust', 'Data Trust Score'], ['history', 'Lịch sử xử lý']
];
let queue = [];
let busy = false;
let current;
let earlyJob;
let selectedTable;
let selectedTab = 'overview';
let renderVersion = 0;
let reviewDefinitions;
let reviewTextFields = {};
let reviewTextLimit = 500;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className = 'secondary') {
  const node = element('button', text, className);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function status(value) {
  return statuses[value] || value || '—';
}

function bytes(value) {
  if (value == null) return '—';
  if (value < 1024) return number.format(value) + ' B';
  if (value < 1024 ** 2) return number.format(value / 1024) + ' KiB';
  return number.format(value / 1024 ** 2) + ' MiB';
}

function display(value) {
  if (value == null) return '—';
  if (typeof value === 'number') return number.format(value);
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function metricText(value, key, state) {
  if (value == null) return state === 'not_applicable' ? 'Không áp dụng' : 'Chưa đủ bằng chứng';
  if (key.endsWith('_ratio') || key.endsWith('_rate')) return percentage.format(value);
  if (key === 'file_size') return bytes(value);
  return display(value);
}

function table(parent, headers, rows) {
  const wrapper = element('div', undefined, 'scroll');
  const grid = element('table');
  const head = grid.createTHead().insertRow();
  for (const title of headers) {
    const th = element('th', title);
    th.scope = 'col';
    head.append(th);
  }
  const body = grid.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = display(value);
    }
  }
  wrapper.append(grid);
  parent.append(wrapper);
}

function details(parent, title, open = false) {
  const result = element('details');
  result.open = open;
  result.append(element('summary', title));
  parent.append(result);
  return result;
}

function stats(target, items) {
  const box = element('div', undefined, 'stats');
  for (const [label, value] of items) {
    const card = element('div', undefined, 'stat');
    card.append(element('strong', display(value)), element('span', label));
    box.append(card);
  }
  target.append(box);
}

function selectControl(parent, text, choices, selected, handler, empty) {
  const label = element('label', text, 'select-label');
  const select = document.createElement('select');
  if (empty) select.add(new Option(empty, ''));
  for (const [value, caption] of choices) select.add(new Option(caption, value));
  select.value = selected ?? '';
  select.addEventListener('change', () => handler(select.value));
  label.append(select);
  parent.append(label);
  return select;
}

function urls(report, key) {
  return '/api/downloads/' + encodeURIComponent(report.collection_id || report.run_id) + '/' + key;
}

function download(target, report, label, path) {
  const link = element('a', label);
  link.href = urls(report, path);
  link.download = '';
  target.append(link);
}

function shortName(name) {
  return name.split('/').at(-1);
}

function setProgress(step, percent) {
  document.querySelector('#progress-area').hidden = false;
  document.querySelector('#status').textContent = step;
  document.querySelector('#percentage').textContent = percent + '%';
  document.querySelector('#progress').value = percent;
}

async function request(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message = response.statusText;
    try { message = (await response.json()).error || message; } catch {}
    throw new Error(message);
  }
  return response.json();
}

function post(url, options = {}) {
  return request(url, {...options, method: 'POST', headers: {'X-DTS-Token': token, ...options.headers}});
}

function renderQueue() {
  const target = document.querySelector('#file-queue');
  target.replaceChildren();
  const note = document.querySelector('#queue-note');
  const hasFolder = !document.querySelector('#folder-import').hidden && Boolean(folder.value.trim());
  const hasInput = Boolean(queue.length || hasFolder);
  domainPicker.hidden = !hasInput;
  scoringDomain.disabled = busy;
  startButton.disabled = busy || !hasInput || !scoringDomain.value;
  folder.disabled = busy || queue.length > 0;
  input.disabled = busy || hasFolder;
  note.textContent = queue.length ? queue.length + ' tệp · ' + bytes(queue.reduce((sum, item) => sum + item.file.size, 0))
    : hasFolder ? 'Đã chọn import theo thư mục' : '';
  if (!queue.length) return;
  table(target, ['Tệp', 'Dung lượng', 'Định dạng', 'Trạng thái', ''], queue.map((item, index) => {
    const remove = button('Xóa', () => {
      queue.splice(index, 1);
      renderQueue();
    });
    remove.disabled = busy;
    remove.setAttribute('aria-label', 'Xóa ' + item.file.name);
    const label = item.message ? status(item.status) + ' · ' + item.message : status(item.status);
    return [item.file.name, bytes(item.file.size), item.format || item.file.name.split('.').at(-1).toUpperCase(), label, remove];
  }));
}

function addFiles(files) {
  if (busy || folder.value.trim()) return;
  for (const file of files) {
    if (queue.some(item => item.file.name === file.name && item.file.size === file.size &&
                           item.file.lastModified === file.lastModified)) continue;
    queue.push({file, status: 'PENDING'});
  }
  renderQueue();
}

function syncFiles(files = []) {
  const sent = queue.filter(item => item.status !== 'FAILED' || !item.transportFailed);
  files.forEach((file, index) => {
    const row = sent[index];
    if (!row) return;
    row.status = file.processing_status;
    row.format = file.file_format;
    row.message = file.issues?.[0]?.message;
  });
  renderQueue();
}

function preview(parent, data) {
  if (!data?.rows?.length) {
    parent.append(element('p', 'Bảng không có bản ghi để xem trước.', 'muted'));
    return;
  }
  table(parent, data.headers, data.rows);
}

function relationshipView(parent, report) {
  const relations = report.relationships || [];
  if (!relations.length) {
    parent.append(element('p', report.relationship_status === 'Unknown' || report.tables?.length < 2
      ? 'Cần ít nhất hai bảng để phân tích quan hệ.' : 'Chưa phát hiện quan hệ đủ bằng chứng.', 'muted'));
    return;
  }
  const graph = element('div', undefined, 'relationship-graph');
  graph.setAttribute('aria-label', 'Sơ đồ các quan hệ ứng viên');
  for (const edge of relations) {
    const line = element('div', undefined, 'relationship-edge');
    const arrow = element('div', edge.relationship_type + ' →', 'edge-arrow');
    arrow.append(element('small', 'Tin cậy ' + percentage.format(edge.confidence_score)));
    const left = element('div', shortName(edge.source_table), 'edge-node');
    left.append(element('small', edge.source_column));
    const right = element('div', shortName(edge.target_table), 'edge-node');
    right.append(element('small', edge.target_column));
    line.append(left, arrow, right);
    graph.append(line);
  }
  parent.append(graph);
  const evidence = details(parent, 'Bằng chứng quan hệ');
  table(evidence, ['Nguồn', 'Đích', 'Khớp', 'Dòng không khớp', 'Bằng chứng'], relations.map(edge => [
    shortName(edge.source_table) + ' · ' + edge.source_column,
    shortName(edge.target_table) + ' · ' + edge.target_column,
    percentage.format(edge.matching_ratio), edge.orphan_record_count, edge.detection_evidence
  ]));
}

async function reportPreview(report, selected, layer) {
  if (earlyJob) return selected.preview;
  return (await request(urls(report, selected.id + '/preview')))[layer];
}

async function reportMetadata(report, selected, layer) {
  const uri = earlyJob ? '/api/jobs/' + earlyJob + '/bronze/' + selected.id :
    urls(report, selected.id + '/' + layer + '_metadata');
  return request(uri);
}

function renderKeyCheck(parent, report, selected) {
  const names=[...new Set((selected.schema||[]).map(c=>c.normalized_column_name).filter(n=>typeof n==='string'&&n))];
  if(!names.length) return;
  const section=details(parent,'Kiểm tra khóa chính trên Bronze (tùy chọn)',true);
  section.append(element('p','Chọn một hoặc nhiều cột tạo thành một khóa. Kiểm tra thiếu và trùng trên toàn bộ Bronze; không tự xác nhận ý nghĩa nghiệp vụ, không thay đổi dữ liệu hay điểm.','muted'));
  const form=element('form',undefined,'key-check-form'),fieldset=element('fieldset',undefined,'key-options');
  fieldset.append(element('legend','Chọn tối đa 8 cột'));
  const controls=names.map(name=>{
    const label=element('label',undefined,'key-option'),input=element('input');
    input.type='checkbox';input.value=name;
    label.append(input,element('span',name));fieldset.append(label);return input;
  });
  form.append(fieldset);
  const submit=element('button','Kiểm tra khóa đã chọn','button');
  submit.type='submit';submit.disabled=true;
  const note=element('p',undefined,'muted');note.setAttribute('role','status');
  const output=element('div');output.setAttribute('aria-live','polite');
  form.append(submit,note);section.append(form,output);
  const chosen=()=>controls.filter(c=>c.checked).map(c=>c.value);
  let pending=false,revision=0,touched=false;
  const version=renderVersion;
  const active=()=>current===report&&selectedTable===selected.id&&renderVersion===version&&section.isConnected!==false;
  const validResult=value=>value&&value.schema==='key-check-v1'&&value.collection_id===report.collection_id&&
    value.run_id===report.run_id&&value.table_id===selected.id&&value.layer==='bronze'&&
    !value.target_table_id&&value.kind!=='foreign'&&
    ['pass','fail','insufficient'].includes(value.status)&&Array.isArray(value.columns)&&value.columns.length&&
    value.columns.every(col=>names.includes(col));
  const count=x=>Number.isSafeInteger(x)&&x>=0?number.format(x):'Chưa đo';
  function draw(check){
    if(!validResult(check))throw new Error('Kết quả kiểm tra khóa không khớp bảng hiện tại.');
    output.replaceChildren();
    const wording={pass:'Không thiếu và không trùng trong snapshot',fail:'Có dòng thiếu hoặc trùng khóa',insufficient:'Chưa đủ căn cứ kiểm tra khóa'};
    output.append(element('h3',wording[check.status]),element('p','Khóa: '+check.columns.join(' + ')));
    stats(output,[['Dòng Bronze',count(check.rows)],['Dòng thiếu ít nhất một thành phần',count(check.missing_rows)],
      ['Dòng có khóa xuất hiện nhiều lần',count(check.duplicate_rows)],['Nhóm khóa trùng',count(check.duplicate_groups)]]);
    output.append(element('p','Dòng trùng tính tất cả dòng thuộc nhóm khóa lặp, không chỉ dòng thừa. Kết quả chỉ áp dụng cho snapshot đã kiểm.','muted'));
    if(typeof check.interpretation==='string')details(output,'Căn cứ kiểm tra').append(element('p',check.interpretation));
    const config=check.config_rule;
    const tables=config?.parameters?.tables;
    if(config?.rule_id==='confirmed_key'&&config.condition==='primary_key'&&
       typeof check.table_name==='string'&&check.table_name===selected.name&&tables&&
       Object.hasOwn(tables,check.table_name)&&Array.isArray(tables[check.table_name])&&
       tables[check.table_name].length===check.columns.length&&
       tables[check.table_name].every((col,i)=>col===check.columns[i])){
      const guide=details(output,'Dùng khóa đã xác nhận trong lượt xử lý tiếp theo');
      guide.append(element('p','Chỉ sử dụng nếu bạn xác nhận đây là khóa nghiệp vụ. Phép kiểm Bronze không tự sửa cấu hình, dữ liệu hoặc điểm đã lưu.','muted'));
      if(typeof check.config_note==='string')guide.append(element('p',check.config_note));
      guide.append(element('p','Sao chép mục bảng sau và hợp nhất vào confirmed_key.parameters.tables trong configs/validation_rules.yaml. Giữ các bảng đã cấu hình khác.'));
      guide.append(element('pre',JSON.stringify({[check.table_name]:check.columns},null,2),'scroll key-config'));
    }
  }
  function update(){
    const n=chosen().length;
    submit.disabled=pending||n<1||n>8;
    note.textContent=n>8?'Chỉ chọn tối đa 8 cột.':n?n+' cột đã chọn':'Chọn cột để bắt đầu.';
  }
  for(const control of controls)control.addEventListener('change',()=>{touched=true;update();});
  update();
  const route='/api/collections/'+encodeURIComponent(report.collection_id)+'/key-checks';
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    const columns=chosen();
    if(!active()||pending||!columns.length||columns.length>8)return;
    pending=true;const ticket=++revision;fieldset.disabled=true;update();note.textContent='Đang kiểm tra…';
    try{
      const check=await post(route,{headers:{'Content-Type':'application/json'},body:JSON.stringify({run_id:report.run_id,table_id:selected.id,columns})});
      if(active()&&ticket===revision){
        if(!validResult(check)||check.columns.length!==columns.length||check.columns.some((c,i)=>c!==columns[i]))
          throw new Error('Kết quả không khớp khóa đã chọn.');
        draw(check);
      }
    }catch(error){
      if(active()&&ticket===revision)output.replaceChildren(element('p',error.message,'error'));
    }finally{pending=false;fieldset.disabled=false;update();}
  });
  // Restore only an exact saved check of this table and run, not a different snapshot.
  request(route,{headers:{'X-DTS-Token':token}}).then(data=>{
    if(!active()||touched||revision!==0||!Array.isArray(data?.checks))return;
    const check=data.checks.find(validResult);
    if(check){for(const control of controls)control.checked=check.columns.includes(control.value);update();draw(check);}
  }).catch(()=>{});
}

function renderForeignCheck(parent,report,selected){
  const names=t=>[...new Set((t?.schema||[]).map(c=>c.normalized_column_name).filter(n=>typeof n==='string'&&n))];
  const sourceNames=names(selected),targets=(report.tables||[]).filter(t=>names(t).length);
  if(!sourceNames.length||!targets.length)return;
  const section=details(parent,'Kiểm tra khóa ngoại trên Bronze (tùy chọn)');
  section.append(element('p','Chọn bảng đích và các cặp cột tương ứng theo đúng thứ tự. Chỉ kiểm tra snapshot Bronze, không xác nhận quan hệ nghiệp vụ hay thay đổi điểm.','muted'));
  const form=element('form',undefined,'key-check-form'),pairs=element('div');
  const target=selectControl(form,'Bảng đích',targets.map(t=>[t.id,shortName(t.name)]),'',reset,'Chọn bảng đích');
  form.append(pairs);
  const add=button('Thêm cặp cột',()=>addPair()),remove=button('Bỏ cặp cuối',()=>{
    if(rows.length>1){rows.pop();pairs.replaceChildren(...rows.map(r=>r.row));update();}
  });
  const submit=element('button','Kiểm tra khóa ngoại','button');submit.type='submit';
  const output=element('div');output.setAttribute('aria-live','polite');
  form.append(add,remove,submit);section.append(form,output);
  let rows=[],pending=false;
  const version=renderVersion;
  const active=()=>current===report&&selectedTable===selected.id&&renderVersion===version&&section.isConnected!==false;
  const values=()=>({columns:rows.map(r=>r.left.value),target_columns:rows.map(r=>r.right.value)});
  const complete=cols=>cols.length>0&&cols.every(Boolean)&&new Set(cols).size===cols.length;
  function update(){
    const v=values(),disabled=!target.value||pending;
    add.disabled=disabled||rows.length>=8;remove.disabled=pending||rows.length<=1;
    submit.disabled=disabled||!complete(v.columns)||!complete(v.target_columns);
  }
  function addPair(){
    if(rows.length>=8)return;
    const row=element('div',undefined,'heading filter-row'),dest=names(targets.find(t=>t.id===target.value));
    const left=selectControl(row,'Cột nguồn '+(rows.length+1),sourceNames.map(n=>[n,n]),'',update,'Chọn cột');
    const right=selectControl(row,'Cột đích '+(rows.length+1),dest.map(n=>[n,n]),'',update,'Chọn cột');
    rows.push({row,left,right});pairs.append(row);update();
  }
  function reset(){rows=[];pairs.replaceChildren();addPair();output.replaceChildren();}
  reset();
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    const v=values(),targetId=target.value;
    if(!active()||pending||submit.disabled)return;
    const payload={run_id:report.run_id,table_id:selected.id,...v,target_table_id:targetId};
    pending=true;target.disabled=true;for(const r of rows)r.left.disabled=r.right.disabled=true;update();
    output.replaceChildren(element('p','Đang kiểm tra…','muted'));
    try{
      const check=await post('/api/collections/'+encodeURIComponent(report.collection_id)+'/key-checks',
        {headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if(!active())return;
      const same=(a,b)=>Array.isArray(a)&&a.length===b.length&&a.every((x,i)=>x===b[i]);
      if(check?.schema!=='key-check-v1'||check.kind!=='foreign'||check.layer!=='bronze'||
         check.collection_id!==report.collection_id||check.run_id!==report.run_id||check.table_id!==selected.id||
         check.target_table_id!==targetId||!same(check.columns,v.columns)||!same(check.target_columns,v.target_columns)||
         !['pass','fail','insufficient'].includes(check.status))throw new Error('Kết quả khóa ngoại không khớp lựa chọn.');
      const wording={pass:'Khớp khóa và đích duy nhất trong snapshot',fail:'Có lỗi liên kết hoặc khóa đích không hợp lệ',insufficient:'Chưa đủ căn cứ kiểm tra khóa ngoại'};
      const count=x=>Number.isSafeInteger(x)&&x>=0?number.format(x):'Chưa đo';
      output.replaceChildren(element('h3',wording[check.status]),element('p',v.columns.join(' + ')+' → '+shortName(targets.find(t=>t.id===targetId).name)+' · '+v.target_columns.join(' + ')));
      stats(output,[['Dòng nguồn',count(check.rows)],['Dòng thiếu thành phần',count(check.missing_rows)],['Dòng nguồn khớp',count(check.matched_complete_rows)],
        ['Dòng nguồn không khớp',count(check.orphan_rows)],['Dòng khóa đích thiếu',count(check.target_key?.missing_rows)],['Dòng khóa đích trùng',count(check.target_key?.duplicate_rows)]]);
      if(typeof check.interpretation==='string')output.append(element('p',check.interpretation,'muted'));
    }catch(error){if(active())output.replaceChildren(element('p',error.message,'error'));}
    finally{pending=false;target.disabled=false;for(const r of rows)r.left.disabled=r.right.disabled=false;update();}
  });
}

function renderSchema(parent, selected, report) {
  if (selected) {
    table(parent, ['Cột gốc', 'Cột chuẩn hóa', 'Kiểu gốc', 'Kiểu suy luận', 'Ngữ nghĩa', 'Tin cậy suy luận',
      'Tin cậy ngữ nghĩa', 'Nullable', 'Duy nhất', 'NULL', 'Tỷ lệ distinct', 'PK ứng viên', 'FK ứng viên'],
    selected.schema.map(field => [
      field.original_column_name, field.normalized_column_name, field.original_dtype, field.inferred_dtype,
      field.semantic_type, percentage.format(field.inference_confidence || 0),
      percentage.format(field.semantic_confidence || 0), field.nullable ? 'Có' : 'Không', field.unique_count,
      field.null_count, field.distinct_ratio != null ? percentage.format(field.distinct_ratio) : '—',
      field.candidate_primary_key ? 'Có' : '—',
      field.candidate_foreign_key.map(item => shortName(item.target_table) + ' · ' + item.target_column).join(', ')
    ]));
  }
  if (selected && !earlyJob && report.collection_id && report.run_id){
    renderKeyCheck(parent,report,selected);
    renderForeignCheck(parent,report,selected);
  }
  parent.append(element('h3', 'Sơ đồ quan hệ', 'section-heading'));
  relationshipView(parent, report);
}

async function renderMetadata(parent, report, selected, layer) {
  const data = await reportMetadata(report, selected, layer);
  const quality = Object.entries(data.quality).filter(([, value]) => typeof value?.status === 'string');
  table(parent, ['Chỉ số', 'Giá trị', 'Trạng thái'], quality.map(([key, value]) =>
    [labels[key] || key, metricText(value.value, key, value.status), value.status]));
  const columns = details(parent, 'Thống kê từng cột', true);
  let area = element('div');
  selectControl(columns, 'Cột', data.column_names.map(col => [col, col]), data.column_names[0], col => {
    area.replaceChildren();
    drawColumn(col);
  });
  columns.append(area);
  function drawColumn(col) {
    table(area, ['Metadata', 'Giá trị', 'Trạng thái'], Object.entries({
      ...data.quality.columns[col], ...data.statistics[col]
    }).map(([key, value]) => [key, value.value, value.status]));
  }
  if (data.column_names.length) drawColumn(data.column_names[0]);
  details(parent, 'Metadata JSON').append(element('pre', JSON.stringify(data, null, 2), 'scroll muted'));
  if (layer === 'silver') preview(details(parent, '10 dòng đầu của Silver', true), await reportPreview(report, selected, layer));
}

async function renderQuarantine(parent, report, selected) {
  if (!selected.quarantine_rows) {
    parent.append(element('p', 'Bảng này không có dòng bị cách ly.', 'muted'));
    return;
  }
  const filters = element('div', undefined, 'heading filter-row');
  const output = element('div');
  parent.append(filters, output);
  const base = '/api/quarantine/' + report.collection_id + '/' + selected.id;
  let offset = 0;
  let revision = 0;
  const initial = await request(base);
  const type = selectControl(filters, 'Loại lỗi', initial.error_types.map(item => [item, item]), '', reset, 'Tất cả');
  const severity = selectControl(filters, 'Mức độ', initial.severities.map(item => [item, item]), '', reset, 'Tất cả');
  function reset() { offset = 0; load(); }
  async function load() {
    const version = ++revision;
    try {
      const params = new URLSearchParams({type: type.value, severity: severity.value, offset});
      const page = await request(base + '?' + params);
      if (version === revision) draw(page);
    } catch (error) {
      output.replaceChildren(element('p', error.message, 'error'));
    }
  }
  function draw(page) {
    output.replaceChildren();
    table(output, ['ID dòng', 'Bản ghi gốc', 'Rule', 'Lỗi', 'Mức độ', 'Thời điểm'],
      page.rows.map(row => [row.__dts_row_id, row.original_record, row.rules.join(', '), row.reasons.join(', '),
        row.severities.join(', '), row.processed_at]));
    const navigation = element('div', undefined, 'heading filter-row');
    const previous = button('Trang trước', () => { offset = Math.max(0, offset - 25); load(); });
    previous.disabled = offset === 0;
    const next = button('Trang sau', () => { offset += 25; load(); });
    next.disabled = !page.has_more;
    navigation.append(previous, next);
    output.append(navigation);
  }
  draw(initial);
}

async function history(parent, report) {
  if (report) {
    const section = element('div', undefined, 'history-summary');
    stats(section, [['Collection', report.collection_id], ['Run', report.run_id],
      ['Thời gian xử lý', number.format(report.duration_seconds) + ' giây'], ['Cache', status(report.status)]]);
    table(section, ['Phiên bản', 'Giá trị'], Object.entries(report.versions || {}));
    if (report.cached_from_collection_id) section.append(element('p', 'Kết quả từ collection ' +
      report.cached_from_collection_id, 'muted'));
    const links = element('div', undefined, 'links');
    for (const item of report.tables || []) download(links, report, 'Lineage · ' + shortName(item.name), item.id + '/lineage');
    section.append(links);
    parent.append(section);
  }
  const records = await request('/api/history');
  if (!records.length) {
    parent.append(element('p', 'Chưa có lượt nhập.', 'muted'));
    return;
  }
  table(parent, ['Lượt nhập', 'Thời điểm', 'Trạng thái', ''], records.map(item => [
    item.title, new Date(item.received_at).toLocaleString('vi'), status(item.status),
    button('Mở', async () => {
      try {
        const saved = await request('/api/collections/' + item.collection_id);
        earlyJob = null;
        selectedTable = null;
        selectedTab = 'overview';
        current = saved;
        renderResult();
      } catch (error) { parent.append(element('p', error.message, 'error')); }
    })
  ]));
}

function renderUsage(parent, report, selected) {
  const rec=report.usage_recommendations;
  const stateLabels={candidate_with_checks:'Có thể khảo sát, cần xác minh',needs_review:'Cần kiểm tra trước khi dùng',
    insufficient_evidence:'Chưa đủ bằng chứng',blocked:'Chưa nên sử dụng'};
  if(!rec||rec.schema!=='usage-recommendations-v1'||rec.layer!=='silver'||!Object.hasOwn(stateLabels,rec.status)){
    return;
  }
  const section=element('section',undefined,'usage-summary');
  section.append(element('h3','Đề xuất sử dụng dữ liệu Silver'),element('p',stateLabels[rec.status],rec.status==='blocked'?'error':''));
  section.append(element('p','Chỉ là gợi ý từ dữ liệu đã đo; chưa xác nhận quyền sử dụng hay độ phù hợp nghiệp vụ.','muted'));
  const validUse=u=>u&&typeof u.label==='string'&&['candidate','needs_review'].includes(u.verdict)&&
    typeof u.reason==='string'&&typeof u.next_action==='string'&&Array.isArray(u.evidence)&&u.evidence.every(x=>typeof x==='string');
  const allTables=Array.isArray(rec.tables)?rec.tables:[];
  const allMulti=Array.isArray(rec.multi_table)?rec.multi_table.filter(validUse):[];
  const allUses=rec.status==='blocked'?[]:[...allTables.flatMap(t=>Array.isArray(t.uses)?t.uses.filter(validUse):[]),...allMulti];
  // The dataset may contain unrelated tables: consolidate opportunities across
  // its observed scopes, not a claim that every table supports the same task.
  const catalog=new Map();
  for(const use of allUses){
    const previous=catalog.get(use.label);
    if(!previous||use.verdict==='candidate')catalog.set(use.label,use.verdict);
  }
  const candidates=[...catalog].filter(([,v])=>v==='candidate').map(([label])=>label);
  const review=[...catalog].filter(([,v])=>v==='needs_review').map(([label])=>label);
  if(catalog.size){
    section.append(element('h4','Gợi ý trên toàn bộ hồ sơ'));
    if(candidates.length)section.append(element('p','Có thể khảo sát một số bảng: '+candidates.join(', ')+'.'));
    if(review.length)section.append(element('p','Cần kiểm tra điều kiện: '+review.join(', ')+'.','muted'));
  }
  const tableRec=allTables.find(t=>t.table_id===selected?.id);
  const single=Array.isArray(tableRec?.uses)?tableRec.uses.filter(validUse):[];
  const multi=allMulti.filter(u=>u.table_ids?.includes(selected?.id));
  const uses=rec.status==='blocked'?[]:[...single,...multi];
  if(uses.length){
    section.append(element('h4','Gợi ý riêng cho bảng đang xem'));
    const list=element('ul',undefined,'usage-list');
    for(const u of uses)
      list.append(element('li',u.label+': '+(u.verdict==='candidate'?'Có thể khảo sát (cần xác minh)':'Cần kiểm tra thêm')));
    section.append(list);
  }
  if(!uses.length&&rec.status!=='blocked')section.append(element('p','Chưa có gợi ý riêng cho bảng đang chọn.','muted'));
  const more=details(section,'Căn cứ và việc cần kiểm tra');
  if(typeof rec.summary==='string')more.append(element('p',rec.summary));
  for(const u of uses){
    more.append(element('h4',u.label),element('p',u.reason),element('p','Bước tiếp theo: '+u.next_action));
    if(u.evidence.length){const list=element('ul');for(const fact of u.evidence)list.append(element('li',fact));more.append(list);}
  }
  if(Array.isArray(rec.caveats)){const list=element('ul');for(const caveat of rec.caveats.filter(x=>typeof x==='string'))list.append(element('li',caveat));more.append(list);}
  parent.append(section);
}

async function renderContent(parent, report, selected, active) {
  if (active === 'overview') {
    if(!earlyJob){
      const item=selectedScore(report,selected);
      if(item){
        parent.append(element('h3',item.result.domain_name));
        renderScoreSummary(parent,item,true);
        parent.append(button('Xem điểm và bổ sung bằng chứng',()=>{selectedTab='trust';renderResult();}));
      }
      renderUsage(parent,report,selected);
    }
    const files = report.inputs || [];
    if (files.length) {
      table(parent, ['Tệp nguồn', 'Dung lượng', 'Định dạng', 'Số bảng', 'Trạng thái', 'Hồ sơ'], files.map(file => {
        const links = element('span', undefined, 'links');
        if (!earlyJob && file.manifest_path) download(links, report, 'Manifest', 'manifest/' + file.dataset_id);
        return [file.file_name, bytes(file.file_size), file.file_format, file.table_list?.length,
          status(file.processing_status), links];
      }));
    }
    const issues = report.errors || files.flatMap(file => (file.issues || []).map(issue => ({...issue, file_name: file.file_name})));
    for (const item of issues) parent.append(element('p',
      [item.location || item.file_name, item.message].filter(Boolean).join(' · '), 'error'));
    if (selected) {
      stats(parent, [['Dòng Bronze', selected.bronze_rows], ['Số cột', selected.column_count],
        ['Trạng thái bảng', status(selected.status || 'PROFILED')]]);
      preview(details(parent, '10 dòng đầu của Bronze', true), await reportPreview(report, selected, 'bronze'));
    }
  } else if (active === 'schema') renderSchema(parent, selected, report);
  else if (active === 'bronze' || active === 'silver') await renderMetadata(parent, report, selected, active);
  else if (active === 'quarantine') await renderQuarantine(parent, report, selected);
  else if (active === 'trust') renderTrustScore(parent, report, selected);
  else if (active === 'history') await history(parent, report);
}

const scoringStatuses = {
  ASSESSED: 'Đã đánh giá', CONDITIONAL: 'Có điều kiện / chưa xác minh', PROVISIONAL: 'Tạm thời',
  UNKNOWN: 'Thiếu bằng chứng', NOT_APPLICABLE: 'Không áp dụng', INSUFFICIENT_EVIDENCE: 'Chưa đủ bằng chứng',
  BLOCKED: 'Bị chặn', FAILED: 'Chấm điểm thất bại',
};
const evidenceLabels = {direct:'Đo trực tiếp', conditional:'Đo theo điều kiện', attested:'Khai báo / tài liệu',
  user:'Người dùng tự đánh giá', unknown:'Chưa có bằng chứng', not_applicable:'Không áp dụng'};
const validPoints=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0&&x<=100;
const pointText=x=>validPoints(x)?number.format(x)+' / 100':'Chưa đủ bằng chứng';
const pct=x=>validPoints(x)?number.format(x)+'%':'Chưa ghi nhận';
const scoreBlocked=r=>['BLOCKED','FAILED'].includes(r.status)||Boolean(r.blockers?.length);
function selectedScore(report, selected) {
  const overall=report.trust_score_evaluation;
  if(!overall || !['2.0','2.1'].includes(overall.contract_version)) return null;
  const group=(overall.groups||[]).find(item=>item.table_ids?.includes(selected?.id));
  const result=group?.final||selected?.trust_score_evaluation?.final||overall.final||overall.input_results?.[0]?.final;
  return result?{result,group,legacy:overall.contract_version==='2.0'}:null;
}
function renderScoreSummary(parent, item, compact=false) {
  const {result:r,legacy}=item;
  const blocked=scoreBlocked(r);
  const cov=r.evidence_coverage,complete=validPoints(r.coverage)&&r.coverage>=100-1e-6&&!r.missing_evidence?.length;
  const direct=!legacy&&!blocked&&complete&&r.status==='ASSESSED'&&validPoints(cov?.direct)&&cov.direct>=100-1e-6&&validPoints(r.score);
  const conditional=!legacy&&!blocked&&complete&&r.status==='CONDITIONAL'&&validPoints(cov?.unknown)&&cov.unknown<=1e-6&&validPoints(r.conditional_score);
  const historical=legacy&&!blocked&&validPoints(r.score);
  const rows=[[direct?'Trust Score tổng':conditional?'Trust Score có điều kiện (chưa xác minh)':historical?'Điểm lịch sử (chưa xác minh)':'Trust Score tổng',
    direct?pointText(r.score):conditional?pointText(r.conditional_score):historical?pointText(r.score):'Chưa công bố']];
  if(!direct&&!conditional&&!historical)rows.push(['Điểm trên phần đã đánh giá (tạm thời)',pointText(r.assessed_score)]);
  rows.push(['Độ bao phủ bằng chứng',pct(r.coverage)]);
  if(!legacy&&!blocked&&!complete&&validPoints(r.score_bounds?.min)&&validPoints(r.score_bounds?.max)&&r.score_bounds.min<=r.score_bounds.max)
    rows.push(['Khoảng điểm theo phần chưa biết',number.format(r.score_bounds.min)+' – '+number.format(r.score_bounds.max)]);
  stats(parent,rows);
  if(compact)parent.append(element('p','Độ bao phủ là tỷ trọng tiêu chí có bằng chứng, không phải tỷ lệ dữ liệu đúng.','muted'));
  if(legacy)parent.append(element('p','Kết quả cũ chỉ để tham khảo. Xử lý lại dữ liệu để dùng mô hình bằng chứng mới và sửa khai báo.','muted'));
  else if(conditional)parent.append(element('p','Điểm theo phép đo và khai báo, chưa được xác minh độc lập.','muted'));
  else if(!direct&&!blocked)parent.append(element('p','Điểm tạm thời chỉ trên phần đã đánh giá, có thể gồm khai báo chưa xác minh. Phần chưa biết không bị chấm 0; khoảng điểm là giới hạn lý thuyết.','muted'));
  if(blocked){
    parent.append(element('p',scoringStatuses[r.status]||'Bị chặn','error'));
    for(const blocker of r.blockers||[])parent.append(element('p',blocker.description||blocker.suggested_action||'Có điều kiện chặn.','error'));
  }
  if(cov&&['direct','conditional','attested','user','unknown'].every(k=>validPoints(cov[k]))){
    const breakdown=details(parent,'Nguồn bằng chứng và độ bao phủ',!compact);
    stats(breakdown,['direct','conditional','attested','user','unknown'].map(k=>[evidenceLabels[k],pct(cov[k])]));
    breakdown.append(element('p','Đây là tỷ trọng các tiêu chí, không phải tỷ lệ dữ liệu đúng.','muted'));
  }
  if(!legacy&&r.missing_evidence?.length)parent.append(element('p',r.missing_evidence.length+' tiêu chí chưa có bằng chứng. Có thể bổ sung nếu biết.','muted'));
}
function renderTrustScore(parent, report, selected) {
  const item=selectedScore(report,selected);
  if(!item){parent.append(element('p','Chưa có kết quả chấm điểm tương thích. Xử lý lại dữ liệu nếu cần.','muted'));return;}
  const {result,group,legacy}=item;
  parent.append(element('h3',result.domain_name+(group?' · Nhóm dataset':'')));
  renderScoreSummary(parent,item);
  if(result.dimensions?.length)renderScoreBreakdown(details(parent,'Xem điểm từng tiêu chí'),result.dimensions,legacy);
  if(!legacy&&reviewDefinitions&&['general','healthcare','finance'].includes(result.domain)&&!scoreBlocked(result))
    renderScoreReview(parent,report,result);
}

function renderScoreBreakdown(parent, dimensions, legacy=false) {
  const weight = value => percentage.format(value / 100);
  const score=(value,state)=>value==null?(state==='NOT_APPLICABLE'?'Không áp dụng':'Chưa có bằng chứng'):pointText(value);
  parent.append(element('h3', 'Điểm từng tiêu chí'));
  table(parent, ['Mã', 'Tiêu chí', legacy?'Điểm đã lưu':'Điểm phần đã đánh giá', 'Bao phủ', 'Trọng số áp dụng', 'Điểm đóng góp'],
    dimensions.map(dim => [dim.criterion_id, dim.criterion_name, score(dim.score,dim.status),pct(dim.coverage),
      weight(dim.effective_weight), dim.supported_points]));

  const subsection = details(parent, 'Xem điểm các tiêu chí con');
  for (const dim of dimensions) {
    subsection.append(element('h4', dim.criterion_id + ' · ' + dim.criterion_name));
    table(subsection, ['Tiêu chí con', 'Điểm', 'Trọng số áp dụng', 'Điểm đóng góp', 'Cách đánh giá'],
      dim.rules.map(rule => [
        reviewDefinitions?.[rule.rule_id]?.[0] ?? rule.metadata_name,
        score(rule.score,rule.evidence_state), weight(rule.effective_weight), rule.contribution,
        rule.evidence_state==='NOT_APPLICABLE'?'Không áp dụng':rule.evidence_state==='UNKNOWN'?'Chưa có bằng chứng':
          evidenceLabels[rule.evidence_basis]||(rule.score_basis==='manual_assessment'?'Người dùng tự đánh giá':'Bằng chứng đã lưu'),
      ]));
  }
}

function renderScoreReview(parent, report, result) {
  const fields = result.dimensions.flatMap(dim => dim.rules).filter(
    item => item.evidence_state === 'UNKNOWN' || item.score_basis === 'manual_assessment');
  if (!fields.length) return;
  const missing = result.missing_evidence.length;
  const section=details(parent,missing?'Bổ sung tiêu chí còn thiếu (tùy chọn)':'Sửa đánh giá bổ sung (tùy chọn)');
  const form = element('form', undefined, 'general-review');
  const error = element('p', undefined, 'error');
  error.setAttribute('role', 'alert');
  error.hidden = true;
  const hasTextFields = fields.some(rule => Object.hasOwn(reviewTextFields, rule.rule_id));
  form.append(element('p', hasTextFields
    ? 'Chỉ nhập điều thực sự biết; để trống nếu chưa rõ. Nội dung tự khai chưa được xác minh.'
    : 'Chỉ chọn mức điểm khi biết. Để Chưa biết nếu không có căn cứ; đây là tự đánh giá.', 'muted'));
  for (const rule of fields) {
    const [name, definition] = reviewDefinitions[rule.rule_id] ||
      [rule.metadata_name, rule.explanation];
    const label = element('label');
    const copy = element('span');
    copy.append(element('strong', name), element('span', definition, 'muted'));
    const placeholder = reviewTextFields[rule.rule_id];
    const control = element(placeholder ? 'input' : 'select');
    control.name = rule.rule_id;
    if (placeholder) {
      control.type = 'text';
      control.placeholder = placeholder;
      control.maxLength = reviewTextLimit;
      control.value = rule.manual_text ?? '';
    } else {
      control.append(new Option('Chưa biết / bỏ qua', ''), new Option('0 · Không đạt', '0'),
        new Option('0,5 · Đạt một phần', '0.5'), new Option('1 · Đạt đầy đủ', '1'));
      control.value = (rule.manual_value ?? '').toString();
    }
    label.append(copy, control);
    form.append(label);
  }
  const submit = element('button', 'Lưu thông tin bổ sung', 'button');
  submit.type = 'submit';
  form.append(submit, error);
  section.append(form);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    error.hidden = true;
    submit.disabled = true;
    const choices=Object.create(null);
    for(const [key,value] of new FormData(form)){
      const rule=fields.find(item=>item.rule_id===key);
      if(value.trim()===''){
        if(rule?.score_basis==='manual_assessment'||rule?.evidence_basis==='user')choices[key]=null;
      }else choices[key]=Object.hasOwn(reviewTextFields,key)?value:Number(value);
    }
    if(!Object.keys(choices).length){error.textContent='Chưa có thông tin để bổ sung.';error.hidden=false;submit.disabled=false;return;}
    try {
      const updated = await post('/api/collections/' + report.collection_id + '/score-review', {
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({snapshot_id: result.snapshot_id, choices}),
      });
      if (current === report) {
        current = updated;
        renderResult();
      }
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
}

function renderResult() {
  const version = ++renderVersion;
  results.replaceChildren();
  results.hidden = false;
  const shell = element('section', undefined, 'panel');
  results.append(shell);
  if (!current) {
    shell.append(element('h2', 'Lịch sử xử lý'));
    history(shell).catch(error => shell.append(element('p', error.message, 'error')));
    return;
  }
  const report = current;
  const tables = report.tables || [];
  const selected = tables.find(table => table.id === selectedTable) || tables[0];
  selectedTable = selected?.id;
  const heading = element('div', undefined, 'heading result-heading');
  heading.append(element('h2', report.dataset_name), element('span', earlyJob ? 'Bronze đã sẵn sàng' : status(report.status), 'pill'));
  shell.append(heading);
  stats(shell, [['Tệp nguồn', report.inputs?.length || 0], ['Bảng', tables.length],
    ['Dòng Bronze', tables.reduce((sum, row) => sum + row.bronze_rows, 0)], ['Dung lượng nguồn', bytes(report.total_bytes)]]);
  const navigation = element('div', undefined, 'tabs');
  navigation.setAttribute('role', 'tablist');
  navigation.setAttribute('aria-label', 'Kết quả xử lý');
  shell.append(navigation);
  const active = tabs.some(([id]) => id === selectedTab) ? selectedTab : 'overview';
  const enabled = tabs.filter(([id]) => id === 'overview' || id === 'history' || id === 'trust' && !earlyJob && report.trust_score_evaluation ||
    selected && (!earlyJob || ['schema', 'bronze'].includes(id)));
  if (!enabled.some(([id]) => id === active)) selectedTab = 'overview';
  for (const [id, caption] of tabs) {
    const tab = button(caption, () => { selectedTab = id; renderResult(); document.querySelector('#tab-' + id)?.focus(); }, 'tab');
    tab.id = 'tab-' + id;
    tab.disabled = !enabled.some(([key]) => key === id);
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', String(selectedTab === id));
    tab.setAttribute('aria-controls', 'tab-body');
    tab.tabIndex = selectedTab === id ? 0 : -1;
    tab.addEventListener('keydown', event => {
      const position = enabled.findIndex(([key]) => key === id);
      const shifts = {ArrowLeft: -1, ArrowRight: 1, Home: -position, End: enabled.length - position - 1};
      if (!(event.key in shifts)) return;
      event.preventDefault();
      const next = enabled[(position + shifts[event.key] + enabled.length) % enabled.length][0];
      selectedTab = next;
      renderResult();
      document.querySelector('#tab-' + next)?.focus();
    });
    navigation.append(tab);
  }
  const body = element('div', undefined, 'tab-body');
  body.id = 'tab-body';
  body.setAttribute('role', 'tabpanel');
  body.setAttribute('aria-labelledby', 'tab-' + selectedTab);
  shell.append(body);
  if (selected && selectedTab !== 'history') {
    selectControl(body, 'Bảng', tables.map(table => [table.id, shortName(table.name)]),
      selectedTable, value => { selectedTable = value; renderResult(); });
  }
  if (!earlyJob && report.run_id) {
    const links = element('div', undefined, 'links');
    download(links, report, 'Báo cáo xử lý JSON', 'report');
    if (['SUCCESS', 'PARTIAL_SUCCESS', 'CACHED'].includes(report.status)) download(links, report, 'Toàn bộ kết quả ZIP', 'bundle');
    if (selectedTab === 'schema') {
      download(links, report, 'Schema JSON', 'schema');
      download(links, report, 'Quan hệ JSON', 'relationships');
    } else if (selectedTab === 'bronze' || selectedTab === 'silver') {
      const layer = selectedTab;
      download(links, report, 'Metadata bảng JSON', selected.id + '/' + layer + '_metadata');
      for (const [name, label] of [['dataset', 'Metadata nguồn'], ['table', 'Metadata cấp bảng'], ['column', 'Metadata cấp cột']]) {
        download(links, report, label, 'metadata/' + layer + '/' + selected.dataset_id + '/' + name);
      }
      if (layer === 'silver') download(links, report, 'Silver Parquet', selected.id + '/silver');
    } else if (selectedTab === 'quarantine') {
      download(links, report, 'Quarantine Parquet', selected.id + '/quarantine');
      download(links, report, 'Lỗi Quarantine JSON', selected.id + '/quarantine_errors');
    } else if (selectedTab === 'trust' && report.exports?.trust_score) {
      download(links, report, 'Điểm cuối JSON', 'trust_score');
      if (selected?.artifacts?.scoring_metadata_mapping) {
        download(links, report, 'Bằng chứng và ánh xạ JSON', selected.id + '/scoring_metadata_mapping');
      }
    }
    body.append(links);
  }
  renderContent(body, report, selected, selectedTab).catch(error => {
    if (version === renderVersion) body.append(element('p', error.message, 'error'));
  });
}

async function run() {
  if (busy || startButton.disabled) return;
  const path = folder.value.trim();
  const domain = scoringDomain.value;
  busy = true;
  earlyJob = null;
  current = null;
  selectedTable = null;
  selectedTab = 'overview';
  results.hidden = true;
  queue.forEach(item => Object.assign(item, {status: 'PENDING', transportFailed: false, message: undefined}));
  renderQueue();
  setProgress('Đang tiếp nhận', 0);
  let route;
  let started = false;
  try {
    const job = await post('/api/jobs');
    route = '/api/jobs/' + job.job_id;
    if (path) {
      await post(route + '/folder', {headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path})});
    } else {
      for (const item of queue) {
        item.status = 'UPLOADING';
        renderQueue();
        try {
          await post(route + '/upload', {headers: {'X-Filename': encodeURIComponent(item.file.name)}, body: item.file});
          item.status = 'UPLOADED';
        } catch (error) {
          Object.assign(item, {status: 'FAILED', transportFailed: true, message: error.message});
        }
        renderQueue();
      }
      if (queue.every(item => item.transportFailed)) throw new Error('Không có tệp tải lên thành công.');
    }
    await post(route + '/start', {
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({scoring_domain: domain}),
    });
    started = true;
    while (true) {
      const live = await request(route);
      setProgress(live.step, live.percent);
      if (live.files?.length) syncFiles(live.files);
      if (live.report) {
        earlyJob = null;
        current = live.report;
        renderResult();
        break;
      }
      if (live.error) throw new Error(live.error);
      if (live.overview && !earlyJob) {
        earlyJob = job.job_id;
        current = {...live.overview, collection_id: live.collection_id, inputs: live.files,
          dataset_name: live.files.map(file => file.file_name).join(' + '),
          total_bytes: live.files.reduce((sum, file) => sum + file.file_size, 0)};
        renderResult();
      }
      await new Promise(resolve => setTimeout(resolve, 450));
    }
  } catch (error) {
    if (route && !started) {
      try { await post(route + '/cancel'); } catch {}
    }
    setProgress('Xử lý thất bại', 100);
    results.hidden = false;
    results.replaceChildren(element('p', error.message, 'panel error'));
  } finally {
    busy = false;
    renderQueue();
  }
}

input.addEventListener('change', () => { addFiles([...input.files]); input.value = ''; });
folder.addEventListener('input', renderQueue);
scoringDomain.addEventListener('change', renderQueue);
startButton.addEventListener('click', run);
dropzone.addEventListener('dragover', event => { event.preventDefault(); dropzone.classList.add('drag'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag'));
dropzone.addEventListener('drop', event => {
  event.preventDefault();
  dropzone.classList.remove('drag');
  addFiles([...event.dataTransfer.files]);
});
document.querySelector('#history-open').addEventListener('click', () => {
  selectedTab = 'history';
  renderResult();
  results.scrollIntoView({block: 'start'});
});
request('/api/settings').then(settings => {
  document.querySelector('#folder-import').hidden = !settings.folder_import;
  reviewDefinitions = settings.review_definitions;
  reviewTextFields = settings.review_text_fields ?? {};
  reviewTextLimit = settings.review_text_limit ?? 500;
  if (settings.scoring_domains?.length) {
    const currentDomain = scoringDomain.value;
    scoringDomain.replaceChildren(...settings.scoring_domains.map(([id, label]) => new Option(label, id)));
    scoringDomain.value = currentDomain;
  }
  renderQueue();
  if (current && selectedTab === 'trust') renderResult();
}).catch(() => {});
const collection = new URLSearchParams(location.search).get('collection');
if (/^[a-f0-9]{16}$/.test(collection || '')) {
  request('/api/collections/' + collection).then(report => {
    if (busy) return;
    current = report;
    renderResult();
  }).catch(error => {
    results.hidden = false;
    results.replaceChildren(element('p', error.message, 'panel error'));
  });
}

