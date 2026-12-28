# AiTripPlan 智能旅行助手（产品版）

单进程 FastAPI 产品：**行程规划（硬约束校验）+ 对话助手（LLM 调工具）**，把原本 7 个进程（3×MCP + 3×A2A + API）合并成一个应用，代码按「功能垂直切分」组织。

## 功能
| 功能包 | 能力 |
|---|---|
| plan | 行程规划：需求解析 → 高德候选池 → LLM 排程 ⇄ 硬约束校验（时间窗/午休/车程/节奏/必去/避开/预算）→ 真实车程 + 文案；最高 2 轮修复 |
| chat | 对话：agent 自主排程（plan_start → day_preview → submit_plan）+ 工具调用 |
| weather | 和风天气实况/预报（3/7/15/30 天） |
| ticket | 火车票 / 航班 / 演出票查询（MySQL travel_rag 库） |
| trip | 租车 / 旅行保险查询 |
| memory | 用户偏好（user_profiles）+ 短期对话（short_term_messages） |
| evidence | 活动/演出线索查询：高德 POI → 百度网页兜底 → 标注可信度（线索，需官方确认） |
| scope | 「周边几个省/当季好玩」→ 候选城市排名：高德行政区划 + Open-Meteo 过去5年同期气候 + 关键词景点密度，打分并给理由 |
| portal | 产品单页首页（行程规划 + 智能助手两个页签） |

## 目录结构（一个功能一个包，包内分层）
```
main.py                          入口：python main.py（PORT 默认 8100）
app/
  main.py                        组装 FastAPI + 中间件 + 异常兜底 + 挂路由
  core/                          公共类：config / logging_setup / llm / db / amap / ttl_cache
  features/
    plan/      router · schemas · models · repository · services/ · data/
    chat/      router · schemas · models · services/(agent, tools, plan_tools)
    weather/   router · schemas · models · services/(qweather)
    ticket/    router · schemas · models · repository · services/(query)
    trip/      router · schemas · models · repository · services/(query)
    memory/    router · schemas · repository · services/(profile)
    portal/    router · data/(page)
tests/                           unittest（27 条）
```

## 启动
```bash
uv venv .venv --python 3.13
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
cp .env.example .env            # 填 AMAP_KEY / DEEPSEEK_API_KEY / QWEATHER_KEY / DB_*
python main.py                   # http://127.0.0.1:8100/
```
数据库：本地 MySQL 库 `travel_rag`（建库建表脚本见 课程资料 sql/create_all_tables.sql、insert_may01_data.sql，灌数据时加 `--default-character-set=utf8mb4`）。

## 接口
- `GET /` 单页（行程规划 + 智能助手）
- `GET /health`
- `GET /api/evidence/events?city=&keyword=` 活动线索（高德优先 + 网页补充，带可信度）
- `POST /api/scope` `{anchor,days,start_date,interests,keywords,hop}` → 推荐城市 + 理由 + 淘汰原因（数据依据：气候/海拔/关键词命中）
- `POST /api/chat` `{message}` → `{reply, tools_used}`；工具：**search_events**（活动线索）+ **排程四件套** plan_start / drive_leg / day_preview / submit_plan，以及 query_weather / query_trains / query_flights / query_concerts / query_car_rental / query_insurance / save_preference / get_profile
  - 排程流程：agent 调 plan_start（解析需求 + 候选池）→ 自己挑点排天 → day_preview 试算时间线 → submit_plan 提交；校验不过按违规清单改；程序只做算数与校验
  - 多城市：`plan_multi(text)` 一次完成：expand 选城（数据打分）→ 按天分摊预算与天数 → 每城排程（LLM 提议 + 修复 + 规则兜底）→ 每城硬约束校验 → 城际车程（高德）→ 合并输出
- `GET /api/weather?city=&days=`
- `GET /api/ticket/{train|flight|concert}?dep=&arr=&date=&city=&artist=`
- `GET /api/trip/car-rentals?pickup=&return_city=&date=`、`GET /api/trip/insurances`
- `GET /api/memory`、`POST /api/memory/profile`

## 测试
```bash
.venv/Scripts/python.exe -m unittest discover tests
```
