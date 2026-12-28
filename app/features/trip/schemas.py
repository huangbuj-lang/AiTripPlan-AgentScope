"""出行服务功能：接口出入参。"""
from pydantic import BaseModel


class TripOut(BaseModel):
    """查询结果：类型 + 条数 + 记录。"""
    type: str
    count: int
    items: list[dict] = []
