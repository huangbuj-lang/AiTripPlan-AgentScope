"""根入口：python main.py 启动服务（端口取 PORT，默认 8100）。"""
import os

from app.main import app

__all__ = ["app"]

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8100")))
