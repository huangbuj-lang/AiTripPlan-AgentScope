"""Brief 字段规格（单一事实来源）：缺省值、类型归一化、目的地白名单。

为什么单独一层：Brief 有 20 个字段，规则解析、LLM 解析、表单三路来源都会往里塞值；
类型校验若散落在 normalize_brief 里写成一段段 if，就会出现"这里认字符串、那里 `int()`
直崩"的连锁问题（线上真出现过 budget="平民价" → 400）。
现在：来源合并只负责"谁覆盖谁"，字段洗白统一走 normalize_fields 这张表。
"""
import re

from .models import BUDGET_TIERS, TIER_WORDS, UNSUPPORTED_DESTINATIONS
from .region_data import NODE_NAMES, REGION_ALIASES, ROUTES
from .sample_data import KNOWN_CITIES

# 目的地白名单：已知城市 + 区域线路 + 区域别名（键与值）+ 区域节点 + 不支持占位
KNOWN_DESTINATIONS = frozenset(
    set(KNOWN_CITIES) | set(ROUTES) | set(REGION_ALIASES) |
    set(REGION_ALIASES.values()) | set(NODE_NAMES) | set(UNSUPPORTED_DESTINATIONS)
)

PACES = ("slow", "normal", "fast")
POPS = ("cold", "hot", "any")

# Brief 全部字段与缺省值（新建 Brief / 合并来源都以它为准）
BRIEF_DEFAULTS = {
    "destination": "", "days": None, "people": None, "budget": None, "pace": None,
    "interests": [], "avoid": [], "popularity_pref": "any", "from_city": "",
    "budget_tier": None, "travelers": {}, "constraints": {}, "signals": [],
    "trip_type": "city", "transport_mode": None, "season": None,
}

# 表单（raw）允许覆盖/携带的字段
FORM_FIELDS = ("destination", "days", "people", "budget", "pace", "interests", "avoid",
               "popularity_pref", "from_city", "budget_tier", "transport_mode", "season")


def empty_brief():
    """新建空 Brief（可变默认值要拷贝，别共用同一份 list/dict）。"""
    return {k: (v.copy() if isinstance(v, (list, dict)) else v) for k, v in BRIEF_DEFAULTS.items()}


def to_number(v):
    """数字归一化：int/float/纯数字字符串 → 数字；其余（"平民价"、"三天"…）返回 None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        s = v.strip()
        return float(s) if "." in s else int(s)
    return None


def to_str_list(v):
    """列表归一化：["美食", "", "自然"] / "美食,自然" → 去空去重列表。"""
    if isinstance(v, str):
        v = re.split(r"[,，、/\s]+", v)
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        s = str(x).strip()
        if s and s not in out:
            out.append(s)
    return out


def tier_from_words(text):
    """从"平民价/宽裕"这类说法里认出预算档位；认不出返回 None。"""
    for tier, words in TIER_WORDS:
        if any(w in text for w in words):
            return tier
    return None


def clean_destination(v):
    """推断出来的目的地：必须命中白名单，否则丢弃（让下游去追问）。"""
    d = str(v or "").strip().removesuffix("市")
    return d if d in KNOWN_DESTINATIONS else ""


def normalize_fields(b):
    """就地归一化 Brief 字段成合法类型；返回需要写进 assumptions 的说明（list[str]）。"""
    notes = []
    b["days"] = to_number(b.get("days"))

    # 预算：数字/数字串 → int；写成档位词（"平民价"）→ 记档位、数值留空，后面按档位估算
    raw_budget = b.get("budget")
    num = to_number(raw_budget)
    if raw_budget is not None and num is None:
        tier = tier_from_words(str(raw_budget))
        if tier:
            b["budget_tier"] = b.get("budget_tier") or tier
        notes.append(f"预算写法非数字（{raw_budget}），按档位估算")
    b["budget"] = int(num) if num is not None else None

    people = to_number(b.get("people"))
    b["people"] = int(people) if people is not None else None
    b["interests"] = to_str_list(b.get("interests"))
    b["avoid"] = to_str_list(b.get("avoid"))
    b["pace"] = b.get("pace") if b.get("pace") in PACES else None
    b["popularity_pref"] = b.get("popularity_pref") if b.get("popularity_pref") in POPS else "any"
    b["budget_tier"] = b.get("budget_tier") if b.get("budget_tier") in BUDGET_TIERS else None
    return notes
