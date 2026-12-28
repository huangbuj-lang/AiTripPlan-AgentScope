"""多城市行程：范围展开选城 → 分天数 → 每城排程+校验 → 合成为一条路线。

流程：expand（scope 打分）→ 锚点 + 推荐城市 → 按分数分天 → 每城单城排程（LLM 提议+规则兜底）
→ 每城 verify 硬约束 → 合每天（全局编号）→ 城际车程 → 预算合计 → 文字摘要/文案。
"""
import copy

from app.core.logging_setup import emit_log
from .. import repository as plan_repo
from . import rules
from .nodes import build_pool, parse_brief, route_leg
from .nodes.planner import propose_plan, rule_plan
from .nodes.render import template_text
from .rules import city_budget, min_to_hhmm, schedule_day, verify
from .nodes.pool import _score
from ..models import ClarificationNeeded
from ...scope.services import rank as scope_rank

MAX_CITIES = 3        # 一次最多串几个城市（锚点 + 2 个）
MIN_DAYS = 2          # 跨城时每个城市至少几天


def _best_city_order(cities, mode="driving"):
    """剩下的城市按驾车里程穷举最佳顺序（≤4 城，24 种排列）；锚点固定在第一位。失败则保持原序。"""
    import itertools

    if len(cities) <= 2:
        return cities
    dist = {}
    for i in range(len(cities)):
        for j in range(i + 1, len(cities)):
            a, b = cities[i], cities[j]
            try:
                km, _m, _src = route_leg({"lng": a["lng"], "lat": a["lat"]}, {"lng": b["lng"], "lat": b["lat"]}, mode)
            except Exception:
                km = (a["km"] + b["km"])
            dist[(i, j)] = dist[(j, i)] = km
    rest = list(range(1, len(cities)))
    best, best_km = rest, None
    for perm in itertools.permutations(rest):
        order = [0] + list(perm)
        total = sum(dist[(order[k], order[k + 1])] for k in range(len(order) - 1))
        if best_km is None or total < best_km:
            best, best_km = list(order), total
    return [cities[i] for i in best]


def allocate_days(cities, days):
    """把总天数分给多个城市：每城至少 MIN_DAYS，剩下按分数比例（最大余数法），返回 [天数...]。

    cities: [{"city":..,"score":..}]；天数不够时每城至少 1 天。
    """
    n = len(cities)
    if n == 0:
        return []
    floor = MIN_DAYS if days >= MIN_DAYS * n else 1
    alloc = [floor] * n
    rem = days - floor * n
    if rem <= 0:
        return alloc
    weights = [max(1.0, float(c.get("score") or 80)) for c in cities]
    tot = sum(weights)
    raw = [rem * w / tot for w in weights]
    extra = [int(x) for x in raw]
    left = rem - sum(extra)
    order = sorted(range(n), key=lambda i: raw[i] - extra[i], reverse=True)
    for i in order[:left]:
        extra[i] += 1
    return [alloc[i] + extra[i] for i in range(n)]


def _sub_brief(brief, city, days, offset, total_days=None):
    """某城市单城排程用的 brief：换城市/天数；预算按天分摊；blocked 的全局天数换算成本城市第几天。"""
    b = copy.deepcopy(brief)
    b["destination"] = city
    b["days"] = days
    if brief.get("budget") and total_days:
        b["budget"] = max(0, round(float(brief["budget"]) * days / float(total_days)))   # 预算按天数分摊
    b["scope"] = "single_city"
    b["scope_area"] = ""
    if offset > 0:
        b["must_see"] = []                           # 必去点只在锚点城市强制（别城没有该点）
    b["blocked"] = []
    for x in brief.get("blocked") or []:
        d = int(x["day"]) - offset
        if 1 <= d <= days:
            b["blocked"].append({**x, "day": d})
    if brief.get("start_date"):
        try:
            from datetime import date, timedelta
            b["start_date"] = (date.fromisoformat(brief["start_date"]) + timedelta(days=offset)).isoformat()
        except Exception:
            b["start_date"] = None
    return b


