"""自我模型（Self Model）：带置信度、带原文引用、可增量更新的身份模型。

核心理念：
- 每条结论 = statement + detail + evidence(日期) + quotes(逐字原文摘录) + confidence。
- 置信度随"独立证据条数"增长，单条日记支撑的结论永远到不了高分。
- 新日记进来时增量更新：模型必须优先合并进已有结论（merge_with），
  不许换个措辞把同一个信念再立一条——车轱辘话在源头堵死。
- 保存前再做一遍语义去重（向量余弦），漏网的近义结论在这里合并。
- 导出时先写一篇跨时间的「叙事综述」（灵魂考古学家人格），再列结构化结论；
  单证据结论折叠成一行"待验证的线索"，不再淹没正文。
"""
import re
import json
from datetime import datetime, date
from pathlib import Path
from typing import List, Dict

from . import store, retrieve, llm, config, embed
from .parse import Entry

CATEGORIES = [
    "核心价值观", "核心动机", "核心恐惧", "核心优势", "核心弱点",
    "性格", "决策风格", "学习风格", "创造力模式", "情绪调节",
    "偏好环境", "关系模式", "矛盾与张力", "转折点",
]

# 语义去重阈值：两条结论标题的余弦相似度超过它就合并
SEM_DUP_THRESHOLD = 0.84


# ---------- 置信度模型 ----------
def recompute_confidence(evidence_dates: List[str], strength: float) -> float:
    """
    evidence_dates : 支撑该结论的不同日期（去重）
    strength       : LLM 对“证据支撑强度”的判断 0~1
    返回 0~0.99。
    base = 1 - 0.5**n  ->  1条=0.5, 2条=0.75, 3条=0.875, 5条≈0.97
    再用 strength 在 0.6~1.0 之间缩放，保证“单条证据 + 强支撑”也只有 ~0.5。
    """
    n = len(set(evidence_dates))
    if n == 0:
        return 0.0
    base = 1 - 0.5 ** n
    strength = max(0.0, min(1.0, strength))
    conf = base * (0.6 + 0.4 * strength)
    return round(min(0.99, conf), 2)


# ---------- 模型结构 ----------
def empty_model() -> dict:
    return {
        "version": 0,
        "updated_at": None,
        "entries_seen": 0,
        "narrative": "",
        "structures": [],
        "categories": {c: [] for c in CATEGORIES},
    }


def load() -> dict:
    m = store.load_self_model()
    if not m:
        return empty_model()
    m.setdefault("narrative", "")
    m.setdefault("structures", [])
    for c in CATEGORIES:                     # 兼容新增类别
        m["categories"].setdefault(c, [])
    for items in m["categories"].values():   # 兼容旧模型：补 quotes 字段
        for b in items:
            b.setdefault("quotes", [])
    return m


def save(model: dict):
    store.save_self_model(model)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _belief_similarity_key(s: str) -> str:
    """用于近重复合并的保守归一化：去掉代词和标点，但保留语义词。"""
    s = _norm(s)
    s = re.sub(r"[，。、“”‘’：:；;！!？?（）()《》【】\[\]`·\-_—\s]", "", s)
    s = re.sub(r"^(他|她|ta|自己|这个人)", "", s)
    return s


def _char_ngrams(s: str, n: int = 2) -> set:
    s = _belief_similarity_key(s)
    if len(s) <= n:
        return {s} if s else set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _is_near_duplicate(a: str, b: str) -> bool:
    """词面近重复（语义去重失败时的兜底）。"""
    ka, kb = _belief_similarity_key(a), _belief_similarity_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    shorter, longer = sorted((ka, kb), key=len)
    if len(shorter) >= 6 and shorter in longer:
        return True
    ga, gb = _char_ngrams(ka), _char_ngrams(kb)
    if not ga or not gb:
        return False
    containment = len(ga & gb) / max(1, min(len(ga), len(gb)))
    return containment >= 0.78


