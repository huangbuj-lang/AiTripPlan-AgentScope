"""记忆功能：数据库层（user_profiles 表）。"""
from app.core import db


def get_profile():
    """读全部偏好 → {key: value}。"""
    rows = db.query("SELECT profile_key, profile_value FROM user_profiles")
    return {r["profile_key"]: r["profile_value"] for r in rows}


def save_profile(key, value):
    """写/更新一条偏好（存在则覆盖）。"""
    db.execute("INSERT INTO user_profiles (profile_key, profile_value) VALUES (%s, %s) "
               "ON DUPLICATE KEY UPDATE profile_value = VALUES(profile_value)", [key, value])


def add_message(role, content):
    """记一条短期消息（role: user/assistant，按时间排序存）。"""
    import time

    rows = db.query("SELECT COUNT(*) AS n FROM short_term_messages")
    n = int(rows[0]["n"]) if rows else 0
    db.execute("INSERT INTO short_term_messages (role, content, message_time, message_order) VALUES (%s, %s, %s, %s)",
               [role, content[:2000], time.strftime("%Y-%m-%d"), n + 1])
