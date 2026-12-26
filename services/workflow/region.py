"""区域游引擎：环线编排、驾驶/海拔约束、逐晚住宿、车辆预算、校验、表达评审。

和城市引擎（planner.py）并存分流：城市是一个住宿点往返，区域是多节点移动。
确定性代码管路线顺序、驾驶时长、海拔爬升和预算；LLM 只做表达/评审（可选）。
"""
import json, math
from concurrent.futures import ThreadPoolExecutor
from shared import config
from .planner import _amap_route, dist_km, _cached_route
from .budget import RATES, solve_budget   # 档位单价表与降档循环（城市/区域共用，见 budget.py）
from .region_data import ROUTES
from .textcheck import missing_days
from . import issues as issues_mod

DRIVE_LIMIT_MIN = {  # 每日驾驶上限（分钟）：自驾最严，包车司机专业可放宽
    "self_drive": {"slow": 300, "normal": 420, "fast": 540},
    "charter": {"slow": 360, "normal": 480, "fast": 600},
    "group": {"slow": 360, "normal": 480, "fast": 600},
    "public": {"slow": 420, "normal": 540, "fast": 600},
}
ALT_GAIN_WARN = 800      # 睡高一晚爬升超过此值告警（高原适应）
ALT_SLEEP_WARN = 4000    # 睡高超过此值告警
CHARTER_DAY = {"穷游": 700, "平民": 850, "标准": 1000, "宽裕": 1300, "高端": 1800}
GROUP_DAY = {"穷游": 300, "平民": 400, "标准": 500, "宽裕": 700, "高端": 1000}  # 元/人/天含车住吃
STAY_VISIT_MINUTES = 480   # 停留日（不赶路）按当地游览 8 小时计
DRIVE_VISIT_MINUTES = 120  # 行车日按 2 小时游览计，其余时间在路上

def drive_limit(brief):
    mode = brief.get("transport_mode") or "charter"
    limit = DRIVE_LIMIT_MIN.get(mode, DRIVE_LIMIT_MIN["charter"])[brief.get("pace") or "normal"]
    c, t = brief.get("constraints") or {}, brief.get("travelers") or {}
    if t.get("elderly") or c.get("accessibility") or (t.get("child_age") is not None):
        limit = min(limit, 300)  # 老人/孩子在车上坐不久，收紧
    return limit

def _pick_variant(route, brief):
    """按必去节点/避开节点/偏好选环线变体；必去装不下时明示取舍。"""
    must = set((brief.get("constraints") or {}).get("must_nodes") or [])
    avoid = set((brief.get("constraints") or {}).get("avoid_nodes") or [])
    interests = set(brief.get("interests") or [])
    best, best_score = None, None
    hint = (brief.get("constraints") or {}).get("variant_hint") or ""
    for v in route["variants"]:
        names = {s["name"] for s in v["stops"]}
        tags = {t for s in v["stops"] for t in s["tags"]}
        score = (15 if hint and hint in v["name"] else 0) + 20 * len(must & names) - 10 * len(avoid & names) + 2 * len(interests & tags)
        if best_score is None or score > best_score:
            best, best_score = v, score
    names = {s["name"] for s in best["stops"]}
    missing = must - names
    if missing:
        brief.setdefault("warnings", []).append(
            f"必去节点{'、'.join(sorted(missing))}与当前线路/天数装不下，已取舍，"
            "如必须都去请增加天数或拆成两次")
    return best

