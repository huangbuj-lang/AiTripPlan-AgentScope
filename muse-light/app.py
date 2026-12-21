#!/usr/bin/env python3
"""智能旅行规划·最轻量版：只做工作流+前端。
工作流：需求输入→Brief校验→高德召回/缓存/示例降级→确定性打分排日（含交通时长
计入pace上限、跨天惩罚与换序优化）预算校验→骨架先出(SSE，含transport明细)
→DeepSeek表达1次→校验+评审1次→结果页。
密钥走环境变量 AMAP_KEY/DEEPSEEK_API_KEY，无Key降级标注。启动：python3 app.py
"""
import hashlib, json, math, os, re, sys, threading, time, traceback, urllib.parse, urllib.request, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "vendor"))
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

AMAP_KEY = os.getenv("AMAP_KEY", "")
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")
def _writable_dir(name):
    # Vercel 等只读文件系统下回退 /tmp
    for cand in (BASE / name, Path("/tmp") / f"trip-light-{name}"):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".probe"; probe.write_text("ok"); probe.unlink()
            return cand
        except OSError:
            continue
    return Path("/tmp")
CACHE_DIR = _writable_dir("cache")
LOG_DIR = _writable_dir("logs")

def emit_log(rec):
    """结构化日志：stdout（Vercel 运行日志可见）+ 文件（本地回放）。"""
    line = json.dumps(rec, ensure_ascii=False, default=str)
    print(line, flush=True)
    try:
        with open(LOG_DIR / "plan.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass

# 示例数据（无高德Key降级）：name,tags,popularity(0-10),rating,ticket,hours,intensity,lng,lat,area
_RAW = {
"成都": [
 ("大熊猫繁育研究基地",["自然","亲子"],9.5,4.8,55,4,2,104.144,30.733,"北郊"),
 ("宽窄巷子",["老街","美食","购物","本地"],9.0,4.6,0,2,1,104.056,30.663,"市中心"),
 ("锦里",["老街","美食","购物"],8.8,4.5,0,2,1,104.049,30.646,"市中心"),
 ("太古里",["购物","美食"],8.6,4.6,0,2,1,104.083,30.654,"市中心"),
 ("武侯祠",["历史","室内"],8.2,4.6,50,2,1,104.047,30.645,"市中心"),
 ("杜甫草堂",["历史","自然","室内"],7.8,4.6,50,2,1,104.029,30.660,"西郊"),
 ("文殊院",["历史","老街"],7.0,4.6,0,1.5,1,104.074,30.676,"市中心"),
 ("人民公园",["自然","老街"],6.5,4.5,0,2,1,104.063,30.657,"市中心"),
 ("青羊宫",["历史"],5.5,4.4,10,1.5,1,104.039,30.660,"西郊"),
 ("浣花溪公园",["自然"],4.5,4.5,0,2,1,104.033,30.663,"西郊"),
 ("望江楼公园",["自然","历史"],4.0,4.4,20,2,1,104.087,30.639,"东郊"),
 ("白鹭湾湿地公园",["自然"],3.0,4.3,0,3,1,104.148,30.579,"南郊"),
 ("兴隆湖湿地公园",["自然"],3.5,4.4,0,3,1,104.071,30.432,"南郊"),
 ("龙泉山城市森林公园",["自然"],3.2,4.2,0,4,2,104.275,30.560,"东郊"),
 ("都江堰",["自然","历史"],8.8,4.8,80,5,2,103.619,31.002,"远郊"),
 ("青城山",["自然"],8.5,4.7,80,6,3,103.567,30.900,"远郊"),
],
"西安": [
 ("兵马俑",["历史"],9.6,4.8,120,4,2,109.279,34.385,"远郊"),
 ("大唐不夜城",["老街","美食","购物"],9.0,4.5,0,2,1,108.964,34.214,"南郊"),
 ("回民街",["美食","老街","购物","本地"],8.8,4.3,0,2,1,108.939,34.267,"市中心"),
 ("西安城墙",["历史"],8.5,4.6,54,3,2,108.945,34.260,"市中心"),
 ("大雁塔",["历史"],8.6,4.6,40,2,1,108.964,34.219,"南郊"),
 ("陕西历史博物馆",["历史","室内"],8.8,4.8,0,3,1,108.954,34.225,"南郊"),
 ("小雁塔",["历史","自然"],5.0,4.5,0,2,1,108.941,34.240,"市中心"),
 ("大明宫国家遗址公园",["历史","自然"],4.5,4.4,60,3,1,108.962,34.297,"北郊"),
 ("曲江池遗址公园",["自然"],4.0,4.4,0,2,1,108.973,34.205,"南郊"),
 ("终南山南五台",["自然"],4.2,4.5,45,5,3,108.933,34.017,"远郊"),
 ("翠华山",["自然"],3.8,4.3,65,5,2,109.008,33.983,"远郊"),
],
"杭州": [
 ("西湖",["自然","摄影"],9.8,4.9,0,4,1,120.149,30.245,"市中心"),
 ("灵隐寺",["历史","自然"],9.0,4.7,75,3,2,120.101,30.240,"西郊"),
 ("河坊街",["老街","美食","购物"],8.5,4.3,0,2,1,120.169,30.244,"市中心"),
 ("西溪湿地",["自然"],7.5,4.6,80,4,1,120.063,30.272,"西郊"),
 ("龙井村",["自然","老街"],6.0,4.5,0,3,2,120.098,30.221,"西郊"),
 ("九溪烟树",["自然"],4.5,4.6,0,3,2,120.122,30.203,"西郊"),
 ("云栖竹径",["自然"],3.5,4.6,8,2,1,120.095,30.188,"西郊"),
 ("良渚古城遗址公园",["历史","自然"],5.5,4.6,60,4,1,119.990,30.392,"北郊"),
 ("小河直街",["老街"],5.0,4.4,0,2,1,120.145,30.310,"北郊"),
 ("宋城",["亲子"],7.8,4.4,300,5,1,120.096,30.164,"南郊"),
],
"北京": [
 ("故宫",["历史"],9.8,4.9,60,5,2,116.397,39.918,"市中心"),
 ("天安门广场",["历史"],9.5,4.8,0,1.5,1,116.397,39.903,"市中心"),
 ("颐和园",["自然","历史"],9.2,4.8,30,4,2,116.275,39.999,"西北郊"),
 ("八达岭长城",["历史","自然"],9.4,4.8,40,6,3,116.016,40.431,"远郊"),
 ("南锣鼓巷",["老街","美食","购物"],8.6,4.3,0,2,1,116.403,39.937,"市中心"),
 ("天坛",["历史","自然"],8.4,4.7,34,3,1,116.410,39.882,"南城"),
 ("什刹海",["老街","自然"],7.5,4.5,0,2,1,116.386,39.941,"市中心"),
 ("景山公园",["自然","摄影"],6.0,4.6,10,1.5,1,116.396,39.925,"市中心"),
 ("奥林匹克森林公园",["自然"],5.0,4.5,0,3,1,116.393,40.017,"北郊"),
 ("百望山森林公园",["自然"],3.5,4.4,6,3,2,116.262,40.022,"西北郊"),
 ("雁栖湖",["自然"],5.5,4.5,45,4,1,116.677,40.397,"远郊"),
],
"三亚": [
 ("亚龙湾海滩",["海滨","自然"],9.2,4.7,0,4,1,109.642,18.222,"海湾"),
 ("蜈支洲岛",["海滨","自然"],9.0,4.6,144,6,2,109.762,18.309,"海岛"),
 ("天涯海角",["海滨","历史"],8.8,4.5,81,3,1,109.357,18.294,"西海岸"),
 ("大东海",["海滨","自然"],8.5,4.5,0,3,1,109.519,18.221,"市中心"),
 ("南山文化旅游区",["历史","自然"],8.7,4.7,129,5,2,109.211,18.306,"西海岸"),
 ("椰梦长廊",["海滨","自然"],7.5,4.5,0,2,1,109.486,18.271,"市中心"),
 ("鹿回头公园",["自然"],7.0,4.4,0,2,2,109.520,18.214,"市中心"),
 ("第一市场",["美食","老街"],7.8,4.3,0,2,1,109.510,18.253,"市中心"),
 ("后海村",["海滨","老街"],6.5,4.4,0,3,1,109.759,18.282,"海湾"),
 ("太阳湾公路",["海滨","自然","摄影"],5.5,4.6,0,2,1,109.668,18.205,"海湾"),
 ("小东海",["海滨","自然"],4.5,4.5,0,3,1,109.540,18.205,"市中心"),
 ("三亚湾红树林",["自然"],4.0,4.3,0,2,1,109.487,18.290,"市中心"),
],
"重庆": [
 ("洪崖洞",["老街","美食","摄影"],9.3,4.6,0,2,1,106.575,29.562,"市中心"),
 ("解放碑",["购物","老街"],8.8,4.5,0,2,1,106.577,29.557,"市中心"),
 ("磁器口古镇",["老街","美食"],8.6,4.4,0,3,1,106.447,29.579,"西郊"),
 ("长江索道",["摄影"],8.4,4.5,20,1.5,1,106.584,29.558,"市中心"),
 ("李子坝轻轨站",["摄影"],8.0,4.4,0,1,1,106.538,29.555,"市中心"),
 ("山城步道",["老街","自然"],6.5,4.6,0,2,2,106.565,29.552,"市中心"),
 ("鹅岭二厂",["老街","摄影"],6.0,4.4,0,2,1,106.532,29.556,"市中心"),
 ("南山一棵树",["自然","摄影"],5.5,4.5,30,2,2,106.595,29.536,"南岸"),
 ("重庆中国三峡博物馆",["历史","室内"],7.0,4.7,0,3,1,106.550,29.564,"市中心"),
 ("缙云山",["自然"],5.0,4.5,12,4,2,106.395,29.833,"北郊"),
],
}
SAMPLE = {c: [dict(name=n, tags=t, popularity=p, rating=r, ticket=tk, hours=h,
                   intensity=i, lng=lng, lat=lat, area=a, source="sample")
              for n,t,p,r,tk,h,i,lng,lat,a in rows] for c, rows in _RAW.items()}
CITIES = list(SAMPLE)
KNOWN_CITIES = CITIES + """重庆 上海 广州 深圳 南京 苏州 厦门 青岛 大连 天津 长沙 武汉 郑州 洛阳 开封
昆明 大理 丽江 贵阳 桂林 三亚 海口 哈尔滨 沈阳 长春 石家庄 太原 呼和浩特 合肥 福州 南昌 济南
兰州 银川 西宁 乌鲁木齐 拉萨 南宁 珠海 中山 佛山 东莞 无锡 宁波 温州 绍兴 嘉兴 扬州 徐州
烟台 威海 潍坊 泉州 漳州 洛阳 敦煌 张家界 黄山 峨眉山 九寨沟 香格里拉 西双版纳 阳朔 凤凰""".split()

# ===== 理解层（架构）=====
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

class ClarificationNeeded(ValueError):
    """关键字段缺失：不生成、不静默默认，返回追问与已识别信息。"""
    def __init__(self, brief, questions):
        super().__init__("需要补充信息：" + "；".join(questions))
        self.brief, self.questions = brief, questions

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
    if not DEEPSEEK_KEY:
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
    if b["destination"] not in SAMPLE and not AMAP_KEY:
        raise ValueError(f"已识别目的地「{b['destination']}」，但当前为示例降级模式（未配置高德Key），"
                         f"仅支持{'/'.join(CITIES)}；配置AMAP_KEY后可规划任意城市")
    return b


def _amap_search(city, keyword):
    q = urllib.parse.urlencode({"key":AMAP_KEY, "keywords":keyword, "city":city,
                                "citylimit":"true", "offset":25, "page":1, "extensions":"all"})
    req = urllib.request.Request(f"https://restapi.amap.com/v3/place/text?{q}")
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode())
    out = []
    for p in data.get("pois", []):
        try:
            lng, lat = [float(x) for x in p["location"].split(",")]
        except Exception:
            continue
        typ = p.get("type", "")
        tags = [t for t, ws in INTEREST_WORDS.items() if any(w in typ + p["name"] for w in ws)] or ["自然"]
        biz = p.get("biz_ext") or {}
        out.append(dict(name=p["name"], tags=tags, popularity=6.0,
                        rating=float(biz.get("rating") or 4.3),
                        ticket=float(biz.get("cost") or 0), hours=2.5, intensity=1,
                        lng=lng, lat=lat, area=p.get("adname", ""), source="amap"))
    return out

