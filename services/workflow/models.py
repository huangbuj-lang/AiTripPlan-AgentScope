"""共享常量与异常：词表、预算档位、目的地分类、追问异常。"""
# 职责：自然语言/表单 -> Brief（含来源、假设、追问、冲突、约束）。
# LLM 解析（有 DEEPSEEK_KEY 时）与规则解析产出同一 Brief schema；
# 缺失字段策略统一在 normalize_brief：能推断的明示假设，关键缺失追问，
# 不支持/非法拦截。LLM 不编造用户没说的信息，默认值是产品策略而非解析。
INTEREST_WORDS = {"自然":["自然","风景","山水","湿地","公园","湖","山"],
 "历史":["历史","古迹","博物馆","寺","文化","老建筑"], "美食":["美食","吃","小吃","火锅"],
 "老街":["老街","古街","巷子"], "购物":["购物","逛街","商场"], "亲子":["亲子","孩子","小孩","带娃"],
 "海滨":["海滨","玩海","海滩","沙滩","海岛","看海"], "室内":["室内"],
 "摄影":["摄影","拍照","日出","日落"], "本地":["本地人","本地"]}
AVOID_WORDS = {"购物":["不要商业街","不要购物","不逛街","避开商业","别去商业街","不要跟团"],
 "老街":["不要老街","避开老街"], "自然":["不要爬山"], "历史":["不要博物馆","不看历史"]}
COLD_WORDS = ["冷门","小众","人少","清净","避开人群","不要网红","不去热门","安静","避开人多","本地人去哪"]
HOT_WORDS = ["热门","必去","打卡","经典","地标","著名"]
# 预算档位：元/人/天（住宿餐饮交通门票的规划口径），模糊词映射到档位并明示
BUDGET_TIERS = {"穷游":500, "平民":800, "标准":1000, "宽裕":1600, "高端":2800}
TIER_WORDS = [("穷游",["穷游","越便宜越好","省钱"]), ("平民",["平民价","平民","实惠","性价比"]),
              ("宽裕",["宽裕","舒适","不差钱"]), ("高端",["无上限","最好的","高端","奢华","五星"])]
REGION_DESTINATIONS = ["川西","川藏","青甘","西北大环线","呼伦贝尔","新疆","西藏","云南全境","江南"]
UNSUPPORTED_DESTINATIONS = ["火星","月球","外太空"]
COASTAL_CITIES = {"三亚","海口","厦门","青岛","大连","珠海","威海","烟台","北海"}
FATAL_PREFIX = "空壳行程"   # 致命问题前缀（校验层用它判断"不交付"）


def has_fatal(issues):
    """校验结果里是否有致命问题（替代原先 `"空壳" in issues[0]` 的位置/字符串嗅探）。"""
    return any(str(i).startswith(FATAL_PREFIX) for i in (issues or []))

class ClarificationNeeded(ValueError):
    """关键字段缺失：不生成、不静默默认，返回追问与已识别信息。"""
    def __init__(self, brief, questions):
        super().__init__("需要补充信息：" + "；".join(questions))
        self.brief, self.questions = brief, questions


__all__ = ["INTEREST_WORDS","AVOID_WORDS","COLD_WORDS","HOT_WORDS","BUDGET_TIERS","TIER_WORDS","REGION_DESTINATIONS","UNSUPPORTED_DESTINATIONS","COASTAL_CITIES","ClarificationNeeded","FATAL_PREFIX","has_fatal"]
