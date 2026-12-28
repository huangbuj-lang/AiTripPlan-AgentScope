"""票务功能：接口出入参。"""
from pydantic import BaseModel


class TicketRow(BaseModel):
    """一条票务记录（不同类型字段略有差异，用 dict 更灵活）。"""
    data: dict


class TicketOut(BaseModel):
    """查询结果：票种 + 条数 + 记录。"""
    type: str
    count: int
    items: list[dict] = []
