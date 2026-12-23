"""Minimal LLM client. Used only for text -> typed data (bylaw extraction,
brief parsing). Provider chosen from environment:
  ANTHROPIC_API_KEY  -> Anthropic Messages API (model: ANTHROPIC_MODEL)
  HF_TOKEN           -> Hugging Face router, OpenAI-compatible (model: LLM_MODEL)
  OPENAI_API_KEY     -> OpenAI-compatible endpoint (OPENAI_BASE_URL, LLM_MODEL)
"""
from __future__ import annotations

import json
import os
import re
import urllib.request


class LLMUnavailable(RuntimeError):
    pass


def provider() -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("HF_TOKEN"):
        return "hf"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    return ""


def _post(url: str, headers: dict, payload: dict, timeout: int = 180) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def complete(system: str, user: str, max_tokens: int = 4000) -> str:
    p = provider()
    if p == "anthropic":
        model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
        out = _post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
             "content-type": "application/json"},
            {"model": model, "max_tokens": max_tokens, "system": system,
             "messages": [{"role": "user", "content": user}]},
        )
        return "".join(b.get("text", "") for b in out.get("content", []))
    if p in ("hf", "openai"):
        if p == "hf":
            base, key = "https://router.huggingface.co/v1", os.environ["HF_TOKEN"]
        else:
            base, key = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"), os.environ["OPENAI_API_KEY"]
        model = os.environ.get("LLM_MODEL", "meta-llama/Llama-3.3-70B-Instruct" if p == "hf" else "gpt-4o")
        out = _post(
            base.rstrip("/") + "/chat/completions",
            {"Authorization": f"Bearer {key}", "content-type": "application/json"},
            {"model": model, "max_tokens": max_tokens, "temperature": 0,
             "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
        )
        return out["choices"][0]["message"]["content"]
    raise LLMUnavailable("No LLM key set (ANTHROPIC_API_KEY, HF_TOKEN or OPENAI_API_KEY).")


def parse_json(text: str):
    """Extract the first JSON object from a model reply."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in reply")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("unterminated JSON object")
