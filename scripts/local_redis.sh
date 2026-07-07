#!/bin/bash

ensure_local_redis() {
  REDIS_STARTED_BY_THIS_SCRIPT=0

  if ! command -v docker >/dev/null 2>&1; then
    echo "  ✗ 没找到 Docker。请先安装并打开 Docker Desktop："
    echo "    https://www.docker.com/products/docker-desktop/"
    return 1
  fi

  if ! docker info >/dev/null 2>&1; then
    if command -v colima >/dev/null 2>&1; then
      echo "  · Docker 还没启动，正在启动 colima（本机的 Docker 运行时，约需半分钟）…"
      colima start >/dev/null 2>&1
    else
      echo "  · Docker 还没启动，正在尝试打开 Docker Desktop…"
      open -a Docker >/dev/null 2>&1
    fi
    for i in {1..60}; do
      if docker info >/dev/null 2>&1; then
        break
      fi
      sleep 2
    done
  fi

  if ! docker info >/dev/null 2>&1; then
    echo "  ✗ Docker 还没有准备好。请等 Docker Desktop 完全启动后，再试一次。"
    return 1
  fi

  if docker ps --format '{{.Names}}' | grep -qx "soul-redis"; then
    echo "  ✓ 本地 Redis 已经在运行。"
    return 0
  fi

  REDIS_STARTED_BY_THIS_SCRIPT=1
  if docker ps -a --format '{{.Names}}' | grep -qx "soul-redis"; then
    echo "  · 正在启动本地 Redis…"
    docker start soul-redis >/dev/null
  else
    echo "  · 正在创建本地 Redis（第一次可能需要下载镜像）…"
    docker run -d \
      --name soul-redis \
      -p 6379:6379 \
      -v soul-redis-data:/data \
      redis/redis-stack:latest >/dev/null
  fi

  echo "  ✓ 本地 Redis 已启动：redis://localhost:6379"
}

stop_local_redis_if_started_here() {
  if [ "${REDIS_STARTED_BY_THIS_SCRIPT:-0}" = "1" ]; then
    echo ""
    echo "  · 正在关闭这次自动启动的本地 Redis…"
    docker stop soul-redis >/dev/null 2>&1 || true
    REDIS_STARTED_BY_THIS_SCRIPT=0
    echo "  ✓ 本地 Redis 已关闭。"
  fi
}
