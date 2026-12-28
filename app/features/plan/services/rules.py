"""业务层纯函数（rules）：时间线模拟、硬约束校验、预算试算、车程估算与骨架交通结构。

不调模型、不读环境、不依赖 LangGraph —— 全部可以单独单测。
"""
import re

from ..models import (AVOID_HIT, BUDGET_OVER, CLOSED_DAY, DAY_COUNT, DUPLICATE, EMPTY_DAY, MUST_SEE_MISSING,
                      OVER_DAY_END, OVER_INTENSITY, OVER_MAX_DRIVE, OVER_PACE, PACE, RATES, SHELL,
                      TIER_ORDER, UNKNOWN_PID, mk)


# ---------- 时间工具 ----------
def hhmm_to_min(s, default=None):
    """'09:30' → 570；解析失败返回 default。"""
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default


def min_to_hhmm(t):
    """570 → '09:30'。"""
    t = int(t) % (24 * 60)
    return f"{t // 60:02d}:{t % 60:02d}"


# ---------- 车程估算 ----------
def dist_km(a, b):
    """两点直线公里（haversine）。"""
    import math
    r = 6371
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dphi, dl = math.radians(b["lat"] - a["lat"]), math.radians(b["lng"] - a["lng"])
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


SPEED_KMH = {"driving": 25.0, "transit": 15.0, "walking": 4.5}   # 各出行方式等效时速（km/h）
PAD_MIN = {"driving": 8, "transit": 18, "walking": 2}            # 停车 / 等车换乘 / 步行附加分钟


def estimate_leg(a, b, mode="driving"):
    """估算车程（分钟）：直线×1.35 绕路，按出行方式时速 + 附加时间；很近给 5 分钟。"""
    road = dist_km(a, b) * 1.35
    if road <= 1.5:
        return 5
    mode = mode if mode in SPEED_KMH else "driving"
    return max(4, round(road / SPEED_KMH[mode] * 60 + PAD_MIN[mode]))


# ---------- 时间线模拟 ----------
def schedule_day(brief, day_no, stops, by_pid):
    """模拟某天：出发 →（车程→游览）* → 12:00 后插一次午休 → 遇 blocked 顺延。

    返回 {"rows":[{pid,name,start,end,drive}], "end": 结束分钟, "drive_total", "visit_total"}。
    """
    t = hhmm_to_min(brief.get("day_start") or "09:00", 540)
    blocked = [b for b in (brief.get("blocked") or []) if int(b.get("day") or 0) == int(day_no)]
    lunch = int(brief.get("lunch_break_min") or 0)
    lunch_done = lunch <= 0
    prev, rows, drive_total, visit_total = None, [], 0, 0
    for s in stops or []:
        p = by_pid.get(s.get("pid"))
        if not p:
            continue
        drive = 15 if prev is None else estimate_leg(prev, p, brief.get("transport_mode") or "driving")
        t += drive
        mins = int(s.get("minutes") or 120)
        for b in blocked:                       # 与占用时段重叠 → 顺延到占用结束
            bs, be = hhmm_to_min(b.get("start"), 0), hhmm_to_min(b.get("end"), 0)
            if t < be and t + mins > bs:
                t = be
        start, t = t, t + mins
        rows.append({"pid": p["pid"], "name": p["name"], "start": start, "end": t, "drive": drive})
        drive_total += drive
        visit_total += mins
        if not lunch_done and t >= 720:
            t += lunch
            lunch_done = True
        prev = p
    if not lunch_done:
        t += lunch
    return {"rows": rows, "end": t, "drive_total": drive_total, "visit_total": visit_total}


# ---------- 硬约束校验 ----------
def day_violations(brief, day_no, stops, by_pid):
    """单天检查：空天 / pid 非法 / 超节奏 / 超结束时间 / 超每日车程。"""
    v = []
    if not stops:
        return [mk(EMPTY_DAY, f"第{day_no}天没有安排景点")]
    if any(s.get("pid") not in by_pid for s in stops):
        v.append(mk(UNKNOWN_PID, f"第{day_no}天引用了候选之外的景点"))
    max_pts, max_int, max_hrs = PACE.get(brief.get("pace") or "normal", PACE["normal"])
    if len(stops) > max_pts:
        v.append(mk(OVER_PACE, f"第{day_no}天排了{len(stops)}个景点，超过{brief.get('pace')}节奏上限{max_pts}个"))
    inten = sum(by_pid[s["pid"]]["intensity"] for s in stops if s.get("pid") in by_pid)
    if inten > max_int:
        v.append(mk(OVER_INTENSITY, f"第{day_no}天强度合计{inten}超上限{max_int}"))
    tl = schedule_day(brief, day_no, stops, by_pid)
    end_limit = hhmm_to_min(brief.get("day_end") or "20:00", 1200)
    if tl["end"] > end_limit:
        v.append(mk(OVER_DAY_END, f"第{day_no}天 {min_to_hhmm(tl['end'])} 才结束，晚于上限 {min_to_hhmm(end_limit)}"))
    if tl["end"] - hhmm_to_min(brief.get("day_start") or "09:00", 540) > max_hrs * 60:
        v.append(mk(OVER_PACE, f"第{day_no}天耗时超{max_hrs}小时节奏上限"))
    if brief.get("max_drive_min") and tl["drive_total"] > int(brief["max_drive_min"]):
        v.append(mk(OVER_MAX_DRIVE, f"第{day_no}天车程{tl['drive_total']}分钟超上限{brief['max_drive_min']}分钟"))
    return v