# ---------- 原文引用 ----------
def _norm_quote(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _validate_quotes(quotes, allowed_dates: set, material_norm: str) -> List[dict]:
    """只保留真实存在于材料中的逐字摘录，防止模型编造'原文'。"""
    out = []
    for q in quotes or []:
        if not isinstance(q, dict):
            continue
        t = (q.get("text") or "").strip().strip('「」""\'')
        d = (q.get("date") or "").strip()
        if not t or len(t) < 8 or d not in allowed_dates:
            continue
        if _norm_quote(t) not in material_norm:
            continue
        out.append({"date": d, "text": t[:220]})
    return out[:3]


def _merge_quotes(a: List[dict], b: List[dict], cap: int = 5) -> List[dict]:
    """合并去重：内容互相包含的只留长的；按日期排序，最多 cap 条。"""
    merged: List[dict] = []
    for q in sorted((a or []) + (b or []), key=lambda x: -len(x.get("text", ""))):
        qn = _norm_quote(q.get("text", ""))
        if not qn:
            continue
        if any(qn in _norm_quote(m["text"]) or _norm_quote(m["text"]) in qn
               for m in merged):
            continue
        merged.append(q)
    merged.sort(key=lambda x: x.get("date", ""))
    return merged[:cap]


# ---------- 结论合并 ----------
def _merge_existing_belief(target: dict, source: dict, today: str):
    dates = sorted(set(target.get("evidence", [])) | set(source.get("evidence", [])))
    prior = max(target.get("confidence", 0.0), source.get("confidence", 0.0))
    target["evidence"] = dates
    target["confidence"] = max(prior, recompute_confidence(dates, 0.8))
    target["last_updated"] = today
    target["quotes"] = _merge_quotes(target.get("quotes", []), source.get("quotes", []))

    # detail 取信息量更大的那条
    sd, td = source.get("detail", ""), target.get("detail", "")
    if sd and (not td or len(sd) > len(td) * 1.15):
        target["detail"] = sd

    contradictions = []
    for text in (target.get("contradiction", ""), source.get("contradiction", "")):
        if text and text not in contradictions:
            contradictions.append(text)
    target["contradiction"] = "；".join(contradictions)


def _semantic_compact(model: dict):
    """按语义合并近义结论（车轱辘话的最后一道闸）。"""
    import numpy as np
    today = date.today().isoformat()
    for cat in CATEGORIES:
        items = sorted(model["categories"].get(cat, []),
                       key=lambda b: (-b.get("confidence", 0), -len(b.get("evidence", []))))
        if len(items) < 2:
            continue
        vecs = np.asarray(embed.embed_texts([b["statement"] for b in items]),
                          dtype=np.float32)
        vecs /= (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
        kept: List[int] = []
        for i, b in enumerate(items):
            merged = False
            for j in kept:
                if float(vecs[i] @ vecs[j]) >= SEM_DUP_THRESHOLD:
                    _merge_existing_belief(items[j], b, today)
                    merged = True
                    break
            if not merged:
                kept.append(i)
        model["categories"][cat] = [items[j] for j in kept]


def compact_model(model: dict) -> dict:
    """合并近重复结论：先词面（免费），再语义（一次便宜的 embedding 调用）。"""
    today = date.today().isoformat()
    for cat in CATEGORIES:
        compacted: List[dict] = []
        items = sorted(model["categories"].get(cat, []),
                       key=lambda b: (-b.get("confidence", 0), -len(b.get("evidence", []))))
        for item in items:
            match = None
            for existing in compacted:
                if _is_near_duplicate(existing.get("statement", ""), item.get("statement", "")):
                    match = existing
                    break
            if match:
                _merge_existing_belief(match, item, today)
            else:
                compacted.append(item)
        model["categories"][cat] = compacted
    try:
        _semantic_compact(model)
    except Exception as e:
        print(f"  （语义去重跳过：{e}）")
    return model


def _merge_belief(bucket: List[dict], proposal: dict, today: str):
    """proposal: {statement, merge_with, detail, dates[], quotes[], strength, contradiction}"""
    dates = sorted(set(d for d in proposal.get("dates", []) if d))
    quotes = proposal.get("quotes", [])

    # 1) 模型显式指定合并目标；2) 标题完全一致 —— 都并进已有结论
    target = None
    mw = _norm(proposal.get("merge_with") or "")
    key = _norm(proposal["statement"])
    for b in bucket:
        bn = _norm(b["statement"])
        if (mw and bn == mw) or bn == key:
            target = b
            break
    if target:
        target["evidence"] = sorted(set(target["evidence"]) | set(dates))
        if proposal.get("detail") and len(proposal["detail"]) > len(target.get("detail", "")):
            target["detail"] = proposal["detail"]
        target["quotes"] = _merge_quotes(target.get("quotes", []), quotes)
        target["confidence"] = max(
            target.get("confidence", 0.0),
            recompute_confidence(target["evidence"], proposal.get("strength", 0.7)))
        target["last_updated"] = today
        if proposal.get("contradiction"):
            target["contradiction"] = proposal["contradiction"]
        return
    bucket.append({
        "id": key[:24],
        "statement": proposal["statement"],
        "detail": proposal.get("detail", ""),
        "evidence": dates,
        "quotes": _merge_quotes(quotes, []),
        "confidence": recompute_confidence(dates, proposal.get("strength", 0.7)),
        "first_seen": today,
        "last_updated": today,
        "contradiction": proposal.get("contradiction", ""),
    })


# ---------- LLM 增量分析 ----------
_UPDATE_SYSTEM = """你是「灵魂考古学家」：一名跨时间重建一个人心智的认知科学家。
你收到：(1) 当前身份模型；(2) 一批新日记；(3) 与之相关的历史日记片段。
任务：用新证据去 深化 / 修正 / 挑战 已有结论，或提出真正新的结论——绝不是复述今天写了什么。

只输出 JSON：
{
  "updates": [
    {
      "category": "必须是给定类别之一",
      "statement": "一句具体、只属于这个人的判断（见下方规则）",
      "merge_with": "若与已有结论同义：一字不差地抄那条已有标签；否则留空字符串",
      "detail": "2~3 句解释：机制是什么、在什么条件下出现、正在如何演化",
      "quotes": [{"date": "YYYY-MM-DD", "text": "逐字摘录的原句或原段（20~150字）"}],
      "dates": ["YYYY-MM-DD", ...],
      "strength": 0.0~1.0,
      "contradiction": "若发现言行不一/与过去矛盾/正在反转，写在这里，否则留空"
    }
  ]
}

铁律：
1. statement = 4~16 字的自然中文标签或短句，像书的小节标题，一眼看懂指的是哪件事。
   风格示例：「对功利主义的反感」「自信与自卑的交织」「在亲密关系中反复忍让直至崩溃」
   「美与自由为最终尺度」「书写即生存」「拖延是对可能性的囤积」。
   一条只说一个机制；一段经历里有多个可独立解读的机制就拆成多条（可共享 dates/quotes）。
   忌两种失败：泛到能套在任何人身上（「对自我表达的渴望」），或机器腔公式
   （「XX升高时用XX抵消XX」）。触发条件与机制细节写进 detail，不塞进标题。
2. quotes 必须逐字来自给定材料（新日记或历史片段均可），禁止改写、禁止拼接。挑最有声音、
   最能作证的句子；句子或整段皆可。每条结论至少给 1 条 quote。
3. 与已有结论说的是同一件事时，必须填 merge_with 并沿用旧标签，禁止换措辞另立新条。
4. 宁可 3 条锋利，不要 10 条平庸。没有新信息就不要硬凑 update。
5. dates 与 quotes 的日期只能用材料里真实出现的日期，禁止编造。
6. 发现矛盾、转折，主动放进「矛盾与张力」「转折点」。
7. 全文不用「她/他」指称日记作者：statement 与 detail 都写成省略主语的自然中文；
   quotes 逐字原样。
类别只能用：%s
""" % "、".join(CATEGORIES)


def _summ_for_prompt(model: dict, max_per_cat: int = 6) -> str:
    lines = []
    for c in CATEGORIES:
        items = sorted(model["categories"][c],
                       key=lambda b: -b["confidence"])[:max_per_cat]
        if not items:
            continue
        lines.append(f"## {c}")
        for b in items:
            dates = "、".join(b.get("evidence", [])[:6])
            if len(b.get("evidence", [])) > 6:
                dates += f" 等{len(b['evidence'])}条"
            dates = dates or "无具体日期"
            lines.append(f"- {b['statement']}（置信度 {b['confidence']}, "
                         f"证据日期：{dates}）")
    return "\n".join(lines) if lines else "（暂无，尚未建立模型）"


def _all_statements_block(model: dict) -> str:
    """全部已有结论标签，merge_with 只能从这里抄。"""
    lines = []
    for c in CATEGORIES:
        items = model["categories"][c]
        if items:
            lines.append(f"{c}：" + "｜".join(b["statement"] for b in items))
    return "\n".join(lines) if lines else "（暂无）"


def _valid_dates(dates: List[str], allowed: set) -> List[str]:
    return [d for d in dates if d in allowed]


def update_incremental(new_entries: List[Entry], verbose: bool = True, reset: bool = False) -> dict:
    """对一批新条目做增量更新。会自动检索相关历史做跨时间对照。"""
    model = empty_model() if reset else load()
    if not new_entries:
        if verbose:
            print("没有新条目，自我模型无需更新。")
        return model

    today = date.today().isoformat()
    # 分批，避免单次 token 过大
    BATCH = 12
    for i in range(0, len(new_entries), BATCH):
        batch = new_entries[i:i + BATCH]
        new_text = "\n\n".join(f"【{e.date}】{e.text}" for e in batch)

        # 跨时间对照：用本批内容检索相关历史片段
        related = []
        try:
            related = retrieve.semantic_search(
                "\n".join(e.text[:300] for e in batch), k=16)
            related = retrieve.dedupe_by_entry(related)
        except Exception:
            pass
        related_block = retrieve.build_evidence_block(
            related, max_chars=6000, max_entry_chars=1600)

        allowed = set(e.date for e in batch) | set(h["date"] for h in related)
        material_norm = _norm_quote(new_text + related_block)

        user = (
            f"# 当前身份模型摘要\n{_summ_for_prompt(model)}\n\n"
            f"# 已有结论标签全清单（merge_with 只能一字不差地抄这里的标签）\n"
            f"{_all_statements_block(model)}\n\n"
            f"# 新日记\n{new_text}\n\n"
            f"# 相关历史片段（用于跨时间对照，quotes 也可以从这里摘）\n"
            f"{related_block or '（无）'}"
        )
        try:
            result = llm.chat_json(_UPDATE_SYSTEM, user, max_tokens=12000)
        except Exception as e:
            if verbose:
                print(f"  第 {i//BATCH+1} 批分析失败：{e}")
            continue

        for up in result.get("updates", []):
            cat = up.get("category")
            if cat not in model["categories"]:
                continue
            up["dates"] = _valid_dates(up.get("dates", []), allowed)
            up["quotes"] = _validate_quotes(up.get("quotes"), allowed, material_norm)
            if not up.get("statement"):
                continue
            _merge_belief(model["categories"][cat], up, today)
        if verbose:
            print(f"  已处理第 {i//BATCH+1}/{(len(new_entries)-1)//BATCH+1} 批")

    compact_model(model)
    # 省 token：叙事综述和核心结构是最贵的两个调用，小批量更新不重算——
    # 攒够 5 条新日记（或全量重建）才重新聚合，平时只更新原子账本。
    if reset or len(new_entries) >= 5:
        try:
            model["structures"] = _generate_structures(model)
            if verbose:
                print(f"  核心结构已聚合（{len(model['structures'])} 个）。")
        except Exception as e:
            if verbose:
                print(f"  核心结构聚合失败（保留旧结构）：{e}")
        try:
            model["narrative"] = _generate_narrative(model)
            if verbose:
                print("  叙事综述已生成。")
        except Exception as e:
            if verbose:
                print(f"  叙事综述生成失败（结构化模型不受影响）：{e}")
    elif verbose:
        print(f"  本次仅 {len(new_entries)} 条新日记：账本已更新，"
              f"综述/结构沿用旧版（攒满 5 条会自动重算）。")
    model["version"] += 1
    model["updated_at"] = datetime.now().isoformat(timespec="seconds")
    model["entries_seen"] = len(new_entries) if reset else model["entries_seen"] + len(new_entries)
    save(model)
    export_markdown(model)
    if verbose:
        print(f"自我模型已更新到 v{model['version']}，累计吸收 {model['entries_seen']} 条日记。")
    return model


# ---------- 核心结构（给人读的顶层：从原子账本跨类别聚合） ----------
def _ledger_material(model: dict, quotes_per_item: int = 2) -> str:
    """全部原子结论（含单证据线索），供聚合用。"""
    lines = []
    for c in CATEGORIES:
        items = sorted(model["categories"][c], key=lambda b: -b["confidence"])
        if not items:
            continue
        lines.append(f"## {c}")
        for b in items:
            lines.append(f"- {b['statement']}（置信度 {b['confidence']}，"
                         f"证据 {len(b.get('evidence', []))} 条：" +
                         "、".join(b.get("evidence", [])[:6]) + "）")
            if b.get("detail"):
                lines.append(f"  {b['detail']}")
            for q in b.get("quotes", [])[:quotes_per_item]:
                lines.append(f"  原文（{q['date']}）：「{q['text']}」")
            if b.get("contradiction"):
                lines.append(f"  矛盾：{b['contradiction']}")
    return "\n".join(lines)


_STRUCTURES_SYSTEM = """你是「灵魂考古学家」。输入是从一个人多年日记里提炼的原子结论账本
（分了很多类别，带置信度与逐字原文引用）。这些原子是碎片；你的任务是把它们跨类别
聚合成 5~8 个「核心结构」——这个人身上真正承重的心理结构。

只输出 JSON：
{"structures": [
  {"title": "一句完整判断（15~30字，主谓宾齐全）",
   "body": "3~6 句：机制是什么、什么条件下触发、与其他结构如何相互喂养或拉锯、
            正在如何演变。可逐字引用材料中的原文（带日期）。",
   "confidence": 0.0~1.0,
   "key_dates": ["最能代表它的 3~6 个日期"]}
]}

要求：
- 结构之间要连成整体：body 里点明它与哪个结构相互喂养、拉锯或制衡。
- 优先覆盖证据最强的主线；低置信度碎片可以不进结构。
- 全文不用「她/他」指称作者，写省略主语的自然中文；写给本人读。
- 禁止机器腔公式、空模板和励志腔。引用必须逐字、带日期。
- title 是判断句不是名词短语：「书写是防止自我被接管的生存锚点」合格，
  「书写与生存」不合格。"""


def _generate_structures(model: dict) -> List[dict]:
    material = _ledger_material(model)
    if not material.strip():
        return []
    result = llm.chat_json(
        _STRUCTURES_SYSTEM,
        f"# 原子结论账本\n{material}\n\n请聚合出 5~8 个核心结构。",
        max_tokens=config.CHAT_MAX_TOKENS)
    out = []
    for s in result.get("structures", []):
        t = (s.get("title") or "").strip()
        b = (s.get("body") or "").strip()
        if not t or not b:
            continue
        out.append({
            "title": t,
            "body": b,
            "confidence": round(max(0.0, min(1.0, float(s.get("confidence", 0.7)))), 2),
            "key_dates": [d for d in s.get("key_dates", []) if isinstance(d, str)][:6],
        })
    return out[:8]


# ---------- 叙事综述 ----------
def _archaeologist_prompt() -> str:
    p = config.ROOT / "prompts" / "system_prompt_zh.md"
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return "你是跨时间重建一个人心智的灵魂考古学家，重证据、直面矛盾、拒绝鸡汤。"


def _narrative_material(model: dict, top_per_cat: int = 5) -> str:
    lines = []
    for c in CATEGORIES:
        items = sorted(model["categories"][c], key=lambda b: -b["confidence"])
        strong = [b for b in items if len(b.get("evidence", [])) >= 2][:top_per_cat]
        if not strong:
            strong = items[:2]
        if not strong:
            continue
        lines.append(f"## {c}")
        for b in strong:
            lines.append(f"- {b['statement']}（置信度 {b['confidence']}，"
                         f"证据 {len(b.get('evidence', []))} 条）")
            if b.get("detail"):
                lines.append(f"  说明：{b['detail']}")
            for q in b.get("quotes", [])[:2]:
                lines.append(f"  原文（{q['date']}）：「{q['text']}」")
            if b.get("contradiction"):
                lines.append(f"  矛盾：{b['contradiction']}")
    return "\n".join(lines)


def _generate_narrative(model: dict) -> str:
    material = _narrative_material(model)
    if not material.strip():
        return ""
    user = (
        "以下是从我全部日记中提炼出的结构化自我模型（带置信度与逐字原文摘录）。\n\n"
        f"{material}\n\n"
        "请写一篇 900~1400 字的「叙事综述」。要求：\n"
        "- 不是罗列结论，而是织成一幅连贯的心智画像：核心张力是什么，什么在变，"
        "什么始终没变，此刻正走向哪里。\n"
        "- 至少 4 处逐字引用上面的原文摘录（带日期），让我自己的声音出现在文中。\n"
        "- 直面矛盾与张力，不要抹平它们；置信度低的地方明说是猜测。\n"
        "- 语气：认知科学家的诚实 + 传记作者的笔力。禁止励志腔、禁止空泛套话、"
        "禁止「TA是一个……的人」式标签句堆叠。\n"
        "- 直接输出正文，不要加标题。"
    )
    return llm.chat(_archaeologist_prompt(), [{"role": "user", "content": user}],
                    temperature=0.6, max_tokens=config.CHAT_MAX_TOKENS).strip()


# ---------- 导出可读版 ----------
def export_markdown(model: dict) -> Path:
    """写两份：SELF_MODEL.md = 速览版（扫一眼就懂）；SELF_MODEL_FULL.md = 完整证据版。"""
    header = [
        f"> 版本 v{model['version']} ｜ 更新于 {model['updated_at']} "
        f"｜ 已吸收 {model['entries_seen']} 条日记\n",
        "> 置信度随独立证据条数增长；仅有单条证据的结论折叠为「待验证的线索」。\n",
    ]

    # ---- 给人读的版本：叙事综述 + 核心结构 ----
    out = config.OUTPUT_DIR / "SELF_MODEL.md"
    lines = ["# 自我模型 · Self Model", ""] + header
    lines.append("> 原子结论账本（分类别、全部引文与解释）见 `SELF_MODEL_FULL.md`。\n")
    if model.get("narrative"):
        lines.append("\n## 叙事综述\n")
        lines.append(model["narrative"])
    if model.get("structures"):
        lines.append("\n---\n")
        lines.append("\n## 核心结构\n")
        for i, s in enumerate(model["structures"], 1):
            lines.append(f"\n### {i}. {s['title']}　`置信度 {s['confidence']}`\n")
            lines.append(s["body"])
            if s.get("key_dates"):
                lines.append(f"\n*关键日期：{'、'.join(s['key_dates'])}*")
    out.write_text("\n".join(lines), encoding="utf-8")

    # ---- 完整证据版 ----
    full = config.OUTPUT_DIR / "SELF_MODEL_FULL.md"
    lines = ["# 自我模型 · 完整证据版", ""] + header
    for c in CATEGORIES:
        items = sorted(model["categories"][c], key=lambda b: -b["confidence"])
        if not items:
            continue
        lines.append(f"\n## {c}\n")
        for b in items:
            lines.append(f"### {b['statement']}")
            lines.append(f"`置信度 {b['confidence']} ｜ {len(b['evidence'])} 条证据`\n")
            if b.get("detail"):
                lines.append(f"{b['detail']}\n")
            for q in b.get("quotes", []):
                lines.append(f"> 「{q['text']}」 ——{q['date']}")
            if b.get("quotes"):
                lines.append("")
            ev = "、".join(b["evidence"][:12])
            more = f" …(+{len(b['evidence'])-12})" if len(b["evidence"]) > 12 else ""
            lines.append(f"*证据：{ev}{more}*")
            if b.get("contradiction"):
                lines.append(f"\n⚠️ **矛盾/张力**：{b['contradiction']}")
            lines.append("")
    full.write_text("\n".join(lines), encoding="utf-8")
    return out


def summary_for_chat(model: dict, max_per_cat: int = 4) -> str:
    """对话时塞进上下文的紧凑版自我模型。"""
    return _summ_for_prompt(model, max_per_cat)
