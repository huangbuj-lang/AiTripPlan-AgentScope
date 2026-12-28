"""天气功能：接口出入参。"""
from pydantic import BaseModel


class WeatherDay(BaseModel):
    """单日预报。"""
    date: str          # 日期 YYYY-MM-DD
    temp: str          # 温度区间，如 "-1~9℃"
    day: str           # 白天天气
    night: str         # 夜间天气
    wind: str          # 风向风力，如 "北风3级"
    humidity: str = "" # 相对湿度 %
    precip: str = ""   # 降水量 mm


class WeatherOut(BaseModel):
    """一次预报查询的结果。"""
    city: str
    days: list[WeatherDay] = []
