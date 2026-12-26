"""校验问题（结构化）：code 给程序判断，text 给人看，fatal 标记"不可交付"。

原先是纯字符串列表，判断致命问题只能靠 `"空壳" in issues[0]`（位置 + 字面量双脆弱），
前端/日志也只能拿整句去匹配。现在统一成 dict：
    {"code": "shell", "text": "空壳行程：目的地或景点为空", "fatal": True}
codes 用常量导出，改文案不影响任何判断。
"""

# ---- 问题码（程序判断用，别改字符串值） ----
SHELL = "shell"                 # 空壳行程（致命）
EMPTY_REGION = "empty_region"   # 区域游节点为空（致命）
DUPLICATE = "duplicate"         # 景点重复
EMPTY_DAY = "empty_day"         # 某天没有安排
INTENSITY = "intensity"         # 强度超限
FAR_PAIR = "far_pair"           # 同一天两点距离超 22km
OVER_PACE = "over_pace"         # 游览+交通超节奏上限
LEG_LONG = "leg_long"           # 单段交通超阈值
CROSS_FAR = "cross_far"         # 跨天距离过大
BUDGET_OVER = "budget_over"     # 超预算
DRIVE_OVER = "drive_over"       # 区域游单日驾驶超上限
ALT_GAIN = "alt_gain"           # 睡高爬升过大
ALT_SLEEP = "alt_sleep"         # 睡高过高

FATAL_CODES = {SHELL, EMPTY_REGION}


def mk(code, text, fatal=None):
    """构造一条问题；默认按 FATAL_CODES 判断是否致命。"""
    return {"code": code, "text": text,
            "fatal": (code in FATAL_CODES) if fatal is None else bool(fatal)}


def texts(issues):
    """取全部文案（给日志/接口展示/旧字符串消费方用）。"""
    return [i["text"] if isinstance(i, dict) else str(i) for i in (issues or [])]


def codes(issues):
    """取全部问题码（给程序判断用）。"""
    return [i["code"] if isinstance(i, dict) else "" for i in (issues or [])]


def has_fatal(issues):
    """是否有致命问题（不可交付）。兼容 dict 与旧的字符串列表。"""
    for i in (issues or []):
        if isinstance(i, dict):
            if i.get("fatal"):
                return True
        elif str(i).startswith("空壳行程"):
            return True
    return False
