"""需求解析（节点子模块）：规则打底 + LLM 补扩展字段 → Brief。"""
import json
import re
from datetime import date

from app.core import config
from app.core.llm import deepseek
from ...models import (ACTIVITY_WORDS, BUDGET_TIERS, DAY_END, DAY_START, INTEREST_WORDS, REGION_ALIASES, ROUTES, SAMPLE,
                       TIER_WORDS, UNSUPPORTED_DESTINATIONS, ClarificationNeeded, known_destinations)

# =====================================================================
# 1) 需求解析：规则打底 + LLM 补扩展字段（必去点/占用时段/午休/每日车程上限）
# =====================================================================
FORM_FIELDS = ("destination", "days", "people", "budget", "budget_per_person", "pace", "interests", "avoid",
               "scope", "scope_area", "keywords",
               "must_see", "popularity_pref", "transport_mode",
               "room_price", "meal_price", "start_date")
_CN = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

BRIEF_PROMPT = """你是旅行需求解析器。把用户的话解析为 JSON，只填用户明确说过的，没说的填 null（数组填 []）。
结构：
{"destination":"城市名(锚点/唯一城市)","days":整数,"people":整数,"budget":整数总预算,"budget_per_person":整数每人预算,
 "scope":"single_city|multi_city","scope_area":"周边几个省","keywords":["打铁花","商业街"],"pace":"slow|normal|fast",
 "popularity_pref":"cold|hot","transport_mode":"driving|transit|walking",
 "interests":["从 自然/人文/美食/购物/摄影/海滨/室内/夜景 选"],"avoid":["不想去的原词"],
 "must_see":["点名必须去的景点原名"],"blocked":[{"day":1,"start":"15:00","end":"23:00","title":"回酒店"}],
 "day_start":"HH:MM","day_end":"HH:MM","lunch_break_min":整数,"max_drive_min":整数,"diet":["忌口原话"],
 "room_price":整数(元/间/晚，用户说的实际住宿价),"meal_price":整数(元/人/天，用户说的实际餐饮标准),"start_date":"YYYY-MM-DD(出发日)"}
规则："第一天下午3点前回酒店"→blocked day1 15:00-23:00；"每天开车不超过1.5小时"→max_drive_min=90；
"中午回酒店午休1小时"→lunch_break_min=60；没说 pace 填 null。
"每个人预算1000"/"人均1000"→budget_per_person=1000 且 budget 填 null（不要自己乘人数，程序会换算）；budget 只填用户明确说的总预算。
"周边几个省/附近几个省/顺路去周边玩"→scope=multi_city、scope_area 填原话、destination 填锚点城市；只提一个城市→scope=single_city。
"打铁花/汉服/滑雪/看演出"这类具体玩法→keywords。
"冷门/小众/人少"→popularity_pref=cold；"热门/网红"→hot；"自驾/开车"→transport_mode=driving；"公交/地铁/公共交通"→transit；"步行/走路"→walking。用户原话：{text}"""


def _int(v, default=None):
    """宽松整数：'3天'/3/3.0 → 3。"""
    try:
        return int(float(str(v).strip().rstrip("天个人元分时")))
    except Exception:
        return default


def _str_list(v):
    """列表归一化：str → [str]（按标点/空格切），去空去重。"""
    if isinstance(v, str):
        v = re.split(r"[,，、;；\s]+", v)
    out = []
    for x in v or []:
        s = str(x).strip()
        if s and s not in out:
            out.append(s)
    return out


