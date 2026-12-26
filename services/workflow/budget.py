"""预算引擎（城市/区域共用）：档位单价表、超预算自动降档、预留与超支口径。

为什么单独一层：planner（城市）与 region（区域）的构成项不同——
城市是门票+餐饮+住宿+市内交通，区域是门票+餐饮+住宿+车辆（包车/自驾/跟团/公交）——
但"档位单价、降档顺序、10% 预留、超支算法"完全一致，写两份就会改一处漏一处。
各引擎只提供自己的 cost_of(tier) 和降档说明文案 note(tier, nxt)。
"""
RATES = {"穷游": (70, 150), "平民": (100, 220), "标准": (120, 320),
         "宽裕": (200, 550), "高端": (350, 1000)}   # 餐饮元/人/天, 住宿元/间/晚
TIER_ORDER = ["高端", "宽裕", "标准", "平民", "穷游"]   # 超预算时逐档下调的顺序
CONTINGENCY_RATE = 0.1   # 预留比例：小计的 10%（门票/餐饮/住宿/交通之外的机动钱）


def solve_budget(brief, cost_of, note):
    """按档位试算 → 超预算就逐档下调，直到不超或降到穷游。

    参数：
      brief   : 归一化需求，用到 budget（总预算，可为 None）、budget_tier（起始档，缺省"标准"）
      cost_of : 回调 tier -> (subtotal, detail)；detail 是该引擎自己的分项字典
      note    : 回调 (tier, nxt) -> str，降档说明文案（两引擎措辞不同，由调用方给）
    返回：(tier, downgraded, subtotal, total, contingency, over, detail)
      total = round(subtotal * (1 + 预留比例))，over = max(0, total - 预算)（无预算给 0）
    """
    tier = brief.get("budget_tier") or "标准"
    downgraded = []
    while True:
        subtotal, detail = cost_of(tier)
        contingency = round(subtotal * CONTINGENCY_RATE)   # 预留
        total = round(subtotal * (1 + CONTINGENCY_RATE))   # 合计（含预留）
        if not brief.get("budget") or total <= brief["budget"] or tier == "穷游":
            break
        nxt = TIER_ORDER[TIER_ORDER.index(tier) + 1]       # 还有下调空间才降
        downgraded.append(note(tier, nxt))
        tier = nxt
    over = max(0, total - brief["budget"]) if brief.get("budget") else 0
    return tier, downgraded, subtotal, total, contingency, over, detail
