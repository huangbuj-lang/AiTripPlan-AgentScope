"""产品首页（单页：行程规划 + 智能助手两个页签）。"""
PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AiTripPlan 智能旅行助手</title>
<style>body{font-family:system-ui;max-width:820px;margin:20px auto;padding:0 14px;line-height:1.6}
input,select,textarea,button{font-size:15px;padding:8px;margin:4px 0;width:100%;box-sizing:border-box}
button{background:#1677ff;color:#fff;border:0;border-radius:8px;cursor:pointer}
.row{display:flex;gap:8px}.row>*{flex:1}pre{white-space:pre-wrap;background:#f6f6f6;padding:12px;border-radius:8px}
.tabs{display:flex;gap:8px;margin-bottom:8px}.tabs button{width:auto;padding:8px 16px;background:#e8eef7;color:#1677ff}
.tabs button.on{background:#1677ff;color:#fff}#prog{color:#555;font-size:13px}.hide{display:none}</style></head><body>
<h2>AiTripPlan 智能旅行助手</h2>
<div class="tabs"><button id="t1" class="on" onclick="tab(1)">行程规划</button><button id="t2" onclick="tab(2)">智能助手</button></div>
<div id="p1">
<textarea id="text" rows="2" placeholder="如：成都3天2人，每人预算1000，第一天必须去大熊猫基地，第一天15点前回酒店"></textarea>
<div class="row"><input id="destination" placeholder="目的地(可选)"><input id="days" type="number" placeholder="天数">
<input id="people" type="number" placeholder="人数"><input id="budget" type="number" placeholder="总预算"></div>
<div class="row"><select id="pace"><option value="">节奏</option><option value="slow">慢</option>
<option value="normal">适中</option><option value="fast">紧凑</option></select></div>
<button onclick="go()">生成行程</button><div id="prog"></div><pre id="out"></pre></div>
<div id="p2" class="hide">
<textarea id="msg" rows="2" placeholder="如：帮我排一个成都3天2人的行程；成都明天天气；北京到成都的高铁票"></textarea>
<button onclick="send()">发送</button><pre id="chatout"></pre></div>
<script>
function tab(n){document.getElementById('p1').className=n==1?'':'hide';document.getElementById('p2').className=n==2?'':'hide';
document.getElementById('t1').className=n==1?'on':'';document.getElementById('t2').className=n==2?'on':''}
async function go(){
  document.getElementById('out').textContent='生成中…';
  const body={text:document.getElementById('text').value.trim(),
    destination:document.getElementById('destination').value.trim(),days:+document.getElementById('days').value||null,
    people:+document.getElementById('people').value||null,budget:+document.getElementById('budget').value||null,
    pace:document.getElementById('pace').value||null};
  const r=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d=await r.json();
  if(!r.ok){document.getElementById('out').textContent='❌ '+d.error;return}
  if(d.status==='needs_clarification'){document.getElementById('out').textContent='需要补充：\n'+d.questions.join('\n');return}
  const es=new EventSource('/api/plan/'+d.task_id+'/stream');
  es.onmessage=e=>{const ev=JSON.parse(e.data);document.getElementById('prog').textContent='阶段 '+ev.stage+' · '+ev.ts+'s';
    if(ev.stage==='end'){es.close();poll(d.task_id)}};
}
async function poll(id){
  const d=await (await fetch('/api/plan/'+id)).json();
  let s='';
  if(d.skeleton){const sk=d.skeleton,tr=sk.transport||{},b=sk.budget||{};
    s+='【骨架 '+d.data_source+' · 交通 '+(tr.source||'-')+'】\n';
    s+=sk.days.map((x,i)=>'第'+(i+1)+'天：'+x.join(' → ')).join('\n');
    if(b.total)s+='\n预算合计 '+b.total+' 元（'+(b.tier||'')+'档）';s+='\n\n';}
  if(d.plan)s+=d.plan+'\n';
  if(d.error)s+='\n❌ '+d.error;
  document.getElementById('out').textContent=s||'生成中…';
}
async function send(){
  document.getElementById('chatout').textContent='思考中…（行程规划约10~20秒）';
  const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({message:document.getElementById('msg').value.trim()})});
  const d=await r.json();
  document.getElementById('chatout').textContent=(d.reply||d.error||'')+(d.tools_used&&d.tools_used.length?'\n\n— 工具：'+d.tools_used.join('、'):'');
}
</script></body></html>"""