def _hhmm(v, default):
    """'9:00' → '09:00'；不合法给 default。"""
    m = re.fullmatch(r"(\d{1,2})[:：](\d{2})", str(v or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else default


def _rule_parse(text):
    """规则解析（无 Key 兜底）：目的地/天数/人数/预算/节奏/兴趣/必去/午休/车程上限。"""
    d = {}
    # 目的地：优先取"必去"之前提到的城市（避免"必去中山陵"被认成目的地中山），再取最早出现、名字更长的
    must_pos = text.find("必去")
    cands = []
    for name in known_destinations():
        i = text.find(name)
        if i < 0:
            continue
        cands.append((1 if (must_pos >= 0 and i > must_pos) else 0, i, -len(name), name))
    if cands:
        d["destination"] = min(cands)[3]
    m = re.search(r"(\d+|[一二两三四五六七八九十])\s*天", text)
    if m:
        d["days"] = _CN.get(m.group(1)) or int(m.group(1))
    m = re.search(r"(\d+|[一二两三四五六七八九十])\s*人", text)
    if m:
        d["people"] = _CN.get(m.group(1)) or int(m.group(1))
    m = re.search(r"(?:每人|每个人|人均|一个人)[^\d]{0,6}?(\d+(?:\.\d+)?)", text)
    if m:
        d["budget_per_person"] = int(float(m.group(1)))
    elif re.search(r"预算\s*(\d+(?:\.\d+)?)\s*万", text):
        m = re.search(r"预算\s*(\d+(?:\.\d+)?)\s*万", text)
        d["budget"] = int(float(m.group(1)) * 10000)
    else:
        m = re.search(r"(?:预算|花费|总价)\s*(-?\d+)", text) or re.search(r"(-?\d+)\s*元", text)
        if m:
            d["budget"] = int(m.group(1))
    for tier, words in TIER_WORDS.items():
        if any(w in text for w in words):
            d["budget_tier"] = tier
            break
    if any(w in text for w in ("特种兵", "紧凑", "暴走")):
        d["pace"] = "fast"
    elif any(w in text for w in ("慢一点", "慢节奏", "悠闲", "轻松", "不累")):
        d["pace"] = "slow"
    if any(w in text for w in ("冷门", "小众", "人少")):
        d["popularity_pref"] = "cold"
    elif any(w in text for w in ("热门", "网红")):
        d["popularity_pref"] = "hot"
    if any(w in text for w in ("自驾", "开车")):
        d["transport_mode"] = "driving"
    elif any(w in text for w in ("公交", "地铁", "公共交通", "坐车")):
        d["transport_mode"] = "transit"
    elif any(w in text for w in ("步行", "走路")):
        d["transport_mode"] = "walking"
    m = re.search(r"(周边|附近|旁边|周围)[^，。；]{0,6}?省|(?:几个|两三个|其他)省", text)
    if m:
        d["scope"] = "multi_city"
        d["scope_area"] = m.group(0)[:30]
    d["interests"] = [k for k, ws in INTEREST_WORDS.items() if any(w in text for w in ws)]
    d["keywords"] = [w for w in ACTIVITY_WORDS if w in text]
    d["avoid"] = re.findall(r"(?:不要|不想去|别去|避开)([\u4e00-\u9fa5]{2,6})", text)
    m = re.search(r"(?:必去|必到|必须去|一定要去|务必去)([^，。；,;]+)", text)
    if m:
        d["must_see"] = [x.strip() for x in re.split(r"[和、与及]", m.group(1)) if 1 < len(x.strip()) <= 12]
    m = re.search(r"午休\s*(\d+(?:\.\d+)?)\s*(?:小时|h)", text)
    if m:
        d["lunch_break_min"] = int(float(m.group(1)) * 60)
    elif "午休" in text:
        d["lunch_break_min"] = 60
    def _hour(prefix, h):
        """'下午'+2 → 14；'晚上'+8 → 20；无前缀原样。"""
        h = int(h)
        return h + 12 if prefix in ("下午", "晚上") and h < 12 else h

    for m in re.finditer(r"第([一二两三四五六七八九十\d]+)天.{0,4}?(下午|晚上|上午|早上|中午)?(\d{1,2})点前(?:回|结束)", text):
        d.setdefault("blocked", []).append({"day": _CN.get(m.group(1)) or int(m.group(1)),
                                            "start": f"{_hour(m.group(2), m.group(3)):02d}:00",
                                            "end": "23:00", "title": "回酒店/结束"})
    for m in re.finditer(r"第([一二两三四五六七八九十\d]+)天.{0,4}?(下午|晚上|上午|早上|中午)?(\d{1,2})点.{0,2}?(?:到|至|-)\s*(\d{1,2})点", text):
        d.setdefault("blocked", []).append({"day": _CN.get(m.group(1)) or int(m.group(1)),
                                            "start": f"{_hour(m.group(2), m.group(3)):02d}:00",
                                            "end": f"{_hour(m.group(2), m.group(4)):02d}:00", "title": "占用"})
    m = re.search(r"开车不超过\s*(\d+(?:\.\d+)?)\s*(?:小时|h)", text)
    if m:
        d["max_drive_min"] = int(float(m.group(1)) * 60)
    else:
        m = re.search(r"开车不超过\s*(\d+)\s*分钟", text)
        if m:
            d["max_drive_min"] = int(m.group(1))
    # 用户给的真实单价（覆盖档位估算）：住宿 元/间/晚
    m = (re.search(r"(?:住宿|酒店|民宿|房价|住)[^，。；\d]{0,8}(\d+)\s*元?\s*(?:/|每)?\s*(?:间)?\s*(?:每晚|一晚|晚|夜)", text)
         or re.search(r"(?:住)[^，。；\d]{0,8}(\d+)\s*元?\s*一?晚", text))
    if m:
        d["room_price"] = int(m.group(1))
    # 餐饮 元/人/天
    m = (re.search(r"(?:餐饮|吃饭|餐费|伙食)[^，。；\d]{0,8}(\d+)\s*元?\s*(?:/|每)?\s*(?:人)?\s*(?:/)?\s*(?:每天|一天|天|人天)", text)
         or re.search(r"(?:每人每天|每人一天|人均每天)[^，。；\d]{0,6}(\d+)\s*元?", text))
    if m:
        d["meal_price"] = int(m.group(1))
    # 出发日期：YYYY-MM-DD 或 M月D日（已过的自动算明年）
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        d["start_date"] = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    else:
        m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text)
        if m:
            y = date.today().year
            sd = None
            for yy in (y, y + 1):
                try:
                    cand = date(yy, int(m.group(1)), int(m.group(2)))
                except ValueError:
                    continue
                if cand >= date.today():
                    sd = cand
                    break
            if sd:
                d["start_date"] = sd.isoformat()
    return d


def _llm_parse(text):
    """DeepSeek JSON 模式解析扩展字段；无 Key/失败返回 {}。"""
    if not (config.DEEPSEEK_KEY and text):
        return {}
    try:
        raw = deepseek(BRIEF_PROMPT.replace("{text}", text), max_tokens=1200, json_mode=True)
        s = raw.strip()
        if s.startswith("```"):
            s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
            s = re.sub(r"\s*```$", "", s)
        i, j = s.find("{"), s.rfind("}")
        return json.loads(s[i:j + 1]) if i >= 0 else {}
    except Exception:
        return {}


def parse_brief(raw):
    """入口：raw（text+表单）→ Brief；缺关键信息抛 ClarificationNeeded，非法抛 ValueError。"""
    raw = raw or {}
    text = str(raw.get("text") or "").strip()
    b = _rule_parse(text) if text else {}
    llm = _llm_parse(text) if text else {}             # LLM 只补规则没认出来的字段（质量优先，保留）
    for k, v in llm.items():                       # LLM 只补规则没认出来的字段
        if v not in (None, "", []) and not b.get(k):
            b[k] = v
    for k in FORM_FIELDS:                          # 表单显式填的最优先
        v = raw.get(k)
        if isinstance(v, str):
            v = v.strip()
        if v not in (None, "", []):
            b[k] = v
    b["text"] = text
    b["parse_source"] = "llm+rule" if llm else "rule"
    dest = str(b.get("destination") or "").strip().removesuffix("市")
    b["destination"] = REGION_ALIASES.get(dest, dest)
    b["trip_type"] = "region" if b["destination"] in ROUTES else "city"
    for k in ("interests", "avoid", "must_see", "diet"):
        b[k] = _str_list(b.get(k))
    b["blocked"] = [{"day": max(1, _int(x.get("day"), 1)), "start": _hhmm(x.get("start"), "00:00"),
                     "end": _hhmm(x.get("end"), "00:00"), "title": str(x.get("title") or "占用")}
                    for x in (b.get("blocked") or []) if isinstance(x, dict) and x.get("start") and x.get("end")]
    b["day_start"] = _hhmm(b.get("day_start"), DAY_START)
    b["day_end"] = _hhmm(b.get("day_end"), DAY_END)
    b["lunch_break_min"] = max(0, _int(b.get("lunch_break_min"), 0) or 0)
    b["max_drive_min"] = _int(b.get("max_drive_min"))
    b["pace"] = b.get("pace") if b.get("pace") in ("slow", "normal", "fast") else "normal"
    b["assumptions"] = []
    b["days"], b["people"], b["budget"] = _int(b.get("days")), _int(b.get("people")), _int(b.get("budget"))
    if b.get("scope") == "multi_city" or b.get("trip_type") == "multi_city":
        # 多城场景常见"在成都玩2天…总共5天"：取句中最大的天数当总天数
        ds = []
        for m in re.finditer(r"(\d+|[一二两三四五六七八九十]+)\s*天", text or ""):
            v = _CN.get(m.group(1)) or (int(m.group(1)) if m.group(1).isdigit() else None)
            if v:
                ds.append(v)
        if ds and (b["days"] is None or max(ds) > b["days"]):
            b["days"] = max(ds)

    if b["destination"] in UNSUPPORTED_DESTINATIONS:
        raise ValueError(f"暂不支持目的地「{b['destination']}」，目前支持中国城市/国内环线")
    if b["days"] is not None and b["days"] <= 0:
        raise ValueError("天数必须为正数")
    if b["budget"] is not None and b["budget"] < 0:
        raise ValueError("预算不能为负数")
    if b["trip_type"] == "region" and b["days"] and b["days"] < ROUTES[b["destination"]]["hard_min_days"]:
        rec = ROUTES[b["destination"]]["recommend_days"]
        raise ValueError(f"「{b['destination']}」是多节点线路游，{b['days']}天不够，建议至少{rec[0]}天")
    if not b["destination"]:
        raise ClarificationNeeded(b, ["想去哪个城市？"])
    if not b["days"]:
        raise ClarificationNeeded(b, ["计划玩几天？"])
    b["days"] = min(15, int(b["days"]))
    b["people"] = max(1, min(20, b["people"] or 2))
    # 人均预算口径：LLM/规则只报"每人 X 元"，这里统一换成总预算（业务上预算=总花费）
    per = _int(b.get("budget_per_person"))
    if per and per > 0 and b["budget"] in (None, per):
        b["budget"] = per * b["people"]
        b["assumptions"].append(f"预算按每人{per}元×{b['people']}人=总{b['budget']}元")
    b["budget_per_person"] = per
    b["scope"] = b.get("scope") if b.get("scope") in ("single_city", "multi_city") else "single_city"
    b["scope_area"] = str(b.get("scope_area") or "").strip()[:40]
    b["keywords"] = _str_list(b.get("keywords"))
    b["room_price"] = _int(b.get("room_price"))
    b["meal_price"] = _int(b.get("meal_price"))
    b["room_price"] = b["room_price"] if (b["room_price"] or 0) > 0 else None
    b["meal_price"] = b["meal_price"] if (b["meal_price"] or 0) > 0 else None
    sd = str(b.get("start_date") or "").strip()
    b["start_date"] = sd if re.fullmatch(r"\d{4}-\d{2}-\d{2}", sd) else None
    if b["room_price"] or b["meal_price"]:
        b["assumptions"].append(
            "按你给的实际价格算：" + "、".join(
                [f"住宿{b['room_price']}元/间/晚" if b["room_price"] else "",
                 f"餐饮{b['meal_price']}元/人/天" if b["meal_price"] else ""]).strip("、"))
    if not b["start_date"]:
        b["assumptions"].append("未给出发日期：不做闭馆日校验（开放时间以高德候选池标注为准）")
    b["scope"] = "multi_city" if (b["scope_area"] and b["scope"] == "single_city") else b["scope"]
    tier = b.get("budget_tier") if b.get("budget_tier") in BUDGET_TIERS else "标准"
    b["budget_tier"] = tier
    if b["budget"] is None:
        b["budget"] = BUDGET_TIERS[tier] * b["people"] * b["days"]
        b["assumptions"].append(f"预算按{tier}档{BUDGET_TIERS[tier]}元/人/天估算")
    if b["trip_type"] == "city" and not config.AMAP_KEY and b["destination"] not in SAMPLE:
        raise ValueError(f"已识别目的地「{b['destination']}」，但当前为示例降级模式（未配置高德Key），"
                         f"仅支持{'/'.join(SAMPLE)}")
    return b


