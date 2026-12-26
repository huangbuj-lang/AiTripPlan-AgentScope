"""确定性规划引擎：打分、排日、预算、交通、校验（纯代码管约束）。"""
import json, math, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from shared.ttl_cache import TTLCache
from shared import config
from .models import COASTAL_CITIES
from . import issues
from .budget import RATES, solve_budget   # 档位单价表与降档循环（城市/区域共用，见 budget.py）

def effective_pace(brief):
    """节奏上限 = pace 档位 ∩ 出行人/场景约束（老人/午睡/无障碍收紧）。"""
    max_pts, max_int, max_hrs = PACE.get(brief.get("pace") or "normal", PACE["normal"])
    c, t = brief.get("constraints") or {}, brief.get("travelers") or {}
    if t.get("elderly") or c.get("accessibility"):
        max_pts, max_int, max_hrs = min(max_pts, 2), min(max_int, 2), min(max_hrs, 6)
    if c.get("nap") or (t.get("child_age") is not None and t["child_age"] <= 3):
        max_pts, max_hrs = min(max_pts, 2), min(max_hrs, 7)
    if c.get("arrive_slot") or c.get("depart_slot") or c.get("business_trip"):
        max_hrs = min(max_hrs, 8)
    return max_pts, max_int, max_hrs

def score(poi, brief):
    """打分架构：兴趣命中 - 避开惩罚 + 热门偏好 + 目的地类型/场景权重。"""
    s = poi["rating"] * 2
    tags = set(poi["tags"]); c = brief.get("constraints") or {}
    s += 6 * len(tags & set(brief.get("interests") or []))
    s -= 14 * len(tags & set(brief.get("avoid") or []))
    if brief.get("popularity_pref") == "cold":
        s += (10 - poi["popularity"]) * 1.2
    elif brief.get("popularity_pref") == "hot":
        s += poi["popularity"] * 0.8
    else:
        s += poi["popularity"] * 0.3
    if brief.get("destination") in COASTAL_CITIES:
        s += 8 if "海滨" in tags else -3
    if c.get("indoor"):
        s += 8 if "室内" in tags else -4
    if c.get("food_only"):
        s += 10 if "美食" in tags else -6
    if c.get("sunrise") or "摄影" in (brief.get("interests") or []):
        s += 5 if "摄影" in tags or "自然" in tags else 0
    if (brief.get("travelers") or {}).get("honeymoon"):
        s += 4 if "海滨" in tags or "自然" in tags else -4 if "购物" in tags else 0
    if c.get("accessibility") or (brief.get("travelers") or {}).get("elderly"):
        s -= 4 * max(0, poi["intensity"] - 1)
    return round(s, 2)

def dist_km(a, b):
    R = 6371
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dphi = math.radians(b["lat"] - a["lat"]); dl = math.radians(b["lng"] - a["lng"])
    h = math.sin(dphi/2)**2 + math.cos(p1) * math.cos(p2) * math.sin(dl/2)**2
    return 2 * R * math.asin(math.sqrt(h))

PACE = {"slow": (2, 3, 7), "normal": (3, 5, 9), "fast": (4, 7, 11)}

# ---- 交通计算 ----
# 住宿锚点：已排景点坐标的经纬度中位数（抗远郊离群点），只是估算住宿区，
# 不是具体酒店，不编造酒店名。无 config.AMAP_KEY 时逐段用直线距离×绕路系数+城市
# 速度模型估算（source=estimate）；有 Key 时只对最终骨架段调高德驾车路线
# （选驾车而非公交：无需城市编码、时长口径稳定；代价是不反映公交班次），
# 并发上限4+进程内缓存（含失败缓存，避免逐段串行重试），失败降级估算。
TRANSPORT_WARN_MINUTES = 45
TRANSPORT_WARN_KM = 15
DETOUR_FACTOR = 1.3
# 高德路线缓存：成功缓存 7 天；失败（限流/抖动）只负缓存 2 分钟并先重试 2 次。
# 原先是"失败也永久缓存 None"→ 一次并发限流就让同一段永远走估算（实测 31% 路段）。
_ROUTE_CACHE = TTLCache(max_size=2000)   # key -> (km, minutes) / None(负缓存)
ROUTE_OK_TTL = 7 * 86400
ROUTE_FAIL_TTL = 120
ROUTE_RETRY = 2

def _median(vals):
    s = sorted(vals); n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2

