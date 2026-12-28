"""带 TTL 的线程安全缓存（公共类）：成功长 TTL，失败可短 TTL 负缓存。"""
import threading
import time


class TTLCache:
    """过期缓存：set(key, value, ttl)；lookup(key) → (是否命中, 值)（命中值可能是 None 负缓存）。"""

    def __init__(self, max_size=2000):
        self.max_size = max_size
        self._data = {}          # key -> (过期时间戳, 值)
        self._lock = threading.Lock()

    def lookup(self, key):
        """返回 (found, value)；过期即删。"""
        with self._lock:
            item = self._data.get(key)
            if not item:
                return False, None
            expire_at, value = item
            if expire_at <= time.time():
                self._data.pop(key, None)
                return False, None
            return True, value

    def get(self, key):
        """未过期返回值，否则 None。"""
        found, value = self.lookup(key)
        return value if found else None

    def set(self, key, value, ttl):
        """写入；ttl<=0 表示立即过期。满了先清过期再淘汰最老的 10%。"""
        with self._lock:
            if len(self._data) >= self.max_size:
                now = time.time()
                self._data = {k: v for k, v in self._data.items() if v[0] > now}
                if len(self._data) >= self.max_size:
                    for k in sorted(self._data, key=lambda k: self._data[k][0])[: max(1, self.max_size // 10)]:
                        self._data.pop(k, None)
            self._data[key] = (time.time() + ttl, value)

    def clear(self):
        with self._lock:
            self._data.clear()
