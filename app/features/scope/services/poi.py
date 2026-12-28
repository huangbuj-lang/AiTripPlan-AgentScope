"""范围业务：关键词内容密度（高德搜多少人少，缓存 7 天；全局限速 3 QPS）。"""
import threading
import time

from app.core import amap
from .. import repository as repo

_LOCK = threading.Lock()
_LAST = [0.0]
_MIN_GAP = 0.34          # 高德个人 Key QPS≈3 → 两次请求至少隔 0.34 秒


def _throttle():
    """全局限速：保证任意两次高德请求间隔 ≥0.34s（跨线程共享）。"""
    with _LOCK:
        gap = time.time() - _LAST[0]
        if gap < _MIN_GAP:
            time.sleep(_MIN_GAP - gap)
        _LAST[0] = time.time()


def keyword_hits(city, keyword):
    """某城市某关键词能搜到多少个景点（0~25，高德一页上限）；失败返回 0。"""
    key = [city, keyword]
    cached = repo.load("poi_hits", key, 7)
    if cached is not None:
        return int(cached.get("n", 0))
    n = 0
    for attempt in range(2):
        try:                     # 限流已在 app.core.amap._get（全局令牌桶）做，这里不再重复 sleep

            n = len(amap.search_poi(city, keyword, 25))
            break
        except Exception:
            time.sleep(0.5)
    repo.save("poi_hits", key, {"n": n})
    return n