def _city_stats(plan, by_pid):
    """一天天的统计：每天车程（估算）与结束时间（min_to_hhmm）。"""
    return plan


def _alt_limits(text):
    """人群画像 → 海拔阈值：带老人/小孩时收紧到 2000 / 2800 米。"""
    t = str(text or "")
    if any(w in t for w in ("老人", "父母", "长辈", "亲子", "小孩", "孩子", "儿童", "宝宝")):
        return 2000.0, 2800.0
    return 1500.0, 3500.0


def _verify_global(brief, parts, all_days, legs):
    """多城合并后的全局终验：天数、必去、跨城重复、长转场。返回 issues 文本列表。"""
    issues = []
    days = len(all_days or [])
    if int(brief.get("days") or 0) and days != int(brief["days"]):
        issues.append(f"总天数不符：应为{brief['days']}天，实际排了{days}天")
    names = []
    for _c, _d, _sb, plan, by_pid, _src, _b in parts:
        for pd in plan.get("days") or []:
            for s in pd.get("stops") or []:
                if s.get("pid") in by_pid:
                    names.append(by_pid[s["pid"]]["name"])
    joined = " / ".join(names)
    for m in brief.get("must_see") or []:
        if m not in joined:
            issues.append(f"必去点「{m}」没排进行程")
    seen = {}
    for n in names:
        if n in seen:
            issues.append(f"景点「{n}」在多个城市/天重复出现")
        seen[n] = 1
    for x in legs or []:
        if int(x.get("minutes") or 0) > 240:
            issues.append(f"{x['from']}→{x['to']} 转场约{round(x['minutes'] / 60, 1)}小时，当天安排可能过满")
    return issues


def _hard_soft(brief, parts, all_days, legs):
    """把全局终验分成 硬约束（天数/必去/重复）与 软风险（转场过久）。"""
    all_issues = _verify_global(brief, parts, all_days, legs)
    hard = [x for x in all_issues if "转场" not in x]
    soft = [x for x in all_issues if "转场" in x]
    return hard, soft


def _plan_city(brief, c, d, offset, total_days):
    """并行单元：一个城市独立排程（候选池 → LLM 提案↔校验修复 ≤2 轮 → 规则兜底 → 预算）。

    城市之间不共享状态（各自 sub_brief / 候选池 / 校验），可以放进线程池并发跑；
    跨城同名去重放到汇总阶段做（顺序处理），所以这里只负责本城。
    返回 {city, days, offset, sb, plan, by_pid, src, budget, issues, error}。
    """
    sb = _sub_brief(brief, c["city"], d, offset, total_days)
    out = {"city": c, "days": d, "offset": offset, "sb": sb, "plan": {"days": []}, "by_pid": {},
           "src": "none", "issues": [], "error": None,
           "budget": {"total": 0, "tier": sb.get("budget_tier"), "detail": {}, "downgraded": [], "over": 0, "basis": {}}}
    try:
        pois, by_pid, src = build_pool(sb)
    except Exception as e:
        out["error"] = f"{c['city']}：找景点失败（{e}）"
        return out
    plan, p_src, v = {"days": []}, "none", []
    for _round in range(3):                         # 排程 → 校验 → 带问题清单重排（最多 2 轮修复）
        prev = plan if _round else None
        issues_prev = [x["text"] for x in v] if _round and v else None
        plan, p_src, err = propose_plan(sb, pois, by_pid, prev, issues_prev)
        v = verify(sb, plan, by_pid)
        if not v:
            break
    if v:                                           # 修复 2 轮仍不过 → 规则排程兜底
        plan = rule_plan(sb, pois, by_pid)
        p_src = "rule-fallback"
        v = verify(sb, plan, by_pid)
    out.update({"plan": plan, "by_pid": by_pid, "src": p_src})
    if v:
        out["issues"] = [f"{c['city']}：{x['text']}" for x in v]
    if plan.get("days"):
        out["budget"] = city_budget(sb, plan, by_pid)
    return out


