"""候选池（节点子模块）：高德 POI 2.0 召回 + 7 天缓存 + 必去点消歧 + 真实/估算车程。"""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

from app.core import amap, config
from app.core.ttl_cache import TTLCache
from ...models import INTEREST_WORDS, SAMPLE
from .. import rules
from ..rules import estimate_leg

# =====================================================================
# 2) 候选池：高德 POI 2.0（缓存 7 天）+ 必去点消歧 + 真实/估算车程
# =====================================================================
_ROUTE_CACHE = TTLCache(max_size=2000)          # key -> (km, minutes) / None 负缓存
_BAD_WORDS = ("餐厅", "酒店", "饭店", "宾馆", "超市", "停车场", "商店", "客栈", "民宿", "售票",
              "游客中心", "入口", "出口", "剧场", "厕所", "活动场", "码头")


def _tags(poi):
    """按 name+type 归 8 个粗标签；认不出给 自然。"""
    text = f"{poi.get('name') or ''} {poi.get('type') or ''}"
    return [t for t, ws in INTEREST_WORDS.items() if any(w in text for w in ws)] or ["自然"]


def _norm(p, source):
    """统一 POI 结构（示例数据与高德数据同构）。"""
    return {"name": p.get("name") or "", "lng": p["lng"], "lat": p["lat"],
            "area": p.get("area") or "", "type": p.get("type") or "",
            "rating": (float(p["rating"]) if p.get("rating") not in (None, "") else None),
            "cost": float(p.get("cost") or 0),
            "open_today": p.get("open_today") or "", "open_week": p.get("open_week") or "",
            "ticket": float(p.get("ticket") or 0), "hours": float(p.get("hours") or 2),
            "intensity": int(p.get("intensity") or 1), "popularity": float(p.get("popularity") or 6.0),
            "tags": p.get("tags") or _tags(p), "source": source}


def _cache_file(city, keywords):
    """召回缓存文件（城市+关键词决定，不同兴趣不共用；v2=已按城市过滤掉高德跨市误命中）。"""
    key = "v2|" + city + "|" + ",".join(keywords)
    return config.CACHE_DIR / (hashlib.md5(key.encode()).hexdigest() + ".json")


def _search_retry(city, keyword, tries=3):
    """单个关键词搜高德，QPS 超限/抖动时退避重试（最多 3 次），全失败返回 []。"""
    for attempt in range(tries):
        try:
            return amap.search_poi(city, keyword)
        except Exception:
            time.sleep(0.4 * (attempt + 1))
    return []


def _same_city(p, city):
    """缓存/高德结果的归属校验：area 是"XX市"且不是目标城市就丢掉（防串市，如南京请求混入中山市）。"""
    a = str(p.get("area") or "")
    c = str(city or "").replace("市", "")
    return not (a.endswith("市") and a[:-1] != c)


def recall_pois(brief):
    """召回候选景点：4~6 个关键词并发（限 2 并发防 QPS 超限）搜高德，缓存 7 天；无 Key/失败用示例数据。"""
    city = brief["destination"]
    keywords = ["景点", "风景名胜", "公园", "博物馆", "古街"]
    if "自然" in (brief.get("interests") or []):
        keywords += ["湿地公园", "森林公园"]
    f = _cache_file(city, keywords)
    if f.exists() and time.time() - f.stat().st_mtime < 7 * 86400:
        cached = [p for p in json.loads(f.read_text(encoding="utf-8")) if _same_city(p, city)]
        if cached:
            return cached, "cache"
    if config.AMAP_KEY:
        with ThreadPoolExecutor(max_workers=2) as ex:
            results = list(ex.map(lambda k: _search_retry(city, k), keywords))
        seen, out = set(), []
        for r in results:
            for p in r:
                if p["name"] in seen or not _same_city(p, city):
                    continue
                seen.add(p["name"])
                out.append(_norm(p, "amap"))
        if out:
            try:
                f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            return out, "amap"
    return [_norm(p, "sample") for p in SAMPLE.get(city, [])], "sample"


def _pick_must_see(res, name):
    """按字面重合度挑最像景点的 POI（排除餐厅/游客中心等子设施）。"""
    chars = set(name)

    def score(r):
        n = r["name"]
        return (len(chars & set(n)) / max(1, len(chars)), name in n, -abs(len(n) - len(name)), r.get("rating") or 0)

    cand = [r for r in res if not any(w in r["name"] for w in _BAD_WORDS)]
    if not cand:
        return None
    best = max(cand, key=score)
    return best if score(best)[0] >= 0.6 else None


