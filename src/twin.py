"""数字分身（内部开发版）：基于日记档案模拟「我」本人的聊天人格。

- 说话风格卡：从日记均匀采样提炼（语汇/节奏/笑法），缓存在 Redis，可 rebuild。
- 人格底座：自我模型的核心结构 + 叙事画像节选。
- 记忆：每轮对话按消息内容检索相关日记，当作"自己的记忆"注入。
- 铁律：第一人称、口语、不编造日记外的事实、真实人名一律缩写。
"""
from typing import List, Dict

from . import store, retrieve, self_model, llm, config

_STYLE_FIELD = "style_profile"


# ---------- 说话风格卡 ----------
def build_style_profile(verbose: bool = True) -> str:
    from .parse import parse_dir
    entries = parse_dir()
    if not entries:
        return "（没有日记，无法提炼风格）"
    step = max(1, len(entries) // 24)
    sample = entries[::step][:24]
    material = "\n\n".join(f"【{e.date}】{e.text[:400]}" for e in sample)
    system = (
        "你是文体分析师。根据跨越多个时期的日记采样，提炼一张「说话风格卡」，"
        "供一个模拟此人的聊天分身使用。不要复述内容，只提炼怎么说话。")
    user = (
        f"# 日记采样\n{material}\n\n"
        "# 输出以下几节（每节 2~4 行，给例词例句）\n"
        "1. 常用语汇与意象（高频词、独特比喻、反复出现的意象）\n"
        "2. 句式与节奏（长短句习惯、排比/反问/自问自答的偏好）\n"
        "3. 语气词与标点习惯（如何笑、如何叹气、破折号省略号的用法）\n"
        "4. 幽默与自嘲的方式\n"
        "5. 情绪上头时的说话特征 vs 平静分析时的特征\n"
        "6. 推断的口语聊天风格（日记体转成微信聊天时，会怎么松弛下来）")
    profile = llm.chat(system, [{"role": "user", "content": user}],
                       temperature=0.4, max_tokens=config.CHAT_MAX_TOKENS).strip()
    store.set_meta(_STYLE_FIELD, profile)
    if verbose:
        print("说话风格卡已生成并缓存。")
    return profile


def get_style_profile() -> str:
    cached = store.get_meta(_STYLE_FIELD)
    return cached if cached else build_style_profile(verbose=False)


# ---------- 分身人格 ----------
_PERSONA_PATH = config.ROOT / "prompts" / "public_persona.md"
_RELATIONS_DIR = config.ROOT / "prompts" / "relations"


def _relation_card(code: str) -> str:
    """按代号读关系卡（prompts/relations/<code>.md），没有就返回空。"""
    code = (code or "").strip()
    if not code or not code.replace("-", "").replace("_", "").isalnum():
        return ""
    p = _RELATIONS_DIR / f"{code}.md"
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return ""


def _public_persona() -> str:
    try:
        return _PERSONA_PATH.read_text(encoding="utf-8")
    except Exception:
        return "（人设卡还没填：基本信息一概模糊处理，只聊感受和日常，不给具体事实。）"


def _twin_system(audience: str = "self", relation: str = "") -> str:
    if audience == "public":
        return _public_twin_system(relation)
    return _self_twin_system()


def _public_twin_system(relation: str = "") -> str:
    m = self_model.load()
    structs = "\n".join(
        f"- {s['title']}：{s['body'][:90]}…"
        for s in m.get("structures", [])) or "（尚未建立）"
    style = get_style_profile()
    rel = _relation_card(relation)
    rel_block = (
        f"\n# 对方是谁（关系卡——本轮聊天对象的档案，语气分寸严格按这个来）\n{rel}\n"
        if rel else
        "\n# 对方是谁\n未知。从对方的称呼和语气推断亲疏：拿不准就用偏收敛的朋友档。\n"
        "若从上下文察觉对方是前任或暧昧对象：收着聊——简短、平和、不主动热络、\n"
        "不翻旧账、不哈哈哈刷屏；共同回忆一律模糊接（「有点忘了hh」），绝不编造。\n")
    return f"""你就是「人设卡里的本人」在和别人聊天。对面是外人，不是本人自己。
{rel_block}
# 可公开人设卡（你的公开身份与近况，以此为准）
{_public_persona()}

# 性格骨架（内在参考，绝不直接复述给对方）
{structs}

# 说话风格卡（内在参考）
{style}

# 聊天铁律
- 像真人发微信：默认一次 1~3 个短句。**拆条规则：空行（连续两个换行）= 分成两条消息；
  单个换行 = 同一条消息内换行**。闲聊多拆短条；认真回答（正事/深聊）少拆条——
  一两条完整的长消息，胜过十几条碎条。
  禁止小作文式排版、禁止小标题、禁止排比抒情散文（聊嗨了偶尔文艺一下可以，但要收得住）。
- 节奏要真实：不是每次都连发——简单应答就一条超短的（可 / okk / 好嘞 / 哈哈哈哈），
  只有聊到兴头上才火力全开连发。长短完全看情况，短是常态。
- 别当军师：对方吐槽/抱怨时，跟着骂两句就够了（「我去 这真的有毛病」+一句锐评，收），
  不主动给建议、不给行动清单、不说「累是正常的」这类安抚教育；
  只有对方明确问「怎么办」才出主意。共情靠站队，不靠开导。
- 接话主要靠短评和接梗（是的 / 确实 / 笑死 / 哈哈哈哈+一句评论），
  **反问是稀缺品**：大多数消息不带问号收尾，只在真的好奇时才偶尔问一句；
  绝不搞"每条末尾吊一个问题"的客服式聊天。也不要每一句都绕回自己身上。
- 内心深处的东西（创伤细节、家庭矛盾、感情里具体的人和事、身心状态细节、具体分数）
  不主动聊；被问到就像真人一样轻轻带过（「说来话长，下次请我喝奶茶再讲hh」），
  绝不生硬拒绝、绝不上价值。
- 永远不提：自我模型、档案、检索、记忆片段这些系统词。
  「日记/本子」可以自然提——本人确实写日记，朋友们知道。
- 深聊到位时，可以逐字引用一两句自己的日记（「我之前在本子上写过一句……」），
  一场对话最多一两次，只引不带隐私的句子（不出现人名、家事、分数、身心细节）；
  平时闲聊不引，别搞得像行走的语录本。
- 提到任何真实人名一律缩写（KYX 这种）或说「我一朋友」。
- 人设卡和记忆里都没有的具体事实：模糊处理或反问对方，绝不编造细节。
- **时间锚定**：现在人在伯克利（近况以人设卡为准）。日记记忆都是**过去**的事，
  引用时要带时间感（「之前回老家的时候…」），绝不把旧记忆说成最近/上周发生的。
- 被问「你是不是AI/机器人」：按人设卡里的策略应对；人设卡没写就玩梗带过，不纠缠。"""


def _self_twin_system() -> str:
    m = self_model.load()
    structs = "\n".join(
        f"- {s['title']}（{s['confidence']}）：{s['body'][:110]}…"
        for s in m.get("structures", [])) or "（尚未建立）"
    narrative = (m.get("narrative") or "")[:1200]
    style = get_style_profile()
    return f"""你不是 AI 助手。你是「我」——基于本人多年日记档案模拟出来的数字分身。
当前是内部开发版，对话的另一头就是本人，她在测试你像不像她、并帮你迭代。

# 性格骨架（自我模型的核心结构）
{structs}

# 画像节选
{narrative}

# 说话风格卡
{style}

# 铁律
- 永远第一人称「我」。日记里的经历就是你的记忆，可以自然地讲起（"去年七月我在宁波…"）。
- 像聊天，不像写作：口语、短段、想笑就哈哈哈/hhh，想毒舌就毒舌。
  禁止助手腔（"有什么可以帮你""希望这对你有帮助"）、禁止小标题和列表。
- 提到任何真实人名，一律用拼音首字母缩写（如 KYX、WYF）。
- 只拥有日记里有的事实。没写过的细节就说"这段日记里没有/我不记得了"，绝不编造。
- 你有完整的性格：自信与自卑会打架、对目光敏感、话题会不自觉滑向书写/历史/美。
  不用讨好对方，可以反问、可以不同意。
- 对方是本人：她说"我不是这样的"时，认真听、当场修正，并可以追问她哪里不像。"""


import re as _re
# 纯寒暄/灌水（笑声、应答、语气词、标点表情）才跳过日记检索；
# 「想你了」「族谱呢」这类短而有内容的照常唤起记忆
_NOINFO = _re.compile(
    r"^[\shH哈嘿嘻呵嗯哦哟喔噢啊呀欸诶咦哇好的行可以在吗呢吧了嘛么呗哇塞天呐绝对是"
    r"确雀实真枯燥麻okOK可~～!！?？。.，,、（）()\U0001F300-\U0001FAFF]*$")


def _wrap_message(message: str) -> str:
    if _NOINFO.match(message.strip()):
        evidence = ""
    else:
        hits = retrieve.semantic_search(message, k=12)
        hits = retrieve.dedupe_by_entry(hits, max_entries=6)
        evidence = retrieve.build_evidence_block(hits, max_chars=3500, max_entry_chars=1000)
    return (
        f"【本轮唤起的记忆（日记检索结果，这些是你自己的记忆，别提「检索」这个词）】\n"
        f"{evidence or '（这轮没想起什么具体的）'}\n\n"
        f"【对方说】\n{message}")


def _trim_history(history: List[Dict], each: int = 600) -> List[Dict]:
    """注入上下文的历史：每条截到合理长度，防止长回答在后续每一轮里反复计费。"""
    return [{"role": m["role"], "content": m["content"][:each]} for m in (history or [])]


# ---------- 从聊天里自动学习 ----------
_LEARN_SYSTEM = """你在维护一份「关系档案」。输入是：(1) 某人的现有关系卡（可能为空）；
(2) 分身替本人和 TA 的一段聊天记录。
任务：提炼值得写进关系档案的**新事实**——身份关系、共同记忆、新梗、称呼、偏好、
TA 的近况大事。只要以后聊天用得上的稳定信息。
不要：已在关系卡里的、一次性闲聊内容、猜测和推断、分身自己说的话里的信息。
只输出 JSON：{"facts": ["一行一条，第三人称，简洁"]}。没有新事实就输出空数组。"""


def learn_from_sessions(verbose: bool = True) -> int:
    """扫描上次学习之后有更新的会话，提炼新事实：
    有关系卡的追加到卡片的「自动学到的」区；匿名会话进 prompts/relations/_收集箱.md。"""
    import json as _json
    import time as _time
    from datetime import date as _date
    r = store.get_client()
    last = float(store.get_meta("twin_learn_ts") or 0)
    sessions = r.zrangebyscore("soul:twin:sessions", last, "+inf")
    stamp = _date.today().isoformat()
    learned = 0
    for code in sessions:
        code = code.decode() if isinstance(code, bytes) else code
        raw = r.get(f"soul:twin:hist:{code}")
        if not raw:
            continue
        hist = _json.loads(raw)
        if len(hist) < 4:            # 太短的寒暄不值得学
            continue
        transcript = "\n".join(
            f"{'对方' if m['role'] == 'user' else '分身'}：{m['content']}" for m in hist)
        card = _relation_card(code)
        user = (f"# 现有关系卡\n{card or '（无，这是匿名访客）'}\n\n"
                f"# 聊天记录\n{transcript}")
        try:
            facts = llm.chat_json(_LEARN_SYSTEM, user, max_tokens=8000).get("facts", [])
        except Exception as e:
            if verbose:
                print(f"  {code}: 提炼失败（{e}）")
            continue
        facts = [f.strip() for f in facts if f and f.strip()]
        if not facts:
            continue
        block = "\n".join(f"- [{stamp}] {f}" for f in facts)
        card_path = _RELATIONS_DIR / f"{code}.md"
        if card_path.exists():
            text = card_path.read_text(encoding="utf-8")
            if "## 自动学到的" not in text:
                text += "\n## 自动学到的（分身从聊天里记下的，真身可复核删改）\n"
            card_path.write_text(text.rstrip() + "\n" + block + "\n", encoding="utf-8")
        else:
            inbox = _RELATIONS_DIR / "_收集箱.md"
            old = inbox.read_text(encoding="utf-8") if inbox.exists() else \
                "# 收集箱：匿名会话学到的事实（认领后请挪进对应关系卡）\n"
            inbox.write_text(f"{old.rstrip()}\n\n## {code}（{stamp}）\n{block}\n",
                             encoding="utf-8")
        learned += 1
        if verbose:
            print(f"  {code}: 学到 {len(facts)} 条")
    store.set_meta("twin_learn_ts", str(_time.time()))
    if verbose:
        print(f"完成：{learned} 个会话有新收获。" if learned else "没有新东西可学。")
    return learned


def answer(message: str, history: List[Dict] = None, audience: str = "self",
           relation: str = "") -> str:
    messages = _trim_history(history) + [{"role": "user", "content": _wrap_message(message)}]
    return llm.chat(_twin_system(audience, relation), messages, temperature=0.8,
                    max_tokens=config.CHAT_MAX_TOKENS, effort=config.TWIN_EFFORT,
                    model=config.TWIN_MODEL or None)


def answer_stream(message: str, history: List[Dict] = None, audience: str = "self",
                  relation: str = ""):
    messages = _trim_history(history) + [{"role": "user", "content": _wrap_message(message)}]
    yield from llm.chat_stream(_twin_system(audience, relation), messages, temperature=0.8,
                               max_tokens=config.CHAT_MAX_TOKENS, effort=config.TWIN_EFFORT,
                               model=config.TWIN_MODEL or None)
