"""DeepSeek 客户端（公共类，唯一出口）：单轮 deepseek()、多轮带工具 chat()。"""
import json
import os
import threading
import urllib.request

from app.core import config

URL = "https://api.deepseek.com/chat/completions"
_SEM = threading.BoundedSemaphore(max(1, int(os.getenv("LLM_MAX_CONCURRENCY", "4"))))   # 全局模型并发上限（防 429/402）


def _request(body, timeout=180):
    """发一次 chat/completions 请求 → JSON；受全局并发上限约束（多城并发×评测并发时排队，不打爆模型接口）。"""
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {config.DEEPSEEK_KEY}"})
    with _SEM:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())


def deepseek(prompt, max_tokens=8000, json_mode=False):
    """单轮问答 → 文本；json_mode=True 要求模型只输出合法 JSON。"""
    body = {"model": config.DEEPSEEK_MODEL, "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return _request(body)["choices"][0]["message"]["content"]


def chat(messages, tools=None, max_tokens=4000, timeout=180):
    """多轮对话（可带 tools）→ assistant message 字典（可能含 tool_calls）。"""
    body = {"model": config.DEEPSEEK_MODEL, "max_tokens": max_tokens, "messages": messages}
    if tools:
        body["tools"] = tools
    return _request(body, timeout)["choices"][0]["message"]
