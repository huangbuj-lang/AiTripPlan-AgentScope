"""理解层：自然语言/表单 -> Brief（LLM+规则双解析同一 schema）。"""
import json, math, re
from shared import config
from .llm_client import deepseek
from .models import *
from .region_data import NODE_NAMES, NODE_REGION, REGION_ALIASES, ROUTES
from .sample_data import CITIES, KNOWN_CITIES, SAMPLE

# 已知目的地白名单：城市 + 区域线路 + 区域别名 + 节点名 + 不支持占位（用于校验 LLM/正则给出的目的地）
_KNOWN_DESTINATIONS = (set(KNOWN_CITIES) | set(ROUTES) | set(REGION_ALIASES)
                       | set(REGION_ALIASES.values()) | set(NODE_NAMES)
                       | set(UNSUPPORTED_DESTINATIONS))


def _to_number(v):
    """数字归一化：int/float/纯数字字符串 → 数字；其余（"平民价"、"三天"、列表…）返回 None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        s = v.strip()
        return float(s) if "." in s else int(s)
    return None


def _to_str_list(v):
    """列表归一化：["美食", "", "自然"] / "美食,自然" → 去空去重的中文标签列表。"""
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


def _clean_destination(v):
    """目的地归一化：必须是已知城市/区域/节点，否则丢弃（LLM 编的或正则误切的都不收）。"""
    d = str(v or "").strip().removesuffix("市")
    return d if d in _KNOWN_DESTINATIONS else ""

def parse_text(text):
    """规则解析：只填用户明确说过/可直接推断的字段，缺失留 None 交策略层。"""
    b = {"destination":"", "days":None, "people":None, "budget":None, "pace":None,
         "interests":[], "avoid":[], "popularity_pref":"any", "from_city":"",
         "budget_tier":None, "travelers":{}, "constraints":{}, "signals":[],
         "trip_type":"city", "transport_mode":None, "season":None}
    # 区域先于城市识别：「从成都出发去川西」目的地是川西，成都是出发地
    for alias in sorted(REGION_ALIASES, key=len, reverse=True):
        if alias in text:
            b["destination"] = REGION_ALIASES[alias]; b["trip_type"] = "region"
            if alias in ("北疆", "伊犁环线", "新疆伊犁"):
                b["constraints"]["variant_hint"] = "北疆" if alias == "北疆" else "伊犁"
            break
    if not b["destination"] and "云南" in text and any(w in text for w in ["环线","玩一圈","全境"]):
        b["destination"] = "云南环线"; b["trip_type"] = "region"
    if not b["destination"]:
        for node, region in NODE_REGION.items():
            if node in text:
                b["destination"] = region; b["trip_type"] = "region"; break
    if not b["destination"]:
        for r in UNSUPPORTED_DESTINATIONS:
            if r in text:
                b["destination"] = r; break
    if not b["destination"]:
        for c in sorted(KNOWN_CITIES, key=len, reverse=True):
            if c in text:
                b["destination"] = c; break
    m = re.search(r"从([\u4e00-\u9fa5]{2,4}?)(?:出发|自驾|包车)", text)
    if m: b["from_city"] = m.group(1)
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
    # 区域游信号：出行方式/季节/必去避开节点/高原与车辆
    if any(w in text for w in ["包车"]): b["transport_mode"] = "charter"
    elif any(w in text for w in ["跟团", "报团"]): b["transport_mode"] = "group"
    elif any(w in text for w in ["大巴", "公共交通", "坐车自由行"]): b["transport_mode"] = "public"
    elif any(w in text for w in ["自驾", "租车", "轮换开"]): b["transport_mode"] = "self_drive"
    m = re.search(r"(\d{1,2})月", text)
    if m: b["season"] = f"{int(m.group(1))}月"
    elif "冬天" in text or "冬季" in text: b["season"] = "冬季"
    elif "雨季" in text: b["season"] = "雨季"
    elif "夏天" in text or "夏季" in text: b["season"] = "夏季"
    must, avoid_nodes = [], []
    for node in NODE_NAMES:
        if node not in text or node == b["destination"]:
            continue
        if any(w in text for w in [f"必去{node}", f"一定要去{node}", f"想去{node}", f"去{node}"]):
            must.append(node)
        elif any(w in text for w in [f"不要{node}", f"避开{node}", f"不去{node}"]):
            avoid_nodes.append(node)
    # 「必去稻城亚丁和色达」这类并列：必去之后出现的节点也算必去
    if "必去" in text:
        tail = text.split("必去", 1)[1]
        for node in NODE_NAMES:
            if node in tail and node not in must and node != b["destination"]:
                must.append(node)
    if "避开" in text:
        tail = text.split("避开", 1)[1].split("，")[0]
        for node in NODE_NAMES:
            if node in tail and node not in avoid_nodes and node != b["destination"]:
                avoid_nodes.append(node)
    if must: c["must_nodes"] = must
    if avoid_nodes: c["avoid_nodes"] = avoid_nodes
    if any(w in text for w in ["怕高原", "高原反应", "高反"]): c["altitude_concern"] = True
    if any(w in text for w in ["车还没租", "没租车", "车未租"]): c["vehicle_unbooked"] = True
    if "独库" in text: c["duku"] = True
    if "不要古镇" in text and "古镇" not in b["avoid"]: b["avoid"].append("古镇")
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
        "from_city":"", "budget_tier":None, "travelers":{}, "constraints":{}, "signals":[],
        "trip_type":"city", "transport_mode":None, "season":None}
    llm = llm_parse_text(text) if text else None
    if llm:  # LLM 只补规则没识别到的字段，不覆盖明确信号
        for k, v in llm.items():
            if v not in (None, "", []) and b.get(k) in (None, "", [], "any"):
                b[k] = v
        b["parse_source"] = "llm+rule"
    else:
        b["parse_source"] = "rule"
    for k in ["destination","days","people","budget","pace","interests","avoid",
              "popularity_pref","from_city","budget_tier","transport_mode","season"]:
        v = raw.get(k)
        if isinstance(v, str): v = v.strip()
        if v in (None, "", [], 0): continue
        b[k] = v
    raw_dest = str(raw.get("destination") or "").strip()
    if raw_dest:   # 表单显式给了目的地（非空白）：信任用户（不套白名单），只做"市"后缀归一
        b["destination"] = raw_dest.removesuffix("市")
    else:          # 由规则/LLM 推断出来的目的地：必须在白名单里，否则丢弃去追问
        b["destination"] = _clean_destination(b.get("destination"))
    if b["destination"] in REGION_ALIASES or b["destination"] in ("云南",):
        b["destination"] = REGION_ALIASES.get(b["destination"], "云南环线")
        b["trip_type"] = "region"
    elif b["destination"] in ROUTES:
        b["trip_type"] = "region"
    b["assumptions"], b["warnings"], b["questions"] = [], [], []
    # --- 归一化：LLM / 表单送来的值先洗成 Brief 期望的类型，脏值丢弃（不猜），
    #     否则后面的 int()/float()/set() 会直接崩（曾出现 budget="平民价" → 400） ---
    b["days"] = _to_number(b.get("days"))
    people = _to_number(b.get("people"))
    b["people"] = int(people) if people is not None else None
    budget_raw = b.get("budget")
    budget_num = _to_number(budget_raw)
    if budget_raw is not None and budget_num is None:
        # 预算写成档位词（"平民价"/"宽裕"）：识别成档位，数值留空交给后面按档位估算
        for tier, words in TIER_WORDS:
            if any(w in str(budget_raw) for w in words):
                b["budget_tier"] = b.get("budget_tier") or tier
                break
        b["assumptions"].append(f"预算写法非数字（{budget_raw}），按档位估算")
    b["budget"] = int(budget_num) if budget_num is not None else None
    b["interests"] = _to_str_list(b.get("interests"))
    b["avoid"] = _to_str_list(b.get("avoid"))
    b["pace"] = b.get("pace") if b.get("pace") in ("slow", "normal", "fast") else None
    b["popularity_pref"] = (b.get("popularity_pref") if b.get("popularity_pref") in ("cold", "hot", "any")
                            else "any")
    b["budget_tier"] = b.get("budget_tier") if b.get("budget_tier") in BUDGET_TIERS else None
    # --- 拦截层：非法/不支持/无目的地 ---
    if text and len(re.findall(r"[\u4e00-\u9fa5]", text)) < 2 and not b["destination"]:
        raise ValueError("无法理解需求，请重新描述（例如：成都4天2人预算6000）")
    if b["destination"] in UNSUPPORTED_DESTINATIONS:
        raise ValueError(f"暂不支持目的地「{b['destination']}」，目前支持中国城市旅行")
    is_region = b.get("trip_type") == "region"
    if is_region and b["days"] is not None and float(b["days"]) > 0 \
            and float(b["days"]) < ROUTES[b["destination"]]["hard_min_days"]:
        rec = ROUTES[b["destination"]]["recommend_days"]
        raise ValueError(f"「{b['destination']}」是多节点线路游，{int(float(b['days']))}天明显不够，"
                         f"建议至少{rec[0]}天（推荐{rec[0]}-{rec[1]}天），请增加天数或改选其中一个城市")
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
    if is_region and b["days"] is None:
        b["questions"].append(f"{b['destination']}计划玩几天？（区域线路按天数排节点，"
                              f"推荐{ROUTES[b['destination']]['recommend_days'][0]}-"
                              f"{ROUTES[b['destination']]['recommend_days'][1]}天）")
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
    b["days"] = max(1, min(20 if is_region else 10, math.ceil(float(b["days"]))))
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
    if is_region:
        route = ROUTES[b["destination"]]
        if not b.get("transport_mode"):
            b["transport_mode"] = route["default_mode"]
            b["assumptions"].append("出行方式未说，默认"
                + {"self_drive":"自驾","charter":"包车","group":"跟团","public":"公共交通"}[b["transport_mode"]])
        if b["transport_mode"] == "public":
            b["warnings"].append("公共交通班次无法在此精确排定，骨架按驾车里程估算，"
                                 "实际请另查班次；区域游更建议包车/自驾")
        if b["transport_mode"] == "group":
            b["warnings"].append("跟团行程灵活性低，骨架为参考线路，实际以旅行社行程为准")
        if b["constraints"].get("vehicle_unbooked"):
            b["warnings"].append("车辆未落实：先出骨架，出发前务必先租车/订包车")
        if b["constraints"].get("duku"):
            b["warnings"].append("独库公路开放时间每年不固定（通常6-10月），出发前查官方公告，"
                                 "未开放时改走高速绕行")
        season = b.get("season") or ""
        month = int(season[:-1]) if season.endswith("月") and season[:-1].isdigit() else None
        if season == "冬季" or month in (12, 1, 2):
            b["warnings"].append("冬季出行：山区/北疆有冰雪路面，备防滑链、预留机动时间，"
                                 "部分景点可能关闭")
        if season == "雨季" or month in (7, 8):
            if route["plateau"]:
                b["warnings"].append("雨季高原山区有塌方落石风险，预留机动日，关注路况公告")
        if route["plateau"] and (b["travelers"].get("elderly")
                                 or b["travelers"].get("child_age") is not None
                                 or b["constraints"].get("altitude_concern")):
            b["warnings"].append("高原提醒：老人/孩子/怕高反者建议提前适应、备氧气与药品，"
                                 "不适立即下撤就医；驾驶上限已收紧")
            if b["pace"] == "fast":
                b["pace"] = "normal"
                b["warnings"].append("高原长线不建议特种兵节奏，已收紧为适中")
        rec = route["recommend_days"]
        if b["days"] < rec[0]:
            b["warnings"].append(f"天数偏紧：{b['destination']}推荐{rec[0]}-{rec[1]}天，"
                                 "已按精选取舍生成，驾驶与海拔告警请重点看")
    if b["constraints"].get("transport_unbooked"):
        b["warnings"].append("机票未订：先出骨架，订票后按到达/离开时段再细化首尾日")
    if b["destination"] in COASTAL_CITIES and "海滨" not in b["interests"]:
        b["interests"].append("海滨")
        b["assumptions"].append("海滨城市默认优先海滨景点")
    if not is_region and b["destination"] not in SAMPLE and not config.AMAP_KEY:
        raise ValueError(f"已识别目的地「{b['destination']}」，但当前为示例降级模式（未配置高德Key），"
                         f"仅支持{'/'.join(CITIES)}；配置AMAP_KEY后可规划任意城市")
    return b

