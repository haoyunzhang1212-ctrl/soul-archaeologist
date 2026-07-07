"""对话层：检索证据 + 自我模型 -> 灵魂考古学家回答。"""
from pathlib import Path
from typing import List, Dict

from . import retrieve, self_model, llm, config

_SYS_PATH = config.ROOT / "prompts" / "system_prompt_zh.md"


def system_prompt() -> str:
    return _SYS_PATH.read_text(encoding="utf-8")


def _answer_messages(question: str, k: int = None, history: List[Dict] = None) -> List[Dict]:
    """构造回答所需的消息：检索相关日记 + 注入当前自我模型。"""
    # 句级检索更细，多取一些命中，再靠 build_evidence_block 去重叠
    k = k or (max(config.TOP_K * 3, 24) if config.CHUNK_MODE == "sentence" else config.TOP_K)
    hits = retrieve.semantic_search(question, k=k)
    hits = retrieve.dedupe_by_entry(hits, max_entries=12)
    evidence = retrieve.build_evidence_block(
        hits, max_chars=config.EVIDENCE_MAX_CHARS, max_entry_chars=2500)

    model = self_model.load()
    model_summary = self_model.summary_for_chat(model)

    user = (
        f"# 我的问题\n{question}\n\n"
        f"# 当前自我模型（带置信度，供你参考，不要照抄）\n{model_summary}\n\n"
        f"# 从我全部日记里检索到的相关证据（带日期，尽量是完整原条目）\n"
        f"{evidence or '（未检索到相关条目）'}\n\n"
        f"# 输出要求\n"
        f"- 逐字引用日记原文，引用必须带日期，形如「……」（2025-09-08）。"
        f"精选最有力的 2~4 段，句子或整段皆可——我要听到自己的声音，但别引文轰炸。\n"
        f"- 长度以 600~1000 字为基准，但这是参考不是铁律：问题简单就短说，"
        f"确有必要阐述的（复杂模式、跨时间演化、重要矛盾）可以超出；"
        f"判断标准是「每一段都有信息增量」，而不是凑字数或掐字数。\n"
        f"- 写成有洞察的分析文章，不是条目清单；结构服从内容。\n"
        f"- 区分长期模式（多条证据）与单条线索；发现矛盾、转折、言行不一，直说。\n"
        f"- 把此刻和多年前并置：如果证据里有跨时间的呼应或反转，务必点出来。\n"
        f"- 不写免责声明，不写励志结语；可以在结尾留一个值得我继续想的问题。"
    )
    return (history or []) + [{"role": "user", "content": user}]


def answer(question: str, k: int = None, history: List[Dict] = None) -> str:
    """回答一个关于「我」的问题。自动检索相关日记 + 注入当前自我模型。"""
    messages = _answer_messages(question, k=k, history=history)
    return llm.chat(system_prompt(), messages, temperature=0.5,
                    max_tokens=config.CHAT_MAX_TOKENS)


def answer_stream(question: str, k: int = None, history: List[Dict] = None):
    """流式回答，供网页端边生成边显示。"""
    messages = _answer_messages(question, k=k, history=history)
    yield from llm.chat_stream(system_prompt(), messages, temperature=0.5,
                               max_tokens=config.CHAT_MAX_TOKENS)


def self_dialogue(theme: str, public: bool = False, k: int = 30) -> str:
    """模拟自我对话：早期的我 vs 现在的我，围绕一个主题对谈。
    public=True 生成可对外分享的版本：不逐字引日记、不出现真实人名。"""
    hits = retrieve.theme_search(theme, k=k)   # 已按时间排序
    evidence = retrieve.build_evidence_block(
        hits, max_chars=config.EVIDENCE_MAX_CHARS, max_entry_chars=2000)
    model = self_model.load()
    structures = model.get("structures", [])
    struct_block = "\n".join(
        f"- {s['title']}（置信度 {s['confidence']}）：{s['body'][:120]}…"
        for s in structures) or "（暂无）"

    if public:
        privacy = (
            "- 这是**对外分享版**：绝不逐字引用日记原文，绝不出现任何真实人名、"
            "校名以外的具体机构、可定位的隐私细节；把经历抽象到主题层，但保留情绪的真实。\n"
            "- 开头加一行斜体说明：*（本对话由日记档案模拟生成，两个声音都是我）*\n")
    else:
        privacy = (
            "- 这是私人版：两个声音都应大量借用日记里的原句原词（带年代感），"
            "让每个'我'说话像那个时期的日记。\n")

    user = (
        f"# 任务\n围绕主题「{theme}」，写一场模拟自我对话：\n"
        f"**早期的我**（证据里靠前时期的声音）与**现在的我**（最近时期的声音）对谈。\n\n"
        f"# 按时间排序的日记证据\n{evidence or '（未检索到）'}\n\n"
        f"# 当前自我模型的核心结构（供把握两个声音的深层差异）\n{struct_block}\n\n"
        f"# 写法要求\n"
        f"- 8~14 轮交锋。两个声音必须有真实张力：早期的我不是幼稚版，现在的我也不是"
        f"进化完成版——各有各的锐利和盲区，允许互相反驳、互相戳痛。\n"
        f"- 每个声音的语汇、节奏要贴合对应时期日记的口吻。\n"
        f"{privacy}"
        f"- 结尾不许和解升华成鸡汤；可以停在一个没有答案的问题上。\n"
        f"- 格式：**早期的我**：…… / **现在的我**：……"
    )
    return llm.chat(system_prompt(), [{"role": "user", "content": user}],
                    temperature=0.7, max_tokens=config.CHAT_MAX_TOKENS)


def themes(theme: str, k: int = 30) -> str:
    """主题复现分析：某个主题如何随时间演化。"""
    hits = retrieve.theme_search(theme, k=k)
    evidence = retrieve.build_evidence_block(
        hits, max_chars=config.EVIDENCE_MAX_CHARS, max_entry_chars=2500)
    user = (
        f"# 主题\n「{theme}」这个主题在我的人生中如何随时间演化？\n\n"
        f"# 按时间排序的相关日记证据\n{evidence or '（未检索到）'}\n\n"
        f"请给出：随时间的演化、转折点、隐藏模式、以及它现在处于什么阶段。\n"
        f"逐字引用最能标记演化节点的 3~5 段原文并带日期，把早期与近期的声音并置对照；"
        f"长度以 600~1000 字为基准，按信息量伸缩，不凑字数也不掐字数。"
    )
    return llm.chat(system_prompt(), [{"role": "user", "content": user}],
                    temperature=0.5, max_tokens=config.CHAT_MAX_TOKENS)
