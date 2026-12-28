"""天气功能：HTTP 路由。"""
from fastapi import APIRouter, Query

from .schemas import WeatherOut
from .services import qweather

router = APIRouter(tags=["weather"])


@router.get("/api/weather", response_model=WeatherOut)
def get_weather(city: str = Query(..., description="城市名，如 成都"), days: int = Query(3, description="预报天数 3/7/15/30")):
    """查某城市天气预报（和风实时接口）。"""
    w = qweather.forecast(city, days)
    if not w:
        return WeatherOut(city=city, days=[])
    return WeatherOut(city=w["city"], days=w["days"])