def lodging_anchor(pois_or_days):
    pois = []
    for x in pois_or_days or []:
        pois.extend(x) if isinstance(x, (list, tuple)) else pois.append(x)
    pois = [p for p in pois if p and p.get("lng") is not None]
    if not pois:
        return None
    return {"name": "住宿锚点（估算）", "lng": round(_median([p["lng"] for p in pois]), 5),
            "lat": round(_median([p["lat"] for p in pois]), 5),
            "area": "估算住宿区", "hours": 0, "source": "estimate",
            "method": "已排景点坐标经纬度中位数附近区域，非具体酒店"}

def _transport_exempt(a, b):
    """远郊/大景点（游览≥5h）单程远属预期，豁免距离告警但仍计入总时长。"""
    for p in (a, b):
        if "远郊" in str(p.get("area", "")) or float(p.get("hours") or 0) >= 5:
            return f"{p.get('name','')}为远郊/大景点，单程远属预期"
    return ""

def _leg_dict(a, b, straight_km, distance_km, minutes, mode, source):
    exempt = _transport_exempt(a, b)
    over = minutes > TRANSPORT_WARN_MINUTES or distance_km > TRANSPORT_WARN_KM
    return {"from": a["name"], "to": b["name"], "from_name": a["name"], "to_name": b["name"],
            "straight_km": round(straight_km, 1), "distance_km": round(distance_km, 1),
            "minutes": int(minutes), "mode": mode, "source": source,
            "warning": bool(over and not exempt), "exempt": bool(over and exempt),
            "exempt_reason": exempt if over else ""}

def estimate_leg(a, b):
    straight = dist_km(a, b)
    road = straight * DETOUR_FACTOR
    if road < 1.2:
        minutes, mode = road / 5 * 60, "步行/短途估算"
    else:
        speed = 18 if road < 3 else 25 if road < 10 else 35 if road < 25 else 50
        minutes, mode = road / speed * 60 + 8, "驾车/公交估算"  # +8分钟等车/停车开销
    return _leg_dict(a, b, straight, road, max(3, round(minutes)), mode, "estimate")

def _amap_route(a, b):
    """高德驾车路线：返回 (distance_km, minutes)。失败抛异常由调用方降级。"""
    q = urllib.parse.urlencode({"key": config.AMAP_KEY,
        "origin": f"{a['lng']},{a['lat']}", "destination": f"{b['lng']},{b['lat']}",
        "strategy": 0, "extensions": "base"})
    req = urllib.request.Request(f"https://restapi.amap.com/v3/direction/driving?{q}")
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode())
    paths = (data.get("route") or {}).get("paths") or []
    if str(data.get("status")) != "1" or not paths:
        raise ValueError(f"amap route failed: {data.get('info', 'no path')}")
    return float(paths[0]["distance"]) / 1000, max(1, math.ceil(float(paths[0]["duration"]) / 60))

def _cached_route(a, b):
    """带 TTL 与重试的高德路线：成功缓存 7 天，失败退避重试 2 次后只负缓存 2 分钟。
    返回 (km, minutes) 或 None（None=本次取不到，调用方降级估算）。
    """
    key = (round(a["lng"], 4), round(a["lat"], 4), round(b["lng"], 4), round(b["lat"], 4))
    found, hit = _ROUTE_CACHE.lookup(key)   # 负缓存存的是 None，必须用 found 区分"没缓存"
    if found:
        return hit
    for attempt in range(ROUTE_RETRY + 1):
        try:
            val = _amap_route(a, b)
            _ROUTE_CACHE.set(key, val, ROUTE_OK_TTL)
            return val
        except Exception:
            time.sleep(0.2 * (attempt + 1))   # 退避，避开 QPS 限流再试
    _ROUTE_CACHE.set(key, None, ROUTE_FAIL_TTL)   # 负缓存只活 2 分钟
    return None


def _route_leg(a, b, use_amap):
    if not use_amap or not config.AMAP_KEY:
        return estimate_leg(a, b)
    hit = _cached_route(a, b)
    if not hit:
        return estimate_leg(a, b)
    return _leg_dict(a, b, dist_km(a, b), hit[0], hit[1], "驾车（高德）", "amap")

