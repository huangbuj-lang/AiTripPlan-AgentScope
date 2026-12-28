"""范围功能：接口出入参。"""
from pydantic import BaseModel


class ScopeIn(BaseModel):
    """范围展开请求：锚点城市 + 日期 + 兴趣/关键词。"""
    anchor: str = ""                       # 锚点城市，如 成都
    days: int = 7                          # 行程天数
    start_date: str = ""                   # 出发日期 YYYY-MM-DD（空=两周后）
    end_date: str = ""                     # 结束日期（空=按天数推）
    interests: list[str] = []              # 兴趣标签（自然/夜景/商业街…）
    keywords: list[str] = []               # 用户点名想玩的（如 打铁花）
    hop: int = 2                           # 想去的“周边省”数量上限


class CandidateOut(BaseModel):
    """一个候选城市及其得分依据（数字都能追溯来源）。"""
    city: str
    province: str
    km: float                              # 离锚点直线公里
    lng: float | None = None               # 经度（算城际车程用）
    lat: float | None = None               # 纬度
    score: float                           # 综合分 0-100
    temp: float | None = None              # 往年同期日均温 ℃
    precip_mm: float | None = None         # 往年同期日均可降水 mm
    sunshine_h: float | None = None        # 往年同期日均日照小时
    altitude: float | None = None          # 海拔米
    hits: dict[str, int] = {}              # 关键词 → 搜到的景点数
    reason: str = ""                       # 一句话解释（为什么排这里/为什么淘汰）


class ScopeOut(BaseModel):
    """范围展开结果：推荐前三 + 其余候选+原因 + 使用的数据窗口。"""
    anchor: str
    window: str
    picked: list[CandidateOut] = []
    others: list[CandidateOut] = []
    note: str = ""
