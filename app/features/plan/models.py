"""领域模型与常量（model 层）：节奏上限、预算档、兴趣词表、问题码、追问异常。"""
from app.features.plan.data.region_data import NODE_NAMES, REGION_ALIASES, ROUTES
from app.features.plan.data.sample_data import CITIES, KNOWN_CITIES, SAMPLE

# ---- 节奏：每天最多景点数 / 强度上限 / 最多小时 ----
PACE = {"slow": (2, 3, 7), "normal": (3, 5, 9), "fast": (4, 7, 11)}
PACE_CN = {"slow": "慢节奏", "normal": "适中", "fast": "紧凑"}

# ---- 预算：每档 (餐饮元/人/天, 住宿元/间/晚)；缺预算时按 餐饮+住宿/2 估人均/天 ----
RATES = {"穷游": (70, 150), "平民": (100, 220), "标准": (120, 320), "宽裕": (200, 550), "高端": (350, 1000)}
TIER_ORDER = ["高端", "宽裕", "标准", "平民", "穷游"]
BUDGET_TIERS = {t: RATES[t][0] + RATES[t][1] // 2 for t in RATES}
TIER_WORDS = {"穷游": ["穷游", "省钱"], "平民": ["平民", "实惠", "便宜"],
              "标准": ["标准"], "宽裕": ["宽裕", "舒服"], "高端": ["高端", "奢华"]}

# ---- 兴趣标签词表：把高德 POI 的 name+type 归到 8 个粗标签 ----
INTEREST_WORDS = {
    "自然": ["公园", "风景区", "山", "湖", "森林", "湿地", "草原", "植物园", "动物园"],
    "人文": ["博物馆", "寺", "庙", "遗址", "纪念馆", "古镇", "古街", "城墙", "塔", "宫", "故居"],
    "美食": ["美食", "小吃", "餐", "好吃"],
    "购物": ["购物", "商场", "步行街", "商店"],
    "摄影": ["摄影", "观景"],
    "海滨": ["海滨", "海滩", "浴场", "海水"],
    "夜景": ["夜色", "夜景", "灯光", "不夜城"],
    "室内": ["博物馆", "美术馆", "科技馆", "海洋馆", "展览"],
}

UNSUPPORTED_DESTINATIONS = {"火星", "月球", "巴黎", "东京", "纽约", "巴厘岛", "曼谷"}
DAY_START, DAY_END = "09:00", "20:00"


class ClarificationNeeded(ValueError):
    """需求缺关键信息：带 brief 与 questions，由接口层转成 200 needs_clarification。"""

    def __init__(self, brief, questions):
        super().__init__("；".join(questions))
        self.brief = brief
        self.questions = questions


# ---- 校验问题码：程序按 code 判断（fatal=不可交付），文案改字不影响逻辑 ----
SHELL = "shell"
DAY_COUNT = "day_count"
EMPTY_DAY = "empty_day"
UNKNOWN_PID = "unknown_pid"
DUPLICATE = "duplicate"
OVER_PACE = "over_pace"
OVER_INTENSITY = "over_intensity"
OVER_DAY_END = "over_day_end"
OVER_MAX_DRIVE = "over_max_drive"
MUST_SEE_MISSING = "must_see_missing"
AVOID_HIT = "avoid_hit"
CLOSED_DAY = "closed_day"
BUDGET_OVER = "budget_over"
NO_PLAN = "no_plan"
FATAL_CODES = {SHELL}


def mk(code, text):
    """构造一条结构化问题。"""
    return {"code": code, "text": text, "fatal": code in FATAL_CODES}


def texts(issues):
    """问题列表 → 文案列表。"""
    return [i["text"] for i in (issues or [])]


def codes(issues):
    """问题列表 → 问题码列表。"""
    return [i["code"] for i in (issues or [])]


def has_fatal(issues):
    """是否含致命问题（决定要不要交付）。"""
    return any(i.get("fatal") for i in (issues or []))


def known_destinations():
    """全部可识别目的地：示例城市 + 已知城市 + 区域线路 + 别名 + 节点名。"""
    return (set(KNOWN_CITIES) | set(SAMPLE) | set(ROUTES) | set(REGION_ALIASES)
            | set(REGION_ALIASES.values()) | set(NODE_NAMES) | set(UNSUPPORTED_DESTINATIONS))


# 用户点名的“具体玩法/活动”→ keywords（规则解析用；LLM 解析也会补）
ACTIVITY_WORDS = ("打铁花", "汉服", "滑雪", "灯会", "庙会", "烟花", "夜市", "商业街", "步行街",
                  "温泉", "漂流", "露营", "徒步", "骑行", "演出", "音乐节", "集市")
