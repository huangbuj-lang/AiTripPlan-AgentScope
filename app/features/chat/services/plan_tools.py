"""对话业务：排程工具集（agent 自己排程，程序负责算数与校验）。"""
import re

from app.features.plan.models import ClarificationNeeded
from app.features.plan.services import rules
from app.features.plan.services.nodes import (build_pool, parse_brief, route_leg,
                                              template_text)
from app.features.plan.services.rules import build_transport, city_budget, min_to_hhmm, schedule_day, verify
from ...memory.services import profile as memory_profile


def _fmt_stops(stops):
    """"名称 120" / "名称*90" / "名称,120" → (名称, 分钟)；没写分钟默认 120。"""
    out = []
    for s in stops or []:
        name, mins = str(s), 120
        m = re.match(r"^(.+?)\s*[\*×xX,，\s]\s*(\d{2,3})\s*(?:分钟|min)?$", str(s).strip())
        if m:
            name, mins = m.group(1).strip(), int(m.group(2))
        out.append((name, mins))
    return out


def region_budget_text(budget):
    """环线预算 → 给用户的文本行（数字旁写口径：明细 + 每项怎么算的）。"""
    d = budget.get("detail") or {}
    basis = budget.get("basis") or {}
    lines = ["", f"## 预算：约 {budget['total']} 元（含 {budget.get('contingency', 0)} 元机动预留）"]
    lines.append(f"- 门票约 {d.get('门票', 0)} 元（{basis.get('门票', '按节点门票价')}）")
    lines.append(f"- 餐饮约 {d.get('餐饮', 0)} 元（{basis.get('餐饮', '按档位估算')}）")
    lines.append(f"- 住宿约 {d.get('住宿', 0)} 元（{basis.get('住宿', '按档位估算')}）")
    for x in budget.get("downgraded") or []:
        lines.append(f"- {x}")
    if budget.get("over"):
        lines.append(f"- 超预算 {budget['over']} 元（已降到最低档仍超）")
    return "\n".join(lines)


