"""混合选城：程序备候选+数据维度 → LLM 定城市与每城天数 → 程序校验硬约束 → 失败回落程序打分。

为什么这样分工：
- 程序：算数据（距离/气候/海拔/内容命中/建议停留天数），这些必须可查证、可复现；
- LLM：在数据之上做取舍（去几座城、每城待几天），能听人话（“只看自然风景/带老人/节奏慢”）；
- 程序再校验：总天数、城数上限、必去城市必须进、海拔超阈值的城市不能选；不合法就回落程序排序。
"""
import json
import re

from app.core import config
from app.core.llm import deepseek
from ..models import ALTITUDE_HIGH_M, ALTITUDE_SAFE_M
from . import climate, geo, poi, rank

MAX_CITY_COUNT = 5        # 硬上限（保险丝，不是按天数规则；实测 5 城约 20~35 秒）

SELECT_PROMPT = """你是旅行规划师。根据下面程序算好的城市数据，决定去哪些城市、每座城待几天。

用户原话：「{text}」
需求：总天数 {days} 天 / {people} 人 / 节奏 {pace} / 兴趣 {interests} / 必须去的城市 {named} / 人群 {crowd}
出发城市：{anchor}（必须保留，算在总城数里）

候选城市（程序用真实数据算的）：
{table}

硬约束：
- 所有城市天数加起来必须正好 {days} 天；每城至少 1 天；连同出发城市最多 {max_n} 座城。
- 必须去的城市 {named} 必须入选。
- 标了「海拔偏高」的城市不适合这个人群，不要选。
- 只能从候选城市里选（必须去的城市除外）。
- 选几座城、每城几天由你根据上面的数据判断：景点多且分散、转场远的城市多待；天数紧就少去一座城。

只输出 JSON，不要解释：
{{"cities":[{{"name":"城市","days":2,"why":"一句话理由"}}],"skipped":[{{"name":"城市","why":"一句话"}}],"summary":"整体取舍一句话"}}"""


def _b(name):
    """城市名去「市」字（统一 成都/成都市 两种写法，避免候选表里重复/对不上）。"""
    return str(name or "").strip().removesuffix("市")


def _hits_total(c):
    """内容命中总数（高德关键词检索到的相关景点数之和）。"""
    return sum((c.get("hits") or {}).values())


def est_days(c):
    """估算这座城市值得待几天（1~3）：内容命中越多待越久，只是给 LLM 的参考值。"""
    h = _hits_total(c)
    return 1 + (1 if h >= 6 else 0) + (1 if h >= 14 else 0)


def collect_candidates(anchor, days, start_date, interests, keywords, alt_safe, alt_high):
    """候选城市：出发城市 + 周边打分城市（最多 6 个），各自带数据维度（气候/海拔/命中/建议天数）。"""
    res = rank.expand(anchor, days, start_date or "", "", interests or [], keywords or [], 6,
                      alt_safe=alt_safe, alt_high=alt_high)
    info = geo.anchor(anchor) or {"city": anchor, "province": "", "lng": 0, "lat": 0}
    rows = [{"city": _b(info.get("city") or anchor), "province": info.get("province") or "",
             "km": 0, "score": 99.0, "lng": info.get("lng"), "lat": info.get("lat"), "altitude": None,
             "temp": None, "precip_mm": None, "sunshine_h": None, "hits": {}, "reason": "出发城市"}]
    for r in (res.get("picked") or []) + (res.get("others") or []):
        rows.append({"city": _b(r["city"]), "province": r.get("province") or "", "km": r.get("km") or 0,
                     "score": r.get("score") or 0, "lng": r.get("lng"), "lat": r.get("lat"),
                     "altitude": r.get("altitude"), "temp": r.get("temp"), "precip_mm": r.get("precip_mm"),
                     "sunshine_h": r.get("sunshine_h"), "hits": r.get("hits") or {}, "reason": r.get("reason") or ""})
    return rows, res


