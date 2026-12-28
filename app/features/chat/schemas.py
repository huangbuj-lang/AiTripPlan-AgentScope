"""对话功能：接口出入参。"""
from pydantic import BaseModel


class ChatIn(BaseModel):
    """用户一句话。"""
    message: str


class ChatOut(BaseModel):
    """助手回复。"""
    reply: str
    tools_used: list[str] = []
