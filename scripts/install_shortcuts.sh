#!/bin/bash
# 安装 / 重建 TV News 桌面快捷方式。
#
# 为什么用 .command 而不是 .app：
#   项目在外接卷（/Volumes/T2）上。macOS 对 .app 访问「可移动卷」有 TCC 限制，
#   从 Finder 启动会报 `Operation not permitted`（实测：`[ -r ]` 返回 yes，
#   但 `cat` 失败）。Terminal 执行 .command 不受此限制，所以用这个形式。
#
# 用法：bash scripts/install_shortcuts.sh [--uninstall]

set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP="$HOME/Desktop"
MAIN="$DESKTOP/TV News.command"
FOLDER="$DESKTOP/TV News 快捷方式"

if [[ "${1:-}" == "--uninstall" ]]; then
  rm -f "$MAIN"
  rm -rf "$FOLDER"
  echo "已移除桌面快捷方式"
  exit 0
fi

if [[ ! -d "$DESKTOP" ]]; then
  echo "找不到桌面目录：$DESKTOP" >&2
  exit 1
fi

echo "项目目录：$ROOT_DIR"
echo "桌面目录：$DESKTOP"
echo

# ── 主快捷方式 ───────────────────────────────────────────────
cat > "$MAIN" <<EOF
#!/bin/bash
# ═══════════════════════════════════════════════════════════════
#  TV News 桌面快捷方式
#  双击 → 启动服务（已在跑则跳过）→ 等就绪 → 打开浏览器
# ═══════════════════════════════════════════════════════════════
#
# 为什么是 .command 而不是 .app：项目在外接卷上，macOS 对 .app 访问可移动卷
# 有 TCC 限制（Finder 启动会报 Operation not permitted）。Terminal 无此限制。

PROJECT="${ROOT_DIR}"
PORT=5888
PAGE="\${1:-/}"
URL="http://127.0.0.1:\${PORT}\${PAGE}"

echo "═══ TV News \${PAGE} ═══"

# 外接卷可能未挂载
for i in \$(seq 1 20); do
  [ -d "/Volumes/T2" ] && break
  sleep 1
done
if [ ! -d "\$PROJECT" ]; then
  echo "❌ 找不到项目目录：\$PROJECT"
  echo "   请确认外接盘 T2 已挂载。"
  read -n 1 -s -r -p "按任意键关闭…"
  exit 1
fi

cd "\$PROJECT" || { echo "❌ 无法进入项目目录"; read -n 1 -s -r; exit 1; }

probe() {
  curl -s -o /dev/null -w '%{http_code}' --noproxy '*' --max-time 3 "\$URL" 2>/dev/null
}

code="\$(probe)"
if [ "\$code" = "200" ]; then
  echo "✅ 服务已在运行 → 打开页面"
  open "\$URL"
  sleep 1
  exit 0
fi

echo "⏳ 正在启动服务…"
bash ./tvnews.sh start 2>&1 | tail -3

for i in \$(seq 1 30); do
  sleep 2
  code="\$(probe)"
  if [ "\$code" = "200" ]; then
    echo "✅ 就绪（约 \$((i*2)) 秒）→ 打开页面"
    open "\$URL"
    sleep 1
    exit 0
  fi
done

echo ""
echo "❌ 启动超时。当前状态："
bash ./tvnews.sh status 2>&1 | sed 's/^/   /'
echo ""
echo "   日志：logs/news.log  logs/web.log"
echo "   常见原因：代理未开启（需要 HTTP_PROXY）、端口 5888 被占用。"
read -n 1 -s -r -p "按任意键关闭…"
exit 1
EOF
chmod +x "$MAIN"
echo "✓ 主快捷方式：$MAIN"

# ── 各页面快捷方式 ───────────────────────────────────────────
mkdir -p "$FOLDER"
make_page() {
  local name="$1" page="$2"
  cat > "$FOLDER/${name}.command" <<EOF
#!/bin/bash
# TV News → ${name}
exec bash "\$HOME/Desktop/TV News.command" "${page}"
EOF
  chmod +x "$FOLDER/${name}.command"
  echo "  ✓ ${name} → ${page}"
}

echo "✓ 页面快捷方式目录：$FOLDER"
make_page "01 看板" "/"
make_page "02 分析" "/analytics"
make_page "03 话题" "/topics"
make_page "04 情报" "/intel"
make_page "05 时间表" "/calendar"
make_page "06 系统" "/system"
make_page "07 备份" "/backup"

echo
echo "完成。双击桌面上的「TV News」即可启动。"
echo "如需移除：bash scripts/install_shortcuts.sh --uninstall"