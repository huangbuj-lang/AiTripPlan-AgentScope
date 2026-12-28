"""区域环线（节点子模块）：种子线路 → 按天数切段。"""
from ...models import ROUTES

# =====================================================================
# 4) 区域环线：种子线路 → 按天切段（不调 LLM 排程）
# =====================================================================
def build_region_plan(brief):
    """选最贴天数的变体，把中间节点按天分摊。返回 (plan, by_pid, route_info)。"""
    route = ROUTES[brief["destination"]]
    days = int(brief["days"])
    stops0 = route["variants"][0]["stops"]

    def mid_count(v):
        s = v["stops"]
        return len(s) - 2 if s and s[0]["name"] == s[-1]["name"] else len(s) - 1

    v = min(route["variants"], key=lambda x: abs(mid_count(x) - days))
    stops, legs_km = v["stops"], v["legs_km"]
    mids = stops[1:-1] if stops[0]["name"] == stops[-1]["name"] else stops[1:]
    per = max(1, -(-len(mids) // days))                   # ceil
    chunks = [mids[i:i + per] for i in range(0, len(mids), per)] or [[stops[0]]]
    while len(chunks) < days:                             # 天数多于节点：最后节点住下当停留日
        chunks.append([chunks[-1][-1]])
    chunks = chunks[:days]
    by_pid, plan_days = {}, []
    for di, chunk in enumerate(chunks, 1):
        day_stops = []
        for ni, node in enumerate(chunk):
            pid = f"r{di}{ni}"
            by_pid[pid] = {"pid": pid, "name": node["name"], "lng": node["lng"], "lat": node["lat"],
                           "alt": node.get("alt"), "ticket": node.get("ticket") or 0, "hours": 3,
                           "intensity": 1, "tags": node.get("tags") or [], "rating": 4.5,
                           "highlight": node.get("highlight") or ""}
            day_stops.append({"pid": pid, "minutes": 360})
        plan_days.append({"day": di, "stops": day_stops})
    info = {"route_name": v["name"], "total_km": int(sum(legs_km)), "tier": brief.get("budget_tier")}
    return {"days": plan_days}, by_pid, info


