#!/usr/bin/env python3
from PIL import Image, ImageDraw, ImageFont

W, H = 2800, 6200
img = Image.new("RGB", (W, H), "#f7f8fa")
d = ImageDraw.Draw(img)
FB = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FR = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
def font(sz, bold=False):
    return ImageFont.truetype(FB if bold else FR, sz)

COLORS = {
    "front": ("#e3f0ff", "#1677ff"),   # 前端
    "api":   ("#e6f7f0", "#0a9d6c"),   # 接口
    "code":  ("#fff4e0", "#e08a00"),   # 确定性代码
    "ext":   ("#f0e8ff", "#7a4fd0"),   # 外部API
    "llm":   ("#ffe8f2", "#d6337a"),   # LLM
    "err":   ("#ffe9e9", "#d93a3a"),   # 异常/降级
    "log":   ("#eceff3", "#5a6b7d"),   # 日志
}

def wrap(text, f, maxw):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for ch in para:
            if d.textlength(cur + ch, font=f) > maxw and cur:
                lines.append(cur); cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines

def box(x, y, w, title, body, kind, title_sz=40, body_sz=33):
    fill, edge = COLORS[kind]
    ft, fb = font(title_sz, True), font(body_sz)
    tl = wrap(title, ft, w - 44)
    bl = wrap(body, fb, w - 44) if body else []
    h = 30 + len(tl) * (title_sz + 12) + (10 if bl else 0) + len(bl) * (body_sz + 11) + 26
    d.rounded_rectangle([x, y, x + w, y + h], 22, fill=fill, outline=edge, width=4)
    d.rectangle([x, y, x + 14, y + h], fill=edge)
    cy = y + 26
    for ln in tl:
        d.text((x + 36, cy), ln, font=ft, fill="#17202a"); cy += title_sz + 12
    cy += 6
    for ln in bl:
        d.text((x + 36, cy), ln, font=fb, fill="#3c4a59"); cy += body_sz + 11
    return y + h

def arrow(x1, y1, x2, y2, color="#44576b", label=None, dashed=False):
    if dashed:
        steps = 24
        for i in range(steps):
            if i % 2 == 0:
                d.line([x1 + (x2-x1)*i/steps, y1 + (y2-y1)*i/steps,
                        x1 + (x2-x1)*(i+1)/steps, y1 + (y2-y1)*(i+1)/steps], fill=color, width=4)
    else:
        d.line([x1, y1, x2, y2], fill=color, width=5)
    # arrowhead (assume mostly downward or rightward)
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    for da in (2.75, -2.75):
        d.line([x2, y2, x2 + 26*math.cos(ang+da), y2 + 26*math.sin(ang+da)], fill=color, width=5)
    if label:
        f = font(30, True)
        tw = d.textlength(label, font=f)
        mx, my = (x1+x2)/2, (y1+y2)/2
        d.rounded_rectangle([mx-tw/2-12, my-24, mx+tw/2+12, my+24], 10, fill="#f7f8fa")
        d.text((mx-tw/2, my-20), label, font=f, fill=color)

# Title
d.text((90, 55), "智能旅行规划 · 轻量版 — 完整工作流图", font=font(72, True), fill="#101820")
d.text((90, 150), "FastAPI 单服务 + 单页前端（同服务托管，端口 8096）｜ 原则：LLM 只做表达/评审，确定性代码管事实与约束，骨架先交付",
       font=font(36), fill="#55677a")

# Legend
lx, ly = 90, 225
labels = [("front","前端"),("api","接口"),("code","确定性代码"),("ext","外部 API"),("llm","LLM（DeepSeek）"),("err","异常 / 降级"),("log","日志")]
for kind, name in labels:
    fill, edge = COLORS[kind]
    d.rounded_rectangle([lx, ly, lx+52, ly+40], 8, fill=fill, outline=edge, width=3)
    d.text((lx+66, ly+2), name, font=font(34), fill="#2c3a49")
    lx += 66 + d.textlength(name, font=font(34)) + 55
d.text((90, 292), "实线 = 主流程　虚线 = 异常 / 降级 / 旁路　每步标注耗时目标与调用次数（实测：骨架毫秒~5.7秒，完整版约 45~78 秒）",
       font=font(32), fill="#7a8a9c")

MX, MW = 90, 1420          # main column
SX, SW = 1640, 1070        # side column
y = 360
main_centers = []

def main_node(num, title, body, kind):
    global y
    top = y
    y = box(MX, y, MW, f"{num}  {title}", body, kind)
    main_centers.append((top, y))
    y += 64
    return top