def recall(brief, log):
    city = brief["destination"]
    cache_file = CACHE_DIR / (hashlib.md5(city.encode()).hexdigest() + ".json")
    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < 7 * 86400:
        log("recall", cache="hit")
        return json.loads(cache_file.read_text()), "cache"
    if AMAP_KEY:
        keywords = ["景点", "公园", "博物馆", "古街"]
        if "自然" in brief["interests"]:
            keywords += ["湿地公园", "森林公园"]
        try:
            with ThreadPoolExecutor(max_workers=3) as ex:
                results = list(ex.map(lambda k: _amap_search(city, k), keywords))
            seen, pois = set(), []
            for r in results:
                for p in r:
                    if p["name"] not in seen:
                        seen.add(p["name"]); pois.append(p)
            if pois:
                try: cache_file.write_text(json.dumps(pois, ensure_ascii=False))
                except OSError: pass
                log("recall", source="amap", calls=len(keywords), pois=len(pois))
                return pois, "amap"
        except Exception as e:
            log("recall", source="amap_failed", error=str(e)[:120])
    log("recall", source="sample", pois=len(SAMPLE.get(city, [])))
    return SAMPLE.get(city, []), "sample"

def effective_pace(brief):
    """节奏上限 = pace 档位 ∩ 出行人/场景约束（老人/午睡/无障碍收紧）。"""
    max_pts, max_int, max_hrs = PACE.get(brief.get("pace") or "normal", PACE["normal"])
    c, t = brief.get("constraints") or {}, brief.get("travelers") or {}
    if t.get("elderly") or c.get("accessibility"):
        max_pts, max_int, max_hrs = min(max_pts, 2), min(max_int, 2), min(max_hrs, 6)
    if c.get("nap") or (t.get("child_age") is not None and t["child_age"] <= 3):
        max_pts, max_hrs = min(max_pts, 2), min(max_hrs, 7)
    if c.get("arrive_slot") or c.get("depart_slot") or c.get("business_trip"):
        max_hrs = min(max_hrs, 8)
    return max_pts, max_int, max_hrs

