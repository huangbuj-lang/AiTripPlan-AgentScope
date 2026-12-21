# 智能旅行规划·轻量版
只做工作流+前端。FastAPI 单服务，`python3 app.py` 打开 http://127.0.0.1:8096 。
接口见 接口文档.md。密钥环境变量 AMAP_KEY/DEEPSEEK_API_KEY，无Key降级示例数据。
交通：以已排景点坐标中位数为住宿锚点（估算区、非具体酒店），逐日算锚点往返+相邻段
距离/时长并计入每日 pace 上限，含跨天明细与超限告警；无 AMAP_KEY 用直线×1.3+城市
速度模型估算（source=estimate），有 Key 对最终骨架段调高德驾车路线（并发+缓存，失败降级）。
公网部署：已备 vercel.json+requirements.txt，部署到 Vercel 需用户账号授权后执行
（vercel deploy），并在平台设置两个环境变量；或任意云服务器 `PORT=80 python3 app.py`。
