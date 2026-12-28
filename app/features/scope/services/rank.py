"""范围业务：候选城市打分 + 理由（可达性/当季气候/内容匹配/海拔风险）。"""
from concurrent.futures import ThreadPoolExecutor

from ..models import (ALTITUDE_HIGH_M, ALTITUDE_SAFE_M, CITY_RADIUS_KM, INTEREST_KEYWORDS, TEMP_IDEAL, WEIGHTS)
from . import climate, geo, poi


def _clamp(v, lo=0.0, hi=1.0):
    """截断到 [lo, hi]。"""
    return max(lo, min(hi, v))


def _keywords(interests, keywords):
    """兴趣 → 高德检索词（每个兴趣取第一个词），再加用户点名关键词；去重后最多 3 个（控 QPS）。"""
    kws = []
    for it in interests or []:
        for kw in INTEREST_KEYWORDS.get(it, [])[:1]:
            kws.append(kw)
    kws += [k for k in (keywords or []) if k]
    out = []
    for k in kws:
        if k not in out:
            out.append(k)
    return out[:3]


def score_city(c, stats, alt, hits, max_hits, rain=None, alt_safe=ALTITUDE_SAFE_M, alt_high=ALTITUDE_HIGH_M):
    """算四个分项与总分 → (总分, 各分项 dict)；有近期预报时按雨天比例扣气候分；alt_safe/high 可按人群收紧。"""
    access = _clamp(1 - c["km"] / CITY_RADIUS_KM)
    if stats:
        t = stats["temp"]
        t_score = 1.0 if TEMP_IDEAL[0] <= t <= TEMP_IDEAL[1] else _clamp(1 - _dist(t) * 0.06)
        p_score = _clamp(1 - stats["precip"] / 6.0)
        s_score = _clamp(stats["sunshine"] / 6.0)
        climate_score = 0.4 * t_score + 0.3 * p_score + 0.3 * s_score
        if rain and rain.get("days"):
            rainy = rain["rain_days"] / rain["days"]
            if rainy >= 0.4:                      # 未来同期四成以上日子明显下雨 → 扣 25%
                climate_score *= 0.75
    else:
        climate_score = 0.5                      # 拿不到气候数据：给中性分并会在理由里写“缺数据”
    content = (sum(hits.values()) / max_hits) if max_hits else 0.5
    if alt is None:
        alt_score = 0.7
    elif alt <= alt_safe:
        alt_score = 1.0
    else:
        alt_score = _clamp(1 - (alt - alt_safe) / max(1.0, alt_high - alt_safe))
    total = 100 * (WEIGHTS["access"] * access + WEIGHTS["climate"] * climate_score +
                   WEIGHTS["content"] * _clamp(content) + WEIGHTS["altitude"] * alt_score)
    return round(total, 1), {"access": round(access * 100, 1), "climate": round(climate_score * 100, 1),
                             "content": round(_clamp(content) * 100, 1), "altitude": round(alt_score * 100, 1)}


def _dist(t):
    """温度偏离舒适区间的度数。"""
    if t < TEMP_IDEAL[0]:
        return TEMP_IDEAL[0] - t
    if t > TEMP_IDEAL[1]:
        return t - TEMP_IDEAL[1]
    return 0.0


def _reason(c, stats, alt, hits, parts, rank, total, picked):
    """一句话理由：数据 + 排名 + 为什么选/为什么没选。"""
    bits = [f"离{c['anchor']}{c['km']}公里"]
    if stats:
        bits.append(f"往年同期均温{stats['temp']}℃、降水{stats['precip']}mm/天、日照{stats['sunshine']}h/天")
    if alt is not None:
        bits.append(f"海拔{int(alt)}米")
    if hits:
        bits.append("；".join(f"「{k}」{v}处" for k, v in hits.items()))
    head = "推荐：" if picked else f"未选（排第{rank}）："
    tail = "" if picked else f" 低于入选城市（内容{parts['content']}分/气候{parts['climate']}分）"
    return head + "；".join(bits) + tail


