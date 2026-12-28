"""天气功能：常量。"""

# 可用的预报天数 → 和风接口路径后缀
FORECAST_PATHS = {3: "/v7/weather/3d", 7: "/v7/weather/7d", 10: "/v7/weather/7d", 15: "/v7/weather/15d", 30: "/v7/weather/30d"}


def forecast_path(days):
    """把用户要的天数映射到和风支持的档位（3/7/15/30）。"""
    days = int(days or 3)
    if days <= 3:
        return FORECAST_PATHS[3], 3
    if days <= 7:
        return FORECAST_PATHS[7], 7
    if days <= 15:
        return FORECAST_PATHS[15], 15
    return FORECAST_PATHS[30], 30
