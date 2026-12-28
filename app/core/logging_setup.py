"""JSON 日志（公共类）：一行一条打 stdout，同时追加到 logs/plan.log。"""
import json
import threading
import time

from app.core import config

_LOCK = threading.Lock()


def emit_log(rec):
    """输出一条结构化日志（dict）；写文件失败不影响主流程。"""
    line = json.dumps({"ts_wall": time.strftime("%Y-%m-%d %H:%M:%S"), **rec}, ensure_ascii=False)
    with _LOCK:
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            with open(config.LOG_DIR / "plan.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
