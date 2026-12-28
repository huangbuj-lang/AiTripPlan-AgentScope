"""天气业务：城市名 → 和风 location_id → 逐日预报。"""
import gzip
import json
import time
import urllib.parse
import urllib.request

from app.core import config
from ..models import forecast_path


def _get(path, params, timeout=12, tries=2):
    """调一次和风接口 → JSON；网络抖动重试 1 次，最终失败抛异常（由上层兜底）。"""
    url = f"https://{config.QWEATHER_HOST}{path}?{urllib.parse.urlencode(params)}"
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"X-QW-Api-Key": config.QWEATHER_KEY})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            if raw[:2] == b"\x1f\x8b":                  # 和风会回 gzip，手动解压
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(0.5)
    raise last


def lookup_city(name):
    """城市名 → (location_id, 标准名)；查不到返回 None。"""
    data = _get("/geo/v2/city/lookup", {"location": name})
    loc = (data.get("location") or [None])[0]
    if not loc:
        return None
    return loc.get("id"), loc.get("name") or name


def forecast(city, days=3):
    """查城市未来 N 天预报 → {"city":str,"days":[{date,temp,day,night,wind,humidity,precip}]}；查不到返回 None。"""
    hit = lookup_city(city)
    if not hit:
        return None
    path, _n = forecast_path(days)
    data = _get(path, {"location": hit[0]})
    out = []
    for x in data.get("daily") or []:
        out.append({"date": x.get("fxDate") or "", "temp": f"{x.get('tempMin','?')}~{x.get('tempMax','?')}℃",
                    "day": x.get("textDay") or "", "night": x.get("textNight") or "",
                    "wind": f"{x.get('windDirDay','')}{x.get('windScaleDay','')}级",
                    "humidity": str(x.get("humidity") or ""), "precip": str(x.get("precip") or "")})
    return {"city": hit[1], "days": out}


def brief_text(city, days=3):
    """把预报拼成一段紧凑文字（给 LLM 当工具结果，省 token）。"""
    w = forecast(city, days)
    if not w:
        return f"没查到「{city}」的天气（城市名可能不对）"
    lines = [f"{w['city']} 未来{len(w['days'])}天天气："]
    for d in w["days"]:
        lines.append(f"- {d['date']} {d['day']}转{d['night']} {d['temp']} {d['wind']} 湿度{d['humidity']}%")
    return "\n".join(lines)
