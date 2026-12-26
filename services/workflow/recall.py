"""候选召回：高德并行搜索 + 7 天文件缓存 + 示例降级。"""
import hashlib, json, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from shared import config
from .models import INTEREST_WORDS
from .sample_data import SAMPLE

def _amap_search(city, keyword):
    q = urllib.parse.urlencode({"key":config.AMAP_KEY, "keywords":keyword, "city":city,
                                "citylimit":"true", "offset":25, "page":1, "extensions":"all"})
    req = urllib.request.Request(f"https://restapi.amap.com/v3/place/text?{q}")
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode())
    out = []
    for p in data.get("pois", []):
        try:
            lng, lat = [float(x) for x in p["location"].split(",")]
        except Exception:
            continue
        typ = p.get("type", "")
        tags = [t for t, ws in INTEREST_WORDS.items() if any(w in typ + p["name"] for w in ws)] or ["自然"]
        biz = p.get("biz_ext") or {}
        out.append(dict(name=p["name"], tags=tags, popularity=6.0,
                        rating=float(biz.get("rating") or 4.3),
                        ticket=float(biz.get("cost") or 0), hours=2.5, intensity=1,
                        lng=lng, lat=lat, area=p.get("adname", ""), source="amap"))
    return out

def _prune_cache(days=7):
    """清掉过期缓存文件（按 mtime），避免缓存目录只增不减。"""
    cutoff = time.time() - days * 86400
    for f in config.CACHE_DIR.glob("*.json"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def recall(brief, log):
    city = brief["destination"]
    # 关键词先算出来再定缓存键：带"自然"会多查湿地/森林公园，不同兴趣不该共用一份缓存
    keywords = ["景点", "公园", "博物馆", "古街"]
    if "自然" in brief["interests"]:
        keywords += ["湿地公园", "森林公园"]
    cache_key = city + "|" + ",".join(keywords)
    cache_file = config.CACHE_DIR / (hashlib.md5(cache_key.encode()).hexdigest() + ".json")
    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < 7 * 86400:
        log("recall", cache="hit")
        return json.loads(cache_file.read_text()), "cache"
    if config.AMAP_KEY:
        try:
            with ThreadPoolExecutor(max_workers=3) as ex:
                results = list(ex.map(lambda k: _amap_search(city, k), keywords))
            seen, pois = set(), []
            for r in results:
                for p in r:
                    if p["name"] not in seen:
                        seen.add(p["name"]); pois.append(p)
            if pois:
                try:
                    cache_file.write_text(json.dumps(pois, ensure_ascii=False))
                    _prune_cache()
                except OSError:
                    pass
                log("recall", source="amap", calls=len(keywords), pois=len(pois))
                return pois, "amap"
        except Exception as e:
            log("recall", source="amap_failed", error=str(e)[:120])
    log("recall", source="sample", pois=len(SAMPLE.get(city, [])))
    return SAMPLE.get(city, []), "sample"

