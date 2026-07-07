"""增量入库：只对新增 / 改动过的日记条目做向量化，其余跳过。

这是“支持日记更新”的核心：每次你往 data/diary 里加新日记或改旧条目，
再跑一次 ingest，只会处理 diff，不会重算全部。
"""
from pathlib import Path
from typing import List, Tuple

from . import config, store, embed
from .parse import parse_dir, parse_file, chunk_entry, Entry


def _diff(entries: List[Entry]) -> Tuple[List[Entry], List[str]]:
    """返回 (需要重建的条目, 需要删除的旧 entry_id)。"""
    existing = store.get_entry_fingerprints()      # entry_id -> content_hash
    seen_ids = set()
    to_build: List[Entry] = []

    # 以“日期+内容指纹”为身份。内容变了 -> entry_id 变 -> 视为新条目，旧的会被清掉。
    current_ids = {e.entry_id: e for e in entries}
    for eid, e in current_ids.items():
        seen_ids.add(eid)
        if eid not in existing:
            to_build.append(e)

    # 已不存在于当前文件中的条目（被删除或被改写）-> 清理
    to_delete = [eid for eid in existing.keys() if eid not in seen_ids]
    return to_build, to_delete


def ingest(path: Path = None, verbose: bool = True) -> dict:
    store.ensure_index()
    entries = parse_file(Path(path)) if (path and Path(path).is_file()) else parse_dir(path)
    if not entries:
        if verbose:
            print("没找到任何日记条目。把 .docx/.txt/.md 放进 data/diary/")
        return {"new": 0, "deleted": 0, "total_entries": 0}

    # 可能出现“指纹还在，但向量分块没了”的半损坏状态：
    # 例如 Redis 被清理/迁移、索引重建中断、旧版全量重建失败。
    # 这时必须清掉指纹，让下面的增量流程把所有条目重新向量化。
    if store.stats()["chunks"] == 0 and store.get_entry_fingerprints():
        if verbose:
            print("检测到原文向量分块为空，正在重新生成全部向量 ...")
        store.clear_vector_store()
        store.ensure_index()

    to_build, to_delete = _diff(entries)

    # 清理被删除/改写的旧条目
    for eid in to_delete:
        store.delete_entry_chunks(eid)
        store.remove_entry_fingerprint(eid)

    # 向量化新条目
    new_chunks = []
    for e in to_build:
        new_chunks.extend(chunk_entry(e))

    if new_chunks:
        if verbose:
            print(f"向量化 {len(to_build)} 条新/改动日记，共 {len(new_chunks)} 个分块 ...")
        vectors = embed.embed_texts([c.text for c in new_chunks])
        for c, v in zip(new_chunks, vectors):
            store.upsert_chunk(c.key, c.entry_id, c.date, c.idx, c.text, v,
                               context=c.context)
        for e in to_build:
            store.set_entry_fingerprint(e.entry_id, e.content_hash)

    st = store.stats()
    if verbose:
        print(f"完成。新增 {len(to_build)} 条，清理 {len(to_delete)} 条。"
              f"库内现有 {st['entries']} 条 / {st['chunks']} 个分块。")
    # 记下哪些条目是“本次新增”，供自我模型增量更新使用
    if to_build:
        store.set_meta("last_new_entry_ids",
                       ",".join(sorted(e.entry_id for e in to_build)))
    return {"new": len(to_build), "deleted": len(to_delete),
            "total_entries": st["entries"], "new_entries": to_build}


if __name__ == "__main__":
    import sys
    ingest(sys.argv[1] if len(sys.argv) > 1 else None)
