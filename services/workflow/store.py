"""接口层的两个有状态组件：任务表（TaskStore）与限流器（RateLimiter）。

原先它们是 api.py 里的模块级 dict + 函数（TASKS / _RATE / _prune_tasks / _rate_ok），
状态与清理逻辑散在路由函数里。拆出来后：路由只负责编排，过期/上限/窗口这些规则
各自封装、可单测，也避免多个地方各写一份清理代码。
"""
import time
from threading import Lock


class TaskStore:
    """任务表：已完成任务按 TTL 过期，总数超上限时先淘汰最老的已完成任务。线程安全。"""

    def __init__(self, ttl=3600, max_tasks=200):
        self.ttl = ttl
        self.max_tasks = max_tasks
        self._tasks = {}
        self._lock = Lock()

    def add(self, task_id, task):
        """放入新任务（顺手清理），保持表大小受控。"""
        with self._lock:
            self._tasks[task_id] = task
            self._prune_locked()

    def get(self, task_id):
        return self._tasks.get(task_id)

    def prune(self):
        with self._lock:
            self._prune_locked()

    def _prune_locked(self, now=None):
        now = now or time.time()
        for k in [k for k, t in self._tasks.items()
                  if t.get("_finished_at") and now - t["_finished_at"] > self.ttl]:
            self._tasks.pop(k, None)
        if len(self._tasks) > self.max_tasks:
            finished = sorted((k for k, t in self._tasks.items() if t.get("_finished_at")),
                              key=lambda k: self._tasks[k]["_finished_at"])
            for k in finished[: len(self._tasks) - self.max_tasks]:
                self._tasks.pop(k, None)

    def clear(self):
        with self._lock:
            self._tasks.clear()

    def __contains__(self, task_id):
        return task_id in self._tasks

    def __getitem__(self, task_id):
        return self._tasks[task_id]

    def __len__(self):
        return len(self._tasks)


class RateLimiter:
    """滑动窗口限流（默认按 IP，1 小时窗口）；limit<=0 表示不限。线程安全。"""

    def __init__(self, limit=300, window=3600):
        self.limit = limit
        self.window = window
        self._hits = {}
        self._lock = Lock()

    def allow(self, key):
        """放行返回 True，超限返回 False（只记放行请求的时间戳）。"""
        if self.limit <= 0:
            return True
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True

    def clear(self):
        with self._lock:
            self._hits.clear()
