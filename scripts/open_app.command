#!/bin/bash
# 一键打开 TV News：启动服务（幂等）→ 等待就绪 → 打开浏览器。
#
# 供桌面快捷方式 / Dock / Spotlight 调用。刻意做到：
#   * 已在运行时不会重复启动
#   * 服务起不来时给出可读提示，而不是静默失败
#   * 启动需要一点时间，轮询到端口可用再开浏览器
#
# 用法：bash scripts/open_app.command [页面路径]
#   默认打开首页；可传 /topics /intel /calendar 等。

set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR" || exit 1

PORT=5888
PAGE="${1:-/}"
URL="http://127.0.0.1:${PORT}${PAGE}"
LOG_DIR="$ROOT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/open_app.log"

say() {
  echo "[$(date '+%H:%M:%S')] $*" | tee -a "$LOG" >/dev/null
  echo "$*"
}

# 用 curl 探测本机端口，必须绕过代理，否则会被 HTTP_PROXY 劫持。
probe() {
  curl -s -o /dev/null -w '%{http_code}' \
       --noproxy '*' --max-time 3 "http://127.0.0.1:${PORT}/" 2>/dev/null
}

say "=== 打开 TV News (${URL}) ==="

# 1) 已在运行则直接开页面
code="$(probe)"
if [[ "$code" == "200" ]]; then
  say "服务已在运行，直接打开页面"
  open "$URL"
  exit 0
fi

# 2) 启动（tvnews.sh start 本身幂等）
say "正在启动服务…"
if ! bash "$ROOT_DIR/tvnews.sh" start >>"$LOG" 2>&1; then
  say "启动命令返回失败，请查看 $LOG"
fi

# 3) 轮询到就绪，最多等 60 秒
for i in $(seq 1 30); do
  sleep 2
  code="$(probe)"
  if [[ "$code" == "200" ]]; then
    say "服务就绪（约 $((i * 2)) 秒），打开页面"
    open "$URL"
    exit 0
  fi
done

# 4) 超时：把状态打出来，方便排查
say "启动超时，当前状态："
bash "$ROOT_DIR/tvnews.sh" status 2>&1 | tee -a "$LOG"
say "日志：$ROOT_DIR/logs/web.log  $ROOT_DIR/logs/news.log"

# 用系统通知提示，避免用户以为双击没反应
osascript -e 'display notification "服务启动超时，请查看日志" with title "TV News"' 2>/dev/null

exit 1