def _fit_days(variant, brief, route):
    """把环线段数调到需求天数：少了合并段（跳低优先级节点），多了加停留日。"""
    stops = [dict(s) for s in variant["stops"]]
    legs = list(variant["legs_km"])
    days = brief["days"]
    must = set((brief.get("constraints") or {}).get("must_nodes") or [])
    avoid = set((brief.get("constraints") or {}).get("avoid_nodes") or [])
    interests = set(brief.get("interests") or [])
    skipped = []
    # 避开节点先跳（路过不停留），哪怕天数够用
    i = 1
    while i < len(stops) - 1:
        if stops[i]["name"] in avoid and stops[i]["name"] not in must:
            skipped.append(stops[i]["name"] + "（避开）")
            legs[i - 1] += legs[i]
            del stops[i], legs[i]
        else:
            i += 1
    limit = drive_limit(brief)
    while len(legs) > days:
        # 选可跳过的中间节点：避开节点优先跳，其次低优先级/不合偏好；必去不跳
        cand = []
        for i in range(1, len(stops) - 1):
            s = stops[i]
            if s["name"] in must:
                continue
            merged_min = _leg_minutes(legs[i - 1] + legs[i], route["speed_kmh"])
            pen = s["priority"] + (6 if interests & set(s["tags"]) else 0) \
                - (20 if s["name"] in avoid else 0) \
                + max(0, merged_min - limit) / 30 \
                + (max(0, stops[i + 1]["alt"] - stops[i - 1]["alt"] - ALT_GAIN_WARN) / 200
                   if route["plateau"] else 0)
            cand.append((pen, i))
        if not cand:
            break
        _, i = min(cand)
        skipped.append(stops[i]["name"])
        legs[i - 1] += legs[i]
        del stops[i], legs[i]
    if skipped:
        brief.setdefault("warnings", []).append(
            f"天数有限，已取舍跳过：{'、'.join(skipped)}（路过不停留）")
    # 逐日行程：每段一天；多出的天数在高优先级节点加停留日
    itinerary = []  # {from,to,km,stay:bool}
    for i, km in enumerate(legs):
        itinerary.append({"from": stops[i], "to": stops[i + 1], "km": km, "stay": False})
    extra = days - len(itinerary)
    if extra > 0:
        stay_at = sorted((s for s in stops[1:-1] if s["priority"] >= 8 and s["alt"] <= 4200),
                         key=lambda s: -s["priority"]) or stops[1:-1]
        idx = 0
        while extra > 0 and stay_at:
            node = stay_at[idx % len(stay_at)]
            pos = next(i for i, d in enumerate(itinerary) if d["to"]["name"] == node["name"])
            itinerary.insert(pos + 1, {"from": node, "to": node, "km": 0, "stay": True})
            extra -= 1; idx += 1
    return itinerary

