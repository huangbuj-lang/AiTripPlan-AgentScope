"""出行服务功能：数据库层。"""
from app.core import db


def query_car_rentals(pickup, return_city, date, car_type=None):
    """按取车/还车城市 + 日期查租车（车型可选）。"""
    sql = ("SELECT company, pickup_city, return_city, pickup_date, car_type, car_model, "
           "price_per_day, seats, transmission, deposit FROM car_rentals "
           "WHERE pickup_city = %s AND return_city = %s AND pickup_date = %s")
    params = [pickup, return_city, date]
    if car_type:
        sql += " AND car_type = %s"
        params.append(car_type)
    return db.query(sql + " ORDER BY price_per_day", params)


def query_insurances(insurance_type=None):
    """查旅行保险（类型可选）。"""
    sql = ("SELECT insurance_type, name, company, price, duration_days, max_coverage, coverage "
           "FROM insurances")
    params = []
    if insurance_type:
        sql += " WHERE insurance_type = %s"
        params.append(insurance_type)
    return db.query(sql + " ORDER BY price", params)
