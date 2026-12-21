"""配置：路径、密钥（环境变量）、可写目录。"""
import os, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent.parent  # shared/ 上一级即项目根
sys.path.insert(0, str(BASE / "vendor"))
AMAP_KEY = os.getenv("AMAP_KEY", "")
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")
def _writable_dir(name):
    # Vercel 等只读文件系统下回退 /tmp
    for cand in (BASE / name, Path("/tmp") / f"trip-light-{name}"):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".probe"; probe.write_text("ok"); probe.unlink()
            return cand
        except OSError:
            continue
    return Path("/tmp")
CACHE_DIR = _writable_dir("cache")
LOG_DIR = _writable_dir("logs")