def compute_transport(days, brief=None, use_amap=None):
    """每日 legs：住宿锚点→首站→…→末站→住宿锚点；含跨天明细。"""
    if use_amap is None:
        use_amap = bool(config.AMAP_KEY)
    anchor = lodging_anchor(days)
    pace = (brief or {}).get("pace", "normal")
    limit_min = effective_pace(brief or {"pace": pace})[2] * 60
    if not anchor:
        return {"anchor": None, "lodging_anchor": None, "source": "estimate",
                "model": "无景点，无交通可算", "days": [], "cross_day": [], "total_minutes": 0}
    specs = []  # (day_idx, a, b)
    for i, day in enumerate(days):
        if day:
            specs += [(i, a, b) for a, b in zip([anchor] + list(day), list(day) + [anchor])]
    if use_amap and config.AMAP_KEY and specs:  # 只对最终骨架段调用，并发封顶
        with ThreadPoolExecutor(max_workers=3) as ex:   # 并发 3：个人 Key QPS 有限，4 并发实测会限流
            legs = list(ex.map(lambda s: _route_leg(s[1], s[2], True), specs))
    else:
        legs = [estimate_leg(a, b) for _, a, b in specs]
    by_day = {i: [] for i in range(len(days))}
    for (i, _, _), leg in zip(specs, legs):
        by_day[i].append(leg)
    day_rows = []
    for i, day in enumerate(days):
        dl = by_day[i]
        transport_min = sum(l["minutes"] for l in dl)
        visit_min = int(round(sum(p["hours"] for p in day) * 60))
        day_rows.append({"day": i + 1, "legs": dl, "total_minutes": transport_min,
                         "visit_minutes": visit_min,
                         "total_minutes_with_visit": visit_min + transport_min,
                         "pace_limit_minutes": limit_min,
                         "over_limit": visit_min + transport_min > limit_min})
    cross = []
    for i in range(len(days) - 1):
        if not days[i] or not days[i + 1]:
            continue
        night, morning = by_day[i][-1], by_day[i + 1][0]
        direct = estimate_leg(days[i][-1], days[i + 1][0])  # 非实际行程，只作直距参考，不调API
        cross.append({"after_day": i + 1, "from_name": days[i][-1]["name"],
                      "to_name": days[i + 1][0]["name"],
                      "night_return": night, "morning_departure": morning,
                      "direct": direct, "direct_distance_km": direct["distance_km"],
                      "direct_straight_km": direct["straight_km"],
                      "direct_minutes": direct["minutes"],
                      "warning": bool(night["warning"] or morning["warning"])})
    sources = {l["source"] for l in legs}
    return {"anchor": anchor, "lodging_anchor": anchor,
            "source": "amap" if sources == {"amap"} else "mixed" if "amap" in sources else "estimate",
            "model": ("高德驾车路线（失败段降级估算）" if use_amap and config.AMAP_KEY else
                      f"估算：直线×{DETOUR_FACTOR}绕路系数，城市速度18-50km/h+8分钟开销，短途步行"),
            "warn_threshold": {"minutes": TRANSPORT_WARN_MINUTES, "km": TRANSPORT_WARN_KM,
                               "exempt": "远郊或游览≥5h的大景点"},
            "days": day_rows, "cross_day": cross,
            "total_minutes": sum(r["total_minutes"] for r in day_rows)}