def named_cities(text, anchor):
    """从原话里找用户点名的其他城市（如「还要去重庆、西安」）→ [{city, province, lng, lat, km}]。

    做法：按标点/连接词切句，取 2~4 字的片段去高德行政区划查；查得到且不是出发地才算点名。最多查 6 个片段（省高德额度）。
    """
    out, seen, tries = [], {anchor}, 0
    for tok in re.split(r"[、,，;；和与及\s]+|还要去|再去|然后去|想去|要去|加上|顺便去", str(text or "")):
        tok = tok.strip().strip("。.!！?？")
        tok = re.sub(r"(玩|逛|游|待|住|旅游|看看|出差|办事)+$", "", tok)   # 「西安玩」「昆明玩」→「西安」「昆明」
        if not (2 <= len(tok) <= 4) or tok in seen or tok in ("周边", "几个省", "附近", "周边省", "周边城市"):
            continue
        if tries >= 6:
            break
        tries += 1
        try:
            info = geo.anchor(tok)
        except Exception:
            info = None
        if not info or not info.get("lng") or _b(info["city"]) in seen:
            continue
        if _b(info["city"]) != _b(tok):                                  # 防模糊匹配（如「西安」匹配到西安区）
            continue
        seen.add(_b(info["city"]))
        out.append({"city": _b(info["city"]), "province": info.get("province") or "",
                    "lng": info["lng"], "lat": info["lat"]})
    return out


def _add_named(rows, named, anchor, days, start_date, interests, keywords):
    """把点名城市补进候选表：没数据就现查（气候/海拔/关键词命中），查不到给中性分。"""
    have = {r["city"] for r in rows}
    a = next((r for r in rows if r["city"] == anchor), rows[0])
    for n in named:
        if n["city"] in have:
            continue
        try:
            km = round(geo.distance_km((a["lng"], a["lat"]), (n["lng"], n["lat"])), 0)
        except Exception:
            km = 0
        stats = alt = hits = None
        try:
            stats = climate.climate_stats(n["lng"], n["lat"], days, start_date or "")
            alt = climate.altitude(n["lng"], n["lat"])
            kws = rank._keywords(interests or [], keywords or [])
            hits = {k: poi.keyword_hits(n["city"], k) for k in kws} if kws else {}
        except Exception:
            pass
        rows.append({"city": _b(n["city"]), "province": n.get("province") or "", "km": km, "score": 80.0,
                     "lng": n["lng"], "lat": n["lat"], "altitude": alt, "temp": (stats or {}).get("temp"),
                     "precip_mm": (stats or {}).get("precip"), "sunshine_h": (stats or {}).get("sunshine"),
                     "hits": hits or {}, "reason": "用户点名必去", "named": True})


def _table(rows, alt_safe, alt_high):
    """候选城市表（给 LLM 看的纯文本行）。"""
    lines = []
    for r in rows:
        bits = [f"{r['city']}（{r.get('province') or '出发地'}）", f"距出发点 {round(r.get('km') or 0)} 公里",
                f"综合分 {r.get('score')}"]
        if r.get("temp") is not None:
            bits.append(f"均温 {r['temp']}℃/降水 {r.get('precip_mm')}mm/天/日照 {r.get('sunshine_h')}h")
        if r.get("altitude"):
            bits.append(f"海拔 {int(r['altitude'])} 米")
            if float(r["altitude"]) > alt_safe:
                bits.append("海拔偏高")
        ht = _hits_total(r)
        if r.get("hits"):
            bits.append("内容命中 " + "/".join(f"{k}{v}" for k, v in (r["hits"] or {}).items()))
        bits.append(f"建议停留 {est_days(r)} 天")
        if r.get("named"):
            bits.append("用户点名必去")
        lines.append("- " + "｜".join(bits))
    return "\n".join(lines)


def _normalize_days(picked, total_days):
    """把 LLM 给的天数校成正好 total_days：每城至少 1 天，剩余按它原本的比例用最大余数法补。"""
    n = len(picked)
    if n == 0:
        return []
    if total_days <= n:
        return [1] * n
    base = [max(1, int(x.get("days") or 1)) for x in picked]
    if sum(base) == total_days:
        return base
    floor = [1] * n
    rem = total_days - n
    w = [float(b) for b in base]
    tot = sum(w) or float(n)
    raw = [rem * x / tot for x in w]
    extra = [int(x) for x in raw]
    left = rem - sum(extra)
    for i in sorted(range(n), key=lambda i: raw[i] - extra[i], reverse=True)[:left]:
        extra[i] += 1
    return [floor[i] + extra[i] for i in range(n)]


