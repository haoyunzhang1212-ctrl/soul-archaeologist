#!/usr/bin/env python3
"""Soul Archaeologist —— 本地网页界面（Flask）。

启动后浏览器打开 http://127.0.0.1:5050
只在本机监听，数据不出你的电脑（除了调用你配置的 OpenAI / Redis）。
"""
import os
import threading
import webbrowser
from flask import Flask, request, jsonify, Response, stream_with_context

from src import config

app = Flask(__name__)

# ---- 外部访问安全门 ----
# 通过隧道(cloudflared/ngrok)进来的请求会带转发头；这类"外面来的"请求
# 只允许访问分身聊天页及其接口，绝不放进考古学家主界面/模型/重建等私有功能。
_PUBLIC_PATHS = {"/chat", "/avatar", "/api/twin_public_stream", "/api/twin_history",
                 }


@app.before_request
def _gate_external():
    external = bool(
        request.headers.get("Cf-Ray")
        or request.headers.get("CF-Connecting-IP")
        or request.headers.get("X-Forwarded-For"))
    if external and request.path not in _PUBLIC_PATHS:
        return Response("not found", status=404)


# ---------------- 接口 ----------------
@app.get("/api/status")
def api_status():
    from src import store
    info = {"provider": f"{config.LLM_PROVIDER}:{config.LLM_MODEL}",
            "embed": config.EMBED_MODEL, "chunk_mode": config.CHUNK_MODE}
    try:
        store.get_client().ping()
    except Exception as e:
        return jsonify(ok=False, stage="redis",
                       msg=f"连不上 Redis：{e}。请检查 .env 里的 REDIS_URL。", **info)
    if not store.has_search_module():
        return jsonify(ok=False, stage="module",
                       msg="Redis 连上了，但缺少向量检索模块。请用本地 Redis Stack，而不是普通 Redis。",
                       **info)
    if not config.OPENAI_API_KEY:
        return jsonify(ok=False, stage="key",
                       msg="缺少 OPENAI_API_KEY，请在 .env 里填写。", **info)
    st = store.stats()
    if st["chunks"] == 0 and st["model_entries"] > 0:
        return jsonify(ok=False, stage="index",
                       msg=("自我模型还在，但原文向量索引是空的，所以无法检索原始日记片段。"
                            "请点右侧「全量重建」重新向量化日记。"),
                       entries=st["entries"], chunks=st["chunks"],
                       model_entries=st["model_entries"], **info)
    return jsonify(ok=True, entries=st["entries"], chunks=st["chunks"], **info)


@app.post("/api/ask")
def api_ask():
    from src import chat
    data = request.get_json(force=True)
    q = (data.get("question") or "").strip()
    history = data.get("history") or []
    if not q:
        return jsonify(ok=False, msg="问题是空的")
    try:
        ans = chat.answer(q, history=history[-6:])
        return jsonify(ok=True, answer=ans)
    except Exception as e:
        return jsonify(ok=False, msg=f"出错了：{e}")


@app.post("/api/ask_stream")
def api_ask_stream():
    from src import chat
    data = request.get_json(force=True)
    q = (data.get("question") or "").strip()
    history = data.get("history") or []
    if not q:
        return Response("问题是空的", mimetype="text/plain; charset=utf-8", status=400)

    def generate():
        try:
            for piece in chat.answer_stream(q, history=history[-6:]):
                yield piece
        except Exception as e:
            yield f"\n\n⚠️ 出错了：{e}"

    return Response(stream_with_context(generate()),
                    mimetype="text/plain; charset=utf-8")


@app.post("/api/twin_stream")
def api_twin_stream():
    """数字分身（内部开发版）：以「我」的口吻聊天。"""
    from src import twin
    data = request.get_json(force=True)
    q = (data.get("question") or "").strip()
    history = data.get("history") or []
    if not q:
        return Response("消息是空的", mimetype="text/plain; charset=utf-8", status=400)

    def generate():
        try:
            for piece in twin.answer_stream(q, history=history[-8:]):
                yield piece
        except Exception as e:
            yield f"\n\n⚠️ 出错了：{e}"

    return Response(stream_with_context(generate()),
                    mimetype="text/plain; charset=utf-8")