def closed_on(poi, weekday):
    """按高德 open_week 文本判断某天（1=周一…7=周日）是否闭馆：True / False / None（没信息，不判）。

    例子："周二至周日 09:00-17:00；周一闭馆" → 周一 True，其他 False；
    "周一至周日 00:00-24:00" → 都 False；没"周"字 → None（不做判断，避免误杀）。
    """
    w = str(poi.get("open_week") or "")
    if not w or "周" not in w:
        return None
    wd = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
    closed, opens = set(), set()
    for part in re.split(r"[;；\n]", w):
        if any(k in part for k in ("闭馆", "休馆", "休息", "不开放", "停业")):
            for m in re.finditer(r"周([一二三四五六日天])(?:\s*(?:至|到|-|~)\s*周?([一二三四五六日天]))?", part):
                a, b = wd[m.group(1)], wd[m.group(2)] if m.group(2) else wd[m.group(1)]
                closed.update(range(a, b + 1) if a <= b else list(range(a, 8)) + list(range(1, b + 1)))
    for m in re.finditer(r"周([一二三四五六日天])\s*(?:至|到|-|~)\s*周?([一二三四五六日天])", w):
        a, b = wd[m.group(1)], wd[m.group(2)]
        opens.update(range(a, b + 1) if a <= b else list(range(a, 8)) + list(range(1, b + 1)))
    if weekday in closed:
        return True
    if opens:
        return weekday not in opens
    return None


def verify(brief, plan, by_pid):
    """全量校验：天数、每天各项、跨天去重、必去点、避开项。返回违规列表（空 = 通过）。"""
    v = []
    days = (plan or {}).get("days") or []
    if len(days) != int(brief["days"]):
        v.append(mk(DAY_COUNT, f"天数应为{brief['days']}，实际{len(days)}"))
    seen = {}
    for i, d in enumerate(days, 1):
        stops = d.get("stops") or []
        v += day_violations(brief, d.get("day") or i, stops, by_pid)
        for s in stops:
            pid = s.get("pid")
            if pid in seen:
                v.append(mk(DUPLICATE, f"景点 {pid} 在第{seen[pid]}天和第{i}天重复"))
            seen[pid] = i
    chosen = [by_pid[p] for p in seen if p in by_pid]
    if not chosen:
        v.append(mk(SHELL, "空壳行程：没有任何有效景点"))
    names = [p["name"] for p in chosen]
    for m in brief.get("must_see") or []:
        alias = [p["pid"] for p in by_pid.values() if m in (p.get("must_keys") or [])]
        ok = bool(set(alias) & set(seen)) if alias else any(m in n or n in m for n in names)
        if not ok:
            v.append(mk(MUST_SEE_MISSING, f"必去点「{m}」没有排进行程"))
    for a in brief.get("avoid") or []:
        if any(a in p["name"] or a in (p.get("tags") or []) for p in chosen):
            v.append(mk(AVOID_HIT, f"行程里出现用户避开的「{a}」"))
    sd = brief.get("start_date")
    if sd:
        try:
            from datetime import date, timedelta
            d0 = date.fromisoformat(str(sd))
        except Exception:
            d0 = None
        if d0:
            for i, d in enumerate(days, 1):
                day_no = int(d.get("day") or i)
                wd = (d0 + timedelta(days=day_no - 1)).isoweekday()
                for s in d.get("stops") or []:
                    p = by_pid.get(s.get("pid"))
                    if p and closed_on(p, wd) is True:
                        v.append(mk(CLOSED_DAY, f"第{day_no}天（周{'一二三四五六日'[wd - 1]}）{p['name']}闭馆，换一个点或换日期"))
    return v


def infeasibility(brief, by_pid):
    """需求本身排不下时给原因（加点建议）。"""
    max_pts = PACE.get(brief.get("pace") or "normal", PACE["normal"])[0]
    must_n = len({p["pid"] for p in by_pid.values() if p.get("must_keys")})
    if must_n > max_pts * int(brief["days"]):
        return [f"必去点{must_n}个，{brief['days']}天按{brief.get('pace')}节奏每天最多{max_pts}个排不下：请加天数或加快节奏"]
    return []


# ---------- 预算 ----------
CONTINGENCY_RATE = 0.1