def side_box(at_y, title, body, kind="err"):
    return box(SX, at_y, SW, title, body, kind, title_sz=36, body_sz=31)

# 1
t = main_node("①", "前端输入（GET / 单页）",
    "表单：目的地 / 天数 / 人数 / 预算 / 节奏（慢·正常·快）\n或自然语言一句话，如「成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街」\n耗时：用户操作，不计入系统耗时", "front")
# 2
t = main_node("②", "提交接口 POST /api/plan",
    "JSON 参数：text / destination / days(1-10) / people / budget(0=不限) / pace\ninterests[] / avoid[] / popularity_pref(cold·hot·any) / from_city（预留）\ntext 与表单可混用，表单优先", "api")
# 3
t = main_node("③", "Brief 解析 parse_text + normalize_brief（规则，0 次模型调用）",
    "正则抽取：城市 / N天 / N人 / 预算N；节奏词：慢·悠闲·老人→slow，特种兵→fast\n标签词典：自然·历史·美食·老街·购物·亲子 → interests\navoid 识别：不要商业街→避开购物，不要爬山/博物馆/老街 同理\n冷门偏好：冷门·小众·人少·不要网红→cold；热门·必去·打卡→hot\n归一化夹紧：days 1-10、people 1-20，缺省 days=3 / people=2 / pace=normal\n耗时目标：<10ms", "code")
# 4
t4 = main_node("④", "校验拦截（目的地为空？）",
    "destination 为空 → 直接终止，不创建任务、不带病继续跑\n通过 → 进入任务创建", "code")
side_box(t4, "异常：400 拦截",
    "返回 {\"error\":\"未能识别旅行目的地，请补充目的地（例如：成都4天2人预算6000）\"}\n前端展示中文报错，用户补全后重新提交")
# 5
t = main_node("⑤", "任务创建 + 后台线程 run_task",
    "生成 task_id（同时作 trace_id）；状态机：pending → recalling →\nskeleton_ready → expressing → done / failed\n接口立即返回 {task_id, brief}，前端不等完整结果", "api")
# 6 side SSE aligned with 5-7
t6 = main_node("⑥", "SSE 进度推送 GET /api/plan/{task_id}/stream",
    "事件 stage：brief → recall → skeleton → express → review → done/failed → end\n每事件含 ts（相对秒数）；前端实时显示阶段，收到 skeleton 即拉取骨架先看\n查状态接口 GET /api/plan/{task_id}：分阶段返回骨架/行程/评审；任务不存在 404", "api")
# 7
t7 = main_node("⑦", "候选召回 recall（高德实时为主）",
    "先查本地缓存 cache/{城市md5}.json，7 天内命中 → 0 次调用，data_source=cache\n未命中且有 AMAP_KEY：关键词 景点/公园/博物馆/古街（自然偏好加 湿地公园/森林公园）\nThreadPool 并发 3 调高德 place/text（citylimit，offset=25，单次超时 10s）→ 去重 → 写缓存\ndata_source=amap；耗时目标：缓存毫秒级 / 冷启动约 5~6 秒，调用 4~6 次", "ext")
side_box(t7, "降级：示例数据 sample",
    "无 AMAP_KEY / 高德失败或限流 / 召回为空 → 内置示例 POI\n（成都/西安/杭州/北京，含坐标·标签·热度·评分·门票·时长·强度）\ndata_source=sample，响应中明确标注，不假装实时")
# 8
t = main_node("⑧", "候选打分 score（确定性代码）",
    "score = 评分×2 + 偏好标签命中×6 − avoid 标签命中×12 + 热度项\n冷门偏好 cold：+(10−热度)×1.2；热门 hot：+热度×0.8；any：+热度×0.3\n按分数降序排序；耗时：毫秒级，0 次外部调用", "code")
# 9
t = main_node("⑨", "排日 build_skeleton（约束编排）",
    "节奏上限 PACE：slow 每日≤2点/强度≤3/≤7h，normal ≤3点/≤5/≤9h，fast ≤4点/≤7/≤11h\n首尾日减量：天数>2 时首日、末日各少 1 个点；大景点（≥5h）占满当天\n同日相邻两点距离 ≤22km（haversine）；景点不重复；强度/时长超限跳过\n耗时：毫秒级（实测引擎 0.004 秒）", "code")
# 10
t10 = main_node("⑩", "预算估算（分项 + 预留金）",
    "门票=Σ门票×人数；餐饮=120×人数×天数；住宿=320×ceil(人数/2)×(天数−1)\n交通=60×天数；预留金=小计×10%；total=小计×1.1\n输出 budget{tickets,food,hotel,transit,contingency,total,limit,over}", "code")
