// Lightweight DOM smoke of actual frontend functions, no browser claims.
// Run from repository root: node tests/integration/test_web_evidence_ui.cjs
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.value='';this.listeners={};this.isConnected=true;this.checked=false;}
  append(...items){this.children.push(...items)}
  add(item){this.append(item)}
  replaceChildren(...items){this.children=items}
  addEventListener(k,fn){this.listeners[k]=fn}
  setAttribute(k,v){this[k]=v}
  createTHead(){const child=new Element('thead');this.append(child);return child}
  createTBody(){const child=new Element('tbody');this.append(child);return child}
  insertRow(){const child=new Element('tr');this.append(child);return child}
  insertCell(){const child=new Element('td');this.append(child);return child}
}
class Option extends Element{constructor(text,value){super('option');this.textContent=text;this.value=value}}
const walk=e=>[e,...e.children.flatMap(walk)];
const visible=e=>[e.textContent??'',...(e.tag==='details'&&!e.open?e.children.slice(0,1):e.children).map(visible)].join('\n');
const text=e=>walk(e).map(x=>x.textContent??'').join('\n');
const ids=new Map(),calls=[];
const sandbox={Node:Element,Option,calls,document:{createElement:tag=>new Element(tag),querySelector(id){if(!ids.has(id))ids.set(id,new Element('div'));return ids.get(id)}},
 FormData:class {constructor(form){return walk(form).filter(x=>x.name).map(x=>[x.name,x.value])}}};