def solve_budget(brief, cost_of, note):
    """按档位试算 → 超预算逐档下调（最多降到穷游）。

    cost_of(tier) -> (小计, 分项)；note(tier, 下一档) -> 说明。
    返回 {tier,total,contingency,over,detail,downgraded}
    """
    tier = brief.get("budget_tier") or "标准"
    downgraded = []
    while True:
        subtotal, detail = cost_of(tier)
        contingency = round(subtotal * CONTINGENCY_RATE)
        total = round(subtotal * (1 + CONTINGENCY_RATE))
        if not brief.get("budget") or total <= brief["budget"] or tier == "穷游":
            break
        nxt = TIER_ORDER[TIER_ORDER.index(tier) + 1]
        downgraded.append(note(tier, nxt))
        tier = nxt
    over = max(0, total - brief["budget"]) if brief.get("budget") else 0
    return {"tier": tier, "total": total, "contingency": contingency, "over": over,
            "detail": detail, "downgraded": downgraded}


def city_budget(brief, plan, by_pid):
    """城市游预算：门票×人数 + 餐饮 + 住宿（含 10% 预留），超预算自动降档。"""
    people, days = brief["people"], brief["days"]
    ticket = round(sum(by_pid[s["pid"]].get("ticket") or 0
                       for d in plan.get("days") or [] for s in d.get("stops") or []
                       if s.get("pid") in by_pid) * people)

    def cost_of(tier):
        food, room = RATES[tier]
        food = brief.get("meal_price") or food          # 用户报的真实价优先
        room = brief.get("room_price") or room
        detail = {"门票": ticket, "餐饮": food * people * days, "住宿": room * days}
        return sum(detail.values()), detail

    def note(tier, nxt):
        return f"{tier}→{nxt}（超预算降档）"

    res = solve_budget(brief, cost_of, note)
    food, room = RATES[res["tier"]]
    res["basis"] = {
        "餐饮": (f"按你给的 {brief['meal_price']} 元/人/天" if brief.get("meal_price")
                 else f"按{res['tier']}档估算 {food} 元/人/天"),
        "住宿": (f"按你给的 {brief['room_price']} 元/间/晚" if brief.get("room_price")
                 else f"按{res['tier']}档估算 {room} 元/间/晚"),
        "门票": "按候选点门票价（缺价按 0）",
    }
    return res


def budget_issue(result):
    """预算结果 → 问题（超预算时 1 条，非致命）。"""
    if result.get("over"):
        return [mk(BUDGET_OVER, f"超预算{result['over']}元（按{result['tier']}档已到最低档）")]
    return []


# ---------- 骨架交通结构（前端/接口沿用） ----------
def build_transport(brief, plan, by_pid, route_fn):
    """组装 transport：每天各段车程（route_fn(a,b)->(km,minutes,source) 可给真实高德或估算）。

    返回 {source, anchor, days:[{day,legs,total_minutes,visit_minutes,total_minutes_with_visit,
    pace_limit_minutes}], cross_day: [], total_minutes}
    """
    max_hrs = PACE.get(brief.get("pace") or "normal", PACE["normal"])[2]
    chosen = [by_pid[s["pid"]] for d in plan.get("days") or [] for s in d.get("stops") or []
              if s.get("pid") in by_pid]
    anchor = None
    if chosen:
        lngs, lats = sorted(p["lng"] for p in chosen), sorted(p["lat"] for p in chosen)
        anchor = {"lng": round(lngs[len(lngs) // 2], 5), "lat": round(lats[len(lats) // 2], 5)}
    rows, sources = [], set()
    for i, d in enumerate(plan.get("days") or [], 1):
        stops = [by_pid[s["pid"]] for s in d.get("stops") or [] if s.get("pid") in by_pid]
        legs, total_min, visit = [], 0, sum(int(s.get("minutes") or 0) for s in d.get("stops") or [])
        prev = anchor
        for p in stops:
            if prev is None:                      # 没有锚点（第一天）按 15 分钟算
                km, minutes, src = round(dist_km(stops[0], p), 1), 15, "estimate"
            else:
                km, minutes, src = route_fn(prev, p)
            sources.add(src)
            legs.append({"from_name": "住宿锚点" if prev is anchor else prev["name"],
                         "to_name": p["name"], "distance_km": km, "minutes": minutes, "source": src})
            total_min += minutes
            prev = p
        rows.append({"day": i, "legs": legs, "total_minutes": total_min, "visit_minutes": visit,
                     "total_minutes_with_visit": total_min + visit, "pace_limit_minutes": max_hrs * 60})
    source = "amap" if sources == {"amap"} else ("estimate" if not sources or sources == {"estimate"} else "mixed")
    return {"source": source, "anchor": anchor, "days": rows, "cross_day": [],
            "total_minutes": sum(r["total_minutes"] for r in rows)}
