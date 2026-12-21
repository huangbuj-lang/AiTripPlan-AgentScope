"""DeepSeek 客户端（唯一出口）。"""
import json, urllib.request
from shared import config

def deepseek(prompt, max_tokens=8000):
    body = json.dumps({"model": "deepseek-chat", "max_tokens": max_tokens,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {config.DEEPSEEK_KEY}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode())["choices"][0]["message"]["content"]

