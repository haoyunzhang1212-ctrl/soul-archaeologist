#!/bin/bash
# ===== 打开灵魂考古学家的网页界面（Mac 双击运行）=====
cd "$(dirname "$0")" || exit 1

if [ ! -d ".venv" ]; then
  echo "  还没装好，请先双击『一键安装.command』。"
  read -p "  按回车关闭…" _; exit 1
fi
source .venv/bin/activate

source scripts/local_redis.sh

cleanup() {
  stop_local_redis_if_started_here
}
trap cleanup EXIT INT TERM

echo "  · 准备本地 Redis…"
ensure_local_redis || { read -p "  按回车关闭…" _; exit 1; }

# 关键：先杀掉任何还占着 5050 端口的旧进程，确保加载的是最新代码
echo "  · 清理可能残留的旧界面进程…"
lsof -ti tcp:5050 | xargs kill -9 2>/dev/null
sleep 1

echo ""
echo "  正在启动界面，浏览器会自动打开 http://127.0.0.1:5050"
echo "  用完后回到这个窗口按 Ctrl+C 关闭。"
echo ""
python app.py

read -p "  已关闭，按回车退出…" _
