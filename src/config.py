"""全局配置：从环境变量 / .env 读取。"""
import os
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _manual_load_env(path: Path):
    """不依赖 python-dotenv 的兜底 .env 读取，确保任何环境下都能读到配置。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        # 去掉引号；去掉行内注释（值里若以引号包裹则保留内部 #）
        if val[:1] in ("'", '"'):
            q = val[0]
            val = val[1:]
            if q in val:
                val = val[: val.index(q)]
        else:
            for sep in (" #", "\t#"):
                if sep in val:
                    val = val.split(sep, 1)[0]
            val = val.strip()
        if key:                              # .env 为准，强制覆盖任何残留的环境变量
            os.environ[key] = val


# 先尝试 python-dotenv（override=True），再用手动兜底，确保 .env 始终生效
try:
    from dotenv import load_dotenv
    load_dotenv(_ENV_PATH, override=True)
except Exception:
    pass
_manual_load_env(_ENV_PATH)

# --- 路径 ---
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "diary"          # 把日记（.docx/.txt/.md）放这里
OUTPUT_DIR = ROOT / "output"                # 自我模型导出的 markdown
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# --- OpenAI 向量 ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")
_DEFAULT_DIM = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
}.get(EMBED_MODEL, 1536)
# 可选：缩短向量维度以省 Redis 空间（text-embedding-3-* 支持）。
# 免费版 Redis 只有 30MB，日记变多时可设 768 / 512，质量损失很小。
EMBED_DIMENSIONS = os.getenv("EMBED_DIMENSIONS", "").strip()
EMBED_DIM = int(EMBED_DIMENSIONS) if EMBED_DIMENSIONS else _DEFAULT_DIM

# --- 分析大脑 ---
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai").lower()
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-5.5")
# 分身聊天可单独用更便宜的模型（.env 里设 TWIN_MODEL=gpt-5-mini 之类）；不设=跟 LLM_MODEL
TWIN_MODEL = os.getenv("TWIN_MODEL", "").strip()
# 分身聊天的推理档位：low=快省（默认）；觉得质量掉了就在 .env 设 TWIN_EFFORT=medium
TWIN_EFFORT = os.getenv("TWIN_EFFORT", "low").strip() or "low"
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# --- Redis ---
import re as _re
_raw_redis = os.getenv("REDIS_URL", "redis://localhost:6379").strip()
# 容错：哪怕你把整条 `redis-cli -u redis://...` 命令粘进来，也能自动抠出 URL
_m = _re.search(r"rediss?://\S+", _raw_redis)
REDIS_URL = _m.group(0).strip("\"' ") if _m else _raw_redis
INDEX_NAME = "soul_idx"
CHUNK_PREFIX = "soul:chunk:"           # 每个向量分块的 key 前缀
ENTRIES_KEY = "soul:entries"           # hash: entry_id -> 内容指纹
MODEL_KEY = "soul:self_model"          # 自我模型 JSON
META_KEY = "soul:meta"                 # 杂项元数据

# --- 切分 / 检索 ---
# CHUNK_MODE: "sentence" = 句级向量 + 上下文窗口(small-to-big，推荐)；"window" = 定长字符块
CHUNK_MODE = os.getenv("CHUNK_MODE", "sentence")
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "600"))     # window 模式下的块长
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "80"))
SENT_MIN_CHARS = int(os.getenv("SENT_MIN_CHARS", "24"))   # 短句合并到至少这么长再向量化
SENT_CONTEXT_WINDOW = int(os.getenv("SENT_CONTEXT_WINDOW", "1"))  # 上下文：前后各取几句
TOP_K = int(os.getenv("TOP_K", "12"))
EVIDENCE_MAX_CHARS = int(os.getenv("EVIDENCE_MAX_CHARS", "14000"))
CHAT_MAX_TOKENS = int(os.getenv("CHAT_MAX_TOKENS", "3000"))
