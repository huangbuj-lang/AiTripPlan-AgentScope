"""TTL 缓存（进程内）：给"能接受短暂过期"的结果用（高德路线、召回等）。

为什么要单独一层：高德路线缓存原来写成 `dict[key] = None` 的永久负缓存，
一次限流就把某一段永久打成估算；缓存逻辑还散在业务函数里。
这里提供统一的 get/set/ttl 语义：
  - 成功值用长 TTL（例如 7 天）
  - 失败值用短 TTL（例如 2 分钟）——负缓存，避免抖动期反复打接口又不永久降级
  - 超过上限时顺手清掉已过期项，缓存不会无限长
线程安全（后端在 ThreadPoolExecutor 里并发读）。
"""
import threading
import time


class TTLCache:
    """最小 TTL 缓存：get(key) 过期返回 None；set(key, value, ttl)。"""

    def __init__(self, max_size=2000):
        self._data = {}          # key -> (过期时间戳, value)
        self._lock = threading.Lock()
        self._max_size = max_size

    def get(self, key):
        """未过期返回值，过期或不存在返回 None。"""
        found, value = self.lookup(key)
        return value if found else None

    def lookup(self, key):
        """返回 (是否命中, 值)。命中也可能是 None（负缓存），必须用 found 区分。"""
        with self._lock:
            item = self._data.get(key)
            if not item:
                return False, None
            expire_at, value = item
            if expire_at <= time.time():
                self._data.pop(key, None)
                return False, None
            return True, value

    def set(self, key, value, ttl):
        """写入；ttl<=0 视为立即过期（测试/手动失效用）。"""
        with self._lock:
            self._data[key] = (time.time() + ttl, value)
            if len(self._data) > self._max_size:
                now = time.time()
                for k in [k for k, v in self._data.items() if v[0] <= now]:
                    self._data.pop(k, None)

    def clear(self):
        """清空（测试/换 Key 后用）。"""
        with self._lock:
            self._data.clear()

    def __len__(self):
        return len(self._data)