def score(poi, brief):
    """打分架构：兴趣命中 - 避开惩罚 + 热门偏好 + 目的地类型/场景权重。"""
    s = poi["rating"] * 2
    tags = set(poi["tags"]); c = brief.get("constraints") or {}
    s += 6 * len(tags & set(brief.get("interests") or []))
    s -= 14 * len(tags & set(brief.get("avoid") or []))
    if brief.get("popularity_pref") == "cold":
        s += (10 - poi["popularity"]) * 1.2
    elif brief.get("popularity_pref") == "hot":
        s += poi["popularity"] * 0.8
    else:
        s += poi["popularity"] * 0.3
    if brief.get("destination") in COASTAL_CITIES:
        s += 8 if "海滨" in tags else -3
    if c.get("indoor"):
        s += 8 if "室内" in tags else -4
    if c.get("food_only"):
        s += 10 if "美食" in tags else -6
    if c.get("sunrise") or "摄影" in (brief.get("interests") or []):
        s += 5 if "摄影" in tags or "自然" in tags else 0
    if (brief.get("travelers") or {}).get("honeymoon"):
        s += 4 if "海滨" in tags or "自然" in tags else -4 if "购物" in tags else 0
    if c.get("accessibility") or (brief.get("travelers") or {}).get("elderly"):
        s -= 4 * max(0, poi["intensity"] - 1)
    return round(s, 2)

def dist_km(a, b):
    R = 6371
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dphi = math.radians(b["lat"] - a["lat"]); dl = math.radians(b["lng"] - a["lng"])
    h = math.sin(dphi/2)**2 + math.cos(p1) * math.cos(p2) * math.sin(dl/2)**2
    return 2 * R * math.asin(math.sqrt(h))

PACE = {"slow": (2, 3, 7), "normal": (3, 5, 9), "fast": (4, 7, 11)}

# ---- 交通计算 ----
# 住宿锚点：已排景点坐标的经纬度中位数（抗远郊离群点），只是估算住宿区，
# 不是具体酒店，不编造酒店名。无 AMAP_KEY 时逐段用直线距离×绕路系数+城市
# 速度模型估算（source=estimate）；有 Key 时只对最终骨架段调高德驾车路线
# （选驾车而非公交：无需城市编码、时长口径稳定；代价是不反映公交班次），
# 并发上限4+进程内缓存（含失败缓存，避免逐段串行重试），失败降级估算。
TRANSPORT_WARN_MINUTES = 45
TRANSPORT_WARN_KM = 15
DETOUR_FACTOR = 1.3
_ROUTE_CACHE = {}

def _median(vals):
    s = sorted(vals); n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2

