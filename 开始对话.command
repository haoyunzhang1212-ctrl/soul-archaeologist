#!/bin/bash
# ===== 和你的灵魂考古学家对话（Mac 双击运行）=====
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

# 每次先增量吸收新日记（你往 data/diary 里加了内容就会被读到）
echo "  · 检查并吸收新日记…"
python soul.py ingest
python soul.py update-model 2>/dev/null

echo ""
echo "  开始对话（输入 exit 退出）。试试问："
echo "    · 我是一个什么样的人？"
echo "    · 我反复在逃避什么？"
echo "    · 这一年我最大的转折点是什么？"
echo ""
python soul.py chat

read -p "  按回车关闭…" _
