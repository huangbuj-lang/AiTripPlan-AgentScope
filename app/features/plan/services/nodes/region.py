"""区域环线（节点子模块）：种子线路 → 变体选择（模型按天数/偏好/必去过）→ 按天切段。"""
import json

from app.core import config
from app.core.llm import deepseek
from ...models import ROUTES

VARIANT_PROMPT = """你在帮用户挑一条国内环线。请从下面这条环线的几个变体里，选最适合用户的那一个。

用户原话：「{text}」
需求：{days} 天 / {people} 人 / 节奏 {pace} / 兴趣 {interests} / 必去 {must_see} / 海拔承受 {alt_hint}

可选变体（程序给的节点与里程）：
{rows}

判断原则：
- 天数够不够跑完这条线，跑不完就换更短的变体（不要硬塞）；
- 用户点名的必去点在哪个变体里就优先哪个；
- 带老人小孩（海拔承受低）时避开最高海拔过高的变体；
- 节奏慢 / 天数紧时宁可少走几个点。

只输出 JSON：{{"variant": 变体编号(从1开始), "why": "一句话理由"}}"""


def variant_days(v):
    """这个变体大概要几天：中间节点个数（回到出发点的不算）。"""
    s = v.get("stops") or []
    return len(s) - 2 if s and s[0]["name"] == s[-1]["name"] else max(1, len(s) - 1)


def _alt_crowd(text):
    """人群 → 海拔承受说明（带老人/小孩更保守）。"""
    t = str(text or "")
    if any(w in t for w in ("老人", "父母", "长辈", "亲子", "小孩", "孩子", "儿童", "宝宝")):
        return "带老人/小孩，最高海拔尽量不超过 3500 米"
    return "一般成年人体力"


def choose_variant(brief):
    """选变体 → (variant, why, source)。

    优先级：用户原话点名变体名/途经点 → 只有一条线 → 模型按数据选 → 回退“天数最接近”。
    """
    route = ROUTES[brief["destination"]]
    vs = route.get("variants") or []
    text = str(brief.get("text") or "")
    for v in vs:                                        # 用户点名变体名（如“稻城亚丁”“色达”）
        if v.get("name") and v["name"] in text:
            return v, f"你点名了「{v['name']}」", "text"
    for v in vs:                                        # 用户点名某个只有它才有的途经节点
        for s in (v.get("stops") or [])[1:-1]:
            if s.get("name") and len(s["name"]) >= 2 and s["name"] in text:
                return v, f"你点名要去的「{s['name']}」在「{v['name']}」上", "text"
    if len(vs) == 1:
        return vs[0], "只有这一条线路", "rule"
    days = int(brief.get("days") or 5)
    if config.DEEPSEEK_KEY:
        try:
            rows = []
            for i, v in enumerate(vs, 1):
                stops = v.get("stops") or []
                mids = [s["name"] for s in stops[1:-1]] if stops and stops[0]["name"] == stops[-1]["name"] else [s["name"] for s in stops[1:]]
                top = max([s.get("alt") or 0 for s in stops] or [0])
                rows.append(f"{i}. {v['name']}｜约 {variant_days(v)} 天｜途经：{'→'.join(mids)}｜"
                            f"里程约 {int(sum(v.get('legs_km') or []))} 公里｜最高海拔约 {int(top)} 米")
            prompt = VARIANT_PROMPT.format(text=text[:300], days=days, people=brief.get("people") or 2,
                                           pace=brief.get("pace") or "normal", interests=brief.get("interests") or [],
                                           must_see=brief.get("must_see") or "无", alt_hint=_alt_crowd(text),
                                           rows="\n".join(rows))
            raw = deepseek(prompt, max_tokens=400, json_mode=True)
            i, j = raw.find("{"), raw.rfind("}")
            out = json.loads(raw[i:j + 1])
            idx = int(out.get("variant") or 0)
            if 1 <= idx <= len(vs):
                return vs[idx - 1], str(out.get("why") or "")[:80], "deepseek"
        except Exception:
            pass
    v = min(vs, key=lambda x: abs(variant_days(x) - days))      # 兜底：天数最接近
    return v, "按天数最接近选（模型没选成）", "rule"


def build_region_plan(brief, variant=None):
    """把选中的变体中间节点按天分摊。variant=None 时按天数最接近的选。

    返回 (plan, by_pid, route_info)；route_info 带 route_name / total_km / variant_days / source。
    """
    route = ROUTES[brief["destination"]]
    days = int(brief["days"])
    v = variant or min(route["variants"], key=lambda x: abs(variant_days(x) - days))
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
    info = {"route_name": v["name"], "total_km": int(sum(legs_km)), "tier": brief.get("budget_tier"),
            "variant_days": variant_days(v)}
    return {"days": plan_days}, by_pid, info