def lodging_anchor(pois_or_days):
    pois = []
    for x in pois_or_days or []:
        pois.extend(x) if isinstance(x, (list, tuple)) else pois.append(x)
    pois = [p for p in pois if p and p.get("lng") is not None]
    if not pois:
        return None
    return {"name": "住宿锚点（估算）", "lng": round(_median([p["lng"] for p in pois]), 5),
            "lat": round(_median([p["lat"] for p in pois]), 5),
            "area": "估算住宿区", "hours": 0, "source": "estimate",
            "method": "已排景点坐标经纬度中位数附近区域，非具体酒店"}

def _transport_exempt(a, b):
    """远郊/大景点（游览≥5h）单程远属预期，豁免距离告警但仍计入总时长。"""
    for p in (a, b):
        if "远郊" in str(p.get("area", "")) or float(p.get("hours") or 0) >= 5:
            return f"{p.get('name','')}为远郊/大景点，单程远属预期"
    return ""

def _leg_dict(a, b, straight_km, distance_km, minutes, mode, source):
    exempt = _transport_exempt(a, b)
    over = minutes > TRANSPORT_WARN_MINUTES or distance_km > TRANSPORT_WARN_KM
    return {"from": a["name"], "to": b["name"], "from_name": a["name"], "to_name": b["name"],
            "straight_km": round(straight_km, 1), "distance_km": round(distance_km, 1),
            "minutes": int(minutes), "mode": mode, "source": source,
            "warning": bool(over and not exempt), "exempt": bool(over and exempt),
            "exempt_reason": exempt if over else ""}

def estimate_leg(a, b):
    straight = dist_km(a, b)
    road = straight * DETOUR_FACTOR
    if road < 1.2:
        minutes, mode = road / 5 * 60, "步行/短途估算"
    else:
        speed = 18 if road < 3 else 25 if road < 10 else 35 if road < 25 else 50
        minutes, mode = road / speed * 60 + 8, "驾车/公交估算"  # +8分钟等车/停车开销
    return _leg_dict(a, b, straight, road, max(3, round(minutes)), mode, "estimate")

def _amap_route(a, b):
    """高德驾车路线：返回 (distance_km, minutes)。失败抛异常由调用方降级。"""
    q = urllib.parse.urlencode({"key": AMAP_KEY,
        "origin": f"{a['lng']},{a['lat']}", "destination": f"{b['lng']},{b['lat']}",
        "strategy": 0, "extensions": "base"})
    req = urllib.request.Request(f"https://restapi.amap.com/v3/direction/driving?{q}")
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode())
    paths = (data.get("route") or {}).get("paths") or []
    if str(data.get("status")) != "1" or not paths:
        raise ValueError(f"amap route failed: {data.get('info', 'no path')}")
    return float(paths[0]["distance"]) / 1000, max(1, math.ceil(float(paths[0]["duration"]) / 60))

def _route_leg(a, b, use_amap):
    if not use_amap or not AMAP_KEY:
        return estimate_leg(a, b)
    key = (round(a["lng"], 4), round(a["lat"], 4), round(b["lng"], 4), round(b["lat"], 4))
    if key not in _ROUTE_CACHE:
        try:
            _ROUTE_CACHE[key] = _amap_route(a, b)
        except Exception:
            _ROUTE_CACHE[key] = None  # 失败也缓存，避免同一进程逐段重试
    hit = _ROUTE_CACHE[key]
    if not hit:
        return estimate_leg(a, b)
    return _leg_dict(a, b, dist_km(a, b), hit[0], hit[1], "驾车（高德）", "amap")

def compute_transport(days, brief=None, use_amap=None):
    """每日 legs：住宿锚点→首站→…→末站→住宿锚点；含跨天明细。"""
    if use_amap is None:
        use_amap = bool(AMAP_KEY)
    anchor = lodging_anchor(days)
    pace = (brief or {}).get("pace", "normal")
    limit_min = effective_pace(brief or {"pace": pace})[2] * 60
    if not anchor:
        return {"anchor": None, "lodging_anchor": None, "source": "estimate",
                "model": "无景点，无交通可算", "days": [], "cross_day": [], "total_minutes": 0}
    specs = []  # (day_idx, a, b)
    for i, day in enumerate(days):
        if day:
            specs += [(i, a, b) for a, b in zip([anchor] + list(day), list(day) + [anchor])]
    if use_amap and AMAP_KEY and specs:  # 只对最终骨架段调用，并发封顶
        with ThreadPoolExecutor(max_workers=4) as ex:
            legs = list(ex.map(lambda s: _route_leg(s[1], s[2], True), specs))
    else:
        legs = [estimate_leg(a, b) for _, a, b in specs]
    by_day = {i: [] for i in range(len(days))}
    for (i, _, _), leg in zip(specs, legs):
        by_day[i].append(leg)
    day_rows = []
    for i, day in enumerate(days):
        dl = by_day[i]
        transport_min = sum(l["minutes"] for l in dl)
        visit_min = int(round(sum(p["hours"] for p in day) * 60))
        day_rows.append({"day": i + 1, "legs": dl, "total_minutes": transport_min,
                         "visit_minutes": visit_min,
                         "total_minutes_with_visit": visit_min + transport_min,
                         "pace_limit_minutes": limit_min,
                         "over_limit": visit_min + transport_min > limit_min})
    cross = []
    for i in range(len(days) - 1):
        if not days[i] or not days[i + 1]:
            continue
        night, morning = by_day[i][-1], by_day[i + 1][0]
        direct = estimate_leg(days[i][-1], days[i + 1][0])  # 非实际行程，只作直距参考，不调API
        cross.append({"after_day": i + 1, "from_name": days[i][-1]["name"],
                      "to_name": days[i + 1][0]["name"],
                      "night_return": night, "morning_departure": morning,
                      "direct": direct, "direct_distance_km": direct["distance_km"],
                      "direct_straight_km": direct["straight_km"],
                      "direct_minutes": direct["minutes"],
                      "warning": bool(night["warning"] or morning["warning"])})
    sources = {l["source"] for l in legs}
    return {"anchor": anchor, "lodging_anchor": anchor,
            "source": "amap" if sources == {"amap"} else "mixed" if "amap" in sources else "estimate",
            "model": ("高德驾车路线（失败段降级估算）" if use_amap and AMAP_KEY else
                      f"估算：直线×{DETOUR_FACTOR}绕路系数，城市速度18-50km/h+8分钟开销，短途步行"),
            "warn_threshold": {"minutes": TRANSPORT_WARN_MINUTES, "km": TRANSPORT_WARN_KM,
                               "exempt": "远郊或游览≥5h的大景点"},
            "days": day_rows, "cross_day": cross,
            "total_minutes": sum(r["total_minutes"] for r in day_rows)}

