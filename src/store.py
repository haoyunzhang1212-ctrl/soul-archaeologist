"""Redis 存储层：向量索引（RediSearch HNSW）+ 自我模型 + 条目指纹。

需要 redis-stack（含 RediSearch / RedisJSON 模块）。
启动：docker run -d -p 6379:6379 redis/redis-stack:latest
"""
import json
import struct
from typing import List, Dict, Optional

import numpy as np
import redis
from redis.exceptions import ResponseError
from redis.commands.search.field import VectorField, TagField, TextField, NumericField
try:  # redis-py >= 6 用 index_definition；旧版用 indexDefinition
    from redis.commands.search.index_definition import IndexDefinition, IndexType
except ImportError:  # pragma: no cover
    from redis.commands.search.indexDefinition import IndexDefinition, IndexType
from redis.commands.search.query import Query

from . import config

_client: Optional[redis.Redis] = None


def get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.from_url(config.REDIS_URL, decode_responses=False)
        _client.ping()
    return _client


def has_search_module() -> bool:
    try:
        mods = get_client().module_list()
        names = {m.get(b"name", b"").decode() if isinstance(m.get(b"name", b""), bytes)
                 else m.get("name", "") for m in mods}
        return any("search" in n.lower() for n in names)
    except Exception:
        return False


# ---------- 向量索引 ----------
def ensure_index(dim: int = None):
    dim = dim or config.EMBED_DIM
    r = get_client()
    try:
        r.ft(config.INDEX_NAME).info()
        return  # 已存在
    except Exception:
        pass
    schema = (
        VectorField(
            "vector", "HNSW",
            {"TYPE": "FLOAT32", "DIM": dim, "DISTANCE_METRIC": "COSINE",
             "M": 16, "EF_CONSTRUCTION": 200},
        ),
        TagField("entry_id"),
        TagField("date"),
        TextField("text"),
        NumericField("ts"),   # 日期转成的可排序数字 YYYYMMDD
    )
    definition = IndexDefinition(prefix=[config.CHUNK_PREFIX], index_type=IndexType.HASH)
    r.ft(config.INDEX_NAME).create_index(schema, definition=definition)


def _has_chunks(r: redis.Redis = None) -> bool:
    r = r or get_client()
    return next(r.scan_iter(match=f"{config.CHUNK_PREFIX}*", count=1000), None) is not None


def clear_vector_store():
    """清空向量索引、分块和条目指纹，用于可靠地全量重建。"""
    r = get_client()
    drop_index(delete_docs=True)
    keys = list(r.scan_iter(match=f"{config.CHUNK_PREFIX}*", count=1000))
    if keys:
        r.delete(*keys)
    r.delete(config.ENTRIES_KEY)


def drop_index(delete_docs: bool = False):
    r = get_client()
    try:
        r.ft(config.INDEX_NAME).dropindex(delete_documents=delete_docs)
    except Exception:
        pass


def _date_to_ts(date: str) -> int:
    return int(date.replace("-", ""))


def to_float32(vec: List[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


# ---------- 写入 / 删除分块 ----------
def upsert_chunk(key: str, entry_id: str, date: str, idx: int,
                 text: str, vector: List[float], context: str = ""):
    get_client().hset(key, mapping={
        "entry_id": entry_id,
        "date": date,
        "idx": idx,
        "text": text,
        "context": context or text,
        "ts": _date_to_ts(date),
        "vector": to_float32(vector),
    })


def delete_entry_chunks(entry_id: str):
    """删除某条目下所有分块（用于条目被修改后重建）。"""
    r = get_client()
    pattern = f"{config.CHUNK_PREFIX}{entry_id}:*"
    keys = list(r.scan_iter(match=pattern, count=500))
    if keys:
        r.delete(*keys)


# ---------- 条目指纹（增量更新用） ----------
def get_entry_fingerprints() -> Dict[str, str]:
    raw = get_client().hgetall(config.ENTRIES_KEY)
    return {k.decode(): v.decode() for k, v in raw.items()}


def set_entry_fingerprint(entry_id: str, content_hash: str):
    get_client().hset(config.ENTRIES_KEY, entry_id, content_hash)


def remove_entry_fingerprint(entry_id: str):
    get_client().hdel(config.ENTRIES_KEY, entry_id)


# ---------- KNN 检索 ----------
def knn_search(query_vec: List[float], k: int = None,
               date_from: str = None, date_to: str = None) -> List[Dict]:
    k = k or config.TOP_K
    r = get_client()
    if not _has_chunks(r):
        return []
    ensure_index()
    filt = "*"
    if date_from or date_to:
        lo = _date_to_ts(date_from) if date_from else 0
        hi = _date_to_ts(date_to) if date_to else 99999999
        filt = f"@ts:[{lo} {hi}]"
    q = (
        Query(f"({filt})=>[KNN {k} @vector $vec AS score]")
        .sort_by("score")
        .return_fields("entry_id", "date", "text", "context", "score")
        .dialect(2)
    )
    try:
        res = r.ft(config.INDEX_NAME).search(
            q, query_params={"vec": to_float32(query_vec)}
        )
    except ResponseError as e:
        if "no such index" not in str(e).lower():
            raise
        ensure_index()
        res = r.ft(config.INDEX_NAME).search(
            q, query_params={"vec": to_float32(query_vec)}
        )

    def _dec(v):
        return v.decode() if isinstance(v, bytes) else v

    out = []
    for doc in res.docs:
        out.append({
            "entry_id": _dec(doc.entry_id),
            "date": _dec(doc.date),
            "text": _dec(doc.text),
            "context": _dec(getattr(doc, "context", "") or ""),
            "score": float(doc.score),  # cosine distance，越小越相关
        })
    return out


# ---------- 自我模型存取 ----------
def load_self_model() -> Optional[dict]:
    raw = get_client().get(config.MODEL_KEY)
    if not raw:
        return None
    return json.loads(raw.decode("utf-8"))


def save_self_model(model: dict):
    get_client().set(config.MODEL_KEY, json.dumps(model, ensure_ascii=False))


# ---------- 元数据 ----------
def get_meta(field: str) -> Optional[str]:
    v = get_client().hget(config.META_KEY, field)
    return v.decode() if v else None


def set_meta(field: str, value: str):
    get_client().hset(config.META_KEY, field, value)


def stats() -> dict:
    r = get_client()
    n_chunks = len(list(r.scan_iter(match=f"{config.CHUNK_PREFIX}*", count=1000)))
    n_entries = r.hlen(config.ENTRIES_KEY)
    model_entries = 0
    raw_model = r.get(config.MODEL_KEY)
    if raw_model:
        try:
            model_entries = int(json.loads(raw_model.decode("utf-8")).get("entries_seen", 0))
        except Exception:
            model_entries = 0
    return {"chunks": n_chunks, "entries": n_entries, "model_entries": model_entries}
