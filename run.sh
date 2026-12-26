#!/usr/bin/env bash
# 一键运行完整流程：抓取 -> 解析 -> 节目单 -> 测速 -> 生成播放列表
set -euo pipefail
cd "$(dirname "$0")"
exec .venv/bin/python scripts/build.py "$@"
