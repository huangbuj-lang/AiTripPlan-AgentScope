"""理解层：自然语言/表单 -> Brief（LLM+规则双解析同一 schema）。"""
import json, math, re
from shared import config
from .llm_client import deepseek
from .models import *
from .sample_data import CITIES, KNOWN_CITIES, SAMPLE

def parse_text(text):
    """规则解析：只填用户明确说过/可直接推断的字段，缺失留 None 交策略层。"""
    b = {"destination":"", "days":None, "people":None, "budget":None, "pace":None,
         "interests":[], "avoid":[], "popularity_pref":"any", "from_city":"",
         "budget_tier":None, "travelers":{}, "constraints":{}, "signals":[]}
    for c in sorted(KNOWN_CITIES, key=len, reverse=True):
        if c in text:
            b["destination"] = c; break
    if not b["destination"]:
        for r in REGION_DESTINATIONS + UNSUPPORTED_DESTINATIONS:
            if r in text:
                b["destination"] = r; break
    if not b["destination"]:
        m = re.search(r"(?:目的地[:：]?|想去|去|到|在)\s*([\u4e00-\u9fa5]{2,6}?)(?:玩|旅行|旅游|度假|\d+\s*天|，|,|。|$)", text)
        if m and m.group(1) not in ("冷门","热门","自然","风景","网红店","最好的"):
            b["destination"] = m.group(1).removesuffix("市")
    m = re.search(r"(\d+(?:\.\d+)?)\s*天半", text)
    if m: b["days"] = float(m.group(1)) + 0.5
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*天", text)
        if m: b["days"] = float(m.group(1))
    if "周末" in text and b["days"] is None: b["days"] = 2
    if b["days"] is None and ("一天" in text or "1天" in text): b["days"] = 1
    if "天数不确定" in text or "天数未定" in text:
        b["days"] = None; b["signals"].append("days_uncertain")
    m = re.search(r"(\d+)\s*[人个]", text)
    if m: b["people"] = int(m.group(1))
    if "一家三口" in text: b["people"] = 3
    if "带父母" in text or "带老人" in text:
        b["people"] = b["people"] or 3; b["travelers"]["elderly"] = True
    if "父母" in text or "老人" in text: b["travelers"]["elderly"] = True
    m = re.search(r"孩子\s*(\d+)\s*岁", text)
    if m:
        b["travelers"]["child_age"] = int(m.group(1))
        b["people"] = b["people"] or 3
        if "亲子" not in b["interests"]: b["interests"].append("亲子")
    if "蜜月" in text: b["travelers"]["honeymoon"] = True; b["people"] = b["people"] or 2
    m = re.search(r"预算\s*(-?\d+)", text)
    if m: b["budget"] = int(m.group(1))
    for tier, words in TIER_WORDS:
        if any(w in text for w in words): b["budget_tier"] = tier; break
    if "无上限" in text: b["constraints"]["budget_unlimited"] = True
    if any(w in text for w in ["慢","悠闲","轻松","老人","父母","散散心","浪漫安静"]): b["pace"] = "slow"
    if any(w in text for w in ["紧凑","特种兵","多玩"]): b["pace"] = "fast"
    for tag, words in INTEREST_WORDS.items():
        if any(w in text for w in words) and tag not in b["interests"]: b["interests"].append(tag)
    for tag, words in AVOID_WORDS.items():
        if any(w in text for w in words) and tag not in b["avoid"]: b["avoid"].append(tag)
    if any(w in text for w in COLD_WORDS): b["popularity_pref"] = "cold"
    elif any(w in text for w in HOT_WORDS): b["popularity_pref"] = "hot"
    c = b["constraints"]
    if any(w in text for w in ["腿脚不便","少走路","无障碍"]): c["accessibility"] = True
    if "午睡" in text: c["nap"] = True
    if "日出" in text: c["sunrise"] = True
    if "室内" in text or "下雨" in text: c["indoor"] = True
    if "只吃不逛" in text: c["food_only"] = True
    if any(w in text for w in ["玩遍所有","所有景点","所有著名","全部景点"]): c["see_all"] = True
    if "凌晨到" in text: c["arrive_slot"] = "凌晨"
    if "晚上飞机走" in text or "晚上走" in text: c["depart_slot"] = "晚上"
    if "出差" in text: c["business_trip"] = True
    if "机票还没买" in text or "机票没买" in text: c["transport_unbooked"] = True
    if "明天就出发" in text or "明天出发" in text: c["depart_soon"] = True
    if b["travelers"].get("elderly") and b["pace"] == "fast":
        b["signals"].append("pace_conflict")
    return b

def llm_parse_text(text):
    """LLM 解析（可选层）：产出与规则解析相同的字段子集，失败回退规则。"""
    if not config.DEEPSEEK_KEY:
        return None
    try:
        txt = deepseek(
            "把旅行需求解析为JSON，只填用户明确说过的信息，没说的填null，禁止编造。"
            "字段：destination,days,people,budget,budget_tier(穷游/平民/标准/宽裕/高端),"
            "pace(slow/normal/fast),interests[],avoid[],popularity_pref(cold/hot/any)。"
            f"需求：{text}", 1000)
        m = re.search(r"\{.*\}", txt, re.S)
        return json.loads(m.group(0)) if m else None
    except Exception:
        return None

