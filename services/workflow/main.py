"""入口：组装 FastAPI 应用；本地运行 python3 -m services.workflow.main 或根目录 main.py。"""
import os
from .api import app

__all__ = ["app"]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8096")))
