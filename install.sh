#!/bin/bash
# =============================================================================
# Telegram Media Downloader Bot — VPS one-command installer (Ubuntu/Debian)
#
# Usage (VPS ပေါ်မှာ root/sudo နဲ့):
#   bash <(curl -fsSL https://raw.githubusercontent.com/sankahchan/telegram-video-bot/main/install.sh) \
#        https://github.com/sankahchan/telegram-video-bot.git
#
# လုပ်ပေးမှာတွေ:
#   1. Python 3.11+ + git install
#   2. Repo clone → /opt/tg-video-bot (existing .env / JSON stores are kept)
#   3. venv + pip install + Deno + Playwright Chromium
#   4. API_ID / API_HASH / BOT_TOKEN / SESSION_STRING မေး → .env ထဲသိမ်း
#   5. systemd service (non-root user) သွင်း → 24/7 auto-run + auto-restart
# =============================================================================
set -euo pipefail

REPO_URL="${1:-}"
INSTALL_DIR="/opt/tg-video-bot"
SERVICE_NAME="tg-video-bot"
SERVICE_USER="tg-video-bot"
POT_IMAGE="brainicism/bgutil-ytdlp-pot-provider:2.0.2"
COBALT_IMAGE="ghcr.io/imputnet/cobalt"

if [ -z "$REPO_URL" ]; then
  echo "❌ Usage:"
  echo "   bash <(curl -fsSL https://raw.githubusercontent.com/sankahchan/telegram-video-bot/main/install.sh) https://github.com/sankahchan/telegram-video-bot.git"
  exit 1
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "❌ root နဲ့ run ပါ:  sudo bash <(curl -fsSL ...) <repo-url>"
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "❌ ဒီ script က Ubuntu/Debian (apt) အတွက်ပါ."
  exit 1
fi

echo "📦 System packages install လုပ်နေပါတယ်..."
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git curl ffmpeg aria2 ca-certificates

