"""表达与评审：DeepSeek 扩写 1 次 + 评审 1 次，失败降级模板/规则。"""
import json
from shared import config
from .llm_client import deepseek
from .planner import compute_transport
from .textcheck import missing_days
from . import issues as issues_mod

def express(brief, days, budget, transport=None):
    if transport is None:
        transport = compute_transport(days, brief, use_amap=False)
    skeleton = "\n".join(f"第{i+1}天：" + " → ".join(p["name"] for p in day)
                         for i, day in enumerate(days))
    if config.DEEPSEEK_KEY:
        try:
            txt = deepseek(
                f"你是旅行规划师。按骨架扩写逐日行程，不改景点顺序、预算数字和交通分钟数，"
                f"逐段写清交通距离与时长（含住宿锚点往返与跨天），再写时段、餐饮、备选与提醒。"
                f"住宿锚点是估算区域、非具体酒店，不得编造酒店名。目的地{brief['destination']}，"
                f"{brief['days']}天{brief['people']}人预算{brief['budget']}元，节奏{brief['pace']}，"
                f"偏好{brief['interests']}避开{brief['avoid']}。\n骨架：\n{skeleton}\n"
                f"交通：{json.dumps(transport, ensure_ascii=False)}\n"
                f"预算：{json.dumps(budget, ensure_ascii=False)}")
            if not missing_days(txt, len(days)):   # 每天都写到才算完整（支持"第 1 天/第一天"）
                return txt, "deepseek"
        except Exception:
            pass
        # 截断/不完整 -> 落模板
    # 完整性检查：LLM 文本缺天数标题视为截断，降级模板补全（不交付残篇）
    anchor = transport.get("anchor") or {}
    lines = [f"# {brief['destination']}{brief['days']}日行程（模板降级，未调用模型）"] + \
        [f"假设：{a}" for a in brief.get("assumptions", [])] + \
        [f"⚠️ {w}" for w in brief.get("warnings", [])] + [
             f"住宿建议区：{anchor.get('name','—')}（{anchor.get('method','')}；"
             f"坐标{anchor.get('lng','—')},{anchor.get('lat','—')}）。交通口径：{transport['model']}。"]
    cross = {c["after_day"]: c for c in transport["cross_day"]}
    for i, day in enumerate(days, 1):
        row = transport["days"][i - 1] if i - 1 < len(transport["days"]) else {"legs": []}
        lines.append(f"\n## 第{i}天（游览{row.get('visit_minutes',0)}分钟+交通"
                     f"{row.get('total_minutes',0)}分钟=共{row.get('total_minutes_with_visit',0)}分钟）")
        legs = row["legs"]
        for j, p in enumerate(day):
            if j < len(legs):
                l = legs[j]
                lines.append(f"- 交通：{l['from_name']} → {l['to_name']}，约{l['distance_km']}km/"
                             f"{l['minutes']}分钟（{l['source']}）" + ("⚠️偏长" if l["warning"] else ""))
            lines.append(f"- {p['name']}（{'/'.join(p['tags'])}，评分{p['rating']}，"
                         f"建议{p['hours']}小时，门票约{p['ticket']}元）")
        if legs:
            l = legs[-1]
            lines.append(f"- 交通：{l['from_name']} → {l['to_name']}，约{l['distance_km']}km/"
                         f"{l['minutes']}分钟（{l['source']}）" + ("⚠️偏长" if l["warning"] else ""))
        if i in cross:
            c = cross[i]; n, m = c["night_return"], c["morning_departure"]
            lines.append(f"- 跨天：第{i}晚回住宿锚点{n['distance_km']}km/{n['minutes']}分钟，"
                         f"次晨去{c['to_name']} {m['distance_km']}km/{m['minutes']}分钟"
                         f"（{c['from_name']}与{c['to_name']}直距{c['direct_straight_km']}km）"
                         + ("⚠️跨天距离过大" if c["warning"] else ""))
    lines.append(f"\n预算合计约{budget['total']}元（门票{budget['tickets']}/餐饮{budget['food']}"
                 f"/住宿{budget['hotel']}/交通{budget['transit']}/预留{budget['contingency']}）")
    if budget["over"]:
        lines.append(f"⚠️ 超预算{budget['over']}元，建议降住宿或餐饮档次。")
    return "\n".join(lines), "template"

def review(brief, days, budget, issues, plan_text):
    if config.DEEPSEEK_KEY:
        try:
            txt = deepseek(
                f"你是挑剔的用户，评审行程：需求满足/节奏/预算可信/可执行/阅读体验各0-10分并给理由，"
                f"最后综合分。需求：{json.dumps(brief, ensure_ascii=False)}\n{plan_text[:3000]}", 2000)
            return {"source": "deepseek", "text": txt}
        except Exception:
            pass
    names = [p["name"] for d in days for p in d]
    hit = sum(1 for d in days for p in d if set(p["tags"]) & set(brief["interests"]))
    avoid_hit = sum(1 for d in days for p in d if set(p["tags"]) & set(brief["avoid"]))
    cold = [p["popularity"] for d in days for p in d]
    return {"source": "rule", "issues": issues_mod.texts(issues),
            "issue_codes": issues_mod.codes(issues),
            "interest_hit": f"{hit}/{len(names)}", "avoid_hit": avoid_hit,
            "avg_popularity": round(sum(cold) / len(cold), 1) if cold else 0,
            "verdict": "FAIL" if issues_mod.has_fatal(issues) else ("有问题" if issues else "通过")}

