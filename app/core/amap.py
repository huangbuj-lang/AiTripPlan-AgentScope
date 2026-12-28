"""高德 Web 服务客户端（公共类）：POI 2.0 搜索 + 驾车路线（只做 HTTP 与字段归一化）。"""
import json
import urllib.parse
import urllib.request

from app.core import config

POI_URL = "https://restapi.amap.com/v5/place/text"
DRIVE_URL = "https://restapi.amap.com/v3/direction/driving"


def _get(url, params, timeout=10):
    """GET 高德接口 → JSON；status!=1 抛 RuntimeError。"""
    q = urllib.parse.urlencode({**params, "key": config.AMAP_KEY})
    with urllib.request.urlopen(f"{url}?{q}", timeout=timeout) as r:
        data = json.loads(r.read().decode())
    if str(data.get("status")) != "1":
        raise RuntimeError(f"高德返回错误：{data.get('info')}")
    return data


def search_poi(city, keyword, limit=25):
    """按城市+关键词搜 POI（v5，business 字段带评分/人均/营业时间）。

    返回 [{name,lng,lat,area,type,rating,cost,open_today,open_week}]。
    """
    data = _get(POI_URL, {"keywords": keyword, "region": city, "city_limit": "true",
                          "show_fields": "business", "page_size": min(25, limit), "page_num": 1})
    out = []
    city_key = str(city or "").replace("市", "")
    for p in data.get("pois") or []:
        loc = (p.get("location") or "").split(",")
        if len(loc) != 2:
            continue
        cn = str(p.get("cityname") or "").replace("市", "")
        if city_key and cn and cn != city_key:
            continue                      # 跨市误命中过滤（如搜"南京 中山陵"混进中山市）
        biz = p.get("business") or {}
        out.append({
            "name": p.get("name") or "", "lng": float(loc[0]), "lat": float(loc[1]),
            "area": p.get("adname") or "", "type": p.get("type") or "",
            "rating": (float(biz["rating"]) if biz.get("rating") not in (None, "", "[]") else None),
            "cost": float(biz.get("cost") or 0),
            "open_today": biz.get("opentime_today") or "", "open_week": biz.get("opentime_week") or "",
        })
    return out


def driving(a, b):
    """驾车路线：a,b 为 {lng,lat} → (公里, 分钟)；失败抛异常（调用方降级估算）。"""
    data = _get(DRIVE_URL, {"origin": f"{a['lng']},{a['lat']}",
                            "destination": f"{b['lng']},{b['lat']}", "strategy": 0})
    path = data["route"]["paths"][0]
    return round(float(path["distance"]) / 1000, 1), max(1, round(float(path["duration"]) / 60))


DISTRICT_URL = "https://restapi.amap.com/v3/config/district"


def district(keywords, subdistrict=0):
    """行政区划查询：keywords='中国' + subdistrict=1 → 各省；keywords='四川省' → 各市；keywords='成都' → 城市本身。

    返回 [{"name","adcode","center":"lng,lat","level","districts":[...]}]（最多两层，够用就行）。
    """
    data = _get(DISTRICT_URL, {"keywords": keywords, "subdistrict": str(subdistrict), "extensions": "base"})
    return [{"name": d.get("name") or "", "adcode": d.get("adcode") or "", "center": d.get("center") or "",
             "level": d.get("level") or "",
             "districts": [{"name": x.get("name") or "", "adcode": x.get("adcode") or "", "center": x.get("center") or "",
                            "level": x.get("level") or ""} for x in (d.get("districts") or [])]}
            for d in (data.get("districts") or [])]
