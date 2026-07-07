#!/bin/bash
# ===== 启动本地 Redis Stack（Mac 双击运行）=====
cd "$(dirname "$0")" || exit 1

echo ""
echo "  启动本地 Redis Stack"
echo "  --------------------"
echo ""

source scripts/local_redis.sh
ensure_local_redis || { read -p "  按回车关闭…" _; exit 1; }

echo ""
echo "  ✓ 本地 Redis 已启动：redis://localhost:6379"
echo "  现在可以双击『打开界面.command』，再点「全量重建」或「吸收新日记」。"
echo ""
read -p "  按回车关闭…" _
