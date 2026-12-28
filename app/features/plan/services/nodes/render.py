"""渲染（节点子模块）：模板文案 + LLM 文案。"""
import json

from app.core import config
from app.core.llm import deepseek
from .. import rules
from ..rules import schedule_day

# =====================================================================
# 5) 渲染：真实车程 + 预算 + 文案（LLM 优先，失败用模板）
# =====================================================================
def template_text(brief, plan, by_pid, region_info=None):
    """确定性模板文案（降级/兜底）。"""
    lines = [f"# {brief['destination']} {brief['days']}天行程（{brief['people']}人，"
             f"预算 {brief.get('budget') or '未定'} 元，{brief['pace']}）"]
    if region_info:
        lines.append(f"线路：{region_info['route_name']}（约 {region_info['total_km']} 公里）")
    if brief.get("must_see"):
        lines.append(f"必去：{'、'.join(brief['must_see'])}")
    for d in plan.get("days") or []:
        day_no = d.get("day") or 0
        tl = schedule_day(brief, day_no, d.get("stops") or [], by_pid)
        lines.append(f"\n## 第{day_no}天（游览约{tl['visit_total']}分钟，车程约{tl['drive_total']}分钟，"
                     f"{rules.min_to_hhmm(tl['rows'][0]['start']) if tl['rows'] else '-'}–{rules.min_to_hhmm(tl['end'])}）")
        for r in tl["rows"]:
            lines.append(f"- {rules.min_to_hhmm(r['start'])}–{rules.min_to_hhmm(r['end'])} {r['name']}"
                         f"（车程约{r['drive']}分钟）")
    if brief.get("diet"):
        lines.append(f"\n饮食注意：{'；'.join(brief['diet'])}")
    return "\n".join(lines)


EXPRESS_PROMPT = """你是旅行规划师，把行程骨架写成给用户直接照做行程单（中文，具体、不夸张、不编造票价）。
需求：{brief}
行程骨架：
{outline}
要求：
- 每天：上午/下午/晚上怎么安排、景点间怎么走（车程已给）、几点出发几点结束；
- 给出住宿片区与餐饮建议（按菜系/人均，只说建议，别编店名）；
- 最后一行给一句总预算提示；
- 不要输出 JSON，纯文字，300~600 字。"""


def llm_text(brief, outline):
    """让 LLM 把骨架扩写成可读行程单；失败返回 None。"""
    if not config.DEEPSEEK_KEY:
        return None
    try:
        return deepseek(EXPRESS_PROMPT.replace("{brief}", json.dumps(
            {k: brief.get(k) for k in ("days", "people", "budget", "pace", "interests", "must_see", "diet",
                                       "blocked", "max_drive_min")}, ensure_ascii=False)
        ).replace("{outline}", outline), max_tokens=1500)
    except Exception:
        return None


