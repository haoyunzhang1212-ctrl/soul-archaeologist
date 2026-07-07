#!/bin/bash
# ===== Soul Archaeologist 一键安装（Mac 双击运行）=====
cd "$(dirname "$0")" || exit 1

echo ""
echo "  🪶  Soul Archaeologist · 一键安装"
echo "  ----------------------------------"
echo ""

# --- 1. 检查 Python ---
if ! command -v python3 >/dev/null 2>&1; then
  echo "  ✗ 没找到 Python3。请先到 https://www.python.org/downloads/ 下载安装，再双击我。"
  read -p "  按回车关闭…" _; exit 1
fi
echo "  ✓ Python：$(python3 --version)"

# --- 2. 建虚拟环境 + 装依赖 ---
if [ ! -d ".venv" ]; then
  echo "  · 正在创建独立环境（第一次会慢一点）…"
  python3 -m venv .venv
fi
source .venv/bin/activate
echo "  · 安装依赖中…"
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt
echo "  ✓ 依赖装好了"

# --- 3. 配置 .env ---
[ -f .env ] || cp .env.example .env

set_env () {  # set_env KEY VALUE
  local key="$1" val="$2"
  if grep -q "^${key}=" .env; then
    # 用 python 安全替换，避免特殊字符问题
    python3 - "$key" "$val" <<'PY'
import sys, re, pathlib
key, val = sys.argv[1], sys.argv[2]
p = pathlib.Path(".env"); lines = p.read_text().splitlines()
out = []
for ln in lines:
    if ln.startswith(key + "="):
        out.append(f"{key}={val}")
    else:
        out.append(ln)
p.write_text("\n".join(out) + "\n")
PY
  else
    echo "${key}=${val}" >> .env
  fi
}

current () { grep "^$1=" .env | head -1 | cut -d= -f2-; }

echo ""
echo "  ===== 填两样东西（直接回车=保留现有）====="

# OpenAI key
cur_key="$(current OPENAI_API_KEY)"
echo ""
echo "  1) OpenAI API Key（在 https://platform.openai.com/api-keys 创建，sk- 开头）"
[ -n "$cur_key" ] && [ "$cur_key" != "sk-xxxxxxxxxxxxxxxxx" ] && echo "     当前：${cur_key:0:7}…（已填）"
read -p "     粘贴 Key（回车跳过）: " in_key
[ -n "$in_key" ] && set_env OPENAI_API_KEY "$in_key"

# Redis URL
cur_redis="$(current REDIS_URL)"
echo ""
echo "  2) Redis 连接串（默认用本地 Redis：redis://localhost:6379）"
echo "     如果还没启动本地 Redis，请先双击『启动本地Redis.command』。"
[ -n "$cur_redis" ] && echo "     当前：${cur_redis}"
read -p "     粘贴连接串（回车跳过，直接用本地）: " in_redis
[ -n "$in_redis" ] && set_env REDIS_URL "$in_redis"

# --- 4. 体检 ---
echo ""
echo "  · 检查连接…"
python soul.py status || { echo "  ✗ 连接没通，按上面的提示改好 .env 再双击我一次。"; read -p "  按回车关闭…" _; exit 1; }

# --- 5. 入库 + 建模 ---
echo ""
read -p "  连接正常！现在开始读日记并建立自我模型？(回车=是 / n=否): " go
if [ "$go" != "n" ]; then
  echo "  · 向量化日记…";   python soul.py ingest
  echo "  · 建立自我模型（会调用大模型，稍等几分钟）…"; python soul.py update-model --all
  echo ""
  echo "  🎉 全部就绪！自我模型已生成在 output/SELF_MODEL.md"
  echo "     以后想聊天，双击『开始对话.command』即可。"
fi

echo ""
read -p "  按回车关闭…" _