def _optimize_transport(days, brief, max_pts, max_int, limit_min):
    """局部优化：换序/跨天换点/挪天，最小化总交通分钟+60×告警段。
    约束：每日点数上限、强度、游览+交通≤pace上限（大景点独占一天除外）。
    景点集合不变→中位数锚点不变，目标函数口径稳定。"""
    import itertools
    anchor = lodging_anchor(days)
    if not anchor or sum(len(d) for d in days) < 2:
        return days
    caps = [max(1, max_pts - (1 if i in (0, len(days) - 1) and len(days) > 2 else 0))
            for i in range(len(days))]
    pts = {p["name"]: p for d in days for p in d}
    pts[anchor["name"]] = anchor
    leg = {(a, b): estimate_leg(pts[a], pts[b]) for a in pts for b in pts if a != b}

    def day_cost(day):
        if not day:
            return 0
        seq = [anchor["name"]] + [p["name"] for p in day] + [anchor["name"]]
        return sum(leg[x, y]["minutes"] + (60 if leg[x, y]["warning"] else 0)
                   for x, y in zip(seq, seq[1:]))

    def feasible(day, cap):
        if len(day) > cap or sum(p["intensity"] for p in day) > max_int:
            return False
        seq = [anchor["name"]] + [p["name"] for p in day] + [anchor["name"]]
        total = sum(p["hours"] * 60 for p in day) + \
            sum(leg[x, y]["minutes"] for x, y in zip(seq, seq[1:]))
        return total <= limit_min or (len(day) == 1 and day[0]["hours"] >= 5)

    def total_cost(ds):
        return sum(day_cost(d) for d in ds)

    cur = [list(d) for d in days]
    for _ in range(30):
        best, best_cost = None, total_cost(cur)
        cands = []
        for i, day in enumerate(cur):  # 日内换序
            for perm in itertools.permutations(day):
                if list(perm) != day:
                    cands.append([list(perm) if k == i else list(d) for k, d in enumerate(cur)])
        for i in range(len(cur)):
            for j in range(len(cur)):
                if i == j:
                    continue
                for a in range(len(cur[i])):
                    for b in range(len(cur[j])):  # 跨天换点
                        ds = [list(d) for d in cur]
                        ds[i][a], ds[j][b] = ds[j][b], ds[i][a]
                        cands.append(ds)
                    if len(cur[i]) > 1:  # 挪天（源天不空）
                        ds = [list(d) for d in cur]
                        ds[j].append(ds[i].pop(a))
                        cands.append(ds)
        for ds in cands:
            if all(feasible(d, caps[k]) for k, d in enumerate(ds)):
                c = total_cost(ds)
                if c < best_cost - 1:
                    best, best_cost = ds, c
        if best is None:
            break
        cur = best
    return cur

def build_skeleton(brief, pois):
    ranked = sorted(pois, key=lambda p: -score(p, brief))
    max_pts, max_int, max_hrs = effective_pace(brief)
    limit_min = max_hrs * 60
    # 预备锚点：头部候选的中位数（最终锚点按已排景点重算，见 compute_transport）。
    # 选点一律用估算交通打分/限时，不逐候选调高德，避免调用爆炸。
    anchor = lodging_anchor(ranked[:max(1, brief["days"] * max_pts)]) or \
        {"name": "住宿锚点（估算）", "lng": 0, "lat": 0, "area": "", "hours": 0}
    days, used, prev_last = [], set(), None
    for d in range(brief["days"]):
        cap = max_pts - (1 if d in (0, brief["days"] - 1) and brief["days"] > 2 else 0)
        cap = max(1, cap)
        today, inten, visit_min, committed_min = [], 0, 0, 0
        while len(today) < cap:
            best = None  # (adjusted_score, poi, leg_in_minutes)
            for p in ranked:
                if p["name"] in used: continue
                if inten + p["intensity"] > max_int: continue
                prev = today[-1] if today else anchor
                if today and dist_km(prev, p) > 22 and not _transport_exempt(prev, p): continue
                leg_in_obj, leg_back_obj = estimate_leg(prev, p), estimate_leg(p, anchor)
                leg_in, leg_back = leg_in_obj["minutes"], leg_back_obj["minutes"]
                projected = visit_min + p["hours"] * 60 + committed_min + leg_in + leg_back
                # 游览+交通≤pace上限；唯一例外：远郊大景点独占一天时允许超限，
                # 由 validate 明示告警（不静默），否则这类景点永远排不进去。
                if projected > limit_min and not (not today and p["hours"] >= 5): continue
                adjusted = score(p, brief) - 0.15 * leg_in
                if leg_in_obj["warning"]:  # 超阈值段重罚，有近替代时自动换序/换点
                    adjusted -= 6
                if not today and prev_last:  # 跨天惩罚：离前一晚末站越远越扣分
                    adjusted -= 0.04 * estimate_leg(prev_last, p)["minutes"]
                if len(today) == cap - 1:  # 末站回酒店也计入打分
                    adjusted -= 0.05 * leg_back + (3 if leg_back_obj["warning"] else 0)
                if best is None or adjusted > best[0]:
                    best = (adjusted, p, leg_in)
            if best is None: break
            _, p, leg_in = best
            today.append(p); used.add(p["name"]); inten += p["intensity"]
            visit_min += p["hours"] * 60; committed_min += leg_in
            if p["hours"] >= 5: break
        if not today:  # 兜底防空天：取剩余最高分独占一天，超限由 validate 告警
            rest = [p for p in ranked if p["name"] not in used]
            if rest:
                today = [rest[0]]; used.add(rest[0]["name"])
        days.append(today)
        if today: prev_last = today[-1]
    days = _optimize_transport(days, brief, max_pts, max_int, limit_min)
    people, nd = brief["people"], brief["days"]
    tickets = sum(p["ticket"] for day in days for p in day) * people
    # 预算引擎：按档位定餐饮/住宿单价；超支先自动降档（明示），仍超才报超支
    RATES = {"穷游": (70, 150), "平民": (100, 220), "标准": (120, 320),
             "宽裕": (200, 550), "高端": (350, 1000)}
    tier_order = ["高端", "宽裕", "标准", "平民", "穷游"]
    tier = brief.get("budget_tier") or "标准"
    downgraded = []
    while True:
        food_rate, hotel_rate = RATES[tier]
        food = food_rate * people * nd
        hotel = hotel_rate * math.ceil(people / 2) * max(0, nd - 1)
        transit = 60 * nd
        subtotal = tickets + food + hotel + transit
        total = round(subtotal * 1.1)
        if not brief["budget"] or total <= brief["budget"] or tier == "穷游":
            break
        nxt = tier_order[tier_order.index(tier) + 1]
        downgraded.append(f"{tier}→{nxt}档（餐饮{food_rate}→{RATES[nxt][0]}元/人/天，"
                          f"住宿{hotel_rate}→{RATES[nxt][1]}元/间/晚）")
        tier = nxt
    budget = dict(tickets=round(tickets), food=food, hotel=hotel, transit=transit,
                  contingency=round(subtotal * 0.1), total=total, limit=brief["budget"],
                  tier=tier, downgraded=downgraded,
                  over=max(0, total - brief["budget"]) if brief["budget"] else 0)
    return days, budget

