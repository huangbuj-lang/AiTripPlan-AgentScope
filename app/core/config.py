"""配置（公共类）：路径与密钥，全部来自环境变量（不落盘、不打印）。"""
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent.parent   # app/core/config.py → 项目根
sys.path.insert(0, str(BASE / "vendor"))               # 兼容旧部署 vendor 目录（可不存在）

AMAP_KEY = os.getenv("AMAP_KEY", "")                   # 高德 Web 服务 Key
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")       # DeepSeek Key
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")  # 官方现在路由到 deepseek-flash


def _writable_dir(name):
    """可写目录：优先项目下，只读文件系统回退 /tmp。"""
    for cand in (BASE / name, Path("/tmp") / f"trip-{name}"):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".probe"
            probe.write_text("ok")
            probe.unlink()
            return cand
        except OSError:
            continue
    return Path("/tmp")


CACHE_DIR = _writable_dir("cache")     # 高德 POI 召回调缓存
LOG_DIR = _writable_dir("logs")        # JSON 日志


# ---------- 数据库（票务 / 租车 / 保险 / 记忆 数据，库 travel_rag） ----------
DB_HOST = os.getenv("DB_HOST", "127.0.0.1")             # MySQL 主机
DB_PORT = int(os.getenv("DB_PORT", "3306"))             # MySQL 端口
DB_USER = os.getenv("DB_USER", "smart_yoyage")          # 库用户（票务库专用，非 root）
DB_PASS = os.getenv("DB_PASS", "123456")                # 库密码
DB_NAME = os.getenv("DB_NAME", "travel_rag")            # 库名

# ---------- 和风天气（实时天气/预报） ----------
QWEATHER_KEY = os.getenv("QWEATHER_KEY", "2d94d56f965b46f3a15cc9a7deeb765b")   # 和风 key
QWEATHER_HOST = os.getenv("QWEATHER_HOST", "k544uav444.re.qweatherapi.com")    # 和风专属域名
