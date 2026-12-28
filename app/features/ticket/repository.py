"""票务功能：数据库层（只写 SQL，不做业务判断）。"""
from app.core import db
from .models import TABLES


def query_trains(dep, arr, date, seat_type=None):
    """按出发/到达城市 + 日期查火车票（座位类型可选）。"""
    sql = ("SELECT train_number, seat_type, departure_time, arrival_time, price, remaining_seats "
           "FROM train_tickets WHERE " + TABLES["train"]["where"])
    params = [dep, arr, date]
    if seat_type:
        sql += " AND seat_type = %s"
        params.append(seat_type)
    return db.query(sql + " ORDER BY departure_time", params)


def query_flights(dep, arr, date, cabin_type=None):
    """按出发/到达城市 + 日期查航班（舱位可选）。"""
    sql = ("SELECT flight_number, cabin_type, departure_time, arrival_time, price, remaining_seats "
           "FROM flight_tickets WHERE " + TABLES["flight"]["where"])
    params = [dep, arr, date]
    if cabin_type:
        sql += " AND cabin_type = %s"
        params.append(cabin_type)
    return db.query(sql + " ORDER BY departure_time", params)


def query_concerts(city, date=None, artist=None):
    """按城市查演出票（日期、艺人可选；不带日期时返回该城市全部场次）。"""
    sql = ("SELECT artist, venue, ticket_type, start_time, price, remaining_seats "
           "FROM concert_tickets WHERE city = %s")
    params = [city]
    if date:
        sql += " AND DATE(start_time) = %s"
        params.append(date)
    if artist:
        sql += " AND artist LIKE %s"
        params.append(f"%{artist}%")
    return db.query(sql + " ORDER BY start_time", params)
