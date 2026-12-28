"""范围业务：把打分结果拼成给大模型看的紧凑文字。"""


def _line(c):
    """一行候选：城市(省) 分数 距锚点 气温 降水 日照 海拔 关键词命中 + 理由。"""
    bits = [f"{c['city']}（{c['province']}）", f"综合{c['score']}分", f"距{c.get('km')}公里"]
    if c.get("temp") is not None:
        bits.append(f"往年同期均温{c['temp']}℃")
    if c.get("precip_mm") is not None:
        bits.append(f"降水{c['precip_mm']}mm/天")
    if c.get("sunshine_h") is not None:
        bits.append(f"日照{c['sunshine_h']}h/天")
    if c.get("altitude") is not None:
        bits.append(f"海拔{int(c['altitude'])}米")
    if c.get("hits"):
        bits.append("；".join(f"「{k}」{v}处" for k, v in c["hits"].items()))
    return " | ".join(bits) + "\n    " + c.get("reason", "")


def scope_text(res):
    """范围展开结果 → 多行文字（推荐 + 备选 + 数据口径）。"""
    if not res.get("picked"):
        return res.get("note") or "没能展开出候选城市"
    lines = [f"锚点 {res['anchor']}，窗口 {res.get('window') or '-'}；按数据选出的推荐城市："]
    for i, c in enumerate(res["picked"], 1):
        lines.append(f"{i}) " + _line(c))
    if res.get("others"):
        lines.append("备选（分数次之，附淘汰原因）：")
        for c in res["others"][:4]:
            lines.append("- " + _line(c))
    lines.append(res.get("note", ""))
    return "\n".join(lines)
