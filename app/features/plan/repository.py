"""数据访问层（repository）：任务表与限流器的内存实现 + 应用级单例。

没有数据库；将来换 Redis/MySQL 只改这一层，上层接口（tasks.add/get/[]/in、rate.allow）不变。
"""
import os
import time
from threading import Lock


class TaskStore:
    """任务表：已完成任务按 TTL 过期，总数超上限先淘汰最老的已完成任务。线程安全。"""

    def __init__(self, ttl=3600, max_tasks=200):
        self.ttl = ttl
        self.max_tasks = max_tasks
        self._tasks = {}
        self._lock = Lock()

    def add(self, task_id, task):
        """放入新任务（顺手清理过期/超限）。"""
        with self._lock:
            self._tasks[task_id] = task
            self._prune_locked()

    def get(self, task_id):
        return self._tasks.get(task_id)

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
    """滑动窗口限流（默认按 IP，1 小时窗口）；limit<=0 不限。线程安全。"""

    def __init__(self, limit=300, window=3600):
        self.limit = limit
        self.window = window
        self._hits = {}
        self._lock = Lock()

    def allow(self, key):
        """放行返回 True，超限返回 False。"""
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


# ---- 应用级单例 ----
TASK_TTL = 3600
MAX_TASKS = 200
PLAN_RATE_LIMIT = int(os.getenv("PLAN_RATE_LIMIT", "300") or 0)   # 每 IP 每小时最多提交数；0=不限
tasks = TaskStore(ttl=TASK_TTL, max_tasks=MAX_TASKS)
rate = RateLimiter(limit=PLAN_RATE_LIMIT)