@app.post("/api/twin_public_stream")
def api_twin_public_stream():
    """对外分身：伪装成本人跟外人聊天（/chat 页面用）。"""
    from src import twin
    data = request.get_json(force=True)
    q = (data.get("question") or "").strip()
    history = data.get("history") or []
    if not q:
        return Response("消息是空的", mimetype="text/plain; charset=utf-8", status=400)

    relation = (data.get("relation") or "").strip()

    # 带关系卡的对话有服务端记忆：TA 隔几天再来，分身记得之前聊过什么
    import json as _json
    from src import store
    hist_key = None
    if relation and relation.replace("-", "").replace("_", "").isalnum():
        hist_key = f"soul:twin:hist:{relation}"
        try:
            raw = store.get_client().get(hist_key)
            history = _json.loads(raw) if raw else []
        except Exception:
            history = []

    def generate():
        chunks = []
        yield "​"        # 立刻发一个隐形字节保活，防止代理/微信在思考期掐断连接
        try:
            for piece in twin.answer_stream(q, history=history[-24:],
                                            audience="public", relation=relation):
                chunks.append(piece)
                yield piece
        except Exception as e:
            yield f"\n\n⚠️ 出错了：{e}"
            return
        if hist_key:
            try:
                import time as _time
                new_hist = (history + [{"role": "user", "content": q},
                                       {"role": "assistant", "content": "".join(chunks)}])[-40:]
                r = store.get_client()
                r.set(hist_key, _json.dumps(new_hist, ensure_ascii=False))
                r.zadd("soul:twin:sessions", {relation: _time.time()})
            except Exception:
                pass

    return Response(stream_with_context(generate()),
                    mimetype="text/plain; charset=utf-8")


@app.get("/api/twin_history")
def api_twin_history():
    """恢复某个关系卡对话的历史（页面刷新后回显）。"""
    code = (request.args.get("p") or "").strip()
    if not code or not code.replace("-", "").replace("_", "").isalnum():
        return jsonify(history=[])
    import json as _json
    from src import store
    try:
        raw = store.get_client().get(f"soul:twin:hist:{code}")
        return jsonify(history=_json.loads(raw) if raw else [])
    except Exception:
        return jsonify(history=[])


@app.post("/api/admin/toggle_privacy")
def api_admin_toggle_privacy():
    """隐私模式开关：开启后后台看不到任何聊天内容（记忆照常保存）。"""
    from src import store
    r = store.get_client()
    key = "soul:twin:admin_hidden"
    hidden = r.get(key) == b"1"
    r.set(key, "0" if hidden else "1")
    return jsonify(hidden=not hidden)


@app.get("/api/admin/chats")
def api_admin_chats():
    """后台：全部分身会话（仅本机可访问，外部被安全门挡掉）。"""
    import json as _json
    from datetime import datetime as _dt
    from src import store
    r = store.get_client()
    if r.get("soul:twin:admin_hidden") == b"1":
        return jsonify(hidden=True, sessions=[])
    out = []
    for code, ts in r.zrevrange("soul:twin:sessions", 0, 100, withscores=True):
        code = code.decode() if isinstance(code, bytes) else code
        raw = r.get(f"soul:twin:hist:{code}")
        hist = _json.loads(raw) if raw else []
        out.append({
            "code": code,
            "updated": _dt.fromtimestamp(ts).strftime("%m-%d %H:%M"),
            "turns": len(hist) // 2,
            "history": hist,
        })
    return jsonify(hidden=False, sessions=out)


@app.get("/admin")
def admin_page():
    html = (config.ROOT / "web" / "admin.html").read_text(encoding="utf-8")
    return Response(html, mimetype="text/html")


@app.get("/avatar")
def avatar():
    """分身头像：把图片放到 web/avatar.jpg（或 .png/.webp）即可生效。"""
    from flask import send_file
    for name in ("avatar.jpg", "avatar.jpeg", "avatar.png", "avatar.webp"):
        p = config.ROOT / "web" / name
        if p.exists():
            return send_file(p)
    return ("", 404)


@app.get("/chat")
def chat_page():
    html = (config.ROOT / "web" / "chat.html").read_text(encoding="utf-8")
    return Response(html, mimetype="text/html")


