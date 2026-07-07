"""把日记文件解析成按日期切分的条目（Entry），并支持把长条目切成检索分块。"""
import re
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from . import config

# 匹配形如 2025年7月3号 / 2025年7月07日 / 2025年8月08日凌晨 / 2025.7.3 / 2025-07-03
DATE_RE = re.compile(
    r"^\s*(20\d{2})\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*[号日]?\s*([^\n]*)$"
)


@dataclass
class Entry:
    date: str            # 规范化 YYYY-MM-DD
    raw_header: str      # 原始日期行（保留“凌晨”等后缀）
    text: str            # 正文（不含日期行）

    @property
    def entry_id(self) -> str:
        # 同一天可能有多条 -> 用内容指纹保证唯一且稳定
        return f"{self.date}-{self.content_hash[:8]}"

    @property
    def content_hash(self) -> str:
        return hashlib.md5(self.text.strip().encode("utf-8")).hexdigest()

    @property
    def full_text(self) -> str:
        return f"{self.raw_header}\n{self.text}".strip()


# ---------- 读取不同格式 ----------
def _read_paragraphs(path: Path) -> List[str]:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from docx import Document
        doc = Document(str(path))
        return [p.text for p in doc.paragraphs]
    else:  # .txt / .md
        text = path.read_text(encoding="utf-8", errors="ignore")
        return text.split("\n")


def _normalize_date(y: str, m: str, d: str) -> str:
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


# ---------- 解析为条目 ----------
def parse_file(path: Path) -> List[Entry]:
    paras = _read_paragraphs(path)
    entries: List[Entry] = []
    cur_date = None
    cur_header = None
    cur_body: List[str] = []

    def flush():
        if cur_date and "".join(cur_body).strip():
            entries.append(Entry(cur_date, cur_header, "\n".join(cur_body).strip()))

    for raw in paras:
        line = raw.rstrip()
        m = DATE_RE.match(line)
        if m:
            flush()
            cur_date = _normalize_date(m.group(1), m.group(2), m.group(3))
            cur_header = line.strip()
            cur_body = []
        else:
            if cur_date is not None:
                cur_body.append(raw)
    flush()
    return entries


def parse_dir(directory: Path = None) -> List[Entry]:
    directory = directory or config.DATA_DIR
    entries: List[Entry] = []
    for p in sorted(Path(directory).glob("*")):
        if p.name.startswith((".", "~$")) or p.name.startswith(".~"):
            continue
        if p.suffix.lower() in (".docx", ".txt", ".md"):
            entries.extend(parse_file(p))
    # 按日期排序；同日按出现顺序
    entries.sort(key=lambda e: e.date)
    return entries


# ---------- 切分长条目 ----------
@dataclass
class Chunk:
    entry_id: str
    date: str
    idx: int
    text: str                 # 用来向量化的文本（句级模式下是一句/一小组句）
    meta_header: str = ""
    context: str = ""         # 上下文窗口（前后几句），只存不向量化，检索时给模型看
    key: str = field(default="")

    def __post_init__(self):
        self.key = f"{config.CHUNK_PREFIX}{self.entry_id}:{self.idx}"


# 句子切分：中英文标点 + 换行
_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;…\n])")


def split_sentences(text: str, min_chars: int = None) -> List[str]:
    """切句，并把过短的句子向后合并到至少 min_chars，避免“好”“嗯”这类碎片单独成块。"""
    min_chars = min_chars or config.SENT_MIN_CHARS
    raw = [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]
    merged: List[str] = []
    buf = ""
    for s in raw:
        buf = (buf + " " + s).strip() if buf else s
        if len(buf) >= min_chars:
            merged.append(buf)
            buf = ""
    if buf:
        if merged:
            merged[-1] = (merged[-1] + " " + buf).strip()
        else:
            merged.append(buf)
    return merged


def _chunk_sentence(entry: Entry, window: int = None) -> List[Chunk]:
    window = config.SENT_CONTEXT_WINDOW if window is None else window
    sents = split_sentences(entry.text)
    chunks: List[Chunk] = []
    for i, s in enumerate(sents):
        lo, hi = max(0, i - window), min(len(sents), i + window + 1)
        ctx = " ".join(sents[lo:hi])
        chunks.append(Chunk(entry.entry_id, entry.date, i, s,
                            entry.raw_header, context=ctx))
    return chunks


def _chunk_window(entry: Entry, size: int, overlap: int) -> List[Chunk]:
    text = entry.text.strip()
    if len(text) <= size:
        return [Chunk(entry.entry_id, entry.date, 0, text, entry.raw_header, context=text)]
    chunks, start, idx = [], 0, 0
    while start < len(text):
        piece = text[start:start + size]
        chunks.append(Chunk(entry.entry_id, entry.date, idx, piece,
                            entry.raw_header, context=piece))
        idx += 1
        start += size - overlap
    return chunks


def chunk_entry(entry: Entry, mode: str = None,
                size: int = None, overlap: int = None) -> List[Chunk]:
    mode = mode or config.CHUNK_MODE
    if mode == "sentence":
        return _chunk_sentence(entry)
    return _chunk_window(entry, size or config.CHUNK_SIZE,
                         overlap or config.CHUNK_OVERLAP)


if __name__ == "__main__":
    # 快速自检
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else config.DATA_DIR
    es = parse_file(target) if target.is_file() else parse_dir(target)
    print(f"解析到 {len(es)} 条日记")
    if es:
        print("最早:", es[0].date, "| 最新:", es[-1].date)
        total = sum(len(e.text) for e in es)
        print("正文总字数:", total)
        print("示例条目:", es[0].date, "->", es[0].text[:60], "...")