def choose_cities(brief, anchor, days, start_date, alt_safe, alt_high):
    """主入口 → {cities:[{city,...,days,why}], skipped, summary, source, candidates, scope}。

    source = llm（模型按数据选）/ program（兜底：程序按综合分取前 3 城）/ program_fallback_why（模型输出不合法时记原因）。
    """
    text = str(brief.get("text") or "")
    rows, res = collect_candidates(anchor, days, start_date, brief.get("interests") or [],
                                   brief.get("keywords") or [], alt_safe, alt_high)
    if len(rows) <= 1:
        return {"cities": [], "skipped": [], "summary": "", "source": "empty", "candidates": rows, "scope": res}
    anchor = _b(anchor)
    named = named_cities(text, anchor)
    have_named = {_b(x["city"]) for x in named} | {anchor}
    for m in brief.get("must_see") or []:
        if len(str(m)) > 4 or _b(m) in have_named:
            continue
        try:
            mi = geo.anchor(_b(m))
        except Exception:
            mi = None
        if mi and _b(mi.get("city")) == _b(m) and _b(m) != anchor:      # 只认能精确匹配的“城市”，景点名跳过
            named.append({"city": _b(mi["city"]), "province": mi.get("province") or "", "lng": mi["lng"], "lat": mi["lat"]})
            have_named.add(_b(mi["city"]))
    _add_named(rows, named, anchor, days, start_date, brief.get("interests") or [], brief.get("keywords") or [])
    # 候选表排序：出发地 → 点名 → 其余按综合分；截到 7 行（别把点名挤掉）
    head = [r for r in rows if r["city"] == anchor]
    mid = [r for r in rows if r.get("named") and r["city"] != anchor]
    tail = sorted([r for r in rows if r["city"] != anchor and not r.get("named")], key=lambda x: -float(x.get("score") or 0))
    rows = (head + mid + tail)[:MAX_CITY_COUNT + 2]
    by = {r["city"]: r for r in rows}
    named_names = [n["city"] for n in named if n["city"] in by]

    # —— 模型选城 ——
    if config.DEEPSEEK_KEY:
        try:
            crowd = "带老人/小孩（海拔阈值更低）" if alt_safe <= 2000 else "不限"
            prompt = SELECT_PROMPT.format(
                text=text[:300], days=days, people=brief.get("people") or 2, pace=brief.get("pace") or "normal",
                interests=brief.get("interests") or [], named=named_names or "无", crowd=crowd, anchor=by.get(anchor, rows[0])["city"],
                table=_table(rows, alt_safe, alt_high), max_n=MAX_CITY_COUNT)
            raw = deepseek(prompt, max_tokens=1200, json_mode=True)
            i, j = raw.find("{"), raw.rfind("}")
            out = json.loads(raw[i:j + 1])
            picked = []
            for x in out.get("cities") or []:
                c = by.get(str(x.get("name") or "").strip())
                if c and c["city"] not in {p["city"] for p in picked}:
                    picked.append({**c, "days": int(x.get("days") or 1), "why": str(x.get("why") or "")[:80]})
            names = [p["city"] for p in picked]
            ok = bool(picked) and len(picked) <= MAX_CITY_COUNT
            ok = ok and all(nm in names for nm in named_names)          # 点名城市必须入选
            ok = ok and all(float(p.get("altitude") or 0) <= alt_high for p in picked)   # 超海拔红线不能选
            if ok:
                days_list = _normalize_days(picked, days)
                for p, d in zip(picked, days_list):
                    p["days"] = d
                picked.sort(key=lambda r: 0 if r["city"] == by.get(anchor, rows[0])["city"] else 1)   # 出发地排第一
                skipped = [{"name": str(x.get("name") or ""), "why": str(x.get("why") or "")[:80]}
                           for x in (out.get("skipped") or []) if str(x.get("name") or "")][:6]
                return {"cities": picked, "skipped": skipped, "summary": str(out.get("summary") or "")[:120],
                        "source": "llm", "candidates": rows, "scope": res}
            why = "模型输出的城市/天数不满足硬约束（点名缺失或超上限）"
        except Exception as e:
            why = "模型调失败：" + str(e)[:60]
    else:
        why = "无模型 Key"

    # —— 程序兜底：出发地 + 取综合分最高的前 2 城（点名城市强制保留） ——
    picked = [{**rows[0], "days": None, "why": "出发城市"}]
    have = {rows[0]["city"]}
    for r in mid:                                   # 点名城市
        if r["city"] not in have and len(picked) < MAX_CITY_COUNT:
            picked.append({**r, "days": None, "why": "用户点名必去"})
            have.add(r["city"])
    for r in tail:                                  # 剩余按综合分补到 3 城
        if len(picked) >= 3:
            break
        if r["city"] not in have:
            picked.append({**r, "days": None, "why": "程序按综合分兜底入选"})
            have.add(r["city"])
    return {"cities": picked[:MAX_CITY_COUNT], "skipped": [], "summary": why, "source": "program",
            "candidates": rows, "scope": res}
