"""检索层：语义检索 + 主题复现检索 + 取原文条目。"""
from typing import List, Dict
from collections import OrderedDict
from functools import lru_cache

from . import store, embed, config
from .parse import parse_dir


def semantic_search(query: str, k: int = None,
                    date_from: str = None, date_to: str = None) -> List[Dict]:
    qv = embed.embed_one(query)
    return store.knn_search(qv, k=k, date_from=date_from, date_to=date_to)


def dedupe_by_entry(hits: List[Dict], max_entries: int = None) -> List[Dict]:
    """同一条日记可能命中多个分块，按条目去重，保留最相关的。"""
    best = OrderedDict()
    for h in sorted(hits, key=lambda x: x["score"]):
        d = h["date"]
        if d not in best:
            best[d] = h
    out = list(best.values())
    return out[:max_entries] if max_entries else out


def theme_search(theme: str, k: int = 30) -> List[Dict]:
    """主题复现：用主题词 + 同义扩写检索，按时间排序，看它如何随时间演变。"""
    hits = semantic_search(theme, k=k)
    hits = dedupe_by_entry(hits)
    return sorted(hits, key=lambda x: x["date"])


@lru_cache(maxsize=1)
def _entry_text_by_id() -> Dict[str, str]:
    return {e.entry_id: e.text.strip() for e in parse_dir()}


def _original_excerpt(hit: Dict, max_entry_chars: int) -> str:
    """优先返回原始日记条目；太长时退回命中的上下文片段。"""
    full = _entry_text_by_id().get(hit.get("entry_id", ""), "").strip()
    if full and len(full) <= max_entry_chars:
        return full
    return (hit.get("context") or hit["text"]).strip()


def build_evidence_block(hits: List[Dict], max_chars: int = 9000,
                         max_entry_chars: int = 1200) -> str:
    """把命中的条目拼成给 LLM 的证据块（带日期，便于引用）。

    优先给原始日记条目，方便直接引用原文；条目太长时退回命中的上下文片段。
    """
    lines, total, seen = [], 0, []
    for h in hits:
        snippet = _original_excerpt(h, max_entry_chars).strip()
        # 跳过与已展示片段高度重叠的（相邻句的上下文会重复）
        if any(snippet in s or s in snippet for s in seen):
            continue
        piece = f"【{h['date']}】{snippet}"
        if total + len(piece) > max_chars:
            lines.append(piece[: max_chars - total])
            break
        lines.append(piece)
        seen.append(snippet)
        total += len(piece)
    return "\n\n".join(lines)
