"""范围业务：当季气候（Open-Meteo 过去 5 年同日历窗口）+ 海拔，缓存 30 天。"""
import json
import urllib.parse
import urllib.request
from datetime import date, timedelta

from .. import repository as repo

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
ELEVATION = "https://api.open-meteo.com/v1/elevation"


def _win(days, start_date=None):
    """目标日期窗口 → (开始, 结束) 日期对象；没给开始就默认两周后。"""
    if start_date:
        s = date.fromisoformat(start_date)
    else:
        today = date.today()
        s = date(today.year, today.month, today.day)
        s = date.fromordinal(s.toordinal() + 14)
    return s, date.fromordinal(s.toordinal() + max(1, int(days)) - 1)


def climate_stats(lng, lat, days, start_date=None, years=5):
    """往年同期（过去 5 年同一日历窗口）统计 → {temp, precip, sunshine, window}；失败返回 None。"""
    key = [round(lng, 2), round(lat, 2), days, start_date]
    cached = repo.load("climate", key, 30)
    if cached:
        return cached
    s, e = _win(days, start_date)
    start = date(s.year - years, 1, 1)
    end = min(date(s.year - 1, 12, 31), date.today() - timedelta(days=1))   # 归档只到昨天
    q = urllib.parse.urlencode({"latitude": round(lat, 3), "longitude": round(lng, 3),
                                "start_date": start.isoformat(), "end_date": end.isoformat(),
                                "daily": "temperature_2m_mean,precipitation_sum,sunshine_duration",
                                "timezone": "Asia/Shanghai"})
    try:
        with urllib.request.urlopen(f"{ARCHIVE}?{q}", timeout=40) as r:
            d = json.loads(r.read().decode())["daily"]
    except Exception:
        return None
    temps, precs, suns = [], [], []
    for t, tm, pr, su in zip(d["time"], d["temperature_2m_mean"], d["precipitation_sum"], d["sunshine_duration"]):
        dd = date.fromisoformat(t)
        if (dd.month, dd.day) >= (s.month, s.day) and (dd.month, dd.day) <= (e.month, e.day):
            if tm is not None:
                temps.append(tm)
            if pr is not None:
                precs.append(pr)
            if su is not None:
                suns.append(su / 3600.0)
    if not temps:
        return None
    out = {"window": f"{s.isoformat()}~{e.isoformat()}", "temp": round(sum(temps) / len(temps), 1),
           "precip": round(sum(precs) / len(precs), 1) if precs else 0.0,
           "sunshine": round(sum(suns) / len(suns), 1) if suns else 0.0}
    repo.save("climate", key, out)
    return out


def altitude(lng, lat):
    """海拔（米）；失败返回 None。"""
    key = [round(lng, 2), round(lat, 2)]
    cached = repo.load("alt", key, 30)
    if cached is not None:
        return cached["alt"]
    try:
        q = urllib.parse.urlencode({"latitude": round(lat, 3), "longitude": round(lng, 3)})
        with urllib.request.urlopen(f"{ELEVATION}?{q}", timeout=20) as r:
            alt = json.loads(r.read().decode())["elevation"][0]
    except Exception:
        return None
    repo.save("alt", key, {"alt": alt})
    return alt


FORECAST = "https://api.open-meteo.com/v1/forecast"


def forecast_rain(lng, lat, days, start_date=None):
    """未来预报（开始日期在 15 天内才查）→ {"rain_days": 明显下雨天数, "days": 总天数, "precip_sum": 累计mm}；不可用返回 None。"""
    s, e = _win(days, start_date)
    if s > date.today() + timedelta(days=15):        # 超出预报范围 → 不查
        return None
    key = [round(lng, 2), round(lat, 2), days, start_date]
    cached = repo.load("rainfc", key, 1)
    if cached:
        return cached
    q = urllib.parse.urlencode({"latitude": round(lat, 3), "longitude": round(lng, 3),
                                "start_date": s.isoformat(), "end_date": e.isoformat(),
                                "daily": "precipitation_sum", "timezone": "Asia/Shanghai"})
    try:
        with urllib.request.urlopen(f"{FORECAST}?{q}", timeout=20) as r:
            vals = json.loads(r.read().decode())["daily"]["precipitation_sum"]
    except Exception:
        return None
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    out = {"rain_days": sum(1 for v in vals if v >= 5.0), "days": len(vals), "precip_sum": round(sum(vals), 1)}
    repo.save("rainfc", key, out)
    return out
