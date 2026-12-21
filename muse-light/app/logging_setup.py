"""结构化日志：stdout（Vercel 运行日志可见）+ 文件（本地回放）。"""
import json
from . import config

def emit_log(rec):
    line = json.dumps(rec, ensure_ascii=False, default=str)
    print(line, flush=True)
    try:
        with open(config.LOG_DIR / "plan.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
