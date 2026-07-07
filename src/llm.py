"""分析大脑封装：支持 OpenAI 与 Anthropic 两种 provider。"""
import json
from typing import List, Dict

from . import config

_client = None


def _get():
    global _client
    if _client is not None:
        return _client
    if config.LLM_PROVIDER == "anthropic":
        from anthropic import Anthropic
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("LLM_PROVIDER=anthropic 但缺少 ANTHROPIC_API_KEY。")
        _client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    else:
        from openai import OpenAI
        if not config.OPENAI_API_KEY:
            raise RuntimeError("缺少 OPENAI_API_KEY。")
        _client = OpenAI(api_key=config.OPENAI_API_KEY)
    return _client


def chat(system: str, messages: List[Dict], temperature: float = 0.4,
         max_tokens: int = 4000, json_mode: bool = False, effort: str = None,
         model: str = None) -> str:
    """messages: [{"role":"user"/"assistant","content":...}]，返回文本。"""
    client = _get()
    model = model or config.LLM_MODEL
    if config.LLM_PROVIDER == "anthropic":
        resp = client.messages.create(
            model=model,
            system=system,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return resp.content[0].text
    else:
        # GPT-5 系列 / o 系列：用 max_completion_tokens，且只接受默认 temperature
        is_new = any(model.startswith(p) for p in ("gpt-5", "o1", "o3", "o4"))
        kwargs = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
        }
        if is_new:
            kwargs["max_completion_tokens"] = max_tokens
            if effort:                       # 推理档位：low=快答（聊天），默认=深想（建模）
                kwargs["reasoning_effort"] = effort
        else:
            kwargs["max_tokens"] = max_tokens
            kwargs["temperature"] = temperature
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = client.chat.completions.create(**kwargs)
        except Exception:
            # 兼容性兜底：逐个去掉可能不被支持的参数重试
            kwargs.pop("response_format", None)
            try:
                resp = client.chat.completions.create(**kwargs)
            except Exception:
                if "reasoning_effort" not in kwargs:
                    raise
                kwargs.pop("reasoning_effort", None)
                resp = client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        content = choice.message.content or ""
        if not content.strip() and choice.finish_reason == "length":
            # 推理模型把预算全花在思考上，没写出正文
            raise RuntimeError(
                f"{model} 的输出被 token 上限截断（预算 {max_tokens}，其中含思考 token）。"
                "请调大 max_tokens / CHAT_MAX_TOKENS。")
        return content


def chat_stream(system: str, messages: List[Dict], temperature: float = 0.4,
                max_tokens: int = 4000, effort: str = None, model: str = None):
    """流式返回文本片段，用于网页端边生成边显示。"""
    client = _get()
    model = model or config.LLM_MODEL
    if config.LLM_PROVIDER == "anthropic":
        with client.messages.stream(
            model=model,
            system=system,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        ) as stream:
            for text in stream.text_stream:
                if text:
                    yield text
        return

    is_new = any(model.startswith(p) for p in ("gpt-5", "o1", "o3", "o4"))
    kwargs = {
        "model": model,
        "messages": [{"role": "system", "content": system}] + messages,
        "stream": True,
    }
    if is_new:
        kwargs["max_completion_tokens"] = max_tokens
        if effort:
            kwargs["reasoning_effort"] = effort
    else:
        kwargs["max_tokens"] = max_tokens
        kwargs["temperature"] = temperature
    for chunk in client.chat.completions.create(**kwargs):
        delta = chunk.choices[0].delta.content or ""
        if delta:
            yield delta


def chat_json(system: str, user: str, temperature: float = 0.2,
              max_tokens: int = 4000) -> dict:
    """要求模型输出 JSON，并解析。容错处理代码块包裹。"""
    txt = chat(system, [{"role": "user", "content": user}],
               temperature=temperature, max_tokens=max_tokens, json_mode=True)
    txt = txt.strip()
    if txt.startswith("```"):
        txt = txt.split("```", 2)[1]
        if txt.startswith("json"):
            txt = txt[4:]
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        # 兜底：截取最外层花括号再试一次（模型偶尔在 JSON 前后加话）
        lo, hi = txt.find("{"), txt.rfind("}")
        if lo >= 0 and hi > lo:
            return json.loads(txt[lo:hi + 1])
        raise
