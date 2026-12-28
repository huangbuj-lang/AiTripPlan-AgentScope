"""证据功能：HTTP 路由。"""
from fastapi import APIRouter, Query

from .schemas import EventOut
from .services import events

router = APIRouter(tags=["evidence"])


@router.get("/api/evidence/events", response_model=EventOut)
def event_evidence(city: str = Query(...), keyword: str = Query(...), date_hint: str = Query("")):
    """查某城市某活动（打铁花/灯会…）的线索：高德优先 + 网页补充，返回可信度。"""
    return EventOut(**events.find_events(city, keyword, date_hint))
