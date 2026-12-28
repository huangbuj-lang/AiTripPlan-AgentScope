"""区域环线（节点子模块）：种子线路 → 变体选择（模型按天数/偏好/必去过）→
按天分配停留（模型定每个点住几晚，不再把同一站堆满剩余天数）→ 预算（门票去重）。"""
import json

from app.core import config
from app.core.llm import deepseek
from ...models import ROUTES
from ..rules import RATES, solve_budget

VARIANT_PROMPT = """你在帮用户挑一条国内环线。请从下面这条环线的几个变体里，选最适合用户的那一个。

用户原话：「{text}」
需求：{days} 天（{range_hint}）/ {people} 人 / 节奏 {pace} / 兴趣 {interests} / 必去 {must_see} / 海拔承受 {alt_hint}

可选变体（程序给的节点与里程）：
{rows}

判断原则：
- 天数够不够跑完这条线：跑不完就换更短的变体（不要硬塞）；
- 天数明显富余、且用户说想多体验：优先选能玩到更多节点的长线，不要选比天数短很多的短线；
- 用户点名的必去点在哪个变体里就优先哪个；
- 带老人小孩（海拔承受低）时避开最高海拔过高的变体；
- 节奏慢 / 天数紧时宁可少走几个点。

只输出 JSON：{{"variant": 变体编号(从1开始), "why": "一句话理由"}}"""

NIGHTS_PROMPT = """你是旅行规划师，给一条环线安排“每个停留点住几晚”（总天数 {days} 天，{people} 人，节奏 {pace}）。
规则：
- 途经点每个都要排到、按给的原顺序，每个至少 1 晚；
- 多出来的天数加在值得多待的点（如 稻城亚丁 2-4 晚、新都桥/丹巴 2 晚），不要堆在最后一点；
- 任何一个点最多 {cap} 晚；所有点的晚数加起来必须正好 = {days}；
- 出发点 {start} / 返程 {end} 不算住宿点，不要写进来。

途经点（含亮点）：
{stops}

只输出 JSON：{{"nights": [{{"name": "雅安", "nights": 1}}, ...]}}（顺序与上面一致，名称照抄）"""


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


def _mids(v):
    """中间节点（去掉首尾：出发地和返程）。"""
    stops = v.get("stops") or []
    return stops[1:-1] if stops and stops[0]["name"] == stops[-1]["name"] else stops[1:]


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
                mids = [s["name"] for s in _mids(v)]
                top = max([s.get("alt") or 0 for s in (v.get("stops") or [])] or [0])
                rows.append(f"{i}. {v['name']}｜约 {variant_days(v)} 天｜途经：{'→'.join(mids)}｜"
                            f"里程约 {int(sum(v.get('legs_km') or []))} 公里｜最高海拔约 {int(top)} 米")
            rng = brief.get("days_range")
            range_hint = f"用户给的是 {rng} 天范围，按上限 {days} 天算" if rng else "用户给的是固定天数"
            prompt = VARIANT_PROMPT.format(text=text[:300], days=days, range_hint=range_hint,
                                           people=brief.get("people") or 2, pace=brief.get("pace") or "normal",
                                           interests=brief.get("interests") or [], must_see=brief.get("must_see") or "无",
                                           alt_hint=_alt_crowd(text), rows="\n".join(rows))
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