def _score(poi, brief):
    """候选排序分（只用于裁剪候选池，不决定最终行程）；评分缺失用中性分 3.8（只参与排序，不当真实评分展示）。"""
    s = (poi.get("rating") if poi.get("rating") is not None else 3.8) * 2 + 6 * len(set(poi["tags"]) & set(brief.get("interests") or []))
    s -= 14 * len(set(poi["tags"]) & set(brief.get("avoid") or []))
    typ = poi.get("type") or ""
    if "风景名胜" in typ:
        s += 3.0                                  # 景区/风景名胜优先
    if "博物馆" in typ:
        s += 2.0
    if "公园广场" in typ and "风景名胜" not in typ:
        s -= 2.5                                  # 纯城市公园/广场 降权（容易凑数）
    if "步行街" in typ or "商业街" in typ:
        s += 1.5
    nm = poi.get("name") or ""
    if nm.endswith(("公园", "广场")) and "景区" not in nm:
        s -= 4.0                                  # 名字就是“某某公园/广场”的普通绿地降权
    pref = brief.get("popularity_pref")
    if pref in ("hot", "cold"):                  # 热度 popularity 默认 6 为中线：hot 加分 / cold 减分
        pop = float(poi.get("popularity") or 6.0) - 6.0
        s += (2 if pref == "hot" else -2) * pop
    return round(s, 2)


def build_pool(brief):
    """候选池：(pois, by_pid, 来源)。必去点补查并挂 must_keys，按分裁剪到 30 个并编 pid。"""
    pois, src = recall_pois(brief)
    pois = [dict(p) for p in pois]
    for m in brief.get("must_see") or []:
        hit = next((p for p in pois if m in p["name"] or p["name"] in m), None)
        if hit:
            hit.setdefault("must_keys", []).append(m)
            continue
        if config.AMAP_KEY:
            try:
                found = _pick_must_see(amap.search_poi(brief["destination"], m), m)
            except Exception:
                found = None
            if found:
                found = _norm(found, "amap")
                found["must_keys"] = [m]
                pois.append(found)
    uniq, idx = [], {}
    for p in pois:
        old = idx.get(p["name"])
        if old is not None:
            for k in p.get("must_keys") or []:
                old.setdefault("must_keys", []).append(k)
            continue
        idx[p["name"]] = p
        uniq.append(p)
    uniq.sort(key=lambda p: (not p.get("must_keys"), -_score(p, brief)))
    uniq = uniq[:30]
    for i, p in enumerate(uniq, 1):
        p["pid"] = f"p{i:02d}"
    return uniq, {p["pid"]: p for p in uniq}, src


def route_leg(a, b, mode="driving"):
    """真实车程 (km, minutes, source)：驾车且有 Key 走高德；公交/步行按对应时速估算。"""
    mode = mode if mode in ("driving", "transit", "walking") else "driving"
    if mode == "driving" and config.AMAP_KEY:
        key = (round(a["lng"], 4), round(a["lat"], 4), round(b["lng"], 4), round(b["lat"], 4))
        found, val = _ROUTE_CACHE.lookup(key)
        if found:
            if val is not None:
                return val[0], val[1], "amap"
        else:
            for attempt in range(2):
                try:
                    km, minutes = amap.driving(a, b)
                    _ROUTE_CACHE.set(key, (km, minutes), 7 * 86400)
                    return km, minutes, "amap"
                except Exception:
                    time.sleep(0.2 * (attempt + 1))
            _ROUTE_CACHE.set(key, None, 120)
    return round(rules.dist_km(a, b) * 1.35, 1), estimate_leg(a, b, mode), "estimate"


def pool_table(pois):
    """候选池紧凑表：pid|名称|区域|标签|建议分钟|强度|评分|开放时间。"""
    return "\n".join(
        f"{p['pid']}|{p['name']}|{p.get('area') or '-'}|{'/'.join(p.get('tags') or [])}|"
        f"{int((p.get('hours') or 2) * 60)}|{p.get('intensity') or 1}|{p.get('rating') if p.get('rating') is not None else '无评分'}|"
        f"{(p.get('open_week') or '-')[:36]}" for p in pois)


def must_names(brief, by_pid):
    """必去点用户说法 → 池中正式名。"""
    out = []
    for m in brief.get("must_see") or []:
        hit = next((p["name"] for p in by_pid.values() if m in (p.get("must_keys") or [])), None)
        out.append(f"{m}（候选里叫：{hit}）" if hit and m not in hit else m)
    return out


