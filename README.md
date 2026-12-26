# 智能旅行规划·轻量版
只做工作流+前端。城市游+区域游（川西等环线）双引擎自动分流。FastAPI 单服务，`python3 main.py` 打开 http://127.0.0.1:8096 。
接口见 接口文档.md。密钥环境变量 AMAP_KEY/DEEPSEEK_API_KEY，无Key降级示例数据。
交通：以已排景点坐标中位数为住宿锚点（估算区、非具体酒店），逐日算锚点往返+相邻段
距离/时长并计入每日 pace 上限，含跨天明细与超限告警；无 AMAP_KEY 用直线×1.3+城市
速度模型估算（source=estimate），有 Key 对最终骨架段调高德驾车路线（并发+缓存，失败降级）。
运行：本地 `python3 main.py`（http://127.0.0.1:8096）；或任意云服务器 `PORT=80 python3 main.py`。
接口保护：`PLAN_API_TOKEN`（设了才校验，请求头 `X-Api-Token` 或 `?token=`）、`PLAN_RATE_LIMIT`（每 IP 每小时提交上限，默认 300，0=不限）。

## 代码结构（按服务模块区分，未来新服务加在 services/ 下）
```
light/
├── main.py                    根入口（本地/服务器）
├── services/                  后端服务层
│   └── workflow/              工作流服务（当前唯一服务）
│       ├── main.py            服务入口
│       ├── api.py             接口层：路由/任务编排/SSE
│       ├── brief.py           理解层：LLM+规则解析、追问策略
│       ├── recall.py          高德召回+缓存+示例降级
│       ├── planner.py         城市引擎：打分/排日/预算/交通/校验
│       ├── region.py          区域引擎：环线编排/驾驶海拔约束/车辆预算
│       ├── region_data.py     区域节点库（8区域环线模板）
│       ├── llm.py             表达+评审
│       ├── llm_client.py      DeepSeek 客户端
│       ├── models.py          工作流常量/词表/异常
│       ├── sample_data.py     示例 POI 数据
│       └── frontend.py        单页前端
├── shared/                    跨服务共享层
│   ├── config.py              配置/密钥/目录
│   └── logging_setup.py       结构化日志
├── tests/                     自动化测试（含30条回归集）
├── 接口文档.md / 测试集.md / 测试报告.md / 区域游*.md
└── requirements.txt
```
依赖单向：api → brief/recall/planner/llm/frontend → models/sample_data → shared。
新服务在 services/ 下新建目录，复用 shared，不与 workflow 互相导入。