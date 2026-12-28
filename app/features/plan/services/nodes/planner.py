"""排程（节点子模块）：LLM 提示词与提议 + 规则兜底排程。"""
import itertools
import json

from app.core import config
from app.core.llm import deepseek
from ...models import PACE
from .. import rules
from ..rules import estimate_leg, schedule_day
from .pool import _score, must_names, pool_table

# =====================================================================
# 3) 排程：LLM 提议（失败回退规则排程）
# =====================================================================
def _constraint_json(brief, by_pid):
    """给模型的约束 JSON（必去点换成候选池正式名）。"""
    keys = ("days", "people", "budget", "pace", "interests", "avoid", "blocked",
            "day_start", "day_end", "lunch_break_min", "max_drive_min", "diet",
            "popularity_pref", "transport_mode")
    c = {k: brief.get(k) for k in keys}
    c["must_see"] = must_names(brief, by_pid)
    return json.dumps(c, ensure_ascii=False)


def build_prompt(brief, pois, by_pid, prev_plan=None, issues=None):
    """排程提示词；带上一版方案与违规时变成修复提示。"""
    prompt = f"""你是资深行程规划师。根据约束和候选景点排每日行程，只输出 JSON。
约束：{_constraint_json(brief, by_pid)}
候选景点（pid|名称|区域|标签|建议时长分钟|强度|评分|开放时间）：
{pool_table(pois)}

要求：
1) 只输出 JSON：{{"days":[{{"day":1,"stops":[{{"pid":"p01","minutes":120}}]}}]}}
2) 每个 pid 只用一次；每天至少 1 个景点；只能用候选里的 pid。
3) must_see 必须全部排进。
4) 每天从 day_start 出发，结束不超过 day_end；blocked 时段不能排景点（重叠会顺延）。
5) lunch_break_min>0 时中午留出这些分钟（程序在 12:00 后第一站后自动插入）。
6) 车程按 transport_mode 估时（driving 25km/h、transit 15km/h、walking 4.5km/h），当天车程之和不超过 max_drive_min。
7) 节奏上限：slow≤2 个点/天、normal≤3、fast≤4；minutes 取建议时长附近。
8) popularity_pref=hot 优先热门高分点，cold 优先小众冷门点。
9) 若 start_date 有值：闭馆日已由程序硬校验——开放时间写着"周X闭馆/休息"的点不要排在那天。
"""
    if prev_plan is not None and issues:
        prompt += ("\n上一版违规，请修正后重新输出完整 JSON（只输出 JSON）：\n"
                   + "\n".join(f"- {t}" for t in issues)
                   + "\n上一版：" + json.dumps(prev_plan, ensure_ascii=False)[:2200])
    return prompt


def _best_order(stops, by_pid, brief):
    """给定一天的景点，穷举排列取车程最短顺序（每天 ≤4 个点，4!=24）。"""
    import itertools
    if len(stops) <= 1:
        return list(stops)
    best, best_min = list(stops), None
    for perm in itertools.permutations(stops):
        m = sum(estimate_leg(by_pid[a["pid"]], by_pid[b["pid"]], brief.get("transport_mode") or "driving")
                for a, b in zip(perm, perm[1:]))
        if best_min is None or m < best_min:
            best, best_min = list(perm), m
    return best


def _fits(brief, day_no, stops, by_pid):
    """某天排这些点是否满足硬约束（规则排程用）。"""
    max_pts, max_int, max_hrs = PACE.get(brief.get("pace") or "normal", PACE["normal"])
    if len(stops) > max_pts or sum(by_pid[s["pid"]]["intensity"] for s in stops) > max_int:
        return False
    tl = schedule_day(brief, day_no, stops, by_pid)
    if tl["end"] > rules.hhmm_to_min(brief.get("day_end") or "20:00", 1200):
        return False
    if tl["end"] - rules.hhmm_to_min(brief.get("day_start") or "09:00", 540) > max_hrs * 60:
        return False
    if brief.get("max_drive_min") and tl["drive_total"] > int(brief["max_drive_min"]):
        return False
    return True


def rule_plan(brief, pois, by_pid):
    """规则兜底排程：必去点定锚 → 贪心填空 → 最短顺序。"""
    n = int(brief["days"])
    days, used = [[] for _ in range(n)], set()

    def stop(pid):
        return {"pid": pid, "minutes": int((by_pid[pid].get("hours") or 2) * 60)}

    for name in brief.get("must_see") or []:
        pid = next((p["pid"] for p in pois if name in (p.get("must_keys") or [])), None) \
            or next((p["pid"] for p in pois if name in p["name"] or p["name"] in name), None)
        if not pid or pid in used:
            continue
        for d in sorted(range(n), key=lambda d: len(days[d])):
            cand = _best_order(days[d] + [stop(pid)], by_pid, brief)
            if _fits(brief, d + 1, cand, by_pid):
                days[d] = cand
                used.add(pid)
                break
    rest = sorted((p["pid"] for p in pois if p["pid"] not in used), key=lambda pid: -_score(by_pid[pid], brief))
    progress = True
    while progress:
        progress = False
        for d in range(n):
            for pid in rest:
                if pid in used:
                    continue
                cand = _best_order(days[d] + [stop(pid)], by_pid, brief)
                if _fits(brief, d + 1, cand, by_pid):
                    days[d] = cand
                    used.add(pid)
                    progress = True
                    break
    return {"days": [{"day": i + 1, "stops": days[i]} for i in range(n)]}


def propose_plan(brief, pois, by_pid, prev_plan=None, issues=None):
    """LLM 排程 → (plan, source, error)；无 Key / 解析失败 / 无方案时回退规则排程。"""
    err = ""
    if config.DEEPSEEK_KEY:
        try:
            txt = deepseek(build_prompt(brief, pois, by_pid, prev_plan, issues),
                           max_tokens=3000, json_mode=True)
            plan = json.loads(txt)
            if isinstance(plan, dict) and plan.get("days"):
                return plan, "deepseek", ""
            err = "模型返回没有 days"
        except Exception as e:
            err = str(e)[:120]
    return rule_plan(brief, pois, by_pid), "rule", err


