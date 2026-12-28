"""范围功能：数据缓存（行政区划 30 天 / 气候 30 天 / 关键词检索 7 天）。"""
import hashlib
import json
import time

from app.core import config

_DIR = config.CACHE_DIR


def _path(prefix, key):
    """缓存文件名：前缀 + md5(key) → cache/<hash>.json。"""
    h = hashlib.md5(json.dumps([prefix, key], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return _DIR / f"{prefix}_{h}.json"


def load(prefix, key, ttl_days):
    """读缓存；过期或没有返回 None。"""
    p = _path(prefix, key)
    try:
        if p.exists() and time.time() - p.stat().st_mtime < ttl_days * 86400:
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def save(prefix, key, value):
    """写缓存（失败不影响主流程）。"""
    try:
        _path(prefix, key).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