def _optimize_transport(days, brief, max_pts, max_int, limit_min):
    """局部优化：换序/跨天换点/挪天，最小化总交通分钟+60×告警段。
    约束：每日点数上限、强度、游览+交通≤pace上限（大景点独占一天除外）。
    景点集合不变→中位数锚点不变，目标函数口径稳定。"""
    import itertools
    anchor = lodging_anchor(days)
    if not anchor or sum(len(d) for d in days) < 2:
        return days
    caps = [max(1, max_pts - (1 if i in (0, len(days) - 1) and len(days) > 2 else 0))
            for i in range(len(days))]
    pts = {p["name"]: p for d in days for p in d}
    pts[anchor["name"]] = anchor
    leg = {(a, b): estimate_leg(pts[a], pts[b]) for a in pts for b in pts if a != b}
    # 自环补 0：搜索时若出现空天，seq=[锚点]+[]+[锚点] 会查 (锚点,锚点)，a != b 的循环里没有这项，
    # 之前这里抛 KeyError（城市游 9~12 天实测崩溃）。补偿后空天能算代价，再由 feasible 决定收不收。
    leg[(anchor["name"], anchor["name"])] = {"minutes": 0, "warning": False}

    def day_cost(day):
        if not day:
            return 0
        seq = [anchor["name"]] + [p["name"] for p in day] + [anchor["name"]]
        return sum(leg[x, y]["minutes"] + (60 if leg[x, y]["warning"] else 0)
                   for x, y in zip(seq, seq[1:]))

    def feasible(day, cap):
        if not day:   # 不允许空天：空天会生成"第N天："空行程（搜索换点挪天时必须排除）
            return False
        if len(day) > cap or sum(p["intensity"] for p in day) > max_int:
            return False
        seq = [anchor["name"]] + [p["name"] for p in day] + [anchor["name"]]
        total = sum(p["hours"] * 60 for p in day) + \
            sum(leg[x, y]["minutes"] for x, y in zip(seq, seq[1:]))
        return total <= limit_min or (len(day) == 1 and day[0]["hours"] >= 5)

    def total_cost(ds):
        return sum(day_cost(d) for d in ds)

    cur = [list(d) for d in days]
    for _ in range(30):
        best, best_cost = None, total_cost(cur)
        cands = []
        for i, day in enumerate(cur):  # 日内换序
            for perm in itertools.permutations(day):
                if list(perm) != day:
                    cands.append([list(perm) if k == i else list(d) for k, d in enumerate(cur)])
        for i in range(len(cur)):
            for j in range(len(cur)):
                if i == j:
                    continue
                for a in range(len(cur[i])):
                    for b in range(len(cur[j])):  # 跨天换点
                        ds = [list(d) for d in cur]
                        ds[i][a], ds[j][b] = ds[j][b], ds[i][a]
                        cands.append(ds)
                    if len(cur[i]) > 1:  # 挪天（源天不空）
                        ds = [list(d) for d in cur]
                        ds[j].append(ds[i].pop(a))
                        cands.append(ds)
        for ds in cands:
            if all(feasible(d, caps[k]) for k, d in enumerate(ds)):
                c = total_cost(ds)
                if c < best_cost - 1:
                    best, best_cost = ds, c
        if best is None:
            break
        cur = best
    return cur

def build_skeleton(brief, pois):
    ranked = sorted(pois, key=lambda p: -score(p, brief))
    max_pts, max_int, max_hrs = effective_pace(brief)
    limit_min = max_hrs * 60
    # 预备锚点：头部候选的中位数（最终锚点按已排景点重算，见 compute_transport）。
    # 选点一律用估算交通打分/限时，不逐候选调高德，避免调用爆炸。
    anchor = lodging_anchor(ranked[:max(1, brief["days"] * max_pts)]) or \
        {"name": "住宿锚点（估算）", "lng": 0, "lat": 0, "area": "", "hours": 0}
    days, used, prev_last = [], set(), None
    for d in range(brief["days"]):
        cap = max_pts - (1 if d in (0, brief["days"] - 1) and brief["days"] > 2 else 0)
        cap = max(1, cap)
        today, inten, visit_min, committed_min = [], 0, 0, 0
        while len(today) < cap:
            best = None  # (adjusted_score, poi, leg_in_minutes)
            for p in ranked:
                if p["name"] in used: continue
                if inten + p["intensity"] > max_int: continue
                prev = today[-1] if today else anchor
                if today and dist_km(prev, p) > 22 and not _transport_exempt(prev, p): continue
                leg_in_obj, leg_back_obj = estimate_leg(prev, p), estimate_leg(p, anchor)
                leg_in, leg_back = leg_in_obj["minutes"], leg_back_obj["minutes"]
                projected = visit_min + p["hours"] * 60 + committed_min + leg_in + leg_back
                # 游览+交通≤pace上限；唯一例外：远郊大景点独占一天时允许超限，
                # 由 validate 明示告警（不静默），否则这类景点永远排不进去。
                if projected > limit_min and not (not today and p["hours"] >= 5): continue
                adjusted = score(p, brief) - 0.15 * leg_in
                if leg_in_obj["warning"]:  # 超阈值段重罚，有近替代时自动换序/换点
                    adjusted -= 6
                if not today and prev_last:  # 跨天惩罚：离前一晚末站越远越扣分
                    adjusted -= 0.04 * estimate_leg(prev_last, p)["minutes"]
                if len(today) == cap - 1:  # 末站回酒店也计入打分
                    adjusted -= 0.05 * leg_back + (3 if leg_back_obj["warning"] else 0)
                if best is None or adjusted > best[0]:
                    best = (adjusted, p, leg_in)
            if best is None: break
            _, p, leg_in = best
            today.append(p); used.add(p["name"]); inten += p["intensity"]
            visit_min += p["hours"] * 60; committed_min += leg_in
            if p["hours"] >= 5: break
        if not today:  # 兜底防空天：取剩余最高分独占一天，超限由 validate 告警
            rest = [p for p in ranked if p["name"] not in used]
            if rest:
                today = [rest[0]]; used.add(rest[0]["name"])
        days.append(today)
        if today: prev_last = today[-1]
    days = _optimize_transport(days, brief, max_pts, max_int, limit_min)
    # 候选景点不够时尾部会出现空天：明示出来（不静默交付"第N天："空行程）
    empty_days = [str(i) for i, d in enumerate(days, 1) if not d]
    if empty_days:
        brief.setdefault("warnings", []).append(
            f"候选景点不足，第{'、'.join(empty_days)}天暂无安排，建议减少天数或放宽目的地")
    people, nd = brief["people"], brief["days"]
    tickets = sum(p["ticket"] for day in days for p in day) * people
    # 预算引擎：按档位定餐饮/住宿单价；超支先自动降档（明示），仍超才报超支
    def cost_of(tier):
        """城市口径试算：返回 (小计, 分项字典)；交通按每天 60 元市内交通估算。"""
        food_rate, hotel_rate = RATES[tier]
        food = food_rate * people * nd
        hotel = hotel_rate * math.ceil(people / 2) * max(0, nd - 1)
        transit = 60 * nd
        return tickets + food + hotel + transit, dict(tickets=round(tickets), food=food,
                                                      hotel=hotel, transit=transit)

    def note(tier, nxt):
        """降档说明（城市口径：写明餐饮/住宿单价怎么变）。"""
        return (f"{tier}→{nxt}档（餐饮{RATES[tier][0]}→{RATES[nxt][0]}元/人/天，"
                f"住宿{RATES[tier][1]}→{RATES[nxt][1]}元/间/晚）")

    tier, downgraded, subtotal, total, contingency, over, detail = solve_budget(
        brief, cost_of, note)
    budget = dict(**detail, contingency=contingency, total=total, limit=brief["budget"],
                  tier=tier, downgraded=downgraded, over=over)
    return days, budget

