"""证据业务：网页检索（手机百度为主，百度PC/Bing 兜底；带限速与相关性过滤）。"""
import html
import re
import threading
import time
import urllib.parse
import urllib.request

_UA_PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
_UA_M = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 "
         "Mobile/15E148 Safari/604.1")
_LOCK = threading.Lock()
_LAST = [0.0]


def _throttle():
    """全局限速：两次检索至少隔 1.2 秒，降低被反爬拦的概率。"""
    with _LOCK:
        gap = time.time() - _LAST[0]
        if gap < 1.2:
            time.sleep(1.2 - gap)
        _LAST[0] = time.time()


def _clean(s):
    """去标签 + 反转义 + 压空白。"""
    s = re.sub(r"<.*?>", "", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _get(url, ua, timeout=15):
    """GET 一页 HTML；失败返回空串。"""
    _throttle()
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"})
    try:
        return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
    except Exception:
        return ""


def _filter(items, must_have, limit):
    """只留标题/摘要提到关键词的结果（相关性过滤）。"""
    out = []
    for it in items:
        if must_have and must_have not in (it["title"] + it["snippet"]):
            continue
        out.append(it)
        if len(out) >= limit:
            break
    return out


def _mobile_baidu(query, must_have, limit):
    """手机百度：h3 为标题，其后 700 字符做摘要。"""
    raw = _get("https://m.baidu.com/s?" + urllib.parse.urlencode({"word": query}), _UA_M, 20)
    items = []
    for m in re.finditer(r"<h3[^>]*>(.*?)</h3>", raw, re.S):
        title = _clean(m.group(1))
        if not title:
            continue
        seg = raw[m.end():m.end() + 1500]
        texts = re.findall(r'"text":"(.*?)"', seg)          # 百度内嵌 JSON 里的摘要文本
        if texts:
            snip = _clean(" ".join(texts[:3]))[:220]
        else:
            snip = _clean(seg.split("<!--")[0].split('{"')[0])[:180]
        items.append({"title": title[:90], "snippet": snip, "url": ""})
    return _filter(items, must_have, limit)


def _pc_baidu(query, must_have, limit):
    """PC 百度：result 容器取 h3 标题 + 摘要。"""
    raw = _get("https://www.baidu.com/s?" + urllib.parse.urlencode({"wd": query, "rn": 20}), _UA_PC)
    items = []
    for block in re.split(r'<div[^>]+class="result[^"]*"', raw)[1:]:
        m = re.search(r'<h3[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        title = _clean(m.group(2))
        snip = _clean(block)[:200]
        items.append({"title": title[:90], "snippet": snip, "url": m.group(1)[:200]})
    return _filter(items, must_have, limit)


def _bing(query, must_have, limit):
    """Bing 兜底：b_algo 块解析标题 + 摘要。"""
    raw = _get("https://cn.bing.com/search?" + urllib.parse.urlencode({"q": query}), _UA_PC)
    items = []
    for b in re.findall(r'<li class="b_algo".*?</li>', raw, re.S):
        t = re.search(r"<h2[^>]*>(.*?)</h2>", b, re.S)
        u = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"', b)
        p = re.search(r"<p[^>]*>(.*?)</p>", b, re.S)
        items.append({"title": _clean(t.group(1) if t else "")[:90], "snippet": _clean(p.group(1) if p else "")[:180],
                      "url": (u.group(1)[:200] if u else "")})
    return _filter(items, must_have, limit)


def web_search(query, must_have="", limit=5):
    """网页检索主入口：手机百度 → 电脑百度 → Bing，任一有结果即返回。"""
    for fn in (_mobile_baidu, _pc_baidu, _bing):
        try:
            out = fn(query, must_have, limit)
        except Exception:
            out = []
        if out:
            return out
    return []
