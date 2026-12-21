"""单页前端 HTML。"""
HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>智能旅行规划·轻量版</title>
<style>body{font-family:system-ui;max-width:760px;margin:24px auto;padding:0 16px;line-height:1.6}
input,select,textarea,button{font-size:16px;padding:8px;margin:4px 0;width:100%;box-sizing:border-box}
button{background:#1677ff;color:#fff;border:0;border-radius:8px;cursor:pointer}
.row{display:flex;gap:8px}.row>*{flex:1}pre{white-space:pre-wrap;background:#f6f6f6;padding:12px;border-radius:8px}
#prog{color:#555;font-size:14px}</style></head><body>
<h2>智能旅行规划 · 轻量版</h2>
<textarea id="text" rows="2" placeholder="一句话需求，如：成都4天2人预算6000冷门自然不要商业街；或自驾川西5天2人预算6000"></textarea>
<div class="row"><input id="destination" placeholder="目的地(可选)"><input id="days" type="number" placeholder="天数">
<input id="people" type="number" placeholder="人数"><input id="budget" type="number" placeholder="预算"></div>
<div class="row"><select id="pace"><option value="">节奏</option><option value="slow">慢</option>
<option value="normal">适中</option><option value="fast">紧凑</option></select>
<select id="pop"><option value="">热门偏好</option><option value="cold">冷门小众</option>
<option value="hot">热门必去</option></select></div>
<button onclick="go()">生成行程</button><div id="prog"></div><pre id="out"></pre>
<script>
async function go(){
 const body={text:document.getElementById('text').value.trim(),
  destination:document.getElementById('destination').value.trim(),
  days:+document.getElementById('days').value||null,
  people:+document.getElementById('people').value||null,
  budget:+document.getElementById('budget').value||null,
  pace:document.getElementById('pace').value||null,
  popularity_pref:document.getElementById('pop').value||null};
 const r=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d=await r.json();
 if(!r.ok){document.getElementById('out').textContent='❌ '+d.error;return}
 if(d.status==='needs_clarification'){document.getElementById('out').textContent='需要补充：\n'+d.questions.join('\n')+(d.assumptions&&d.assumptions.length?'\n假设：'+d.assumptions.join('；'):'');return}
 const es=new EventSource('/api/plan/'+d.task_id+'/stream');
 es.onmessage=e=>{const ev=JSON.parse(e.data);
  document.getElementById('prog').textContent='阶段 '+ev.stage+' · '+ev.ts+'s';
  if(ev.stage==='skeleton')poll(d.task_id);
  if(ev.stage==='end'){es.close();poll(d.task_id)}};
}
async function poll(id){
 const d=await (await fetch('/api/plan/'+id)).json();
 let s='';
 if(d.skeleton){const tr=d.skeleton.transport;
  s+='【骨架 '+d.skeleton_seconds+'s】\\n';
  if(tr&&tr.anchor)s+='住宿锚点（估算区，非具体酒店）：'+tr.anchor.lng+','+tr.anchor.lat+' · 交通口径 '+tr.source+'\\n';
  s+=d.skeleton.days.map((x,i)=>{const r=tr&&tr.days[i];
   return '第'+(i+1)+'天：'+x.join(' → ')+(r?'（交通 '+r.total_minutes+' 分钟，游览+交通 '+r.total_minutes_with_visit+'/'+r.pace_limit_minutes+' 分钟）':'')}).join('\\n');
  if(tr&&tr.cross_day.length)s+='\\n跨天：'+tr.cross_day.map(c=>'第'+c.after_day+'晚回锚点 '+c.night_return.minutes+'分钟 → 次晨 '+c.morning_departure.minutes+'分钟（直距'+c.direct_straight_km+'km）'+(c.warning?' ⚠️过大':'')).join('；');
  s+='\\n预算合计 '+d.skeleton.budget.total+' 元\\n\\n';}
 if(d.plan)s+=d.plan+'\\n\\n【评审】'+JSON.stringify(d.review,null,1);
 if(d.error)s+='❌ '+d.error;
 document.getElementById('out').textContent=s||'生成中…';
}
</script></body></html>"""