def validate(brief, days, budget, transport=None):
    """城市游校验：返回结构化问题列表（见 issues.py：code/text/fatal）。"""
    out = []
    names = [p["name"] for d in days for p in d]
    if not brief["destination"] or not names:
        out.append(issues.mk(issues.SHELL, "空壳行程：目的地或景点为空"))
    if len(names) != len(set(names)):
        out.append(issues.mk(issues.DUPLICATE, "景点重复"))
    max_pts, max_int, max_hrs = effective_pace(brief)
    if transport is None and names:  # 校验阶段只用估算，不额外调高德
        transport = compute_transport(days, brief, use_amap=False)
    for i, day in enumerate(days, 1):
        if not day:   # 空天：候选不足（build_skeleton 已在 warnings 里明示），校验要记一条
            out.append(issues.mk(issues.EMPTY_DAY, f"第{i}天空缺：候选景点不足，建议减少天数"))
        if sum(p["intensity"] for p in day) > max_int:
            out.append(issues.mk(issues.INTENSITY, f"第{i}天强度超限"))
        for a, b in zip(day, day[1:]):
            if dist_km(a, b) > 22 and not _transport_exempt(a, b):
                out.append(issues.mk(issues.FAR_PAIR, f"第{i}天两点距离超22km"))
    if transport:
        for row in transport["days"]:
            if row["over_limit"]:
                out.append(issues.mk(issues.OVER_PACE,
                                     f"第{row['day']}天游览+交通{row['total_minutes_with_visit']}分钟"
                                     f"超pace上限{row['pace_limit_minutes']}分钟"))
            for leg in row["legs"]:
                if leg["warning"]:
                    out.append(issues.mk(issues.LEG_LONG,
                                         f"第{row['day']}天交通过长：{leg['from_name']}→{leg['to_name']} "
                                         f"{leg['distance_km']}km/{leg['minutes']}分钟"
                                         f"（阈值{TRANSPORT_WARN_KM}km/{TRANSPORT_WARN_MINUTES}分钟）"))
        for c in transport["cross_day"]:
            if c["warning"]:
                n, m = c["night_return"], c["morning_departure"]
                out.append(issues.mk(issues.CROSS_FAR,
                                     f"跨天距离过大：第{c['after_day']}晚{c['from_name']}→住宿锚点 "
                                     f"{n['distance_km']}km/{n['minutes']}分钟，次晨住宿锚点→{c['to_name']} "
                                     f"{m['distance_km']}km/{m['minutes']}分钟"
                                     f"（两站直距{c['direct_straight_km']}km）"))
    if budget["over"]:
        out.append(issues.mk(issues.BUDGET_OVER, f"超预算{budget['over']}元"))
    return out