def validate(brief, days, budget, transport=None):
    issues = []
    names = [p["name"] for d in days for p in d]
    if not brief["destination"] or not names:
        issues.append("空壳行程：目的地或景点为空")
    if len(names) != len(set(names)):
        issues.append("景点重复")
    max_pts, max_int, max_hrs = effective_pace(brief)
    if transport is None and names:  # 校验阶段只用估算，不额外调高德
        transport = compute_transport(days, brief, use_amap=False)
    for i, day in enumerate(days, 1):
        if sum(p["intensity"] for p in day) > max_int:
            issues.append(f"第{i}天强度超限")
        for a, b in zip(day, day[1:]):
            if dist_km(a, b) > 22 and not _transport_exempt(a, b):
                issues.append(f"第{i}天两点距离超22km")
    if transport:
        for row in transport["days"]:
            if row["over_limit"]:
                issues.append(f"第{row['day']}天游览+交通{row['total_minutes_with_visit']}分钟"
                              f"超pace上限{row['pace_limit_minutes']}分钟")
            for leg in row["legs"]:
                if leg["warning"]:
                    issues.append(f"第{row['day']}天交通过长：{leg['from_name']}→{leg['to_name']} "
                                  f"{leg['distance_km']}km/{leg['minutes']}分钟"
                                  f"（阈值{TRANSPORT_WARN_KM}km/{TRANSPORT_WARN_MINUTES}分钟）")
        for c in transport["cross_day"]:
            if c["warning"]:
                n, m = c["night_return"], c["morning_departure"]
                issues.append(f"跨天距离过大：第{c['after_day']}晚{c['from_name']}→住宿锚点 "
                              f"{n['distance_km']}km/{n['minutes']}分钟，次晨住宿锚点→{c['to_name']} "
                              f"{m['distance_km']}km/{m['minutes']}分钟"
                              f"（两站直距{c['direct_straight_km']}km）")
    if budget["over"]:
        issues.append(f"超预算{budget['over']}元")
    return issues