def allocate_nights(brief, variant):
    """给变体的中间节点分配“住几晚” → [晚数...]（与中间节点一一对应）。

    仅当 days >= 节点数 时用（天数少时走“一天串多点”）；先让模型按亮点/节奏分，
    不合法（少点/乱序/总和不对/超上限）或没 Key 时用规则分散兜底（不把剩余天数全堆给最后一站）。
    """
    mids = _mids(variant)
    days = int(brief.get("days") or 0)
    n = len(mids)
    if n == 0 or days < n:
        return None
    cap = max(4 if brief.get("pace") == "slow" else 3, -(-days // n))      # 每站上限；天数/站数 超 3 时自动抬高
    if config.DEEPSEEK_KEY:
        try:
            lines = [f"{i + 1}. {s['name']}｜亮点 {s.get('highlight') or '-'}｜海拔 {int(s.get('alt') or 0)} 米"
                     for i, s in enumerate(mids)]
            prompt = NIGHTS_PROMPT.format(days=days, people=brief.get("people") or 2, pace=brief.get("pace") or "normal",
                                          cap=cap, start=(variant.get("stops") or [{}])[0].get("name") or "",
                                          end=(variant.get("stops") or [{}])[-1].get("name") or "",
                                          stops="\n".join(lines))
            raw = deepseek(prompt, max_tokens=500, json_mode=True)
            i, j = raw.find("{"), raw.rfind("}")
            arr = json.loads(raw[i:j + 1]).get("nights") or []
            if len(arr) == n:
                out = []
                for k, item in enumerate(arr):
                    name = str(item.get("name") or "").strip()
                    try:
                        val = int(item.get("nights"))
                    except Exception:
                        val = 0
                    if name and name != mids[k]["name"]:            # 名称/顺序必须和给定的一致
                        raise ValueError("night name mismatch")
                    if not (1 <= val <= cap):
                        raise ValueError("nights out of range")
                    out.append(val)
                if sum(out) == days:
                    return out
        except Exception:
            pass
    # 规则兜底：每站先 1 晚，剩余按“亮点字数多（内容更丰富）优先”轮流加，上限 cap
    alloc = [1] * n
    extra = days - n
    order = sorted(range(n), key=lambda i: -len(mids[i].get("highlight") or ""))
    while extra > 0:
        moved = False
        for i in order:
            if extra <= 0:
                break
            if alloc[i] < cap:
                alloc[i] += 1
                extra -= 1
                moved = True
        if not moved:
            break
    return alloc


def build_region_plan(brief, variant=None):
    """按天出环线骨架：天数 >= 节点数 → 每个节点按分配的晚数展开；否则一天串多点。

    返回 (plan, by_pid, route_info)；route_info 带 route_name / total_km / variant_days /
    start（出发地）/ nights（每个点住几晚）。
    """
    route = ROUTES[brief["destination"]]
    days = int(brief["days"])
    v = variant or min(route["variants"], key=lambda x: abs(variant_days(x) - days))
    stops, legs_km = v["stops"], v["legs_km"]
    mids = _mids(v)
    alloc = allocate_nights(brief, v)
    if alloc:                                             # 天数 >= 节点数：每站展开成 n 天，不重复堆最后一站
        chunks = [[mids[i]] for i in range(len(mids)) for _ in range(alloc[i])]
    else:                                                 # 天数少：节点按顺序均分到 days 天（一天串多点）
        k, rem = len(mids) // days, len(mids) % days
        chunks, p = [], 0
        for di in range(days):
            sz = k + (1 if di < rem else 0)
            chunks.append(mids[p:p + max(1, sz)])
            p += max(1, sz)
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
            "variant_days": variant_days(v), "start": stops[0]["name"], "end": stops[-1]["name"],
            "nights": [(mids[i]["name"], alloc[i]) for i in range(len(mids))] if alloc else []}
    return {"days": plan_days}, by_pid, info


def region_budget(brief, plan, by_pid):
    """环线预算：门票（同一景点只算一次，多住几晚不重复收）+ 餐饮 + 住宿（含 10% 预留），超预算自动降档。"""
    people, days = brief["people"], brief["days"]
    seen, ticket = set(), 0
    for d in plan.get("days") or []:
        for s in d.get("stops") or []:
            p = by_pid.get(s.get("pid")) or {}
            if p.get("name") and p["name"] not in seen:
                seen.add(p["name"])
                ticket += p.get("ticket") or 0
    ticket = round(ticket * people)

    def cost_of(tier):
        """某档位下的小计与分项（用户给的真实单价优先）。"""
        food, room = RATES[tier]
        food = brief.get("meal_price") or food
        room = brief.get("room_price") or room
        detail = {"门票": ticket, "餐饮": food * people * days, "住宿": room * days}
        return sum(detail.values()), detail

    def note(tier, nxt):
        """超预算降档时记一句。"""
        return f"{tier}→{nxt}（超预算降档）"

    res = solve_budget(brief, cost_of, note)
    food, room = RATES[res["tier"]]
    res["basis"] = {
        "餐饮": (f"按你给的 {brief['meal_price']} 元/人/天" if brief.get("meal_price")
                 else f"按{res['tier']}档估算 {food} 元/人/天"),
        "住宿": (f"按你给的 {brief['room_price']} 元/间/晚" if brief.get("room_price")
                 else f"按{res['tier']}档估算 {room} 元/间/晚"),
        "门票": "按线路节点门票价，同一景点多日停留只算一次",
    }
    return res
