"""表达层文本校验：LLM 扩写是否每天都写到了（替代原先 `"第N天" in txt` 的字面匹配）。

原写法只认"第1天"这种写法：模型写成"第 1 天""第一天""Day 1"就被判成截断而误降级成模板。
这里统一识别"第X天"（阿拉伯数字/全角数字/中文数字，允许中间有空格），
判定口径：1..N 每天都要出现，缺则视为截断（调用方降级模板）。
"""
import re

_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_DAY_RE = re.compile(r"第\s*([0-9０-９]+|[一二两三四五六七八九十]+)\s*天")


def _to_int(token):
    """把匹配到的天序号转成整数：支持 阿拉伯/全角/中文（十、十二、二十）。"""
    token = token.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if token.isdigit():
        return int(token)
    if "十" in token:                       # 十=10, 十二=12, 二十=20
        head, _, tail = token.partition("十")
        return (_CN_DIGIT.get(head, 1) if head else 1) * 10 + (_CN_DIGIT.get(tail, 0) if tail else 0)
    return _CN_DIGIT.get(token, 0)


def missing_days(text, n):
    """返回 1..n 里没有被提到的天序号列表（空列表=每天都写到了）。"""
    got = {_to_int(m.group(1)) for m in _DAY_RE.finditer(text or "")}
    return [i for i in range(1, n + 1) if i not in got]
