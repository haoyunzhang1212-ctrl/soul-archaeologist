#!/usr/bin/env python3
"""Soul Archaeologist —— 命令行入口。

用法：
  python soul.py ingest                 # 增量入库 data/diary 里的日记（新增/改动才会重算）
  python soul.py update-model           # 用“本次新增”的日记增量更新自我模型
  python soul.py update-model --all     # 用全部日记重建自我模型（首次或想全量重算时）
  python soul.py model                  # 打印当前自我模型摘要
  python soul.py ask "我是一个什么样的人？"   # 问一个问题
  python soul.py chat                   # 进入多轮对话
  python soul.py theme 自由              # 看某主题如何随时间演化
  python soul.py status                 # 查看库内统计 / Redis 连接
  python soul.py reindex                # 清空向量索引并全量重建（谨慎）
"""
import sys
import argparse


def cmd_status(args):
    from src import store, config
    try:
        store.get_client().ping()
    except Exception as e:
        print(f"✗ 连不上 Redis（{config.REDIS_URL}）：{e}")
        print("  请先双击『启动本地Redis.command』，或运行：")
        print("  docker run -d -p 6379:6379 --name soul-redis -v soul-redis-data:/data redis/redis-stack:latest")
        return
    if not store.has_search_module():
        print("✗ Redis 已连上，但没有 RediSearch 模块。请用 redis-stack 镜像，而非普通 redis。")
        return
    st = store.stats()
    print(f"✓ Redis OK ｜ 模型 {config.LLM_PROVIDER}:{config.LLM_MODEL} ｜ 向量 {config.EMBED_MODEL}")
    print(f"  原文索引：{st['entries']} 条日记指纹 / {st['chunks']} 个向量分块")
    print(f"  自我模型：已吸收 {st['model_entries']} 条")
    if st["chunks"] == 0 and st["model_entries"] > 0:
        print("  ⚠ 自我模型还在，但原文向量索引为空。请运行 reindex 或在网页点「全量重建」。")


def cmd_ingest(args):
    from src import ingest
    ingest.ingest(args.path)


def cmd_update_model(args):
    from src import self_model, store, ingest
    from src.parse import parse_dir
    if args.all:
        entries = parse_dir()
        print(f"全量重建：{len(entries)} 条日记 ...")
        self_model.update_incremental(entries, reset=True)
    else:
        ids = store.get_meta("last_new_entry_ids")
        if not ids:
            print("没有记录到“本次新增”的条目。先跑 `ingest`，或用 `update-model --all` 全量重建。")
            return
        id_set = set(ids.split(","))
        entries = [e for e in parse_dir() if e.entry_id in id_set]
        print(f"增量更新：{len(entries)} 条新日记 ...")
        self_model.update_incremental(entries)


def cmd_model(args):
    from src import self_model
    m = self_model.load()
    if m["version"] == 0:
        print("自我模型还是空的。先 `python soul.py update-model --all`。")
        return
    print(self_model.summary_for_chat(m, max_per_cat=8))
    print(f"\n完整版见：output/SELF_MODEL.md（v{m['version']}）")


def cmd_ask(args):
    from src import chat
    print(chat.answer(args.question))


def cmd_theme(args):
    from src import chat
    print(chat.themes(args.theme))


def cmd_dialogue(args):
    from src import chat, config
    from datetime import datetime
    text = chat.self_dialogue(args.theme, public=args.public)
    outdir = config.OUTPUT_DIR / "dialogues"
    outdir.mkdir(exist_ok=True)
    tag = "public" if args.public else "private"
    path = outdir / f"{args.theme}_{tag}_{datetime.now():%m%d_%H%M}.md"
    path.write_text(f"# 自我对话 · {args.theme}\n\n{text}\n", encoding="utf-8")
    print(text)
    print(f"\n已保存 -> {path}")


def cmd_chat(args):
    from src import chat
    print("进入对话（输入 exit / 空行退出）。")
    history = []
    while True:
        try:
            q = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in ("exit", "quit"):
            break
        ans = chat.answer(q, history=history)
        print("\n灵魂考古学家>\n" + ans)
        history.append({"role": "user", "content": q})
        history.append({"role": "assistant", "content": ans})


