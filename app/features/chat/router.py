"""对话功能：HTTP 路由。"""
from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from .schemas import ChatIn, ChatOut
from .services import agent

router = APIRouter(tags=["chat"])


@router.post("/api/chat", response_model=ChatOut)
async def chat(payload: ChatIn):
    """一句话 → 助手回复（内部可能调用行程规划/天气/票务/租车/保险/记忆工具）。"""
    reply, used = await run_in_threadpool(agent.handle, payload.message)
    return ChatOut(reply=reply, tools_used=used)
