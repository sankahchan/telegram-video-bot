#!/bin/bash
# Bot update: GitHub က code အသစ် pull → deps update → restart
# Usage (VPS ပေါ် root နဲ့): bash /opt/tg-video-bot/update.sh
set -euo pipefail

INSTALL_DIR="/opt/tg-video-bot"
SERVICE_NAME="tg-video-bot"
SERVICE_USER="tg-video-bot"

if [ "$(id -u)" -ne 0 ]; then
  echo "❌ root နဲ့ run ပါ: sudo bash $INSTALL_DIR/update.sh"
  exit 1
fi

cd "$INSTALL_DIR"
echo "📥 GitHub ကနေ အသစ်ဆွဲနေပါတယ်..."
git pull --ff-only
# v6.3.3: self-update re-exec — bash reads this script incrementally, so
# without re-exec the steps below would run from the OLD file content
# (new Restart-section patches would silently never run).
if [ "${UPDATE_REEXEC:-}" != "1" ]; then
  export UPDATE_REEXEC=1
  exec bash "$0" "$@"
fi
echo "🔍 Code စစ်နေပါတယ်..."
./venv/bin/python -m py_compile ./*.py \
  || { echo "❌ Code error တွေ့လို့ restart မလုပ်ပါ — အဟောင်း ဆက် run နေမယ်."; exit 1; }
echo "📚 Dependencies update..."
./venv/bin/pip install -q -r requirements.txt
# YouTube က ခဏခဏ ပြောင်းလို့ yt-dlp ကို latest ထားမှ ရမယ်
./venv/bin/pip install -q -U "yt-dlp[default]"
echo "🦕 Deno (YouTube JS runtime) စစ်နေပါတယ်..."
if ! command -v deno >/dev/null 2>&1; then
  echo "📥 Deno မရှိသေးလို့ install လုပ်နေပါတယ်..."
  curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s -- -y \
    || echo "⚠️ Deno install မအောင်မြင်ပါ — YouTube formats အချို့ ပျောက်နိုင်ပါတယ်."
fi
echo "🌐 Headless browser (watch-page Cloudflare fallback) စစ်နေပါတယ်..."
# one-time Playwright Chromium install (~170MB). Guarded so a
# failed install NEVER blocks the bot restart — the code degrades to its
# old behavior when the browser is missing.
BROWSERS_PATH="$INSTALL_DIR/.playwright"
mkdir -p "$BROWSERS_PATH"
RUN_AS=()
if id -u "$SERVICE_USER" >/dev/null 2>&1; then
  RUN_AS=(sudo -u "$SERVICE_USER")
fi
if ! "${RUN_AS[@]}" env PLAYWRIGHT_BROWSERS_PATH="$BROWSERS_PATH" \
  ./venv/bin/python -c "
from playwright.sync_api import sync_playwright
import os
p = sync_playwright().start()
ok = os.path.exists(p.chromium.executable_path)
p.stop()
raise SystemExit(0 if ok else 1)
" 2>/dev/null; then
  echo "📥 Playwright Chromium install လုပ်နေပါတယ် (တစ်ခါသာ)..."
  (./venv/bin/python -m playwright install-deps chromium \
    && "${RUN_AS[@]}" env PLAYWRIGHT_BROWSERS_PATH="$BROWSERS_PATH" \
         ./venv/bin/python -m playwright install chromium) \
    || echo "⚠️ Browser install မအောင်မြင်ပါ — bot က old behavior နဲ့ ဆက် run မယ်."
fi
echo "🎬 ffmpeg စစ်နေပါတယ်..."
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "📥 ffmpeg မရှိသေးလို့ install လုပ်နေပါတယ်..."
  apt-get update -qq && apt-get install -y -qq ffmpeg
fi
echo "🧲 aria2c (torrent) စစ်နေပါတယ်..."
if ! command -v aria2c >/dev/null 2>&1; then
  echo "📥 aria2c မရှိသေးလို့ install လုပ်နေပါတယ်..."
  apt-get update -qq && apt-get install -y -qq aria2
fi
echo "🔄 Restart..."
# v6.3.2: run python unbuffered (-u) so print() reaches the journal
# immediately — without it, stdout stays block-buffered and debug lines
# (e.g. the YouTube fallback chain) never appear in journalctl.
SVC_FILE="/etc/systemd/system/$SERVICE_NAME.service"
if [ -f "$SVC_FILE" ] && ! grep -q "python -u" "$SVC_FILE"; then
  sed -i 's|/venv/bin/python |/venv/bin/python -u |' "$SVC_FILE"
  systemctl daemon-reload
  echo "🔧 service: python -u (unbuffered logs) ထည့်ပြီးပြီ"
fi
if [ -f "$SVC_FILE" ] && ! grep -q "^User=" "$SVC_FILE"; then
  echo "ℹ️ service ကို non-root user နဲ့ ပြန်သွင်းချင်ရင် install.sh ကို ပြန် run ပါ ( .env မပျက်ပါ)."
fi
if id -u "$SERVICE_USER" >/dev/null 2>&1; then
  chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"
  [ -f "$INSTALL_DIR/.env" ] && chmod 600 "$INSTALL_DIR/.env"
fi
systemctl restart "$SERVICE_NAME"
sleep 2
systemctl is-active -q "$SERVICE_NAME" && echo "✅ Bot run နေပါပြီ." || echo "⚠️ Service စမရပါ: journalctl -u $SERVICE_NAME -f"
