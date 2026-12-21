#!/usr/bin/env python3
"""根入口（Vercel/本地）：python3 main.py；业务在 services/workflow/。"""
import os
from services.workflow.api import app

__all__ = ["app"]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8096")))