vm.createContext(sandbox);
const src=fs.readFileSync(path.join(__dirname,'../../web/app.js'),'utf8');
// Event boot requires actual browser; test functions directly without initial network.
vm.runInContext(src.split("input.addEventListener('change'")[0],sandbox);
const run=js=>vm.runInContext(js,sandbox);
run(`
  const partial={domain:"general",domain_name:"Chung",status:"PROVISIONAL",score:null,conditional_score:null,
    coverage:40,assessed_score:80,score_bounds:{min:32,max:92},evidence_coverage:{direct:35,conditional:5,attested:0,user:0,unknown:60},
    missing_evidence:[{rule_id:"unknown1"}],blockers:[],dimensions:[]};
  const covFull={direct:40,conditional:10,attested:10,user:40,unknown:0};
  const conditional={...partial,status:"CONDITIONAL",conditional_score:0,coverage:100,assessed_score:0,missing_evidence:[],evidence_coverage:covFull};
  root=element('main');
  renderScoreSummary(root,{result:partial,legacy:false},true);
`);
assert.match(visible(sandbox.root),/80 \/ 100\nĐiểm trên phần đã đánh giá/);
assert.match(visible(sandbox.root),/40%\nĐộ bao phủ/);
assert.match(visible(sandbox.root),/32 – 92/);
assert.match(visible(sandbox.root),/Chưa công bố\nTrust Score tổng/);
run("root=element('main');renderScoreSummary(root,{result:conditional,legacy:false},true)");
assert.match(visible(sandbox.root),/0 \/ 100\nTrust Score có điều kiện/);
run("root=element('main');renderScoreSummary(root,{result:{...conditional,status:'BLOCKED',blockers:[{description:'Khóa lỗi'}]},legacy:false},true)");
assert.match(visible(sandbox.root),/Chưa công bố\nTrust Score tổng/);assert.match(visible(sandbox.root),/Khóa lỗi/);
run("root=element('main');renderScoreSummary(root,{result:{...conditional,status:'ASSESSED',score:0,evidence_coverage:{direct:100,conditional:0,attested:0,user:0,unknown:0}},legacy:false},true)");
assert.match(visible(sandbox.root),/0 \/ 100\nTrust Score tổng/);
run(`
const t={id:'T',name:'orders.csv',schema:[{normalized_column_name:'order_id'},{normalized_column_name:'item_id'}]};
const rec={schema:'usage-recommendations-v1',layer:'silver',status:'candidate_with_checks',summary:'Lý do dài',caveats:['Chưa xác minh nguồn'],
tables:[{table_id:'T',uses:[{label:'Khảo sát giá',verdict:'candidate',reason:'Cột giá đã đo',next_action:'Xác nhận đơn vị',evidence:['Chi tiết bằng chứng']}]}],
multi_table:[{table_ids:['OTHER'],label:'Gợi ý nhóm khác',verdict:'candidate',reason:'Chi tiết nhóm khác',next_action:'a',evidence:[]}]};
root=element('main');renderUsage(root,{usage_recommendations:rec},t);
`);
assert.match(visible(sandbox.root),/Khảo sát giá: Có thể khảo sát/);
assert.match(visible(sandbox.root),/Gợi ý trên toàn bộ hồ sơ/);assert.match(visible(sandbox.root),/Gợi ý nhóm khác/);
assert.doesNotMatch(visible(sandbox.root),/Chi tiết bằng chứng|Lý do dài|Chi tiết nhóm khác/);
assert.match(text(sandbox.root),/Chi tiết bằng chứng|Lý do dài/);
run("root=element('main');renderUsage(root,{usage_recommendations:{...rec,status:'blocked'}},t)");
assert.doesNotMatch(visible(sandbox.root),/Khảo sát giá/);assert.match(visible(sandbox.root),/Chưa nên sử dụng/);
run(`
 const review={...partial,snapshot_id:'SN',dimensions:[{rules:[
 {rule_id:'unknown1',evidence_state:'UNKNOWN',metadata_name:'Chưa biết'},
 {rule_id:'unknown2',evidence_state:'UNKNOWN',metadata_name:'Chưa biết 2'},
 {rule_id:'old',evidence_state:'ASSESSED',score_basis:'manual_assessment',manual_value:1,metadata_name:'Đã khai'},
 {rule_id:'text',evidence_state:'UNKNOWN',metadata_name:'Chưa biết chữ'}]}]};
 reviewDefinitions={};reviewTextFields={text:'Nhập nếu biết'};current=null;
 post=async(url,options)=>{calls.push({url,body:JSON.parse(options.body)});return {}};
 root=element('main');renderScoreReview(root,{collection_id:'C'},review);
`);
(async()=>{
 let form=walk(sandbox.root).find(x=>x.tag==='form');
 let controls=walk(form).filter(x=>x.name);
 assert.ok(controls.every(x=>!x.required));
 controls.find(x=>x.name==='unknown1').value='0';
 controls.find(x=>x.name==='old').value='';
 await form.listeners.submit({preventDefault(){}});
 assert.deepEqual(JSON.parse(JSON.stringify(calls.pop().body.choices)),{unknown1:0,old:null});
 run(`
 const report={collection_id:'C',run_id:'R'};current=report;selectedTable='T';
 request=async()=>({checks:[]});
 post=async(url,options)=>{const body=JSON.parse(options.body);calls.push({url,body});
 return {schema:'key-check-v1',collection_id:'C',run_id:'R',table_id:'T',layer:'bronze',columns:body.columns,
 status:'fail',table_name:'orders.csv',rows:4,missing_rows:1,duplicate_rows:2,duplicate_groups:1,interpretation:'Exact bronze',config_note:'Merge next run',config_rule:{rule_id:'confirmed_key',condition:'primary_key',parameters:{tables:{'orders.csv':body.columns}}}}};
 root=element('main');renderKeyCheck(root,report,t);
 `);
 form=walk(sandbox.root).find(x=>x.tag==='form');
 controls=walk(form).filter(x=>x.type==='checkbox');
 assert.equal(controls.length,2);controls.forEach(x=>{x.checked=true;x.listeners.change()});
 await form.listeners.submit({preventDefault(){}});
 assert.deepEqual(JSON.parse(JSON.stringify(calls.pop().body)),{run_id:'R',table_id:'T',columns:['order_id','item_id']});
 assert.match(text(sandbox.root),/Có dòng thiếu hoặc trùng khóa/);
 assert.match(text(sandbox.root),/Khóa: order_id \+ item_id/);
 assert.match(visible(sandbox.root),/Dùng khóa đã xác nhận trong lượt xử lý tiếp theo/);
 const config=walk(sandbox.root).find(x=>x.tag==='pre'&&x.className.includes('key-config'));
 assert.deepEqual(JSON.parse(config.textContent),{'orders.csv':['order_id','item_id']});
 assert.doesNotMatch(visible(sandbox.root),/Merge next run/);
 assert.match(text(sandbox.root),/Merge next run/);
 run(`
 const targetTable={id:'P',name:'parent.csv',schema:[{normalized_column_name:'parent_id'},{normalized_column_name:'ordinal'}]};
 report.tables=[t,targetTable];
 post=async(url,options)=>{const body=JSON.parse(options.body);calls.push({url,body});return {
 schema:'key-check-v1',kind:'foreign',collection_id:'C',run_id:'R',table_id:'T',target_table_id:'P',
 columns:body.columns,target_columns:body.target_columns,layer:'bronze',status:'fail',
 rows:10,missing_rows:1,matched_complete_rows:7,orphan_rows:2,target_key:{missing_rows:0,duplicate_rows:0}}};
 root=element('main');renderForeignCheck(root,report,t);
 `);
 form=walk(sandbox.root).find(x=>x.tag==='form');
 let selects=walk(form).filter(x=>x.tag==='select');
 selects[0].value='P';selects[0].listeners.change();
 selects=walk(form).filter(x=>x.tag==='select');
 selects[1].value='order_id';selects[1].listeners.change();
 selects[2].value='parent_id';selects[2].listeners.change();
 await form.listeners.submit({preventDefault(){}});
 assert.deepEqual(JSON.parse(JSON.stringify(calls.pop().body)),{run_id:'R',table_id:'T',columns:['order_id'],target_table_id:'P',target_columns:['parent_id']});
 assert.match(text(sandbox.root),/Có lỗi liên kết hoặc khóa đích không hợp lệ/);
 assert.match(text(sandbox.root),/7\nDòng nguồn khớp/);
 console.log('Frontend partial/conditional/zero/blocked, optional review, scoped recommendations, primary and foreign key handlers passed.');
})().catch(e=>{console.error(e);process.exitCode=1});
