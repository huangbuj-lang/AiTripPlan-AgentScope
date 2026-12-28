"""记忆功能：HTTP 路由。"""
from fastapi import APIRouter

from . import repository
from .schemas import ProfileIn
from .services import profile

router = APIRouter(tags=["memory"])


@router.get("/api/memory")
def get_memory():
    """读用户偏好与最近消息数。"""
    rows = repository.db.query("SELECT role, content FROM short_term_messages ORDER BY message_order DESC LIMIT 20")
    return {"profile": repository.get_profile(), "recent_messages": rows}


@router.post("/api/memory/profile")
def save_profile(payload: ProfileIn):
    """写一条偏好。"""
    return {"status": "success", "message": profile.save(payload.key, payload.value)}
