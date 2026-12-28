"""范围业务：锚点省会 / 周边省 / 周边城市（高德行政区划，缓存 30 天）。"""
import math

from app.core import amap
from .. import repository as repo
from ..models import CITY_RADIUS_KM, PROVINCE_RADIUS_KM


def _point(center):
    """'104.06,30.66' → (lng, lat)；格式不对返回 None。"""
    try:
        lng, lat = center.split(",")
        return float(lng), float(lat)
    except Exception:
        return None


def distance_km(a, b):
    """两点球面直线距离（公里）。a/b = (lng, lat)。"""
    r = 6371.0
    lng1, lat1, lng2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlng = lat2 - lat1, lng2 - lng1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def anchor(name):
    """锚点城市 → {city, province, adcode, lng, lat}；查不到返回 None。

    高德行政区划会返回一堆同名/模糊结果（如「西安」→ 西安区(牡丹江)、西安市(陕西)；「重庆」→ 重庆城区/重庆郊县/重庆市(直辖市)）：
    所以优先取「名字去掉市后全等且 level 是 city/province」的那条，其次才退回第一个 city，最后 d[0]。
    """
    d = amap.district(name, 0)
    if not d:
        return None
    key = str(name or "").strip().removesuffix("市")

    def norm(x):
        return (x.get("name") or "").removesuffix("市")

    hit = (next((x for x in d if norm(x) == key and x["level"] in ("city", "province")), None)
           or next((x for x in d if x["level"] == "city"), None)
           or d[0])
    pt = _point(hit["center"])
    if not pt:
        return None
    provs = provinces()
    prefix = hit["adcode"][:2]
    prov = next((p["name"] for p in provs if p["adcode"][:2] == prefix), "")
    return {"city": hit["name"], "province": prov, "adcode": hit["adcode"], "lng": pt[0], "lat": pt[1]}


def provinces():
    """全国省级列表（缓存 30 天）→ [{name, adcode, center}]。"""
    cached = repo.load("geo_prov", "all", 30)
    if cached:
        return cached
    d = amap.district("中国", 1)
    out = [{"name": p["name"], "adcode": p["adcode"], "center": p["center"]} for p in (d[0]["districts"] if d else [])]
    repo.save("geo_prov", "all", out)
    return out


def province_cities(prov):
    """某省下辖城市（缓存 30 天）→ [{name, adcode, center}]（只留 level=city）。"""
    cached = repo.load("geo_city", prov, 30)
    if cached is not None:
        return cached
    d = amap.district(prov, 1)
    out = [{"name": c["name"], "adcode": c["adcode"], "center": c["center"]} for c in (d[0]["districts"] if d else [])
           if c["level"] == "city"]
    repo.save("geo_city", prov, out)
    return out


def nearby_cities(anchor_info, city_radius=CITY_RADIUS_KM, province_radius=PROVINCE_RADIUS_KM):
    """周边城市：先按“省中心距离 ≤province_radius”挑周边省，再挑“城市中心距离 ≤city_radius”的市。

    返回 [{city, province, km, lng, lat}]，按距离升序。
    """
    a = (anchor_info["lng"], anchor_info["lat"])
    provs = sorted((p for p in provinces() if p["name"] != anchor_info["province"]),
                   key=lambda p: distance_km(a, _point(p["center"]) or a))
    out = []
    for p in provs:
        pc = _point(p["center"])
        if not pc or distance_km(a, pc) > province_radius:
            continue
        for c in province_cities(p["name"]):
            cc = _point(c["center"])
            if not cc:
                continue
            if "城区" in c["name"] or "郊县" in c["name"]:
                continue                                   # 直辖市的“城区/郊县”不是真城市名
            km = distance_km(a, cc)
            if km <= city_radius:
                out.append({"city": c["name"].replace("市", ""), "province": p["name"].replace("省", ""),
                            "km": round(km, 1), "lng": cc[0], "lat": cc[1]})
    out.sort(key=lambda x: x["km"])
    return out
