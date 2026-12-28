"""票务功能：表与字段常量。"""

# 三个票种对应的表 / 排序列 / 查询条件模板
TABLES = {
    "train": {"table": "train_tickets", "where": "departure_city = %s AND arrival_city = %s AND DATE(departure_time) = %s",
              "seat_col": "seat_type", "number_col": "train_number", "time_col": "departure_time"},
    "flight": {"table": "flight_tickets", "where": "departure_city = %s AND arrival_city = %s AND DATE(departure_time) = %s",
               "seat_col": "cabin_type", "number_col": "flight_number", "time_col": "departure_time"},
    "concert": {"table": "concert_tickets", "where": "city = %s AND DATE(start_time) = %s",
                "seat_col": "ticket_type", "number_col": "artist", "time_col": "start_time"},
}