pick_python() {
  local cand
  for cand in python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
        echo "$cand"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(pick_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "📥 Python 3.11+ မရှိသေးလို့ python3.12 ထည့်နေပါတယ်..."
  apt-get install -y -qq python3.12 python3.12-venv python3.12-dev || true
  PYTHON_BIN="$(pick_python || true)"
fi
if [ -z "$PYTHON_BIN" ]; then
  echo "❌ Python 3.11+ လိုပါတယ် — Ubuntu 24.04+ သုံးပါ."
  exit 1
fi

PYVER=$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "🐍 Python $PYVER ($PYTHON_BIN)"

install_deno() {
  if command -v deno >/dev/null 2>&1; then
    echo "✅ Deno ရှိပြီးသား ($(deno --version | head -n1))"
    return 0
  fi
  echo "📥 Deno (YouTube JS runtime) install လုပ်နေပါတယ်..."
  curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s -- -y
  if ! command -v deno >/dev/null 2>&1 && [ -x /usr/local/bin/deno ]; then
    ln -sf /usr/local/bin/deno /usr/bin/deno || true
  fi
  command -v deno >/dev/null 2>&1 || {
    echo "⚠️ Deno install မအောင်မြင်ပါ — YouTube formats အချို့ ပျောက်နိုင်ပါတယ်."
    return 0
  }
}

install_deno

EXISTING=0
if [ -d "$INSTALL_DIR/.git" ]; then
  EXISTING=1
  echo "📂 Existing install တွေ့ပါတယ် — .env / JSON stores / cookies ကို မဖျက်ပါ."
  git -C "$INSTALL_DIR" fetch --depth 1 origin
  git -C "$INSTALL_DIR" reset --hard FETCH_HEAD
elif [ -d "$INSTALL_DIR" ] && [ -n "$(ls -A "$INSTALL_DIR" 2>/dev/null || true)" ]; then
  echo "❌ $INSTALL_DIR ရှိပြီးသား (git repo မဟုတ်) — လက်ရှိဖိုင်တွေ မဖျက်ပါ. ဖိုင်တွေကို ရွှေ့ပြီးမှ ပြန် run ပါ."
  exit 1
else
  echo "📥 Code download: $REPO_URL"
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"

echo "📚 Dependencies install..."
if [ ! -x venv/bin/python ]; then
  "$PYTHON_BIN" -m venv venv
fi
./venv/bin/pip install -q --upgrade pip
./venv/bin/pip install -q -r requirements.txt

echo "🌐 Playwright Chromium..."
./venv/bin/python -m playwright install-deps chromium \
  || echo "⚠️ playwright install-deps မအောင်မြင်ပါ — watch-page fallback ပိတ်နိုင်ပါတယ်."

if [ "$EXISTING" -eq 1 ] && [ -f .env ]; then
  echo "🔑 Existing .env ကို ဆက်သုံးပါမယ် (ပြန်မရေးပါ)."
else
  echo ""
  echo "🔑 Bot settings ဖြည့်ပါ"
  read -rp "API_ID (my.telegram.org): " API_ID
  # ဂဏန်းသက်သက် ဆွဲထုတ် (quote/smart-quote/space မှန်သမျှ ခံနိုင်ရည်ရှိ)
  API_ID=$("$PYTHON_BIN" -c "import re,sys; m=re.findall(r'\d+', sys.argv[1]); print(m[0] if m else '')" "$API_ID")
  if [ -z "$API_ID" ]; then
    echo "❌ API_ID ဂဏန်းဖြစ်ရမယ် — my.telegram.org က App api_id ကို ပြန်ထည့်ပါ."
    exit 1
  fi
  read -rp "API_HASH: " API_HASH
  read -rp "BOT_TOKEN (@BotFather): " BOT_TOKEN
  # paste လုပ်ရင် ပါလာတတ်တဲ့ space/newline တွေ ဖယ် (quote မပါဘဲ .env ထဲ ရေးမှာ)
  API_HASH=$(printf '%s' "$API_HASH" | tr -d '[:space:]')
  BOT_TOKEN=$(printf '%s' "$BOT_TOKEN" | tr -d '[:space:]')
  if [ -z "$API_HASH" ] || [ -z "$BOT_TOKEN" ]; then
    echo "❌ API_HASH / BOT_TOKEN အလွတ် မရပါ — ပြန်ဖြည့်ပါ."
    exit 1
  fi
  # ALLOWED_USER_IDS: ဂဏန်း ID တွေပဲ လက်ခံ — username မှားထည့်မိရင် တန်းသတိပေး
  while true; do
    read -rp "ALLOWED_USER_IDS (ဂဏန်း Telegram ID — @userinfobot မှာ ကြည့်နိုင်, Enter=default): " ALLOWED_IDS_RAW
    ALLOWED_IDS=$("$PYTHON_BIN" -c "import re,sys; print(','.join(re.findall(r'\d+', sys.argv[1])))" "$ALLOWED_IDS_RAW")
    if [ -n "$ALLOWED_IDS" ] || [ -z "$ALLOWED_IDS_RAW" ]; then
      break
    fi
    echo "⚠️ '$ALLOWED_IDS_RAW' ထဲမှာ ဂဏန်း ID မတွေ့ပါ."
    echo "   @userinfobot ကို Telegram မှာ စာပို့ပြီး ရတဲ့ ဂဏန်းသက်သက် ထည့်ပါ (ဥပမာ 1180438393)."
    echo "   Username (@...) နဲ့ မရပါ."
  done

  # .env အရင်ရေး (generate_session.py က API_ID/API_HASH ကို .env ကနေ ဖတ်မယ်)
  # NOTE: quote မပါဘဲ ရေး — systemd EnvironmentFile က quote ကို မဖယ်ဘူး
  cat > .env <<EOF
API_ID=$API_ID
API_HASH=$API_HASH
BOT_TOKEN=$BOT_TOKEN
SESSION_STRING=
ALLOWED_USER_IDS=$ALLOWED_IDS
EOF
  chmod 600 .env

  echo ""
  echo "SESSION_STRING (သင့် Telegram account session):"
  echo "  1) ရှိပြီးသား session string ကို paste လုပ်"
  echo "  2) အသစ်ထုတ် (ဖုန်းနံပါတ် + Telegram login code လိုမယ်)"
  read -rp "ရွေးပါ [1/2]: " SCHOICE
  if [ "$SCHOICE" = "2" ]; then
    ./venv/bin/python generate_session.py
  else
    read -rp "SESSION_STRING paste: " SESSION_STRING
    printf '%s' "$SESSION_STRING" | ./venv/bin/python -c "
import sys
from dotenv import set_key
set_key('.env', 'SESSION_STRING', sys.stdin.read().strip())
print('✅ .env ထဲ သိမ်းပြီးပါပြီ')
"
  fi
  rm -f session_string.txt tmp_session.session*
  chmod 600 .env

  echo ""
  echo "🍪 Cookie files (optional — login လိုတဲ့ site တွေအတွက်)"
  echo "   ရှိရင် file path ထည့်ပါ, မရှိရင် Enter နှိပ်"
  echo "   (နောက်မှ scp နဲ့ $INSTALL_DIR/ ကို တင်လို့ရပါတယ်)"
  for f in cookies.txt cookies_youtube.txt cookies_instagram.txt cookies_twitter.txt cookies_tiktok.txt; do
    read -rp "  $f path (Enter=skip): " CPATH
    if [ -n "$CPATH" ] && [ -f "$CPATH" ]; then
      cp "$CPATH" "$INSTALL_DIR/$f"
      chmod 600 "$INSTALL_DIR/$f"
      echo "  ✅ $f ထည့်ပြီးပါပြီ"
    elif [ -n "$CPATH" ]; then
      echo "  ⚠️ file မတွေ့ပါ: $CPATH — skip"
    fi
  done

  echo ""
  echo "🧩 YouTube PO-token provider (optional — YouTube 'not a bot' block ဖြေရှင်းဖို့)"
  echo "   bgutil server run ထားရင် URL ထည့်ပါ, မရှိရင် Enter နှိပ် (နောက်မှ ပြင်လို့ရ)"
  echo "   server run ရန် (Docker, plugin/server 2.0.2+):"
  echo "     docker run --name bgutil-provider -d --init -p 127.0.0.1:4416:4416 \\"
  echo "       $POT_IMAGE"
  read -rp "  POT_PROVIDER_URL [Enter=skip]: " POT_URL
  if [ -n "$POT_URL" ]; then
    ./venv/bin/python -c "
from dotenv import set_key
set_key('.env', 'POT_PROVIDER_URL', '''$POT_URL'''.strip())
print('  ✅ POT_PROVIDER_URL သိမ်းပြီးပါပြီ')
"
  fi

  echo ""
  echo "🧩 Cobalt self-hosted (optional — YouTube bot-wall fallback အတွက် ကိုယ်ပိုင် instance)"
  echo "   run ထားရင် API URL ထည့်ပါ, မရှိရင် Enter နှိပ် (နောက်မှ ပြင်လို့ရ)"
  echo "   run ရန် (Docker):"
  echo "     docker run --name cobalt -d --restart unless-stopped -p 127.0.0.1:9000:9000 \\"
  echo "       -e API_URL=http://127.0.0.1:9000 $COBALT_IMAGE"
  read -rp "  COBALT_API_URL [Enter=skip]: " COBALT_URL
  if [ -n "$COBALT_URL" ]; then
    ./venv/bin/python -c "
from dotenv import set_key
set_key('.env', 'COBALT_API_URL', '''$COBALT_URL'''.strip())
print('  ✅ COBALT_API_URL သိမ်းပြီးပါပြီ')
"
  fi
fi

if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home "$INSTALL_DIR" --shell /usr/sbin/nologin \
    --no-create-home "$SERVICE_USER"
fi

mkdir -p "$INSTALL_DIR/.playwright"
chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"
chmod 750 "$INSTALL_DIR"
[ -f "$INSTALL_DIR/.env" ] && chmod 600 "$INSTALL_DIR/.env"
for f in cookies.txt cookies_youtube.txt cookies_instagram.txt cookies_twitter.txt cookies_tiktok.txt session_string.txt token.json client_secret.json; do
  [ -f "$INSTALL_DIR/$f" ] && chmod 600 "$INSTALL_DIR/$f"
done

echo "🌐 Playwright Chromium (service user)..."
sudo -u "$SERVICE_USER" env PLAYWRIGHT_BROWSERS_PATH="$INSTALL_DIR/.playwright" \
  "$INSTALL_DIR/venv/bin/python" -m playwright install chromium \
  || echo "⚠️ Chromium install မအောင်မြင်ပါ — bot က old watch behavior နဲ့ ဆက် run မယ်."

echo ""
echo "⚙️ systemd service သွင်းနေပါတယ်..."
cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=Telegram Media Downloader Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$INSTALL_DIR/.env
Environment=PLAYWRIGHT_BROWSERS_PATH=$INSTALL_DIR/.playwright
Environment=PATH=/usr/local/bin:/usr/bin:/bin
ExecStart=$INSTALL_DIR/venv/bin/python -u $INSTALL_DIR/bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable -q "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"
sleep 3

echo ""
if systemctl is-active -q "$SERVICE_NAME"; then
  echo "✅ Bot run နေပါပြီ! Telegram မှာ /start ပို့ပြီး စမ်းကြည့်ပါ."
else
  echo "⚠️ Service စမရပါ — log ကြည့်ပါ:"
fi
echo ""
echo "📋 Commands:"
echo "  Status : systemctl status $SERVICE_NAME"
echo "  Logs   : journalctl -u $SERVICE_NAME -f"
echo "  Restart: systemctl restart $SERVICE_NAME"
echo "  Stop   : systemctl stop $SERVICE_NAME"
echo "  Update : bash $INSTALL_DIR/update.sh"
