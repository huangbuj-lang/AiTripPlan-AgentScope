"""全国分段总览（节点子模块）：用户说“全国/把中国玩一遍”时，不硬塞进 15 天，
让模型按整片中国给出若干段区域线路（每段天数/城市/最佳季节/理由），用户挑一段再排每日行程。"""
import json

from app.core import config
from app.core.llm import deepseek

OVERVIEW_PROMPT = """你是资深国内旅行规划师。用户想“把中国都玩一遍”，这是没法一次排完的大工程，
请把它拆成若干条区域线路（每一条都是可独立成行的一段），覆盖全国各地（东北、华北、西北、西南、
华中、华东、华南、闽粤、云贵、高原等都要照顾到），给用户一张全国分段总览。

用户原话：「{text}」
{extra}
请输出 JSON：
{{"intro": "一两句总思路（怎么分月/分季、预算不定就先不提钱）",
 "segments": [{{"name": "线路名（如 西北大环线）", "days": 12, "cities": ["西宁","张掖","敦煌"],
              "season": "最佳季节（如 6-9 月）", "why": "这一段的特色一句话"}}],
 "tips": ["实操建议（如 一次只玩一段、每段之间高铁/飞机衔接）2-3 条"]}}
要求：8-10 条线路；每条 3-5 个城市；days 为该段建议天数（8-15 之间）；不要编造票价；
不要只推荐一条，要能拼成“全部体验一遍”的完整拼图。"""

# 模型没返回时的兜底（纯静态数据）：八大区 + 城市 + 季节
FALLBACK = [
    ("东北雪乡线", 10, ["哈尔滨", "雪乡", "长白山", "沈阳"], "12-2 月", "冰雪大世界、雾凇、林海雪原"),
    ("京津冀晋线", 10, ["北京", "天津", "承德", "大同"], "4-5 月 / 9-10 月", "故宫长城、清东陵、云冈石窟"),
    ("西北大环线", 12, ["西宁", "青海湖", "张掖", "敦煌", "西安"], "6-9 月", "莫高窟、丹霞、戈壁大漠"),
    ("新疆线", 14, ["乌鲁木齐", "赛里木湖", "伊犁", "喀什"], "6-9 月", "雪山草原 + 南疆古城"),
    ("川滇高原线", 14, ["成都", "川西", "稻城亚丁", "香格里拉", "丽江"], "4-6 月 / 9-10 月", "雪山湖泊、藏地风情"),
    ("云贵湘西线", 12, ["昆明", "大理", "丽江", "贵阳", "长沙"], "全年（春、秋最佳）", "喀斯特、古城、少数民族风情"),
    ("华东江南线", 10, ["杭州", "苏州", "乌镇", "黄山", "南京"], "3-5 月 / 9-11 月", "园林古镇、江南烟雨"),
    ("闽粤琼海线", 10, ["厦门", "泉州", "潮汕/广州", "海南"], "10-4 月", "海岸、海岛、美食"),
    ("鄂渝三峡线", 8, ["武汉", "宜昌", "重庆"], "3-5 月 / 9-11 月", "三峡、江城、山城火锅"),
    ("青藏线", 14, ["西宁", "格尔木", "拉萨", "林芝"], "5-10 月", "青藏公路、珠峰/纳木错（注意高反）"),
]


def _fallback(text):
    """没 Key / 模型失败：用静态八大区拼一张分段总览（不编票价）。"""
    lines = ["## 全国旅行分段总览", "",
             "把中国玩一遍建议拆成 9~10 段来走，每段 8~14 天，一次走一段、段间高铁/飞机衔接：", ""]
    for name, days, cities, season, why in FALLBACK:
        lines.append(f"- **{name}**｜约 {days} 天｜最佳季节 {season}｜城市：{'、'.join(cities)}｜{why}")
    lines += ["", "**实操建议**", "- 先选一段（按季节 + 假期长度），确定后我再给你排每日亮点、车程与预算；",
              "- 一次只走一段，别一段里塞两条线；高原段（青藏/新疆）注意高反，留 1-2 天适应。"]
    return "\n".join(lines)


def build_overview(brief):
    """全国分段总览 → 文本（模型生成；失败用静态兜底）。"""
    text = str(brief.get("text") or "")
    if config.DEEPSEEK_KEY:
        try:
            extra = ""
            if brief.get("days"):
                extra += f"用户给的参考天数：{brief['days']} 天。"
            if brief.get("start_date"):
                extra += f"参考出发日期：{brief['start_date']}。"
            prompt = OVERVIEW_PROMPT.replace("{text}", text[:300]).replace("{extra}", extra)
            raw = deepseek(prompt, max_tokens=1600, json_mode=True)
            i, j = raw.find("{"), raw.rfind("}")
            out = json.loads(raw[i:j + 1])
            segs = out.get("segments") or []
            if segs:
                lines = ["## 全国旅行分段总览（把中国玩一遍的拼图）"]
                if out.get("intro"):
                    lines.append(str(out["intro"]))
                lines.append("")
                for s in segs:
                    cities = s.get("cities") or []
                    lines.append(f"- **{s.get('name', '线路')}**｜约 {s.get('days') or '-'} 天｜最佳季节 {s.get('season') or '-'}｜"
                                 f"城市：{'、'.join(cities) if isinstance(cities, list) else cities}｜{s.get('why') or ''}")
                tips = out.get("tips") or []
                if tips:
                    lines.append("")
                    lines.append("**实操建议**")
                    lines.append("\n".join(f"- {t}" for t in tips[:3]))
                lines.append("")
                lines.append("想走哪一段告我，我直接给那一段排每日行程、车程和预算。")
                return "\n".join(lines)
        except Exception:
            pass
    return _fallback(text)