def plan_multi(text, hop=2, start_date=""):
    """多城市排程入口 → dict（skeleton/text/issues）；失败返回 {"error": ...}。"""
    try:
        brief = parse_brief({"text": text})
    except ClarificationNeeded as e:
        return {"clarify": e.questions}
    except ValueError as e:
        return {"error": str(e)}
    if brief["trip_type"] != "city":
        return {"error": "内置环线走 /api/plan 单线路排程"}
    anchor = brief["destination"]
    from ...scope.services import geo as scope_geo
    geo_anchor = scope_geo.anchor(anchor) or {"lng": 0, "lat": 0}
    days = int(brief["days"] or 5)
    alt_safe, alt_high = _alt_limits(brief.get("text"))
    res = scope_rank.expand(anchor, days, start_date, "", brief.get("interests") or [],
                            brief.get("keywords") or [], hop, alt_safe=alt_safe, alt_high=alt_high)
    picked = res.get("picked") or []
    if not picked:
        return {"error": f"周边没找到合适城市：{res.get('note')}"}
    cities = [{"city": anchor, "province": "", "km": 0, "score": 90.0, "reason": "出发城市",
               "lng": float(geo_anchor["lng"]), "lat": float(geo_anchor["lat"])}] + picked[:MAX_CITIES - 1]
    cities = _best_city_order(cities, brief.get("transport_mode") or "driving") if len(cities) > 2 else cities
    alloc = allocate_days(cities, days)
    from concurrent.futures import ThreadPoolExecutor

    # 各城 (offset, 天数) 先算好 → 线程池并发排程（城市互相独立）；并发 3 路（高德 QPS≈3、LLM 并发也有限）
    jobs, off = [], 0
    for c, d in zip(cities, alloc):
        jobs.append((c, d, off))
        off += d
    with ThreadPoolExecutor(max_workers=min(3, max(1, len(jobs)))) as ex:
        outs = list(ex.map(lambda j: _plan_city(brief, j[0], j[1], j[2], days), jobs))

    all_days, all_pois, issues, subtotal, legs, parts = [], {}, [], 0, [], []
    used_names = set()                                  # 已用景点名（跨城去重，按城市顺序做）
    for o in outs:
        c, d, offset = o["city"], o["days"], o["offset"]
        if o["error"]:
            issues.append(o["error"])
            continue
        plan, by_pid, p_src = o["plan"], o["by_pid"], o["src"]
        issues += o["issues"]
        if not plan.get("days"):
            continue
        if used_names:                                   # 后面城市去掉与前面城市同名的景点（当天还有别的点才删）
            for pd in plan.get("days") or []:
                stops = pd.get("stops") or []
                keep = [s for s in stops if s.get("pid") in by_pid and by_pid[s["pid"]]["name"] not in used_names]
                if keep and len(keep) != len(stops):
                    pd["stops"] = keep
        for pd in plan.get("days") or []:
            for s in pd.get("stops") or []:
                if s.get("pid") in by_pid:
                    used_names.add(by_pid[s["pid"]]["name"])
        b2 = o["budget"]
        subtotal += b2.get("total") or 0
        for pd in plan["days"]:
            all_days.append({"day": offset + int(pd.get("day") or 1), "city": c["city"],
                             "stops": pd.get("stops") or []})
        all_pois[c["city"]] = by_pid
        parts.append((c, d, o["sb"], plan, by_pid, p_src, b2))
        emit_log({"stage": "multi_city", "city": c["city"], "days": d, "plan_source": p_src})

    # 城际车程：上一城最后一个点 → 本城第一个点（汇总阶段按顺序算）
    for i in range(1, len(parts)):
        pc, pd_, psb, pplan, pby, psrc, pb2 = parts[i - 1]
        c, d, sb, plan, by_pid, p_src, b2 = parts[i]
        try:
            prev_poi = pby[pplan["days"][-1]["stops"][-1]["pid"]]
            cur = by_pid[plan["days"][0]["stops"][0]["pid"]]
            km, mins, srcc = route_leg(prev_poi, cur, brief.get("transport_mode") or "driving")
            legs.append({"from": pc["city"], "to": c["city"], "km": km, "minutes": mins, "source": srcc,
                         "after_day": sum(x[1] for x in parts[:i])})
        except Exception as e:
            emit_log({"stage": "multi_leg_error", "error": str(e)[:80]})

    if not all_days:
        return {"error": "多城市排程没产出有效方案：" + "；".join(issues[:3])}

    hard, soft = _hard_soft(brief, parts, all_days, legs)
    if hard:
        return {"error": "无法生成合规方案：" + "；".join(hard[:4]) + "。可放宽约束（加天数/减少城市/去掉必去点）后重试。",
                "issues": hard}
    issues = soft + issues
    if not start_date:
        gwd = res.get("window") or ""
        if gwd:
            lines_pre = [f"（未给出发日期：气候按 {gwd} 的往年同期估算）"]
        else:
            lines_pre = ["（未给出发日期：按两周后窗口估算气候）"]
    else:
        lines_pre = []

    # 汇总文字
    lines = [f"{days}天 {brief['people']}人，多城市路线：" ] + lines_pre
    for c, d, sb, plan, by_pid, p_src, b2 in parts:
        names = []
        for pd in plan["days"]:
            day_names = [by_pid[s["pid"]]["name"] for s in pd.get("stops") or [] if s.get("pid") in by_pid]
            names.append(f"  第{int(pd.get('day') or 1)}天：" + " → ".join(day_names))
        lines.append(f"· {c['city']}（{c['province'] or '锚点'}，{d}天，排程 {p_src}）")
        lines += names
        lines.append(f"  预算 {b2.get('total')} 元（{b2.get('tier')}档）"
                     + ("；口径：" + "、".join(f"{k}{v}" for k, v in (b2.get("basis") or {}).items() if k != "门票")
                        if b2.get("basis") else "")
                     + (f"；降档记录：{'；'.join(b2.get('downgraded') or [])}" if b2.get("downgraded") else ""))
    if legs:
        lines.append("城际移动：" + "；".join(f"{x['from']}→{x['to']} 约{x['km']}公里/{x['minutes']}分钟（{x['source']}）" for x in legs))
        km_sum = sum(float(x.get("km") or 0) for x in legs)
        lines.append(f"城际交通估算：自驾约 ¥{round(km_sum)}（按 1 元/公里油费+过路，4人摊；高铁/机票另计）")
    lines.append(f"合计约 {subtotal} 元（门票+餐饮+住宿+10%预留；预算为估算，住宿按套计；降档由程序自动完成，见上）")
    if brief.get("budget") and subtotal > brief["budget"]:
        lines.append(f"超预算 {round(subtotal - brief["budget"])} 元（已降到最低档仍不够，可减少天数或提高预算）。")
    if brief.get("keywords"):
        lines.append("你提到的「" + "、".join(brief["keywords"]) + "」属于活动/演出类：排程里没有当作已确认项目，可调 search_events 查线索（高德优先+网页），并标注需官方确认。")
    lines.append("说明：城市取舍由程序按 可达/当季气候/内容/海拔 打分给出；每天安排经硬约束校验。")
    if issues:
        lines.append("需要留意：" + "；".join(issues[:4]))
    return {"brief": brief, "cities": cities, "alloc": alloc, "days": all_days, "legs": legs,
            "budget_total": subtotal, "issues": issues, "text": "\n".join(lines), "scope": res}