side_box(t10, "超支处理：明示不凑数",
    "over = max(0, total − budget)；超支在校验记 issue、文案明示\n「⚠️ 超预算N元，建议降住宿或餐饮档次」\n注：轻量版未做自动降档重算（v2 项），绝不改数字凑预算")
# 11
t11 = main_node("⑪", "程序校验 validate（兜底）",
    "查：空壳（目的地或景点为空）/ 景点重复 / 每日强度超限 / 同日距离>22km / 超预算\n产出 issues[]；耗时毫秒级", "code")
side_box(t11, "异常：空壳 FAIL 不交付",
    "issues 含「空壳行程」→ status=failed\nerror=「校验FAIL：空壳行程不交付」，SSE 发 failed\n其余 issue（超预算等）记录在案，随结果交付并明示")
# 12
t = main_node("⑫", "骨架先交付 skeleton_ready ★渐进交付",
    "skeleton{days[][], budget} + skeleton_seconds 写入任务，SSE 发 skeleton 事件\n前端先展示逐日骨架与预算，用户不用等模型；耗时目标：缓存毫秒级 / 冷启动 ≤6 秒", "api")
# 13
t13 = main_node("⑬", "DeepSeek 表达扩写 express（LLM 1 次）",
    "有 DEEPSEEK_API_KEY：deepseek-chat，max_tokens=8000，超时 180s\n提示词约束：按骨架扩写逐日行程，不改景点顺序、不改预算数字\n写清时段 / 交通 / 餐饮 / 备选 / 提醒；express_source=deepseek\n耗时实测约 36~52 秒", "llm")
side_box(t13, "降级：模板文案 template",
    "无 Key / 模型超时或异常 → 模板逐日清单\n（景点·标签·评分·建议时长·门票 + 预算分项 + 超支提醒）\nexpress_source=template，骨架与行程照常交付")
# 14
t14 = main_node("⑭", "评审 review（LLM 1 次 / 规则兜底）",
    "有 Key：模拟挑剔用户评审，需求满足/节奏/预算可信/可执行/阅读体验各 0-10 分\nmax_tokens=2000；无 Key 走规则评审：偏好命中率 / avoid 命中数 / 平均热度\nverdict：FAIL（空壳）/ 有问题 / 通过；耗时实测约 9~21 秒", "llm")
side_box(t14, "不达标处理（轻量版）",
    "评审只出分与问题清单，不自动回炉重跑（避免整段重演 10 分钟）\nissues + verdict 随结果返回，用户可改需求重新提交\nv2 计划：不达标回炉 1 轮 + 评测集防回归")
# 15
t = main_node("⑮", "结果页 done",
    "status=done，total_seconds 记录；前端展示：逐日行程全文 + 骨架 + 预算分项\n+ data_source / express_source 来源标注 + 评审结果\n完整版耗时目标：约 45~78 秒（模型共 2 次；无 Key 降级模式秒级）", "front")

# main arrows
for i in range(len(main_centers) - 1):
    arrow(MX + MW/2, main_centers[i][1], MX + MW/2, main_centers[i+1][0])

# side dashed connectors (approx rows 4,7,10,11,13,14 -> indices 3,6,9,10,12,13)
for idx in (3, 6, 9, 10, 12, 13):
    top, bot = main_centers[idx]
    arrow(MX + MW, (top+bot)/2, SX, (top+bot)/2, color="#c0392b", dashed=True)

# Bottom: logs + call accounting
by = y + 10
box(90, by, 1280, "日志（全链路 trace_id）",
    "logs/plan.log 结构化 JSON 逐行追加：{trace_id=task_id, stage, ts, ...}\n记录：brief 内容 / recall 来源与调用数·POI 数·缓存命中 / skeleton 秒数与 issues\n/ express 来源 / review / done 总耗时 / failed 原因；按 task_id 可全链路回放", "log",
    title_sz=38, body_sz=32)
box(1430, by, 1280, "调用账与耗时总览",
    "模型调用：表达 1 次 + 评审 1 次 = 共 2 次（Brief 解析为规则，0 次）\n高德调用：缓存命中 0 次 / 冷启动 4~6 次并发 3；无 Key 走示例降级\n骨架：毫秒~5.7 秒先交付；完整版：约 45~78 秒（对比仓库版 439~624 秒）\n健康检查 GET /health：{ok, amap, deepseek, mode: live|sample-degraded}", "log",
    title_sz=38, body_sz=32)

img.save("/home/hatch/workspace/travel-planner/light/工作流图.png")
print(img.size)
