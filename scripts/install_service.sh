#!/usr/bin/env bash
# 安装/更新 systemd 用户服务：HTTP 服务 + 每日 05:30 自动更新
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
for unit in iptv-aggregator.service iptv-aggregator.timer iptv-serve.service; do
  sed "s|@PROJECT_DIR@|$PROJECT_DIR|g" "systemd/$unit" > "$UNIT_DIR/$unit"
done
chmod 644 "$UNIT_DIR"/iptv-aggregator.service "$UNIT_DIR"/iptv-aggregator.timer "$UNIT_DIR"/iptv-serve.service
systemctl --user daemon-reload
systemctl --user enable --now iptv-serve.service
systemctl --user enable --now iptv-aggregator.timer
systemctl --user --no-pager status iptv-serve.service | head -8
systemctl --user --no-pager list-timers iptv-aggregator.timer --no-pager | head -4
