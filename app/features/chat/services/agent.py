"""对话业务：LLM 多轮工具调用（agent 自主排程 + 调工具 + 组织回答）。"""
import datetime
import json
import time

from app.core import config, llm
from ..models import MAX_TOOL_ROUNDS, SYSTEM_PROMPT
from .plan_tools import PlanSession
from .tools import TOOLS, execute

_STOP_MARKS = ("<｜｜DSML", "<|", "<｜DS")      # 模型偶发把工具调用标记吐成文本，直接截掉


def _clean_reply(text):
    """截掉模型伪工具调用标记，返回干净文本。"""
    s = (text or "").strip()
    for m in _STOP_MARKS:
        i = s.find(m)
        if i >= 0:
            s = s[:i].strip()
    return s


def _chat(messages, **kw):
    """调模型：失败（限流/临时错误/余额抖动）重试一次再抛。"""
    last = None
    for attempt in range(2):
        try:
            return llm.chat(messages, **kw)
        except Exception as e:
            last = e
            if attempt == 0:
                time.sleep(1.5)
    raise last


def _final_answer(messages):
    """收口：不再给工具，要求模型直接给用户答复（防止继续要工具/吐标记）。"""
    messages.append({"role": "user", "content": "（系统提示）工具调用次数已达上限，请直接用中文向用户总结答复，不要再调用任何工具，也不要输出工具调用标记。"})
    msg = _chat(messages, tools=None, max_tokens=1800)
    return _clean_reply(msg.get("content") or "")


def handle(message):
    """处理一句话 → (回复文本, 用到的工具名列表)；模型服务异常时给可读提示而不是 500。"""
    try:
        return _run(message)
    except Exception as e:
        return f"模型服务暂时不可用（{type(e).__name__}），请稍后再试。", []


def _run(message):
    """真正的对话循环；_chat 调模型失败会重试一次。"""
    if not config.DEEPSEEK_KEY:
        return "服务未配置模型 Key（DEEPSEEK_API_KEY），无法回答。", []
    today = datetime.date.today().isoformat()
    messages = [{"role": "system", "content": SYSTEM_PROMPT.replace("{today}", today)},
                {"role": "user", "content": message}]
    session = PlanSession()                       # 本次请求内共享：需求/候选池/方案
    used = []
    n_calls = 0
    for _ in range(MAX_TOOL_ROUNDS):
        msg = _chat(messages, tools=TOOLS, max_tokens=2000)
        calls = msg.get("tool_calls") or []
        if not calls:
            return _clean_reply(msg.get("content") or ""), used
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            name = c.get("function", {}).get("name", "")
            try:
                args = json.loads(c.get("function", {}).get("arguments") or "{}")
            except Exception:
                args = {}
            used.append(name)
            n_calls += 1
            messages.append({"role": "tool", "tool_call_id": c.get("id"),
                             "content": execute(name, args, session)[:6000]})
        if n_calls >= 16:                         # 工具调用过多：不再给工具，让模型直接给用户一个收口答复
            return _final_answer(messages) or "按目前条件试排太多次都过不了校验：建议放宽一条约束（天数/每天车程/必去点）再试。", used
    return _final_answer(messages) or "这个问题我调用工具轮次太多了，请换个更具体的问法。", used