class PlanSession:
    """一次对话请求内的排程会话：需求/候选池/上次提交结果都放这里。"""

    def __init__(self):
        """空会话；首次调用 plan_start 时才解析需求与建候选池。"""
        self.text = ""
        self.brief = None
        self.pois = []
        self.by_pid = {}
        self.data_source = ""
        self.result = None
        self.preview_calls = 0          # day_preview 已用次数（防止逐天暴力试排）
        self.leg_calls = 0              # drive_leg 已用次数（防止反复查车程）

    # ---------- 内部：名称 → 候选池 poi ----------
    def _find(self, name):
        """按名称找候选项：全等 → 互含 → 都找不到返回 None。"""
        name = str(name or "").strip()
        if name in self.by_pid:
            return self.by_pid[name]
        for p in self.pois:
            if name and (name in p["name"] or p["name"] in name):
                return p
        return None

    # ---------- 工具 1：解析需求 + 给候选池 ----------
    def start(self, text):
        """解析用户需求 → 返回需求摘要 + 候选池（含名称/标签/建议分钟/评分）。"""
        self.text = str(text or "")
        try:
            self.brief = parse_brief({"text": self.text})
            if self.brief.get("trip_type") == "overview":     # 全国/中国全境：分段总览（不硬塞天数）
                from ...plan.services.nodes import build_overview
                body = build_overview(self.brief)
                self.data_source = "overview"
                self.result = {"overview": True, "text": body, "budget": {}, "issues": []}
                return ("全国范围：程序已生成「分段线路总览」（不是每日行程）。请按下面线路整理给用户："
                        "每条给线路名、约几天、城市、最佳季节、一句特色；最后请用户挑一段，再给那一段排每日行程。"
                        "\n" + body[:1800])
            if self.brief.get("trip_type") == "region":      # 内置环线：模型按天数/偏好/必去挑变体 → 骨架 + 预算
                from ...plan.services.nodes import build_region_plan
                from ...plan.services.nodes.region import choose_variant, region_budget, variant_days
                variant, vwhy, vsrc = choose_variant(self.brief)
                plan, by_pid, info = build_region_plan(self.brief, variant=variant)
                self.pois, self.by_pid, self.data_source = list(by_pid.values()), by_pid, "region-seed"
                budget = region_budget(self.brief, plan, by_pid)
                body = template_text(self.brief, plan, by_pid, info) + region_budget_text(budget)
                self.result = {"days": [[by_pid[s["pid"]]["name"] for s in d["stops"]] for d in plan["days"]],
                               "text": body, "transport": {"source": "region-seed"}, "budget": budget, "issues": [],
                               "region": True, "variant": info.get("route_name")}
                from ...plan.models import ROUTES
                others = [f"{v['name']}（约{variant_days(v)}天）" for v in ROUTES[self.brief["destination"]]["variants"]
                          if v["name"] != info.get("route_name")]
                return ("内置环线「%s」｜变体选择依据：%s｜从 %s 出发、回 %s｜共 %d 天｜里程约 %s 公里。"
                        "按下面骨架直接答复（不用 submit_plan）：每天去哪按骨架顺序，停留多日的是安排好的慢玩停留；"
                        "预算数字必须用下面程序算好的、数字旁写口径。"
                        % (info.get("route_name"), vwhy, info.get("start"), info.get("end"),
                           len(plan["days"]), info.get("total_km"))
                        + ("\n其它可换变体：" + "、".join(others) + "（用户说换哪条我就换）" if others else "")
                        + "\n" + body[:1800])
            self.pois, self.by_pid, self.data_source = build_pool(self.brief)
        except ClarificationNeeded as e:
            return "需要向用户追问（先问清楚，不要自己猜）：" + "；".join(e.questions)
        except ValueError as e:
            return f"需求无法受理：{e}"
        b = self.brief
        lines = [f"需求：{b['destination']} {b['days']}天 {b['people']}人，总预算 {b.get('budget')} 元"
                 f"（{b.get('budget_tier')}档），节奏 {b['pace']}，出行方式 {b.get('transport_mode') or 'driving'}，"
                 f"数据源 {self.data_source}。"]
        if b.get("must_see"):
            lines.append(f"必去：{b['must_see']}")
        if b.get("start_date"):
            from datetime import date as _date
            wd0 = "一二三四五六日"[_date.fromisoformat(b["start_date"]).isoweekday() - 1]
            lines.append(f"出发日期：{b['start_date']}（已按此日期做闭馆日校验；第1天=周{wd0}）")
        if b.get("room_price") or b.get("meal_price"):
            lines.append(f"用户给的实际单价：住宿 {b.get('room_price') or '按档位估算'} 元/间/晚；餐饮 {b.get('meal_price') or '按档位估算'} 元/人/天")
        if b.get("blocked"):
            lines.append("占用时段：" + "；".join(f"第{x['day']}天 {x['start']}-{x['end']} {x['title']}" for x in b["blocked"]))
        lines.append(f"每天时间窗 {b['day_start']}–{b['day_end']}；午休 {b.get('lunch_break_min') or 0} 分钟；"
                     f"每日车程上限 {b.get('max_drive_min') or '不限'} 分钟；"
                     f"兴趣 {b.get('interests') or '[]'}；避开 {b.get('avoid') or '[]'}；"
                     f"热门偏好 {b.get('popularity_pref') or '无'}；忌口 {b.get('diet') or '[]'}")
        lines.append("节奏上限：slow≤2 个点/天 & 强度≤3 & ≤7 小时；normal≤3 / 5 / 9；fast≤4 / 7 / 11")
        lines.append("候选池（名称|区域|标签|建议分钟|强度|评分|开放时间）：")
        for p in self.pois:
            lines.append(f"{p['name']}|{p.get('area') or '-'}|{'/'.join(p.get('tags') or [])}|"
                         f"{int((p.get('hours') or 2) * 60)}|{p.get('intensity') or 1}|"
                         f"{p.get('rating') if p.get('rating') is not None else '无评分'}|"
                         f"{(p.get('open_week') or '-')[:36]}"
                         + ("|必去" if p.get("must_keys") else ""))
        lines.append("用户长期偏好：" + memory_profile.profile_text().replace("\n", " "))
        if b.get("scope") == "multi_city":
            from ...scope.services import rank as scope_rank, render as scope_render
            from ...plan.services.multi import _alt_limits
            a_safe, a_high = _alt_limits(b.get("text"))
            res = scope_rank.expand(b["destination"], b.get("days") or 7, "", "",
                                    b.get("interests") or [], b.get("keywords") or [], 2,
                                    alt_safe=a_safe, alt_high=a_high)
            lines.append("【检测到多城市/周边省需求】以下是程序按科学数据选出的城市：")
            lines.append(scope_render.scope_text(res))
            lines.append("要出完整多城路线请直接调 plan_multi(text=用户原话)；这里只给城市排名与理由。")
        return "\n".join(lines)

    # ---------- 工具 2：两点车程 ----------
    def leg(self, a, b):
        """查两点间车程（按用户出行方式）：返回 公里 / 分钟 / 来源；每会话最多 6 次（提交时程序会自动算）。"""
        if self.brief is None:
            return "先调 plan_start 解析需求。"
        self.leg_calls += 1
        if self.leg_calls > 6:
            return ("查车程次数已用完（每次对话最多 6 次）。直接排好方案调 submit_plan，车程和超限会在提交时由程序一次算清。")
        pa, pb = self._find(a), self._find(b)
        if not pa or not pb:
            return f"候选池里找不到「{a if not pa else b}」，请用候选池里的名称。"
        km, mins, src = route_leg(pa, pb, self.brief.get("transport_mode") or "driving")
        return f"{pa['name']} → {pb['name']}：约 {km} 公里 / {mins} 分钟（{src}）"

    # ---------- 工具 3：试排一天 ----------
    def preview(self, day, stops):
        """试排某一天 → 时间线 + 是否超结束时间/超车程/撞占用；每个会话最多 3 次（防逐天暴力试排）。"""
        if self.brief is None:
            return "先调 plan_start 解析需求。"
        self.preview_calls += 1
        if self.preview_calls > 3:
            return ("试排次数已用完（每次对话最多 3 次）。请直接整理整份方案调 submit_plan——"
                    "它会一次返回所有违规（哪一天、什么问题），按清单改再提交；若确实排不下，如实告诉用户哪条做不到。")
        b = self.brief
        rows = []
        for name, mins in _fmt_stops(stops):
            p = self._find(name)
            if not p:
                return f"候选池里找不到「{name}」，请用候选池里的名称。"
            rows.append({"pid": p["pid"], "minutes": mins})
        tl = schedule_day(b, int(day), rows, self.by_pid)
        lines = [f"第{day}天试排（{len(rows)} 个点）："]
        for r in tl["rows"]:
            lines.append(f"  {min_to_hhmm(r['start'])}–{min_to_hhmm(r['end'])} {r['name']}（车程 {r['drive']} 分钟）")
        end_lim = rules.hhmm_to_min(b.get("day_end") or "20:00", 1200)
        flags = []
        if tl["end"] > end_lim:
            flags.append(f"✗ 结束 {min_to_hhmm(tl['end'])} 超过 day_end {b.get('day_end')}")
        if b.get("max_drive_min") and tl["drive_total"] > int(b["max_drive_min"]):
            flags.append(f"✗ 当天车程 {tl['drive_total']} 分钟 超过上限 {b['max_drive_min']}")
        max_pts, max_int, max_hrs = rules.PACE.get(b.get("pace") or "normal", rules.PACE["normal"])
        if len(rows) > max_pts:
            flags.append(f"✗ 点数 {len(rows)} 超过节奏上限 {max_pts}")
        if sum(self.by_pid[r["pid"]]["intensity"] for r in rows) > max_int:
            flags.append(f"✗ 强度超上限 {max_int}")
        if (tl["end"] - rules.hhmm_to_min(b.get("day_start") or "09:00", 540)) > max_hrs * 60:
            flags.append(f"✗ 总时长超 {max_hrs} 小时")
        lines.append(f"  结束 {min_to_hhmm(tl['end'])}，总车程 {tl['drive_total']} 分钟，游览 {tl['visit_total']} 分钟；"
                     + ("；".join(flags) if flags else "本天没问题 ✓"))
        return "\n".join(lines)

    # ---------- 工具 4：提交方案（程序校验） ----------
    def submit(self, days):
        """提交完整方案 → 程序硬约束校验；通过则生成骨架/预算/文案，不通过返回违规清单。"""
        if self.brief is None:
            return "先调 plan_start 解析需求。"
        b = self.brief
        plan_days = []
        for i, d in enumerate(days or [], 1):
            day_no = int(d.get("day") or i)
            stops = []
            for name, mins in _fmt_stops(d.get("stops") or []):
                p = self._find(name)
                if not p:
                    return f"第{day_no}天：候选池里找不到「{name}」，请改用候选池里的名称。"
                stops.append({"pid": p["pid"], "minutes": mins})
            plan_days.append({"day": day_no, "stops": stops})
        plan = {"days": plan_days}
        issues = verify(b, plan, self.by_pid)
        if issues:
            return f"未通过校验（{len(issues)} 条）：\n" + "\n".join(f"- {x['text']}" for x in issues) +                    "\n请按上面逐条修改后重新 submit_plan。"
        # 通过：真实车程 + 预算 + 文案（与 /api/plan 同一套计算）
        mode = b.get("transport_mode") or "driving"
        route_fn = lambda x, y: route_leg(x, y, mode)
        transport = build_transport(b, plan, self.by_pid, route_fn)
        budget = city_budget(b, plan, self.by_pid) if b["trip_type"] == "city" else             {"tier": b.get("budget_tier"), "total": 0, "contingency": 0, "over": 0, "detail": {}, "downgraded": []}
        outline = template_text(b, plan, self.by_pid)
        text = outline           # 省掉一次润色模型调用：最终答复由对话模型自己组织，这里只作参考文本
        issues2 = rules.budget_issue(budget)
        self.result = {"days": [[self.by_pid[s["pid"]]["name"] for s in d["stops"]] for d in plan_days],
                       "budget": budget, "transport": transport, "text": text,
                       "issues": [x["text"] for x in issues2]}
        lines = ["通过校验 ✓ 方案已生成："]
        for i, ds in enumerate(self.result["days"], 1):
            lines.append(f"第{i}天：" + " → ".join(ds))
        if budget.get("total"):
            d = budget.get("detail") or {}
            lines.append(f"预算合计 {budget['total']} 元（{budget.get('tier')}档，含10%预留；估算）："
                         f"门票 {d.get('门票')} + 餐饮 {d.get('餐饮')} + 住宿 {d.get('住宿')}")
            if budget.get("basis"):
                lines.append("估算口径：" + "；".join(f"{k}：{v}" for k, v in budget["basis"].items()))
            if self.result["budget"].get("downgraded"):
                lines.append("降档：" + "；".join(budget["downgraded"]))
        if self.result["issues"]:
            lines.append("注意：" + "；".join(self.result["issues"]))
        lines.append("交通来源：" + transport["source"])
        lines.append("正文：\n" + text[:1500])
        return "\n".join(lines)
