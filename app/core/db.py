"""MySQL 访问（公共类）：一次性短连接 + 字典游标，统一把 date/Decimal 转成字符串。"""
import datetime
import decimal

from app.core import config


def _clean(v):
    """MySQL 类型 → JSON 友好类型：date/datetime→'YYYY-MM-DD HH:MM:SS'，Decimal→float。"""
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat(sep=" ") if isinstance(v, datetime.datetime) else v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


def query(sql, params=None, timeout=5):
    """执行 SELECT → [dict]；连接失败/语法错误直接抛异常，由调用方转成用户可读文案。"""
    import mysql.connector                      # 延迟导入：没装 MySQL 驱动也能跑只读功能

    conn = mysql.connector.connect(host=config.DB_HOST, port=config.DB_PORT, user=config.DB_USER,
                                   password=config.DB_PASS, database=config.DB_NAME,
                                   charset="utf8mb4", connection_timeout=timeout)
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params or [])
        rows = cur.fetchall() or []
        cur.close()
    finally:
        conn.close()
    return [{k: _clean(v) for k, v in row.items()} for row in rows]


def execute(sql, params=None, timeout=5):
    """执行写操作（INSERT/UPDATE/DELETE）→ 影响行数。"""
    import mysql.connector

    conn = mysql.connector.connect(host=config.DB_HOST, port=config.DB_PORT, user=config.DB_USER,
                                   password=config.DB_PASS, database=config.DB_NAME,
                                   charset="utf8mb4", connection_timeout=timeout)
    try:
        cur = conn.cursor()
        cur.execute(sql, params or [])
        conn.commit()
        n = cur.rowcount
        cur.close()
        return n
    finally:
        conn.close()
