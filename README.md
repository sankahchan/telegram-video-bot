# 📥 Telegram Restricted Media Downloader Bot

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![VPS 24/7](https://img.shields.io/badge/VPS-24%2F7-orange)

Download restricted Telegram videos/photos/files through **your own account session** (Kurigram / MTProto) and receive them via your bot. Requires **Python 3.11+**.

သင့် Telegram account session ကနေ restricted media တွေကို download လုပ်ပြီး bot ကနေ ပြန်ပို့ပေးမယ်။

## ✨ Features

- ⚡ **Parallel download** — multi-connection chunk download (much faster on high-latency links)
- 📥 **Batch download** — up to 10 links at once / တစ်ခါတည်း 10 ခုအထိ
- 📝 Original caption preserved / မူရင်း caption အတိုင်း
- 🖼️ video / photo / video_note / document / animation / audio / voice
- 📦 `/mode` — send as streamable video or as file
- 🔗 Comment-thread links supported (`t.me/c/.../.../...`)
- 🔒 Only allowed user IDs can use the bot
- 🌐 **Web video download** — YouTube / TikTok / Facebook (video·reel·story) / Instagram (video·reel·story) / X + hundreds of sites (yt-dlp). **PDF & direct file links** supported too
- 📊 `/stats` — download stats (day / 30 days / all-time)
- 🎵 `/mp3` — extract audio from video
- 👥 `/adduser` `/deluser` `/users` `/extend` `/admin` `/quota` `/join` — multi-user (owner only)
- 📊 `/quota` — check your download quota; owner can set `/quota <id> [GB|off]`
- 👁️ `/watch` — auto-download new posts from channels (checks every 5 min)
- 📶 Live download progress %
- 🗜️ `/quality high|low` — low = compressed 720p (saves bandwidth). The bot also asks **Low/High per download** for video links (Telegram video / YouTube / direct .mp4); PDFs and other non-video files skip the prompt
- 🎛️ **`/menu`** — button UI: search / follow / toggles (mode, quality, MP3, ZIP, save, night) without typing commands; the `/` command menu is also auto-registered
- 📖 `/help <command>` — detailed usage + examples for each command (e.g. `/help quality`)
- 💾 `/save` — also save a copy to your Saved Messages
- 🌙 `/nightmode` — queue big files (>100MB) for night download (KST hour)
- 📦 `/zip` — send a batch as one ZIP archive
- ✂️ `/trim <start> <end>` — cut a video segment (e.g. `/trim 0:10 0:45`)
- 🔍 `/find <channel> <keyword>` — search media in a channel, tap number to download
- 🐦 **X/Twitter no-login cascade** — FxTwitter → VxTwitter → syndication CDN before yt-dlp (works for age-restricted tweets yt-dlp can't see); `/xtimeline @user [n]` downloads latest videos from a public profile
- 🧩 **YouTube PO-token provider** (optional) — `bgutil-ytdlp-pot-provider` **2.0.2+** server to beat YouTube "not a bot" blocks on VPS IPs (`POT_PROVIDER_URL`). Plugin and Docker image versions must match.
- 🦕 **Deno JS runtime** — required for full YouTube support with current yt-dlp (`yt-dlp[default]` ships the EJS solver scripts; Deno itself is installed by `install.sh` / `update.sh`)
- ⚡ **file_id cache** — repeat links are re-sent instantly from Telegram's servers, no re-download; `/clearcache` (owner only), entries auto-expire after 30 days
- 🍪 **Per-site cookies** — `cookies_youtube.txt` / `cookies_instagram.txt` / `cookies_twitter.txt` / `cookies_tiktok.txt` (fallback: shared `cookies.txt`); **proxy** support via `YTDLP_PROXY` (e.g. `socks5://user:pass@host:port`)
- 🛡️ **Download integrity check** — every web video is ffprobe-verified after download (truncated/corrupt files are auto-retried, never silently sent); soundless videos get a silent audio track so Telegram shows them as video instead of GIF
- 🎞️ **H.264 normalization** — Instagram/YouTube serve VP9/AV1 which iOS Telegram can't decode (frozen frame + audio). Web videos are normalized to H.264 + AAC + faststart before sending; H.264 sources are stream-copied (no re-encode)
- 🧲 **Torrents** — send a magnet link or upload a `.torrent` file; the bot fetches metadata, picks the largest video file, and downloads it via aria2c (seeding disabled, ~2GB Telegram cap)
- 📱 **iOS-friendly remux** — torrent videos are auto-converted to MP4 + AAC (video stream-copied, no quality loss) so they play with sound on iPhone — fixes silent HEVC/MKV downloads with EAC3/DTS audio
- 🔎 **`/search <text>`** — search torrents in-bot (movies / music / series / software via TPB index); tap a result to download, sorted by seeders
- 🔍 **`/tv <series name>`** — search series in-bot (TVMaze) and follow it; new episodes auto-download via EZTV (1080p preferred, every 30 min). `/follow <rss-url>` also still works (e.g. showRSS feeds)
- 🎬 **`/stream <title>`** — movie/series streaming download (v6.8.0): TMDB search → auto-resolves via VidNest / VixSrc / VidEasy / VidRock / 2Embed / VidCore / VidLink / VidSrc (needs free `TMDB_API_KEY` in `.env`); v6.8.2 adds a quality + file-size picker before download (v6.8.3: Range-accurate probing, ⚠️ flags; v6.8.4: dead providers auto-skipped)
- 🔗 **`/watchlink <watch-page url> [season episode]`** — download from free-streaming watch pages (v6.9.0): paste an andyday.sx watch link (or use the command) → resolves the page's servers (vidsrc/vidrock/vidnest/vidlink/videasy/2embed) → quality + file-size picker
- 🌐 **More video sites** (v6.8.0) — VK (vk.com) + Bluesky (bsky.app) videos via yt-dlp (v6.15.0: Bluesky links are pre-checked via the public bsky.app API — deleted posts and non-video posts fail fast with a clean bilingual error instead of yt-dlp's cryptic messages; v6.16.0: VK uses a dedicated extractor via the public embed page — yt-dlp's VK extractor is broken, no login needed)
- 📁 **More file hosts** (v6.8.0) — Dropbox / WeTransfer / send.vis.ee / Mega4Upload (joins MEGA / MediaFire / pCloud / Google Drive)
- 📁 **UploadNow** (v6.8.1) — uploadnow.io share links, anonymous download (no login needed)
- ⏹️ **`/dl` cancel** (v6.10.0) — active downloads (torrent + web + stream) with live % and a ❌ button each; cancelling a web/stream download aborts it mid-way (yt-dlp hook / HTTP chunk checks), MEGA finishes then discards
- ☁️ `/drivestatus` — Google Drive upload status / setup
- 🔄 `/setconvert [ask|always|never]` — MKV torrent convert prompt
- 🚫 `/blacklist` `/setminseeders` — follow auto-download filters
- 🧲 `/totorrent <magnet>` — magnet → `.torrent` file
- 👀 `/watchdead <magnet>` — watch a dead magnet until seeders appear
- 🔍 `/ytcheck [url]` — YouTube pipeline diagnostics (owner only)

> ⚠️ **Torrent note:** some VPS providers prohibit torrent traffic (copyright complaints can get the VPS suspended) and torrenting shares bandwidth with other services on the box. Seeding is disabled by the bot (`--seed-time=0`), but prefer legal torrents.

> 📌 Instagram/Facebook **private** content (stories etc.) needs login cookies:
> export `cookies.txt` (browser extension "Get cookies.txt") and place it next to `bot.py`.
> Per-site cookies are also supported: `cookies_youtube.txt`, `cookies_instagram.txt`, `cookies_twitter.txt`, `cookies_tiktok.txt`
> (used for that site when present, otherwise the shared `cookies.txt`).

## 🚀 Run on VPS 24/7 (one command)

On a fresh **Ubuntu 24.04+** VPS as root (Python 3.11+ required):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/sankahchan/telegram-video-bot/main/install.sh) https://github.com/sankahchan/telegram-video-bot.git
```

The script will:
1. Install Python 3.11+, git, ffmpeg, Deno, Playwright Chromium, and Python dependencies
2. Clone the repo to `/opt/tg-video-bot` (re-running keeps an existing `.env` and JSON stores)
3. Ask for `API_ID` / `API_HASH` / `BOT_TOKEN` / `SESSION_STRING` → saves to `.env`
4. Install a **systemd service** that runs as the dedicated `tg-video-bot` user → bot runs 24/7 with auto-restart

Useful commands:

```bash
systemctl status tg-video-bot      # status
journalctl -u tg-video-bot -f      # live logs
systemctl restart tg-video-bot     # restart
bash /opt/tg-video-bot/update.sh  # update from GitHub
```

## 💻 Run locally (Mac/Windows)

```bash
cp .env.example .env   # fill in your values
pip install -r requirements.txt
python -m playwright install chromium   # optional watch-page fallback
# YouTube needs Deno on PATH: https://docs.deno.com/runtime/getting_started/installation/
./start.sh             # or: python bot.py
```

Get `SESSION_STRING`:

```bash
python generate_session.py   # login with your phone number + Telegram code
```

Get `API_ID` / `API_HASH`: https://my.telegram.org → API development tools
Get `BOT_TOKEN`: [@BotFather](https://t.me/BotFather) → /newbot

## ⚙️ Configuration (`.env`)

| Variable | Description |
|---|---|
| `API_ID` / `API_HASH` | From my.telegram.org |
| `BOT_TOKEN` | From @BotFather |
| `SESSION_STRING` | Your user session (via `generate_session.py`) |
| `ALLOWED_USER_IDS` | Comma-separated Telegram user IDs allowed to use the bot |
| `DOWNLOAD_WORKERS` | Parallel download connections (default 8) |
| `NIGHT_MIN_MB` | Night-queue threshold in MB (default 100) |
| `POT_PROVIDER_URL` | YouTube PO-token provider server (optional, default `http://127.0.0.1:4416`) |
| `YTDLP_PROXY` | Proxy for yt-dlp downloads (optional, e.g. `socks5://user:pass@host:port`) |
| `TMDB_API_KEY` | Free TMDB key for `/stream` movie/series search |
| `COBALT_API_URL` / `COBALT_API_KEY` | Self-hosted cobalt API for the YouTube fallback chain (optional) |

### YouTube fallback chain: Cobalt → Piped → Invidious (v6.3.0, automatic)

When yt-dlp is blocked by YouTube's bot-check on datacenter IPs, the bot
automatically tries third-party frontends running on non-flagged IPs:

1. **Cobalt** — only if `COBALT_API_URL` is set (self-hosted instance):
   ```bash
   docker run -d --name cobalt --restart unless-stopped -p 127.0.0.1:9000:9000 -e API_URL=http://127.0.0.1:9000 ghcr.io/imputnet/cobalt
   ```
   then `COBALT_API_URL=http://127.0.0.1:9000/` (and `COBALT_API_KEY=` if your
   instance needs one).
2. **Piped** — public API instances, auto-discovered (no setup).
3. **Invidious** — public API instances, auto-discovered (no setup).

The resolved file is verified and normalized (H.264) exactly like a normal
download. This is how big public downloader bots stay working — no proxy
needed, though success isn't 100% guaranteed as public instances fluctuate.

### YouTube PO-token provider (optional)

YouTube often blocks VPS IPs ("confirm you're not a bot"). A local
[bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)
server can generate PO tokens that lift the block. Bind it to **localhost only**
— it has no auth:

```bash
docker run --name bgutil-provider -d --init \
  -p 127.0.0.1:4416:4416 \
  brainicism/bgutil-ytdlp-pot-provider:2.0.2
```

Use plugin **and** server **2.0.2 or newer** (2.0.0 fixed the RCE in GHSA-qpv9-8xfj-xx9m; 2.0.2 patches remaining CVEs). Keep the published port on `127.0.0.1` — the server has no auth.

The bot auto-detects the server at `POT_PROVIDER_URL` (default `http://127.0.0.1:4416`);
if it's not running, the bot silently falls back to the normal flow.
If YouTube still blocks after this, a residential proxy (`YTDLP_PROXY`) is the
durable fallback — typically a paid service (~$3–10/month). Neither option
guarantees success; YouTube may still block aggressively-flagged IPs.

## 🚀 Speed tips

- **Parallel download** is built in (8 connections by default, adjustable via `DOWNLOAD_WORKERS`).
  It helps most when the network latency to Telegram's servers is high.
- **VPS location matters most**: Telegram's data centers are in Europe —
  a VPS in the EU (e.g. Hetzner Germany) downloads noticeably faster than one in Asia.

## 🔐 Security

- **Never commit `.env` or `session_string.txt`** — they are in `.gitignore`.
- If your bot token was ever exposed, regenerate it via @BotFather → /revoke.
- If your session string was exposed, terminate it via Telegram → Settings → Devices.

## 📁 Files

| File | Purpose |
|---|---|
| `bot.py` | Main bot |
| `web_download.py` | yt-dlp web downloads, PO-token, proxy, per-site cookies |
| `fast_download.py` | Parallel Telegram media download |
| `filehost.py` | MEGA / MediaFire / pCloud / Dropbox / WeTransfer / Send / Mega4Upload / UploadNow |
| `media_tools.py` | ffmpeg helpers (mp3, trim, compress, iOS remux) |
| `store.py` | JSON stores (stats, users, watchlist, queue, settings, bookmarks) |
| `filecache.py` | URL → Telegram file_id cache |
| `follow.py` | Series RSS / EZTV auto-follow |
| `torrent_download.py` / `torrent_health.py` | Magnet / `.torrent` download via aria2c |
| `x_media.py` / `tiktok_media.py` / `vk_media.py` | Site-specific no-login extractors |
| `embed.py` / `embed_providers.py` / `watch.py` / `watch_browser.py` | `/stream` and `/watchlink` resolvers |
| `yt_fallback.py` | YouTube Cobalt → Piped → Invidious fallback |
| `gdrive.py` / `gdrive_auth.py` | Google Drive upload for files over the Telegram cap |
| `sendshare.py` | send.vis.ee downloads |
| `subs.py` | Subtitle search/download |
| `deadwatch.py` | Dead-magnet watchlist |
| `generate_session.py` | Create user session string |
| `install.sh` | VPS one-command installer |
| `update.sh` | Update bot from GitHub on VPS |
| `start.sh` | Local run script |
| `requirements.txt` | Python dependencies |
| `.env.example` | Environment variable template |