def deepseek(prompt, max_tokens=8000):
    body = json.dumps({"model": "deepseek-chat", "max_tokens": max_tokens,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {DEEPSEEK_KEY}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode())["choices"][0]["message"]["content"]

def express(brief, days, budget, transport=None):
    if transport is None:
        transport = compute_transport(days, brief, use_amap=False)
    skeleton = "\n".join(f"第{i+1}天：" + " → ".join(p["name"] for p in day)
                         for i, day in enumerate(days))
    if DEEPSEEK_KEY:
        try:
            txt = deepseek(
                f"你是旅行规划师。按骨架扩写逐日行程，不改景点顺序、预算数字和交通分钟数，"
                f"逐段写清交通距离与时长（含住宿锚点往返与跨天），再写时段、餐饮、备选与提醒。"
                f"住宿锚点是估算区域、非具体酒店，不得编造酒店名。目的地{brief['destination']}，"
                f"{brief['days']}天{brief['people']}人预算{brief['budget']}元，节奏{brief['pace']}，"
                f"偏好{brief['interests']}避开{brief['avoid']}。\n骨架：\n{skeleton}\n"
                f"交通：{json.dumps(transport, ensure_ascii=False)}\n"
                f"预算：{json.dumps(budget, ensure_ascii=False)}")
            if all(f"第{i+1}天" in txt for i in range(len(days))):
                return txt, "deepseek"
        except Exception:
            pass
        # 截断/不完整 -> 落模板
    # 完整性检查：LLM 文本缺天数标题视为截断，降级模板补全（不交付残篇）
    anchor = transport.get("anchor") or {}
    lines = [f"# {brief['destination']}{brief['days']}日行程（模板降级，未调用模型）"] + \
        [f"假设：{a}" for a in brief.get("assumptions", [])] + \
        [f"⚠️ {w}" for w in brief.get("warnings", [])] + [
             f"住宿建议区：{anchor.get('name','—')}（{anchor.get('method','')}；"
             f"坐标{anchor.get('lng','—')},{anchor.get('lat','—')}）。交通口径：{transport['model']}。"]
    cross = {c["after_day"]: c for c in transport["cross_day"]}
    for i, day in enumerate(days, 1):
        row = transport["days"][i - 1] if i - 1 < len(transport["days"]) else {"legs": []}
        lines.append(f"\n## 第{i}天（游览{row.get('visit_minutes',0)}分钟+交通"
                     f"{row.get('total_minutes',0)}分钟=共{row.get('total_minutes_with_visit',0)}分钟）")
        legs = row["legs"]
        for j, p in enumerate(day):
            if j < len(legs):
                l = legs[j]
                lines.append(f"- 交通：{l['from_name']} → {l['to_name']}，约{l['distance_km']}km/"
                             f"{l['minutes']}分钟（{l['source']}）" + ("⚠️偏长" if l["warning"] else ""))
            lines.append(f"- {p['name']}（{'/'.join(p['tags'])}，评分{p['rating']}，"
                         f"建议{p['hours']}小时，门票约{p['ticket']}元）")
        if legs:
            l = legs[-1]
            lines.append(f"- 交通：{l['from_name']} → {l['to_name']}，约{l['distance_km']}km/"
                         f"{l['minutes']}分钟（{l['source']}）" + ("⚠️偏长" if l["warning"] else ""))
        if i in cross:
            c = cross[i]; n, m = c["night_return"], c["morning_departure"]
            lines.append(f"- 跨天：第{i}晚回住宿锚点{n['distance_km']}km/{n['minutes']}分钟，"
                         f"次晨去{c['to_name']} {m['distance_km']}km/{m['minutes']}分钟"
                         f"（{c['from_name']}与{c['to_name']}直距{c['direct_straight_km']}km）"
                         + ("⚠️跨天距离过大" if c["warning"] else ""))
    lines.append(f"\n预算合计约{budget['total']}元（门票{budget['tickets']}/餐饮{budget['food']}"
                 f"/住宿{budget['hotel']}/交通{budget['transit']}/预留{budget['contingency']}）")
    if budget["over"]:
        lines.append(f"⚠️ 超预算{budget['over']}元，建议降住宿或餐饮档次。")
    return "\n".join(lines), "template"

def review(brief, days, budget, issues, plan_text):
    if DEEPSEEK_KEY:
        try:
            txt = deepseek(
                f"你是挑剔的用户，评审行程：需求满足/节奏/预算可信/可执行/阅读体验各0-10分并给理由，"
                f"最后综合分。需求：{json.dumps(brief, ensure_ascii=False)}\n{plan_text[:3000]}", 2000)
            return {"source": "deepseek", "text": txt}
        except Exception:
            pass
    names = [p["name"] for d in days for p in d]
    hit = sum(1 for d in days for p in d if set(p["tags"]) & set(brief["interests"]))
    avoid_hit = sum(1 for d in days for p in d if set(p["tags"]) & set(brief["avoid"]))
    cold = [p["popularity"] for d in days for p in d]
    return {"source": "rule", "issues": issues, "interest_hit": f"{hit}/{len(names)}",
            "avoid_hit": avoid_hit,
            "avg_popularity": round(sum(cold) / len(cold), 1) if cold else 0,
            "verdict": "FAIL" if issues and "空壳" in issues[0] else ("有问题" if issues else "通过")}

app = FastAPI(title="智能旅行规划·轻量版")
TASKS = {}

@app.middleware("http")
async def request_log(request: Request, call_next):
    t0 = time.time()
    try:
        resp = await call_next(request)
    except Exception as e:
        emit_log({"stage": "http_error", "method": request.method, "path": request.url.path,
                  "error": str(e), "traceback": traceback.format_exc()})
        raise
    emit_log({"stage": "http", "method": request.method, "path": request.url.path,
              "status": resp.status_code, "seconds": round(time.time() - t0, 3)})
    return resp

@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    emit_log({"stage": "unhandled", "method": request.method, "path": request.url.path,
              "error": str(exc), "traceback": traceback.format_exc()})
    return JSONResponse({"error": f"服务器内部错误：{exc}"}, status_code=500)

def run_task(task_id, brief):
    t = TASKS[task_id]; t0 = time.time()
    def log(stage, **kw):
        rec = {"trace_id": task_id, "stage": stage, "ts": round(time.time() - t0, 3), **kw}
        t["events"].append(rec)
        emit_log(rec)
    try:
        t["status"] = "recalling"; log("brief", brief=brief)
        pois, src = recall(brief, log); t["data_source"] = src
        days, budget = build_skeleton(brief, pois)
        transport = compute_transport(days, brief)  # 有Key调高德驾车（并发+缓存），否则估算
        issues = validate(brief, days, budget, transport)
        t["skeleton"] = {"days": [[p["name"] for p in d] for d in days], "budget": budget,
                         "transport": transport}
        t["skeleton_seconds"] = round(time.time() - t0, 3)
        t["status"] = "skeleton_ready"
        log("skeleton", seconds=t["skeleton_seconds"], issues=issues,
            transport_source=transport["source"], transport_minutes=transport["total_minutes"])
        if issues and "空壳" in issues[0]:
            t["status"] = "failed"; t["error"] = "校验FAIL：空壳行程不交付"; log("failed"); return
        t["status"] = "expressing"
        plan, esrc = express(brief, days, budget, transport)
        t["plan"] = plan; t["express_source"] = esrc; log("express", source=esrc)
        t["review"] = review(brief, days, budget, issues, plan)
        log("review", source=(t["review"] or {}).get("source"))
        t["status"] = "done"; t["total_seconds"] = round(time.time() - t0, 3)
        log("done", total_seconds=t["total_seconds"], skeleton_seconds=t.get("skeleton_seconds"))
    except Exception as e:
        t["status"] = "failed"; t["error"] = str(e)
        log("failed", error=str(e), traceback=traceback.format_exc())

@app.get("/health")
def health():
    return {"ok": True, "amap": bool(AMAP_KEY), "deepseek": bool(DEEPSEEK_KEY),
            "mode": "live" if AMAP_KEY else "sample-degraded",
            "transport": "amap-driving" if AMAP_KEY else "estimate"}

@app.post("/api/plan")
async def create_plan(request: Request):
    raw = await request.json()
    try:
        brief = normalize_brief(raw)
    except ClarificationNeeded as e:
        emit_log({"stage": "clarification", "questions": e.questions})
        return {"status": "needs_clarification", "questions": e.questions,
                "brief": e.brief, "assumptions": e.brief.get("assumptions", [])}
    except ValueError as e:
        emit_log({"stage": "brief_rejected", "error": str(e)})
        return JSONResponse({"error": str(e)}, status_code=400)
    task_id = uuid.uuid4().hex[:12]
    emit_log({"trace_id": task_id, "stage": "accepted", "brief": brief})
    TASKS[task_id] = {"task_id": task_id, "status": "pending", "brief": brief, "events": []}
    threading.Thread(target=run_task, args=(task_id, brief), daemon=True).start()
    return {"task_id": task_id, "brief": brief}

@app.get("/api/plan/{task_id}")
def get_plan(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    return {k: v for k, v in t.items() if k != "events"}

@app.get("/api/plan/{task_id}/stream")
def stream(task_id: str):
    if task_id not in TASKS:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    def gen():
        sent = 0
        while True:
            t = TASKS[task_id]
            while sent < len(t["events"]):
                yield f"data: {json.dumps(t['events'][sent], ensure_ascii=False)}\n\n"
                sent += 1
            if t["status"] in ("done", "failed"):
                yield f"data: {json.dumps({'stage':'end','status':t['status']}, ensure_ascii=False)}\n\n"
                break
            time.sleep(0.2)
    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/", response_class=HTMLResponse)
def index():
    return HTML

HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>智能旅行规划·轻量版</title>
<style>body{font-family:system-ui;max-width:760px;margin:24px auto;padding:0 16px;line-height:1.6}
input,select,textarea,button{font-size:16px;padding:8px;margin:4px 0;width:100%;box-sizing:border-box}
button{background:#1677ff;color:#fff;border:0;border-radius:8px;cursor:pointer}
.row{display:flex;gap:8px}.row>*{flex:1}pre{white-space:pre-wrap;background:#f6f6f6;padding:12px;border-radius:8px}
#prog{color:#555;font-size:14px}</style></head><body>
<h2>智能旅行规划 · 轻量版</h2>
<textarea id="text" rows="2" placeholder="一句话需求，如：成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街"></textarea>
<div class="row"><input id="destination" placeholder="目的地(可选)"><input id="days" type="number" placeholder="天数">
<input id="people" type="number" placeholder="人数"><input id="budget" type="number" placeholder="预算"></div>
<div class="row"><select id="pace"><option value="">节奏</option><option value="slow">慢</option>
<option value="normal">适中</option><option value="fast">紧凑</option></select>
<select id="pop"><option value="">热门偏好</option><option value="cold">冷门小众</option>
<option value="hot">热门必去</option></select></div>
<button onclick="go()">生成行程</button><div id="prog"></div><pre id="out"></pre>
<script>
async function go(){
 const body={text:document.getElementById('text').value.trim(),
  destination:document.getElementById('destination').value.trim(),
  days:+document.getElementById('days').value||null,
  people:+document.getElementById('people').value||null,
  budget:+document.getElementById('budget').value||null,
  pace:document.getElementById('pace').value||null,
  popularity_pref:document.getElementById('pop').value||null};
 const r=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d=await r.json();
 if(!r.ok){document.getElementById('out').textContent='❌ '+d.error;return}
 const es=new EventSource('/api/plan/'+d.task_id+'/stream');
 es.onmessage=e=>{const ev=JSON.parse(e.data);
  document.getElementById('prog').textContent='阶段 '+ev.stage+' · '+ev.ts+'s';
  if(ev.stage==='skeleton')poll(d.task_id);
  if(ev.stage==='end'){es.close();poll(d.task_id)}};
}
async function poll(id){
 const d=await (await fetch('/api/plan/'+id)).json();
 let s='';
 if(d.skeleton){const tr=d.skeleton.transport;
  s+='【骨架 '+d.skeleton_seconds+'s】\\n';
  if(tr&&tr.anchor)s+='住宿锚点（估算区，非具体酒店）：'+tr.anchor.lng+','+tr.anchor.lat+' · 交通口径 '+tr.source+'\\n';
  s+=d.skeleton.days.map((x,i)=>{const r=tr&&tr.days[i];
   return '第'+(i+1)+'天：'+x.join(' → ')+(r?'（交通 '+r.total_minutes+' 分钟，游览+交通 '+r.total_minutes_with_visit+'/'+r.pace_limit_minutes+' 分钟）':'')}).join('\\n');
  if(tr&&tr.cross_day.length)s+='\\n跨天：'+tr.cross_day.map(c=>'第'+c.after_day+'晚回锚点 '+c.night_return.minutes+'分钟 → 次晨 '+c.morning_departure.minutes+'分钟（直距'+c.direct_straight_km+'km）'+(c.warning?' ⚠️过大':'')).join('；');
  s+='\\n预算合计 '+d.skeleton.budget.total+' 元\\n\\n';}
 if(d.plan)s+=d.plan+'\\n\\n【评审】'+JSON.stringify(d.review,null,1);
 if(d.error)s+='❌ '+d.error;
 document.getElementById('out').textContent=s||'生成中…';
}
</script></body></html>"""

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8096")))
