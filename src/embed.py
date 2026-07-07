"""OpenAI 向量化封装，带批处理与简单重试。"""
import time
from typing import List

from . import config

_client = None


def _get():
    global _client
    if _client is None:
        from openai import OpenAI
        if not config.OPENAI_API_KEY:
            raise RuntimeError("缺少 OPENAI_API_KEY，请在 .env 中填写。")
        _client = OpenAI(api_key=config.OPENAI_API_KEY)
    return _client


def embed_texts(texts: List[str], batch_size: int = 64) -> List[List[float]]:
    """把一批文本转成向量；自动分批。"""
    client = _get()
    out: List[List[float]] = []
    for i in range(0, len(texts), batch_size):
        batch = [t.replace("\n", " ")[:8000] for t in texts[i:i + batch_size]]
        kwargs = {}
        if config.EMBED_DIMENSIONS and "text-embedding-3" in config.EMBED_MODEL:
            kwargs["dimensions"] = int(config.EMBED_DIMENSIONS)
        for attempt in range(4):
            try:
                resp = client.embeddings.create(
                    model=config.EMBED_MODEL, input=batch, **kwargs)
                out.extend([d.embedding for d in resp.data])
                break
            except Exception as e:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
    return out


def embed_one(text: str) -> List[float]:
    return embed_texts([text])[0]