def _leg_minutes(km, speed_kmh):
    if km <= 0:
        return 0
    return int(round(km / speed_kmh * 60 + 30 * (km / speed_kmh // 3)))  # 每3小时休整30分钟

def _resolve_legs(itinerary, route):
    """逐段里程/时长：有高德Key调驾车路线（并发+失败降级），否则种子里程估算。"""
    speed = route["speed_kmh"]
    legs = []
    specs = [d for d in itinerary if not d["stay"]]
    amap = {}
    if config.AMAP_KEY and specs:
        def fetch(d):
            """单段取高德路线；失败由 _cached_route 内部重试并只做短 TTL 负缓存（不永久降级）。"""
            return id(d), _cached_route(d["from"], d["to"])
        with ThreadPoolExecutor(max_workers=3) as ex:   # 并发降到 3，避开个人 Key 的 QPS 上限
            amap = dict(ex.map(fetch, specs))
    for d in itinerary:
        if d["stay"]:
            legs.append({"km": 0, "minutes": 0, "source": "stay"})
            continue
        hit = amap.get(id(d))
        if hit:
            legs.append({"km": round(hit[0]), "minutes": hit[1], "source": "amap"})
        else:
            legs.append({"km": d["km"], "minutes": _leg_minutes(d["km"], speed),
                         "source": "estimate"})
    return legs

def build_region(brief):
    """返回 (days_names, budget, transport, issues, route_info)。"""
    route = ROUTES[brief["destination"]]
    variant = _pick_variant(route, brief)
    itinerary = _fit_days(variant, brief, route)
    legs = _resolve_legs(itinerary, route)
    limit = drive_limit(brief)
    mode = brief.get("transport_mode") or route["default_mode"]
    days_names, day_rows, nights, issues = [], [], [], []
    total_km = total_min = 0
    prev_sleep_alt = itinerary[0]["from"]["alt"]
    for i, (d, leg) in enumerate(zip(itinerary, legs), 1):
        a, b = d["from"], d["to"]
        total_km += leg["km"]; total_min += leg["minutes"]
        label = f"{a['name']}（停留游览）" if d["stay"] else f"{a['name']} → {b['name']}"
        days_names.append([label])
        over = leg["minutes"] > limit
        if over:
            issues.append(issues_mod.mk(issues_mod.DRIVE_OVER,
                                        f"第{i}天驾驶{leg['minutes']}分钟（{leg['km']}km）超上限{limit}分钟，"
                                        "建议加一天或拆段住宿"))
        gain = b["alt"] - prev_sleep_alt
        if route["plateau"] and gain > ALT_GAIN_WARN:
            issues.append(issues_mod.mk(issues_mod.ALT_GAIN,
                                        f"第{i}晚睡高爬升{gain}米（{prev_sleep_alt}→{b['alt']}米），"
                                        "高原适应风险，建议中间加一晚过渡"))
        if route["plateau"] and b["alt"] > ALT_SLEEP_WARN:
            issues.append(issues_mod.mk(issues_mod.ALT_SLEEP,
                                        f"第{i}晚睡高{b['alt']}米（{b['name']}），注意高原反应，备氧气/药品"))
        prev_sleep_alt = b["alt"]
        nights.append({"day": i, "sleep_at": b["name"], "altitude": b["alt"]})
        day_rows.append({
            "day": i, "legs": [{"from_name": a["name"], "to_name": b["name"],
                                "distance_km": leg["km"], "minutes": leg["minutes"],
                                "mode": {"self_drive": "自驾", "charter": "包车",
                                         "group": "跟团", "public": "公共交通"}.get(mode, mode),
                                "source": leg["source"], "warning": over}],
            "total_minutes": leg["minutes"],
            "visit_minutes": STAY_VISIT_MINUTES if d["stay"] else DRIVE_VISIT_MINUTES,
            "total_minutes_with_visit": leg["minutes"] + (STAY_VISIT_MINUTES if d["stay"]
                                                          else DRIVE_VISIT_MINUTES),
            "pace_limit_minutes": limit, "over_limit": over,
            "sleep_at": b["name"], "sleep_altitude": b["alt"],
            "highlight": b["highlight"]})
    if not days_names:
        issues.append(issues_mod.mk(issues_mod.EMPTY_REGION, "空壳行程：区域节点为空"))
    # ---- 预算：车辆口径按出行方式三选一 ----
    people, nd = brief["people"], brief["days"]
    # 门店按实际到达的节点收：跳过的节点（_fit_days 里路过不停留）不计门票
    visited = set()
    for d in itinerary:
        visited.add(d["from"]["name"]); visited.add(d["to"]["name"])
    tickets = sum(s["ticket"] for s in variant["stops"] if s["name"] in visited) * people
    vehicles = max(1, math.ceil(people / 5))

    def cost_of(tier):
        """区域口径试算：返回 (小计, 分项字典)；车辆费按出行方式（跟团/包车/公交/自驾）算。"""
        food_rate, hotel_rate = RATES[tier]
        if mode == "group":
            vehicle = GROUP_DAY[tier] * people * nd
            food = hotel = 0  # 团费含车住吃，口径明示
            vehicle_label = "团费（含车住吃）"
        elif mode == "charter":
            vehicle = CHARTER_DAY[tier] * nd * vehicles
            food = food_rate * people * nd
            hotel = hotel_rate * math.ceil(people / 2) * max(0, nd - 1)
            vehicle_label = "包车费"
        elif mode == "public":
            vehicle = round(total_km * 0.25) * people
            food = food_rate * people * nd
            hotel = hotel_rate * math.ceil(people / 2) * max(0, nd - 1)
            vehicle_label = "公共交通估算"
        else:
            vehicle = round(total_km * (0.55 + 0.40)) * vehicles  # 油费+过路费 元/km
            food = food_rate * people * nd
            hotel = hotel_rate * math.ceil(people / 2) * max(0, nd - 1)
            vehicle_label = "油费+过路费"
        return tickets + food + hotel + vehicle, dict(
            tickets=round(tickets), food=food, hotel=hotel, transit=vehicle,
            transit_label=vehicle_label)

    def note(tier, nxt):
        """降档说明（区域口径：餐饮/住宿/车辆三项一起降）。"""
        return f"{tier}→{nxt}档（餐饮/住宿/车辆同步降档）"

    tier, downgraded, subtotal, total, contingency, over, detail = solve_budget(
        brief, cost_of, note)
    budget = dict(**detail, contingency=contingency, total=total, limit=brief["budget"],
                  tier=tier, downgraded=downgraded, over=over)
    if budget["over"]:
        issues.append(issues_mod.mk(issues_mod.BUDGET_OVER, f"超预算{budget['over']}元"))
    sources = {l["source"] for l in legs if l["source"] != "stay"}
    transport = {
        "anchor": None, "lodging_anchor": None,
        "source": "amap" if sources == {"amap"} else "mixed" if "amap" in sources else "estimate",
        "model": ("高德驾车路线（失败段降级估算）" if "amap" in sources else
                  f"种子里程估算：均速{route['speed_kmh']}km/h+每3小时休整30分钟"),
        "days": day_rows, "cross_day": [], "nights": nights,
        "total_minutes": total_min, "total_km": total_km,
        "drive_limit_minutes": limit, "transport_mode": mode}
    route_info = {"region": brief["destination"], "route_name": variant["name"],
                  "loop": itinerary[0]["from"]["name"] == itinerary[-1]["to"]["name"],
                  "total_km": total_km, "nights": nights}
    return days_names, budget, transport, issues, route_info

def express_region(brief, days_names, budget, transport, route_info):
    """表达层：有Key DeepSeek扩写1次（完整性检查），否则模板逐日清单。"""
    skeleton = "\n".join(f"第{i+1}天：{d[0]}" for i, d in enumerate(days_names))
    if config.DEEPSEEK_KEY:
        try:
            from .llm_client import deepseek
            txt = deepseek(
                f"你是区域线路规划师。按骨架扩写逐日行程，不改节点顺序、驾驶公里/分钟、"
                f"逐晚住宿地和预算数字；写清驾驶节奏、海拔适应、沿途看点、餐饮与提醒，"
                f"不得编造酒店名。区域{brief['destination']}（{route_info['route_name']}），"
                f"{brief['days']}天{brief['people']}人预算{brief['budget']}元，"
                f"出行方式{transport['transport_mode']}。\n骨架：\n{skeleton}\n"
                f"交通：{json.dumps(transport, ensure_ascii=False)}\n"
                f"预算：{json.dumps(budget, ensure_ascii=False)}")
            if not missing_days(txt, len(days_names)):   # 每天都写到才算完整
                return txt, "deepseek"
        except Exception:
            pass
    lines = [f"# {brief['destination']}·{route_info['route_name']} {brief['days']}日行程"
             "（模板降级，未调用模型）"] + \
        [f"假设：{a}" for a in brief.get("assumptions", [])] + \
        [f"⚠️ {w}" for w in brief.get("warnings", [])] + \
        [f"全程约{transport['total_km']}km，驾驶共{transport['total_minutes']}分钟，"
         f"每日上限{transport['drive_limit_minutes']}分钟。交通口径：{transport['model']}。"]
    for row in transport["days"]:
        leg = row["legs"][0]
        lines.append(f"\n## 第{row['day']}天 {leg['from_name']} → {leg['to_name']}")
        if leg["distance_km"]:
            lines.append(f"- 驾驶约{leg['distance_km']}km/{leg['minutes']}分钟（{leg['source']}）"
                         + ("⚠️超驾驶上限" if leg["warning"] else ""))
        else:
            lines.append("- 停留日：当地游览，不赶路")
        lines.append(f"- 看点：{row['highlight']}；今晚住{row['sleep_at']}"
                     f"（海拔约{row['sleep_altitude']}米）")
    lines.append(f"\n预算合计约{budget['total']}元（门票{budget['tickets']}/餐饮{budget['food']}"
                 f"/住宿{budget['hotel']}/{budget['transit_label']}{budget['transit']}"
                 f"/预留{budget['contingency']}）")
    if budget["downgraded"]:
        lines.append("已自动降档：" + "；".join(budget["downgraded"]))
    if budget["over"]:
        lines.append(f"⚠️ 超预算{budget['over']}元，建议减天数/降住宿档/拼车分摊。")
    return "\n".join(lines), "template"

def review_region(brief, days_names, budget, issues, plan_text):
    if config.DEEPSEEK_KEY:
        try:
            from .llm_client import deepseek
            txt = deepseek(
                f"你是挑剔的用户，评审区域线路行程：需求满足/驾驶节奏/海拔适应/预算可信/"
                f"可执行各0-10分并给理由，最后综合分。需求："
                f"{json.dumps(brief, ensure_ascii=False)}\n{plan_text[:3000]}", 2000)
            return {"source": "deepseek", "text": txt}
        except Exception:
            pass
    return {"source": "rule", "issues": issues_mod.texts(issues),
            "issue_codes": issues_mod.codes(issues),
            "verdict": "FAIL" if issues_mod.has_fatal(issues) else ("有问题" if issues else "通过")}