@app.post("/api/interview")
def api_interview():
    """冷启动采访：上一题的回答存成日记语料，返回下一题（仅本机可用）。"""
    from datetime import date as _date
    from src import llm, self_model
    data = request.get_json(force=True)
    q_prev = (data.get("question") or "").strip()
    a_prev = (data.get("answer") or "").strip()
    asked = data.get("asked") or []
    if q_prev and a_prev:
        path = config.DATA_DIR / "采访自述.md"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n{_date.today().strftime('%Y年%m月%d日')}\n[被问到] {q_prev}\n{a_prev}\n")
    try:
        m = self_model.load()
        summary = self_model.summary_for_chat(m) if m.get("version") else "（还一无所知，从零开始认识这个人）"
        system = (
            "你是灵魂考古学家，正在采访一个想认识自己的人。基于已有了解和本次已问过的问题，"
            "提出下一个问题：具体、开放、一次只问一件事，优先钓出有信息量的自述"
            "（关键经历、反复出现的情绪、在乎与恐惧、转折点）。别问空泛的"
            "「你的价值观是什么」，要问「上一次你熬夜到天亮是为了什么」这种。只输出问题本身。")
        user = (f"# 已有了解\n{summary}\n\n# 本次已问\n"
                + ("\n".join(asked) if asked else "（无）"))
        q = llm.chat(system, [{"role": "user", "content": user}],
                     max_tokens=2000, effort="low").strip()
        return jsonify(ok=True, question=q)
    except Exception as e:
        return jsonify(ok=False, msg=f"出错了：{e}")


@app.get("/interview")
def interview_page():
    html = (config.ROOT / "web" / "interview.html").read_text(encoding="utf-8")
    return Response(html, mimetype="text/html")


@app.post("/api/theme")
def api_theme():
    from src import chat
    theme = (request.get_json(force=True).get("theme") or "").strip()
    if not theme:
        return jsonify(ok=False, msg="主题是空的")
    try:
        return jsonify(ok=True, answer=chat.themes(theme))
    except Exception as e:
        return jsonify(ok=False, msg=f"出错了：{e}")


@app.get("/api/model")
def api_model():
    from src import self_model
    try:
        m = self_model.load()
    except Exception:
        return jsonify(version=0, entries_seen=0, updated_at=None, categories=[])
    cats = []
    for c in self_model.CATEGORIES:
        items = sorted(m["categories"].get(c, []), key=lambda b: -b["confidence"])
        if items:
            cats.append({"name": c, "items": items})
    return jsonify(version=m["version"], entries_seen=m["entries_seen"],
                   updated_at=m["updated_at"],
                   narrative=m.get("narrative", ""),
                   structures=m.get("structures", []),
                   categories=cats)


@app.post("/api/refresh")
def api_refresh():
    """吸收新日记：增量入库 + 增量更新自我模型。"""
    from src import ingest, self_model, store
    from src.parse import parse_dir
    try:
        res = ingest.ingest(verbose=False)
        new_entries = res.get("new_entries", [])
        if new_entries:
            self_model.update_incremental(new_entries, verbose=False)
        return jsonify(ok=True, new=res["new"], deleted=res["deleted"],
                       total=res["total_entries"])
    except Exception as e:
        return jsonify(ok=False, msg=f"出错了：{e}")


@app.post("/api/rebuild")
def api_rebuild():
    """全量重建自我模型（首次或想重算时）。"""
    from src import ingest, self_model, store
    from src.parse import parse_dir
    try:
        store.clear_vector_store()
        ingest.ingest(verbose=False)
        m = self_model.update_incremental(parse_dir(), verbose=False, reset=True)
        return jsonify(ok=True, version=m["version"], entries_seen=m["entries_seen"])
    except Exception as e:
        msg = str(e)
        if "Non-Sortable non-Indexable fields" in msg:
            msg = "Redis 向量索引创建失败：当前 Redis/RediSearch 不支持旧版 context 字段写法，请重启应用后再点全量重建。"
        return jsonify(ok=False, msg=f"出错了：{msg}")


@app.get("/")
def index():
    html = (config.ROOT / "web" / "index.html").read_text(encoding="utf-8")
    return Response(html, mimetype="text/html")


def open_browser():
    # SOUL_OPEN_PATH=/chat 时直接打开分身聊天页
    webbrowser.open("http://127.0.0.1:5050" + os.environ.get("SOUL_OPEN_PATH", "/"))


if __name__ == "__main__":
    threading.Timer(1.2, open_browser).start()
    print("\n  灵魂考古学家已启动 → http://127.0.0.1:5050  (按 Ctrl+C 关闭)\n")
    # threaded=True：多人同时聊、开后台、传头像互不排队
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