def normalize_brief(raw):
    text = (raw.get("text") or "").strip()
    b = parse_text(text) if text else {"destination":"", "days":None, "people":None,
        "budget":None, "pace":None, "interests":[], "avoid":[], "popularity_pref":"any",
        "from_city":"", "budget_tier":None, "travelers":{}, "constraints":{}, "signals":[]}
    llm = llm_parse_text(text) if text else None
    if llm:  # LLM 只补规则没识别到的字段，不覆盖明确信号
        for k, v in llm.items():
            if v not in (None, "", []) and b.get(k) in (None, "", [], "any"):
                b[k] = v
        b["parse_source"] = "llm+rule"
    else:
        b["parse_source"] = "rule"
    for k in ["destination","days","people","budget","pace","interests","avoid",
              "popularity_pref","from_city","budget_tier"]:
        v = raw.get(k)
        if isinstance(v, str): v = v.strip()
        if v in (None, "", [], 0): continue
        b[k] = v
    b["destination"] = str(b.get("destination") or "").strip().removesuffix("市")
    b["assumptions"], b["warnings"], b["questions"] = [], [], []
    # --- 拦截层：非法/不支持/无目的地 ---
    if text and len(re.findall(r"[\u4e00-\u9fa5]", text)) < 2 and not b["destination"]:
        raise ValueError("无法理解需求，请重新描述（例如：成都4天2人预算6000）")
    if b["destination"] in UNSUPPORTED_DESTINATIONS:
        raise ValueError(f"暂不支持目的地「{b['destination']}」，目前支持中国城市旅行")
    if b["destination"] in REGION_DESTINATIONS:
        raise ValueError(f"「{b['destination']}」是区域线路游（多节点移动+驾驶分段），"
                         "当前版本只做城市游，区域版规划中；可先选其中一个城市生成")
    if not b["destination"]:
        b["questions"] = ["想去哪个城市？"] + (["带老人与特种兵节奏冲突，请二选一：慢节奏保安全还是紧凑打卡？"]
            if "pace_conflict" in b["signals"] else [])
        raise ClarificationNeeded(b, b["questions"])
    if b["days"] is not None and float(b["days"]) <= 0:
        raise ValueError("天数必须为正数，请重新填写")
    if b["budget"] is not None and int(b["budget"]) < 0:
        raise ValueError("预算不能为负数，请重新填写")
    if b["people"] is not None and int(b["people"]) <= 0:
        raise ValueError("人数必须为正数，请重新填写")
    # --- 冲突检测（架构层：生成前暴露，不静默取舍）---
    if b["travelers"].get("elderly") and b["pace"] == "fast":
        b["warnings"].append("冲突：带老人与特种兵节奏矛盾，已按慢节奏保安全，如需紧凑请明确确认")
        b["pace"] = "slow"
    if b["constraints"].get("see_all") and (b["days"] or 99) <= 2:
        b["warnings"].append("提示：短天数玩遍所有景点不现实，已按精选取舍生成")
    # --- 缺失策略：关键缺失追问，其余明示假设 ---
    missing_core = [k for k in ("days","people") if b[k] is None]
    if "days_uncertain" in b["signals"]:
        b["questions"].append("计划玩几天？（可回复3/4/5天，或说周末2天）")
    elif b["days"] is None and len(missing_core) >= 1 and not text:
        pass
    elif b["days"] is None and b["budget_tier"] and not b["constraints"].get("accessibility"):
        b["questions"].append("计划玩几天？")
    elif b["days"] is None and len(missing_core) >= 2 and not (
            b["interests"] or b["constraints"] or b["travelers"]):
        b["questions"].append("计划玩几天？")
    if b["people"] is None and b["questions"]:
        b["questions"].append("几个人出行？")
    if b["questions"]:
        if b["budget_tier"]:
            b["assumptions"].append(f"预算按{b['budget_tier']}档约{BUDGET_TIERS[b['budget_tier']]}元/人/天估算")
        raise ClarificationNeeded(b, b["questions"])
    if b["days"] is None:
        b["days"] = 3; b["assumptions"].append("天数未说，默认3天")
    if b["people"] is None:
        b["people"] = 2; b["assumptions"].append("人数未说，默认2人")
    b["days"] = max(1, min(10, math.ceil(float(b["days"]))))
    b["people"] = max(1, min(20, int(b["people"])))
    if b["constraints"].get("budget_unlimited"):
        b["budget"] = 0; b["budget_tier"] = b["budget_tier"] or "高端"
        b["assumptions"].append("预算无上限，按高端档规划不设上限")
    elif b["budget"] is None:
        tier = b["budget_tier"] or "标准"
        b["budget_tier"] = tier
        b["budget"] = BUDGET_TIERS[tier] * b["people"] * b["days"]
        b["assumptions"].append(f"预算按{tier}档{BUDGET_TIERS[tier]}元/人/天估算为{b['budget']}元")
    else:
        b["budget"] = int(b["budget"])
        b["budget_tier"] = b["budget_tier"] or "标准"
    if not b["pace"]:
        b["pace"] = "slow" if (b["travelers"].get("elderly") or b["travelers"].get("honeymoon")
                               or b["constraints"].get("nap")) else "normal"
    if b["constraints"].get("transport_unbooked"):
        b["warnings"].append("机票未订：先出骨架，订票后按到达/离开时段再细化首尾日")
    if b["destination"] in COASTAL_CITIES and "海滨" not in b["interests"]:
        b["interests"].append("海滨")
        b["assumptions"].append("海滨城市默认优先海滨景点")
    if b["destination"] not in SAMPLE and not config.AMAP_KEY:
        raise ValueError(f"已识别目的地「{b['destination']}」，但当前为示例降级模式（未配置高德Key），"
                         f"仅支持{'/'.join(CITIES)}；配置AMAP_KEY后可规划任意城市")
    return b