def cmd_interview(args):
    """冷启动采访：没有日记也能开始——考古学家提问，你的回答直接变成日记语料。"""
    from datetime import date
    from src import llm, self_model, config
    m = self_model.load()
    summary = self_model.summary_for_chat(m) if m.get("version") else "（还一无所知，从零开始认识这个人）"
    path = config.DATA_DIR / "采访自述.md"
    asked, saved = [], 0
    print("冷启动采访模式：它问，你答；每条回答都会存成带日期的日记语料。")
    print("答得越具体越好。空行 / exit 结束。\n")
    system = (
        "你是灵魂考古学家，正在采访一个想认识自己的人。基于已有了解和本次已问过的问题，"
        "提出下一个问题：具体、开放、一次只问一件事，优先钓出有信息量的自述"
        "（关键经历、反复出现的情绪、在乎与恐惧、转折点）。别问空泛的"
        "「你的价值观是什么」，要问「上一次你熬夜到天亮是为了什么」这种。只输出问题本身。")
    while True:
        user = (f"# 已有了解\n{summary}\n\n# 本次已问\n"
                + ("\n".join(asked) if asked else "（无）"))
        try:
            q = llm.chat(system, [{"role": "user", "content": user}],
                         max_tokens=2000, effort="low").strip()
        except Exception as e:
            print(f"出题失败：{e}")
            break
        print(f"考古学家> {q}")
        try:
            a = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not a or a.lower() in ("exit", "quit"):
            break
        asked.append(q)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n{date.today().strftime('%Y年%m月%d日')}\n[被问到] {q}\n{a}\n")
        saved += 1
        print()
    if saved:
        print(f"\n已存 {saved} 条问答 -> data/diary/{path.name}")
        print("接着运行：python soul.py ingest && python soul.py update-model")


def cmd_twin(args):
    from src import twin
    if args.rebuild_style:
        print(twin.build_style_profile())
        return
    print("数字分身·内部开发版（输入 exit / 空行退出）。")
    history = []
    while True:
        try:
            q = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in ("exit", "quit"):
            break
        ans = twin.answer(q, history=history)
        print("\n我（分身）>\n" + ans)
        history.append({"role": "user", "content": q})
        history.append({"role": "assistant", "content": ans})


def cmd_reindex(args):
    from src import store, ingest
    print("清空向量索引与条目指纹 ...")
    store.clear_vector_store()
    ingest.ingest()


def main():
    p = argparse.ArgumentParser(prog="soul", description="Soul Archaeologist")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("ingest"); sp.add_argument("path", nargs="?"); sp.set_defaults(func=cmd_ingest)
    sp = sub.add_parser("update-model"); sp.add_argument("--all", action="store_true"); sp.set_defaults(func=cmd_update_model)
    sp = sub.add_parser("model"); sp.set_defaults(func=cmd_model)
    sp = sub.add_parser("ask"); sp.add_argument("question"); sp.set_defaults(func=cmd_ask)
    sp = sub.add_parser("theme"); sp.add_argument("theme"); sp.set_defaults(func=cmd_theme)
    sp = sub.add_parser("dialogue"); sp.add_argument("theme")
    sp.add_argument("--public", action="store_true", help="对外分享版：不引原文、不出现真实人名")
    sp.set_defaults(func=cmd_dialogue)
    sp = sub.add_parser("chat"); sp.set_defaults(func=cmd_chat)
    sp = sub.add_parser("interview", help="冷启动采访：没有日记也能开始积累语料")
    sp.set_defaults(func=cmd_interview)
    sp = sub.add_parser("twin"); sp.add_argument("--rebuild-style", action="store_true",
        help="重新提炼说话风格卡"); sp.set_defaults(func=cmd_twin)
    sp = sub.add_parser("learn"); sp.set_defaults(
        func=lambda a: __import__("src.twin", fromlist=["twin"]).learn_from_sessions())
    sp = sub.add_parser("status"); sp.set_defaults(func=cmd_status)
    sp = sub.add_parser("reindex"); sp.set_defaults(func=cmd_reindex)

    args = p.parse_args()
    if not getattr(args, "cmd", None):
        p.print_help(); return
    args.func(args)


if __name__ == "__main__":
    main()
