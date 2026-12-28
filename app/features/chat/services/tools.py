"""对话业务：工具定义（OpenAI function 格式）+ 执行分发。

排程类工具（plan_start / drive_leg / day_preview / submit_plan）绑定到一次请求的
PlanSession：agent 自己查、自己排、自己改，程序只负责「算数 + 校验」。
"""
from ...memory.services import profile as memory_profile
from ...evidence.services import events as evidence_events
from ...scope.services import rank as scope_rank, render as scope_render
from ...ticket.services import query as ticket_query
from ...trip.services import query as trip_query
from ...weather.services import qweather

# ---------- 工具定义（给 LLM 看的 JSON Schema） ----------
TOOLS = [
    {"type": "function", "function": {
        "name": "search_events",
        "description": "查某城市某活动/演出线索（如 打铁花、灯会）：先查高德 POI，搜不到再到网上搜，返回标题/摘要/来源，并明确标注可信度。只用于给线索，不能说成已确认的演出。",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "keyword": {"type": "string"},
            "date_hint": {"type": "string", "description": "月份/日期提示，可空"}}, "required": ["city", "keyword"]}}},
    {"type": "function", "function": {
        "name": "plan_multi",
        "description": "多城市/周边省排程：传入用户原话。程序备候选城市与数据（距离/气候/海拔/内容命中/建议停留）→ 模型定去哪几城、各几天（含点名城市必进）→ 程序复核并逐城排程校验 → 合成一条路线（含城际车程、预算、选城理由）。用户说「X玩完去周边几个省/几个城市串着玩」或点名多座城市时用这个。",
        "parameters": {"type": "object", "properties": {"text": {"type": "string", "description": "用户需求原话"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "expand_scope",
        "description": "把「周边几个省/当季哪里好玩就去哪」展开成候选城市排名：程序按高德行政区划 + Open-Meteo 过去5年同期气候 + 关键词景点密度打分（不是模型猜）。返回推荐城市+理由。",
        "parameters": {"type": "object", "properties": {
            "anchor": {"type": "string", "description": "出发城市，如 成都"},
            "days": {"type": "integer", "description": "总共玩几天"},
            "start_date": {"type": "string", "description": "出发日期 YYYY-MM-DD，可不填"},
            "interests": {"type": "array", "items": {"type": "string"}, "description": "兴趣，如 自然、夜景"},
            "keywords": {"type": "array", "items": {"type": "string"}, "description": "用户点名的玩法，如 打铁花、商业街"},
            "hop": {"type": "integer", "description": "想去的省数，默认 2"}},
            "required": ["anchor"]}}},
    {"type": "function", "function": {
        "name": "plan_start",
        "description": "排行程第1步：把用户原话完整传入，解析需求并返回候选景点池（名称/标签/建议分钟/评分）。必须先调这个。若目的地是内置环线（川西/新疆/西藏等）则直接返回按天数和偏好挑好的环线骨架与预算（不用再 submit_plan）；若用户说全国/中国全境，则返回全国分段线路总览。",
        "parameters": {"type": "object", "properties": {"text": {"type": "string", "description": "用户的需求原话"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "drive_leg",
        "description": "查候选池里两点之间的车程（分钟/公里）",
        "parameters": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
                       "required": ["from", "to"]}}},
    {"type": "function", "function": {
        "name": "day_preview",
        "description": "试排某一天：传入景点列表，返回时间线并告诉你是否超结束时间/超车程/超节奏。景点写成「名称 120」表示停留120分钟。",
        "parameters": {"type": "object", "properties": {
            "day": {"type": "integer"},
            "stops": {"type": "array", "items": {"type": "string"}, "description": "如 [\"宽窄巷子 120\", \"人民公园 90\"]"}},
            "required": ["day", "stops"]}}},
    {"type": "function", "function": {
        "name": "submit_plan",
        "description": "排行程最后一步：提交完整方案（每天+当天景点）。程序会做硬约束校验：通过则生成行程/预算；不通过会返回违规清单让你改。",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "array", "items": {"type": "object", "properties": {
                "day": {"type": "integer"},
                "stops": {"type": "array", "items": {"type": "string"}, "description": "如 [\"宽窄巷子 120\"]"}},
                "required": ["day", "stops"]}}},
            "required": ["days"]}}},
    {"type": "function", "function": {
        "name": "query_weather", "description": "查询城市未来几天天气预报",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "days": {"type": "integer", "description": "3/7/15/30"}},
                       "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "query_trains", "description": "查询火车/高铁票",
        "parameters": {"type": "object", "properties": {"dep": {"type": "string"}, "arr": {"type": "string"},
                                                          "date": {"type": "string", "description": "YYYY-MM-DD"}},
                       "required": ["dep", "arr", "date"]}}},
    {"type": "function", "function": {
        "name": "query_flights", "description": "查询航班机票",
        "parameters": {"type": "object", "properties": {"dep": {"type": "string"}, "arr": {"type": "string"},
                                                          "date": {"type": "string"}},
                       "required": ["dep", "arr", "date"]}}},
    {"type": "function", "function": {
        "name": "query_concerts", "description": "查询演出/演唱会门票",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "date": {"type": "string"},
                                                          "artist": {"type": "string"}},
                       "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "query_car_rental", "description": "查询租车信息",
        "parameters": {"type": "object", "properties": {"pickup": {"type": "string"}, "return_city": {"type": "string"},
                                                          "date": {"type": "string"}, "car_type": {"type": "string"}},
                       "required": ["pickup", "return_city", "date"]}}},
    {"type": "function", "function": {
        "name": "query_insurance", "description": "查询旅行保险产品",
        "parameters": {"type": "object", "properties": {"insurance_type": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "save_preference", "description": "记住用户的长期偏好",
        "parameters": {"type": "object", "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
                       "required": ["key", "value"]}}},
    {"type": "function", "function": {
        "name": "get_profile", "description": "读取用户已有偏好", "parameters": {"type": "object", "properties": {}, "required": []}}},
]

PLAN_TOOLS = ("plan_start", "drive_leg", "day_preview", "submit_plan")


def execute(name, args, session=None):
    """执行一个工具调用 → 给模型的文字结果（异常转成可读错误，不让整轮失败）。"""
    try:
        if name == "search_events":
            return evidence_events.events_text(str(args.get("city") or ""), str(args.get("keyword") or ""), str(args.get("date_hint") or ""))
        if name == "plan_multi":
            from ...plan.services import multi
            r = multi.plan_multi(str(args.get("text") or ""))
            if r.get("clarify"):
                return "需要先追问用户：" + "；".join(r["clarify"])
            return r.get("text") or r.get("error") or "多城市排程失败"
        if name == "expand_scope":
            res = scope_rank.expand(str(args.get("anchor") or ""), int(args.get("days") or 7),
                                    str(args.get("start_date") or ""), "", args.get("interests") or [],
                                    args.get("keywords") or [], int(args.get("hop") or 2))
            return scope_render.scope_text(res)
        if name == "plan_start":
            return session.start(str(args.get("text") or ""))
        if name == "drive_leg":
            return session.leg(str(args.get("from") or ""), str(args.get("to") or ""))
        if name == "day_preview":
            return session.preview(int(args.get("day") or 1), args.get("stops") or [])
        if name == "submit_plan":
            return session.submit(args.get("days") or [])
        if name == "query_weather":
            return qweather.brief_text(str(args.get("city") or ""), int(args.get("days") or 3))
        if name == "query_trains":
            return ticket_query.trains_text(str(args.get("dep") or ""), str(args.get("arr") or ""), str(args.get("date") or ""))
        if name == "query_flights":
            return ticket_query.flights_text(str(args.get("dep") or ""), str(args.get("arr") or ""), str(args.get("date") or ""))
        if name == "query_concerts":
            return ticket_query.concerts_text(str(args.get("city") or ""), args.get("date") or None, args.get("artist") or None)
        if name == "query_car_rental":
            return trip_query.car_rentals_text(str(args.get("pickup") or ""), str(args.get("return_city") or ""),
                                               str(args.get("date") or ""), args.get("car_type") or None)
        if name == "query_insurance":
            return trip_query.insurances_text(args.get("insurance_type") or None)
        if name == "save_preference":
            return memory_profile.save(args.get("key"), args.get("value"))
        if name == "get_profile":
            return memory_profile.profile_text()
        return f"未知工具：{name}"
    except Exception as e:
        return f"工具 {name} 执行失败：{e}"