def expand(anchor, days=7, start_date="", end_date="", interests=None, keywords=None, hop=2,
           alt_safe=ALTITUDE_SAFE_M, alt_high=ALTITUDE_HIGH_M):
    """范围展开主入口：锚点 → 周边省 → 周边城市（≤6）→ 取气候/海拔/关键词 → 打分 → 推荐 hop 个省。

    alt_safe/alt_high：人群不同可收紧（带老人/小孩时 alt_safe=2000、alt_high=2800）。返回 dict（与 ScopeOut 同构）。
    """
    interests, keywords = list(interests or []), list(keywords or [])
    info = geo.anchor(anchor)
    if not info:
        return {"anchor": anchor, "window": "", "picked": [], "others": [], "note": f"没查到锚点城市「{anchor}」"}
    cands = geo.nearby_cities(info)[:6]
    if not cands:
        return {"anchor": info["city"], "window": "", "picked": [], "others": [], "note": "周边 550 公里内没找到候选城市"}
    kws = _keywords(interests, keywords)
    with ThreadPoolExecutor(max_workers=4) as ex:
        stats_list = list(ex.map(lambda c: climate.climate_stats(c["lng"], c["lat"], days, start_date), cands))
        alt_list = list(ex.map(lambda c: climate.altitude(c["lng"], c["lat"]), cands))
        rain_list = list(ex.map(lambda c: climate.forecast_rain(c["lng"], c["lat"], days, start_date), cands))
    hits_list = []
    for c in cands:
        hits_list.append({k: poi.keyword_hits(c["city"], k) for k in kws} if kws else {})
    max_hits = max([sum(h.values()) for h in hits_list] or [0])
    rows = []
    for c, st, alt, hits in zip(cands, stats_list, alt_list, hits_list):
        rows.append({**c, "anchor": info["city"], "stats": st, "alt": alt, "hits": hits})
    scored = []
    for r, rain in zip(rows, rain_list):
        total, parts = score_city(r, r["stats"], r["alt"], r["hits"], max_hits, rain=rain,
                                  alt_safe=alt_safe, alt_high=alt_high)
        scored.append({**r, "score": total, "parts": parts})
    scored.sort(key=lambda x: -x["score"])
    picked, used_prov, others = [], set(), []
    for i, r in enumerate(scored, 1):
        prov = r["province"]
        if len(picked) < int(hop) and prov not in used_prov:
            used_prov.add(prov)
            picked.append(r)
        else:
            others.append(r)
    for arr, flag in ((picked, True), (others, False)):
        for i, r in enumerate(arr, 1):
            st = r["stats"] or {}
            r["reason"] = _reason(r, r["stats"], r["alt"], r["hits"], r["parts"], i, r["score"], flag)

    def to_out(r):
        st = r["stats"] or {}
        return {"city": r["city"], "province": r["province"], "km": r["km"], "score": r["score"],
                "lng": r.get("lng"), "lat": r.get("lat"),
                "temp": st.get("temp"), "precip_mm": st.get("precip"), "sunshine_h": st.get("sunshine"),
                "altitude": r["alt"], "hits": r["hits"], "reason": r["reason"]}

    window = (stats_list[0] or {}).get("window", "")
    note = f"数据：Open-Meteo 过去5年同期气候 + 高德行政区划/关键词检索（{len(cands)} 个候选城市，评分权重 可达{WEIGHTS['access']} 气候{WEIGHTS['climate']} 内容{WEIGHTS['content']} 海拔{WEIGHTS['altitude']}）"
    return {"anchor": info["city"], "window": window, "picked": [to_out(r) for r in picked],
            "others": [to_out(r) for r in others],
            "note": note + "；关键词命中=高德搜到的相关景点数（单页上限25，属于“有没有这类内容”的代理指标，不等于官方确认）"}
