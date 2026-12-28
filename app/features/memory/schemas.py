"""记忆功能：接口出入参。"""
from pydantic import BaseModel


class ProfileIn(BaseModel):
    """写一条用户偏好：key=偏好名，value=内容。"""
    key: str
    value: str
