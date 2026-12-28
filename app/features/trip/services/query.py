"""出行服务业务：查库 + 拼紧凑文字。"""
from .. import repository


def car_rentals_text(pickup, return_city, date, car_type=None):
    """租车查询 → 文字。"""
    rows = repository.query_car_rentals(pickup, return_city, date, car_type)
    if not rows:
        return "没查到租车信息（取车/还车城市与日期需精确，日期格式 YYYY-MM-DD）"
    lines = [f"{r['company']} {r['car_type']} {r['car_model']} ¥{r['price_per_day']}/天 {r['seats']}座 {r['transmission']} 押金¥{r['deposit']}"
             for r in rows]
    return f"共{len(rows)}条：\n" + "\n".join(lines)


def insurances_text(insurance_type=None):
    """保险查询 → 文字。"""
    rows = repository.query_insurances(insurance_type)
    if not rows:
        return "没查到保险产品"
    lines = [f"{r['insurance_type']} {r['name']}（{r['company']}） ¥{r['price']}/{r['duration_days']}天 最高保额¥{r['max_coverage']}"
             for r in rows]
    return f"共{len(rows)}条：\n" + "\n".join(lines)
