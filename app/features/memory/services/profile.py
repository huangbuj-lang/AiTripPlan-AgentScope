"""记忆业务：偏好读写 + 拼成文字给 LLM。"""
from .. import repository


def profile_text():
    """用户偏好 → 文字（没记录给提示）。"""
    p = repository.get_profile()
    if not p:
        return "暂无用户偏好记录"
    return "用户偏好：\n" + "\n".join(f"- {k}: {v}" for k, v in p.items())


def save(key, value):
    """写一条偏好。"""
    repository.save_profile(str(key)[:50], str(value)[:200])
    return f"已记住：{key} = {value}"
