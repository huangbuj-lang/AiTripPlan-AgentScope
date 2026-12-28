"""证据功能：接口出入参。"""
from pydantic import BaseModel


class EventItem(BaseModel):
    """一条线索：标题 + 摘要 + 链接。"""
    title: str
    snippet: str = ""
    url: str = ""


class EventOut(BaseModel):
    """活动线索查询结果。"""
    city: str
    keyword: str
    amap: list[str] = []          # 高德命中的场地/商家名
    web: list[EventItem] = []     # 网上检索到的页面线索
    confidence: str = ""          # 可信度说明
