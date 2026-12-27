"""Universal web video downloader (yt-dlp).

Supports: YouTube, TikTok, Facebook (video/reel/story),
Instagram (video/reel/story), X/Twitter, + hundreds of other sites.

Private/login-walled content: put browser cookies in cookies.txt
(next to this file) — export with a "Get cookies.txt" browser extension.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import time

import httpx

from x_media import XMediaError, extract_x_media, is_x_url
from tiktok_media import TikTokMediaError, extract_tiktok_media, is_tiktok_url
from vk_media import VkMediaError, extract_vk_media, is_vk_url
from yt_fallback import youtube_fallback_url, FallbackError as _YTFallbackError

DATA_DIR = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(DATA_DIR, "cookies.txt")

# --- v5.4.0: per-site cookie files + proxy + PO-token provider ---------------
# cookies_<site>.txt ရှိရင် အဲဒါကို သုံးမယ်, မရှိရင် cookies.txt (backward compat)
SITE_COOKIES = (
    (("youtube.com", "youtu.be"), "cookies_youtube.txt"),
    (("instagram.com",), "cookies_instagram.txt"),
    (("x.com", "twitter.com"), "cookies_twitter.txt"),
    (("tiktok.com",), "cookies_tiktok.txt"),
)

# YouTube PO-token provider (bgutil-ytdlp-pot-provider) — VPS IP "not a bot"
# block ကို ဖြေရှင်းဖို့. server မရှိရင် တိတ်တဆိတ် ကျော်မယ်.
POT_PROVIDER_URL = os.environ.get("POT_PROVIDER_URL",
                                  "http://127.0.0.1:4416").strip()
# Paid residential proxy (durable YouTube fallback) — ဥပမာ:
# YTDLP_PROXY=socks5://user:pass@host:port
YTDLP_PROXY = os.environ.get("YTDLP_PROXY", "").strip()


def _cookie_for(url: str) -> str | None:
    lu = (url or "").lower()
    for hosts, fname in SITE_COOKIES:
        if any(h in lu for h in hosts):
            p = os.path.join(DATA_DIR, fname)
            return p if os.path.exists(p) else (
                COOKIE_FILE if os.path.exists(COOKIE_FILE) else None)
    return COOKIE_FILE if os.path.exists(COOKIE_FILE) else None


def _is_youtube(url: str) -> bool:
    lu = (url or "").lower()
    return "youtube.com" in lu or "youtu.be" in lu


class WebDownloadCancelled(Exception):
    """Raised when the user cancels an in-progress web download
    (/dl -> ❌). Not an error — callers report it as a clean cancel."""
    CANCEL_MSG = ("❌ ရပ်လိုက်ပါပြီ.\n\n❌ Download cancelled.")


_pot_ok = None            # last reachability result
_pot_checked_at = 0.0     # monotonic() when last probed
_POT_RECHECK_S = 60.0     # re-probe at most once a minute


def pot_status() -> bool:
    """Public wrapper: PO-token provider server reachable? (re-checked every minute)."""
    return _pot_available()


def pot_server_hint() -> str:
    """Bilingual hint to run the PO-token server ('' when it's reachable).

    Storyboard-only / empty YouTube format lists are the signature of a
    missing PO token — every YouTube error branch with that signature
    should append this hint.
    """
    try:
        if pot_status():
            return ""
    except Exception:
        pass
    return (
        "\n\n💡 PO-token server မရှိသေးပါ — YouTube က video stream တွေ "
        "ထုတ်မပေးတာ ဒီနည်းနဲ့ free ဖြေရှင်းလို့ရပါတယ်. VPS မှာ run ပါ:\n"
        "  docker run -d --restart unless-stopped \\\n"
        "    --name pot-provider -p 127.0.0.1:4416:4416 \\\n"
        "    brainicism/bgutil-ytdlp-pot-provider:2.0.2\n"
        "ပြီးရင်: sudo systemctl restart tg-video-bot\n"
        "ပြီးရင် link ပြန်ပို့ပါ — /ytcheck နဲ့ server တက်မတက် စစ်လို့ရပါတယ်.\n\n"
        "The free PO-token server isn't running on the VPS — that's why "
        "YouTube withholds the video streams. Run the Docker command above "
        "on the VPS, restart the bot, then resend the link."
    )


def storyboard_only(err_text: str) -> bool:
    """Does the error's format diagnosis show the PO-token signature?

    YouTube served the page (public video) but withheld every playable
    stream — only storyboards (sb0..sb3, mhtml) or nothing came back.
    err_text is the full exception string, which embeds the "||" diagnosis.
    """
    diag = err_text.split("||", 1)[1] if "||" in err_text else err_text
    low = diag.lower()
    if "formats=0" in low:
        return True
    m = re.search(r"sample=\[([^\]]*)\]", diag)
    if not m:
        return False
    ids = [p.split(":")[0].strip().lower()
           for p in m.group(1).split(",") if p.strip()]
    return bool(ids) and all(i.startswith("sb") for i in ids)


def yt_pipeline_status() -> dict:
    """VPS-side YouTube pipeline state for /ytcheck. No downloads."""
    st: dict = {}
    try:
        import yt_dlp
        st["ytdlp"] = yt_dlp.version.__version__
    except Exception as e:
        st["ytdlp"] = f"missing ({e})"
    try:
        import importlib.metadata as md
        st["pot_plugin"] = md.version("bgutil-ytdlp-pot-provider")
    except Exception:
        st["pot_plugin"] = None
    try:
        st["pot_server"] = bool(pot_status())
    except Exception:
        st["pot_server"] = False
    st["pot_url"] = POT_PROVIDER_URL
    ck = _cookie_for("https://www.youtube.com/watch?v=probe")
    if ck and os.path.exists(ck):
        age_d = (time.time() - os.path.getmtime(ck)) / 86400
        st["cookies"] = f"{os.path.basename(ck)} ({age_d:.0f} days old)"
    else:
        st["cookies"] = None
    return st


def _pot_available() -> bool:
    """PO-token provider server reachable? Re-probed at most once a minute.

    A permanent cache was a bug: if the container was still booting when the
    bot started, PO-token stayed disabled for the whole process lifetime.
    """
    global _pot_ok, _pot_checked_at
    now = time.monotonic()
    if _pot_ok is not None and now - _pot_checked_at < _POT_RECHECK_S:
        return _pot_ok
    _pot_ok, _pot_checked_at = False, now
    if POT_PROVIDER_URL:
        try:
            import socket
            import urllib.parse
            u = urllib.parse.urlparse(POT_PROVIDER_URL)
            with socket.create_connection(
                    (u.hostname or "127.0.0.1", u.port or 80), timeout=2):
                _pot_ok = True
                print(f"✅ PO-token provider ရှိပါတယ် ({POT_PROVIDER_URL})")
        except Exception as e:
            print(f"ℹ️ PO-token provider မရှိပါ ({POT_PROVIDER_URL}): {e}")
    return _pot_ok

# http(s) links that are NOT t.me
WEB_URL_RE = re.compile(r"https?://[^\s<>\"]+")

# Sites we explicitly advertise (yt-dlp handles many more generically)
KNOWN_HOSTS = (
    "youtube.com", "youtu.be",
    "tiktok.com",
    "facebook.com", "fb.watch",
    "instagram.com",
    "x.com", "twitter.com",
)


def extract_web_urls(text: str):
    """Return web URLs from text (skip t.me links)."""
    urls = []
    for m in WEB_URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(").,;!?'\"")
        if "t.me" in u:
            continue
        if u not in urls:
            urls.append(u)
    return urls


def is_known_video_site(url: str) -> bool:
    return any(h in url for h in KNOWN_HOSTS)


# Direct file links (PDF, archives, docs...) — yt-dlp can't handle these
DIRECT_FILE_RE = re.compile(
    r"\.(pdf|zip|rar|7z|epub|mobi|azw3|doc|docx|xls|xlsx|ppt|pptx|txt|csv|mp3|mp4|mkv|avi|mov|webm|jpg|jpeg|png|gif)(\?|#|$)",
    re.IGNORECASE,
)


def looks_like_direct_file(url: str) -> bool:
    return bool(DIRECT_FILE_RE.search(url))


_DIRECT_VIDEO = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".ts")
_DIRECT_AUDIO = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac")
_DIRECT_PHOTO = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def direct_file_kind(url: str) -> str:
    """video | audio | photo | doc — for sending direct files correctly."""
    path = url.lower().split("?")[0].split("#")[0]
    if path.endswith(_DIRECT_VIDEO):
        return "video"
    if path.endswith(_DIRECT_AUDIO):
        return "audio"
    if path.endswith(_DIRECT_PHOTO):
        return "photo"
    return "doc"


# Telegram (MTProto) can send up to 2GB; torrents already allow ~1.9GB total.
# Direct HTTP downloads (X/Twitter, TikTok, direct links) use the same cap.
DIRECT_MAX_MB = 1900


def _enforce_download_cap(path: str, max_mb: int = DIRECT_MAX_MB) -> None:
    """Reject (and delete) a finished download that exceeds the Telegram cap."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size > max_mb * 1048576:
        try:
            os.remove(path)
        except OSError:
            pass
        raise RuntimeError(
            f"File ကြီးလွန်းပါတယ် ({size / 1048576:.0f}MB > {max_mb}MB) — "
            f"Telegram က 2GB ထိပဲ ပို့လို့ရပါတယ်.\n\n"
            f"File too large ({size / 1048576:.0f}MB > {max_mb}MB) — "
            f"Telegram caps at 2GB.")


async def download_direct_file(url: str, tmpdir: str, max_mb: int = DIRECT_MAX_MB,
                               progress_cb=None, loop=None, tag: str = "📥",
                               cancel_event=None):
    """Plain HTTP download for direct file links (PDF etc.). Returns (path, filename).

    Retries up to 3 times; verifies size against Content-Length when known —
    a truncated file is never returned silently.
    cancel_event: threading.Event — when set, aborts with WebDownloadCancelled.
    """
    import time
    import urllib.parse
    import urllib.request

    def _cancelled():
        return cancel_event is not None and cancel_event.is_set()

    def _run():
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        last = [0.0, -1]
        with urllib.request.urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            if total and total > max_mb * 1048576:
                raise RuntimeError(f"File ကြီးလွန်းပါတယ် ({total/1048576:.0f}MB > {max_mb}MB)")
            ct = resp.headers.get("Content-Type", "")
            if "text/html" in ct.lower():
                # e.g. yt-dlp "Unsupported URL" fallback landing on a video
                # watch page — never send the page HTML as file.bin
                raise RuntimeError(
                    "webpage (HTML) သာ ရရှိပါတယ် — video file မဟုတ်ပါ. "
                    "link က login-walled / extractor မသိတဲ့ ပုံစံဖြစ်နိုင်ပါတယ်.")
            # filename from URL or Content-Disposition
            name = os.path.basename(urllib.parse.urlparse(url).path) or "file"
            cd = resp.headers.get("Content-Disposition", "")
            m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
            if m:
                name = urllib.parse.unquote(m.group(1))
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "file"
            if "." not in name:
                ct = (resp.headers.get("Content-Type", "") or "").lower()
                if "pdf" in ct:
                    name += ".pdf"
                elif "video/mp4" in ct or ct.startswith("video/"):
                    name += ".mp4"
                elif "audio/mpeg" in ct or "audio/mp3" in ct:
                    name += ".mp3"
                elif ct.startswith("audio/"):
                    name += ".m4a"
                else:
                    name += ".bin"
            path = os.path.join(tmpdir, name)
            done = 0
            with open(path, "wb") as f:
                while True:
                    if _cancelled():
                        raise WebDownloadCancelled(
                            WebDownloadCancelled.CANCEL_MSG)
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if done > max_mb * 1048576:
                        raise RuntimeError(f"File ကြီးလွန်းပါတယ် (>{max_mb}MB)")
                    if progress_cb and loop and total:
                        pct = int(done / total * 100)
                        now = time.time()
                        if pct != last[1] and now - last[0] >= 3:
                            last[0], last[1] = now, pct
                            fut = progress_cb(tag, pct)
                            asyncio.run_coroutine_threadsafe(fut, loop)
            if total and done != total:
                raise RuntimeError(f"incomplete download ({done}/{total} bytes)")
            return path, name

    last_err = None
    for attempt in range(3):
        if _cancelled():
            raise WebDownloadCancelled(WebDownloadCancelled.CANCEL_MSG)
        try:
            return await asyncio.to_thread(_run)
        except WebDownloadCancelled:
            raise  # never retry a user cancel
        except Exception as e:
            if "webpage (HTML)" in str(e) or "ကြီးလွန်းပါတယ်" in str(e):
                raise  # deterministic — retrying changes nothing
            last_err = str(e)
            print(f"⚠️ direct download failed ({type(e).__name__}: {last_err}) — retrying ({attempt + 1}/3)")
            await asyncio.sleep(2 * (attempt + 1))
    raise RuntimeError(f"download မအောင်မြင်ပါ (3 ကြိမ် စမ်းပြီးပြီ): {last_err}")


def _base_opts(outtmpl: str, fmt: str, player_clients=None, url=""):
    opts = {
        "format": fmt,
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
        "socket_timeout": 30,
        "retries": 3,
        "noplaylist": True,
    }
    ck = _cookie_for(url)
    if ck:
        opts["cookiefile"] = ck
    # v6.4.3: paid proxy is YouTube-only — other sites download direct
    # so proxy GB is not burned on TikTok/IG/X.
    if YTDLP_PROXY and _is_youtube(url):
        opts["proxy"] = YTDLP_PROXY
    # NOTE: yt-dlp stops at the FIRST client that extracts without error,
    # even if it returns zero formats — so clients are retried one-by-one
    # in download_web(), not as a combined list here.
    ea = {}
    yt_ea = {}
    if player_clients:
        yt_ea["player_client"] = player_clients
    # v6.4.2: skip YouTube webpage/config fetches — these extra requests
    # contribute to bot-check triggering (idea from cccaaannn's downloader).
    if _is_youtube(url):
        yt_ea["player_skip"] = ["webpage", "configs"]
    if yt_ea:
        ea["youtube"] = yt_ea
    # YouTube PO-token provider (bgutil) — official extractor arg form:
    #   youtubepot-bgutilhttp:base_url=<url>
    if _is_youtube(url) and _pot_available():
        ea["youtubepot-bgutilhttp"] = {"base_url": POT_PROVIDER_URL}
    if ea:
        opts["extractor_args"] = ea
    return opts


def cookie_file_for(url: str) -> str | None:
    """Public helper (tests/docs): which cookie file applies to this URL."""
    return _cookie_for(url)


def pot_extractor_args(url: str) -> dict:
    """Public helper (tests): PO-token extractor_args for a YouTube URL."""
    if _is_youtube(url) and POT_PROVIDER_URL and _pot_available():
        return {"youtubepot-bgutilhttp": {"base_url": POT_PROVIDER_URL}}
    return {}


def _hook(progress_cb, loop, tag, cancel_event=None):
    """yt-dlp progress hook -> throttled Telegram status updates.
    Raises WebDownloadCancelled (aborts the yt-dlp download) when
    cancel_event is set."""
    import time
    last = [0.0, -1]  # [last_time, last_pct]

    def hook(d):
        if cancel_event is not None and cancel_event.is_set():
            raise WebDownloadCancelled(WebDownloadCancelled.CANCEL_MSG)
        if d.get("status") != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes", 0)
        pct = int(done / total * 100) if total else -1
        now = time.time()
        if pct != last[1] and (now - last[0] >= 3 or pct == 100):
            last[0], last[1] = now, pct
            if progress_cb and pct >= 0:
                fut = progress_cb(tag, pct)
                asyncio.run_coroutine_threadsafe(fut, loop)

    return hook


def web_info(url: str) -> dict:
    """No-download probe -> {title, duration, uploader, site, formats}.

    formats: [{ext, height, mb|None}] top-4 by resolution, deduped.
    Raises on failure.
    """
    from yt_dlp import YoutubeDL
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
    ck = _cookie_for(url)
    if ck:
        opts["cookiefile"] = ck
    # v6.4.3: paid proxy is YouTube-only (see _base_opts).
    if YTDLP_PROXY and _is_youtube(url):
        opts["proxy"] = YTDLP_PROXY
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("info ရမရပါ")
    best = {}
    for f in info.get("formats") or []:
        if (f.get("vcodec") or "none") == "none":
            continue
        h = f.get("height") or 0
        sz = f.get("filesize") or f.get("filesize_approx")
        cur = best.get(h)
        if cur is None or (sz or 0) > (cur.get("_sz") or 0):
            best[h] = {"ext": f.get("ext") or "?",
                       "height": h,
                       "mb": round(sz / 1048576, 1) if sz else None,
                       "_sz": sz or 0}
    fmts = sorted(best.values(), key=lambda x: -x["height"])[:4]
    for x in fmts:
        x.pop("_sz", None)
    return {"title": info.get("title") or "?",
            "duration": info.get("duration"),
            "uploader": info.get("uploader") or info.get("channel"),
            "site": info.get("extractor_key") or "?",
            "formats": fmts}


async def probe_size(url: str):
    """Return approx file size in MB (None if unknown). No download."""
    # v6.5.0: file hosts (MEGA/MediaFire/pCloud) have no yt-dlp probe —
    # size unknown without downloading, so night-queue them (None).
    from filehost import detect_filehost as _detect_fh
    if _detect_fh(url):
        return None

    def _run():
        from yt_dlp import YoutubeDL
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
        ck = _cookie_for(url)
        if ck:
            opts["cookiefile"] = ck
        # v6.4.3: paid proxy is YouTube-only (see _base_opts).
        if YTDLP_PROXY and _is_youtube(url):
            opts["proxy"] = YTDLP_PROXY
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None
            size = info.get("filesize") or info.get("filesize_approx")
            if not size and info.get("formats"):
                # best guess from largest format
                sizes = [f.get("filesize") or f.get("filesize_approx") or 0
                         for f in info["formats"]]
                size = max(sizes) if sizes else 0
            return round(size / 1048576, 1) if size else None
    try:
        return await asyncio.to_thread(_run)
    except Exception:
        return None


# YouTube errors worth retrying with the next client/format — often transient
# or client-specific (flagged IP, missing PO token, rate limit...)
_RETRYABLE_YT = (
    "Requested format is not available",
    "The page needs to be reloaded",
    "try again later",
    "HTTP Error 429",
)

# YouTube bot-wall markers — no point retrying other yt-dlp clients, go
# straight to the Cobalt -> Piped -> Invidious fallback chain.
_BOTWALL_MARKERS = (
    "sign in to confirm you're not a bot",
    "confirm you're not a bot",
)


def _norm_quotes(s: str) -> str:
    """v6.3.4: YouTube's bot-wall message uses a Unicode curly apostrophe
    (you’re, U+2019), not ASCII '. Normalize before matching markers."""
    return (s.lower()
            .replace("\u2018", "'").replace("\u2019", "'").replace("\u02bc", "'")
            .replace("\u201c", '"').replace("\u201d", '"'))


def _is_botwall_error(e: Exception) -> bool:
    s = _norm_quotes(str(e))
    return any(m in s for m in _BOTWALL_MARKERS)


def _retryable_yt_error(e: Exception) -> bool:
    s = _norm_quotes(str(e))
    return any(k.lower() in s for k in _RETRYABLE_YT)


async def _resolve_url(url: str) -> str:
    """Follow HTTP redirects to the canonical URL.

    e.g. facebook.com/share/v/<token>/ -> facebook.com/reel/<id>,
    which yt-dlp's site extractors can actually match.
    Sends cookies.txt cookies (same session yt-dlp uses) so private/
    friends-only links can resolve when the user is logged in.
    """
    if "/share/" not in url:
        return url

    def _run():
        import http.cookiejar
        import urllib.request
        try:
            cj = http.cookiejar.MozillaCookieJar()
            if os.path.exists(COOKIE_FILE):
                try:
                    cj.load(COOKIE_FILE, ignore_discard=True, ignore_expires=True)
                except Exception:
                    pass
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(cj))
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            # urlopen follows redirects; geturl() is the final URL.
            # Body is never read — we only want the resolved address.
            with opener.open(req, timeout=20) as resp:
                return resp.geturl()
        except Exception as e:
            print(f"⚠️ redirect resolve failed ({e}) — original URL သုံးမယ်")
            return url
    try:
        return await asyncio.to_thread(_run)
    except Exception:
        return url


async def _diagnose_formats(url: str) -> str:
    """Probe video info (no download) to explain an empty format list."""
    def _run():
        from yt_dlp import YoutubeDL
        # ignore_no_formats_error: get the info dict even with zero formats
        opts = _base_opts("/tmp/yt_diag", "b", url=url)
        opts.update({"skip_download": True, "ignore_no_formats_error": True})
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False) or {}
        except Exception as e:
            return f"info probe failed: {type(e).__name__}: {str(e)[:300]}"
        fmts = info.get("formats") or []
        bits = [f"formats={len(fmts)}"]
        # environment context — explains WHY streams may be missing
        # (storyboard-only + pot=down is the missing-PO-token signature)
        try:
            bits.append(f"pot={'ok' if _pot_available() else 'down'}")
        except Exception:
            bits.append("pot=unknown")
        ck = _cookie_for(url)
        bits.append(f"cookies={(os.path.basename(ck) if ck else 'none')}")
        try:
            import yt_dlp
            bits.append(f"ytdlp={yt_dlp.version.__version__}")
        except Exception:
            pass
        if info.get("age_limit"):
            bits.append(f"age_limit={info['age_limit']}")
        if info.get("availability"):
            bits.append(f"availability={info['availability']}")
        if info.get("live_status"):
            bits.append(f"live={info['live_status']}")
        if fmts:
            sample = [f"{f.get('format_id')}:{f.get('ext')}:"
                      f"{'url' if f.get('url') else 'nourl'}"
                      for f in fmts[:6]]
            bits.append("sample=[" + ",".join(sample) + "]")
        return "YouTube returned " + ", ".join(bits)
    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        return f"diagnosis failed: {e}"


def _pick_x_video(items: list) -> dict:
    """First video item from cascade results (photos fall through to yt-dlp)."""
    videos = [i for i in items if i.get("kind") == "video"]
    if not videos:
        raise XMediaError("no_media", "video မတွေ့ပါ (photo ပဲ ရှိ)")
    return videos[0]


class _CorruptDownload(Exception):
    """verify_web_video() failed — the file downloaded but is corrupt
    (truncated video track / no video stream). Retryable."""


def verify_web_video(path: str) -> tuple:
    """ffprobe sanity check for a downloaded web video.

    Catches the "silent corruption" class: yt-dlp exits 0 but the file's
    video track is truncated (frozen frame + working audio) or missing.
    Returns (ok, reason). Skips (ok=True) when ffprobe is unavailable —
    never block a download on the checker itself.
    """
    if not shutil.which("ffprobe"):
        return True, "no ffprobe — skipped"
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries",
             "stream=codec_type,width,height,avg_frame_rate,duration,nb_frames",
             "-show_entries", "format=duration",
             "-of", "json", path],
            capture_output=True, text=True, timeout=60)
        info = json.loads(proc.stdout or "{}")
        vids = [s for s in (info.get("streams") or [])
                if s.get("codec_type") == "video"]
        if not vids:
            return False, "no video stream"
        v = vids[0]
        if int(v.get("width") or 0) <= 0 or int(v.get("height") or 0) <= 0:
            return False, "video stream has no dimensions"
        try:
            vdur = float(v.get("duration") or 0)
        except (TypeError, ValueError):
            vdur = 0
        try:
            cdur = float((info.get("format") or {}).get("duration") or 0)
        except (TypeError, ValueError):
            cdur = 0
        if cdur > 1 and vdur > 0 and vdur < cdur * 0.9:
            return False, (f"video track truncated "
                           f"({vdur:.1f}s of {cdur:.1f}s)")
        if cdur > 1 and vdur <= 0:
            try:
                nfs = sum(int(s.get("nb_frames") or 0) for s in vids)
            except (TypeError, ValueError):
                nfs = 0
            if nfs <= 1:
                return False, "video has no decodable frames"
        # v6.13.0: a container with (near-)zero duration but a non-trivial
        # file size is not a video — e.g. HLS hosts that serve placeholder
        # images instead of segments produce a 0:00 "mp4" that slipped
        # through as ok. Reject it so it never gets delivered.
        if cdur <= 1:
            try:
                fsize = os.path.getsize(path)
            except OSError:
                fsize = 0
            if fsize > 102400:
                return False, (f"no playable duration "
                               f"({cdur:.1f}s, {fsize // 1024}KB)")
        return True, "ok"
    except Exception as e:
        # checker itself failed — don't punish the download
        return True, f"probe error ({e}) — skipped"


def normalize_web_video(path: str) -> str:
    """Normalize a downloaded web video to H.264 + AAC (faststart).

    Instagram/YouTube serve VP9/AV1, which iOS Telegram cannot decode —
    the video freezes on the first frame while the audio keeps playing.
    H.264 + AAC plays everywhere. Sources already H.264 are stream-copied
    (fast); only other codecs pay for a transcode. Soundless videos get a
    silent AAC track (Telegram renders soundless videos with a GIF badge).
    Returns path (replaced in place when changed; original kept on any
    failure).
    """
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return path
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries", "stream=codec_type,codec_name",
             "-of", "json", path],
            capture_output=True, text=True, timeout=60)
        info = json.loads(proc.stdout or "{}")
        vcodec = acodec = None
        for s in info.get("streams") or []:
            if s.get("codec_type") == "video" and vcodec is None:
                vcodec = (s.get("codec_name") or "").lower()
            elif s.get("codec_type") == "audio" and acodec is None:
                acodec = (s.get("codec_name") or "").lower()
        if not vcodec:
            return path
        has_audio = acodec is not None
        if vcodec == "h264" and (acodec == "aac" or not has_audio):
            if has_audio:
                return path  # already universal
            inputs = ["-i", path, "-f", "lavfi",
                      "-i", "anullsrc=r=44100:cl=stereo"]
            args = ["-shortest", "-c:v", "copy", "-c:a", "aac"]
            note = "silent AAC muxed (GIF-badge fix)"
        else:
            inputs = ["-i", path]
            args = ["-c:v", "libx264", "-crf", "23", "-preset", "veryfast",
                    "-pix_fmt", "yuv420p"]
            if has_audio:
                args += ["-c:a", "aac"]
            else:
                inputs += ["-f", "lavfi",
                           "-i", "anullsrc=r=44100:cl=stereo"]
                args += ["-shortest", "-c:a", "aac"]
            note = f"{vcodec} -> H.264 (iOS playback fix)"
        out = path + ".norm.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", *inputs, *args,
             "-movflags", "+faststart", out],
            capture_output=True, timeout=1800, check=True)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            os.replace(out, path)
            print(f"🎞️ {note}")
        return path
    except Exception as e:
        print(f"⚠️ video normalize failed: {e}")
        return path


class _NextCandidate(Exception):
    """Internal: current candidate URL failed, try the next one."""


def _is_unsupported_url(e: Exception) -> bool:
    return "Unsupported URL" in str(e) or "Unsupported" in type(e).__name__


# --- v6.11.1: deep embed resolution --------------------------------------
# Video-blog pages iframe the real host; the embed page often carries the
# .m3u8/.mp4 URL in plain HTML (e.g. turbovidhls). Resolving one level deep
# and handing yt-dlp the direct media URL is far faster and more reliable
# than generic page analysis. ?tape=N servers that are JS-walled are skipped
# in favor of sibling tapes that expose direct media.
_AD_HOSTS = (
    "tsyndicate.com", "magsrv.com", "doubleclick.net",
    "googlesyndication.com", "googleadservices.com", "adnxs.com",
    "criteo.", "taboola.com", "outbrain.com", "popads", "popcash",
    "adcash",
)
_EMBED_FETCH_TIMEOUT = 15


def _page_iframes(html: str) -> "list[str]":
    """All absolute iframe/embed/video srcs, minus ad servers."""
    found: "list[str]" = []
    for m in re.finditer(
            r'<(?:iframe|embed|video)[^>]+src=["\']([^"\']+)["\']',
            html, re.IGNORECASE):
        src = m.group(1).strip()
        if src.startswith("//"):
            src = "https:" + src
        if not src.startswith("http"):
            continue
        host = src.split("/", 3)[2].lower()
        if any(a in host for a in _AD_HOSTS):
            continue
        if src not in found:
            found.append(src)
    return found


def _direct_media_urls(html: str) -> "list[str]":
    """Scrape direct .m3u8/.mp4 URLs from HTML (handles \\/ escapes)."""
    clean = html.replace("\\/", "/")
    found: "list[str]" = []
    for pat in (r'(https?://[^\s"\']+?\.m3u8(?:[^\s"\']*))',
                r'(https?://[^\s"\']+?\.mp4(?:[^\s"\']*))'):
        for m in re.finditer(pat, clean, re.IGNORECASE):
            u = m.group(1)
            if u not in found:
                found.append(u)
    return found


async def _fetch_html(url: str,
                      timeout: int = _EMBED_FETCH_TIMEOUT) -> str:
    async with httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; "
                                   "Win64; x64) Chrome/126.0"},
            timeout=timeout, follow_redirects=True) as c:
        r = await c.get(url)
        if "html" not in r.headers.get("content-type", ""):
            return ""
        return r.text


def _hls_first_segment_ok(m3u8_url: str) -> bool:
    """Blocking: does this HLS playlist actually serve video segments?

    Some hosts (e.g. Drive-backed HLS like turbovid's) serve placeholder
    images / 429 HTML to datacenter IPs instead of video data. A full
    yt-dlp run then "succeeds" but produces an unplayable 0:00 file.
    Probe: fetch playlist (one master->variant hop), Range-GET the first
    bytes of the first media segment, require video magic bytes.
    Runs in a thread via asyncio.to_thread.
    """
    from urllib.parse import urljoin
    try:
        h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "Chrome/126.0"}
        with httpx.Client(headers=h, timeout=15, follow_redirects=True,
                          trust_env=False) as c:
            r = c.get(m3u8_url)
            if r.status_code != 200 or not r.text.strip():
                return False
            txt = r.text
            if "#EXT-X-STREAM-INF" in txt:  # master -> first variant
                var = next((ln.strip() for ln in txt.splitlines()
                            if ln.strip() and not ln.strip().startswith("#")),
                           None)
                if not var:
                    return False
                r = c.get(urljoin(m3u8_url, var))
                if r.status_code != 200:
                    return False
                txt = r.text
            seg = next((ln.strip() for ln in txt.splitlines()
                        if ln.strip() and not ln.strip().startswith("#")),
                       None)
            if not seg:
                return False
            seg_url = urljoin(str(r.url), seg)
            h2 = dict(h)
            h2["Range"] = "bytes=0-2047"
            with c.stream("GET", seg_url, headers=h2) as rs:
                if rs.status_code in (403, 429):
                    return False
                ct = (rs.headers.get("content-type") or "").lower()
                if ct.startswith("image/") or "text/html" in ct:
                    return False
                head = b""
                try:
                    for chunk in rs.iter_bytes(2048):
                        head += chunk
                        break
                except Exception:
                    pass
                if not head:
                    return False
                if head[:1] == b"\x47":  # MPEG-TS sync byte
                    return True
                if b"ftyp" in head[:32]:  # fragmented MP4 init
                    return True
                if ct.startswith("video/"):
                    return True
                return False
    except Exception:
        return False


async def _resolve_embeds(url: str) -> "tuple[list[str], list[str]]":
    """Return (direct media urls, embed page urls). Never raises."""
    try:
        if looks_like_direct_file(url):
            return [], []
        html = await _fetch_html(url)
        if not html:
            return [], []
        media: "list[str]" = []
        embeds: "list[str]" = []
        for iframe in _page_iframes(html):
            try:
                ehtml = await _fetch_html(iframe)
            except Exception:
                continue
            for mu in _direct_media_urls(ehtml):
                if mu not in media:
                    media.append(mu)
            if iframe not in embeds:
                embeds.append(iframe)
        # the page itself may carry the media URL directly
        for mu in _direct_media_urls(html):
            if mu not in media:
                media.append(mu)
        return media, embeds
    except Exception as e:
        print(f"⚠️ embed resolve failed ({e}) — generic extraction ဆက်မယ်")
        return [], []


def _tape_variants(url: str) -> "list[str]":
    """This WP video theme lists servers as ?tape=1/2/3 — the pasted tape may
    be JS-walled, so also try its siblings (pasted one first)."""
    m = re.search(r"([?&]tape=)\d+", url)
    if not m:
        return [url]
    out = [url]
    for n in ("1", "2", "3"):
        v = url[:m.start()] + m.group(1) + n + url[m.end():]
        if v not in out:
            out.append(v)
    return out


# --- Bluesky (v6.15.0) -------------------------------------------------------
# yt-dlp ships a native Bluesky extractor (no login/proxy needed) and it
# downloads fine — but its failures are cryptic ("Unsupported URL:
# <external link>", "HTTP Error 400"). A quick public-API check BEFORE
# yt-dlp fails fast with a clean bilingual message instead. The API needs
# no auth: https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread
BSKY_API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread"

_BSKY_POST_RE = re.compile(
    r"bsky\.app/profile/([^/?#]+)/post/([^/?#]+)", re.IGNORECASE)


def is_bsky_url(url: str) -> bool:
    return "bsky.app" in (url or "").lower()


class BskyError(Exception):
    """kind: notfound | novideo | network. message is bilingual (send as-is)."""
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _bsky_post_ref(url: str):
    """bsky.app/profile/<user>/post/<rkey> -> (user, rkey), else None."""
    m = _BSKY_POST_RE.search(url or "")
    if not m:
        return None
    return m.group(1), m.group(2)


def check_bsky_video(url: str) -> str:
    """Pre-validate a bsky.app post link. Returns "video" or "unknown"
    (not a post link, or the API is unreachable — let yt-dlp try).
    Raises BskyError on definitive failures: notfound (deleted /
    nonexistent post), novideo (post has no video embed). Bounded: 10s
    timeout, never stalls the download flow."""
    ref = _bsky_post_ref(url)
    if not ref:
        return "unknown"
    user, rkey = ref
    try:
        r = httpx.get(BSKY_API, params={
            "depth": 0, "parentHeight": 0,
            "uri": f"at://{user}/app.bsky.feed.post/{rkey}",
        }, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
    except Exception:
        return "unknown"
    if r.status_code == 400:
        try:
            err = r.json().get("error", "")
        except Exception:
            err = ""
        if err in ("NotFound", "InvalidRequest"):
            raise BskyError(
                "notfound",
                "❌ ဒီ Bluesky post ကို မတွေ့ပါ — ဖျက်လိုက်တာ (သို့) link မှားနေနိုင်ပါတယ်.\n\n"
                "❌ This Bluesky post was not found — it may be deleted or the link is wrong.")
        return "unknown"
    if r.status_code != 200:
        return "unknown"
    try:
        post = r.json().get("thread", {}).get("post", {})
    except Exception:
        return "unknown"
    embed = post.get("embed") or {}
    etype = embed.get("$type", "")
    if etype == "app.bsky.embed.video#view":
        return "video"
    if etype == "app.bsky.embed.recordWithMedia#view":
        media = embed.get("media") or {}
        if media.get("$type") == "app.bsky.embed.video#view":
            return "video"
    raise BskyError(
        "novideo",
        "❌ ဒီ Bluesky post မှာ video မပါဘူး — text / image / link post ဖြစ်နေပါတယ်.\n\n"
        "❌ This Bluesky post has no video — it's a text, image, or link post.")


async def download_web(url: str, tmpdir: str, quality: str = "high",
                       audio_only: bool = False, progress_cb=None,
                       loop=None, tag: str = "📥", cancel_event=None):
    """Download a web video. Returns (file_path, title).

    progress_cb: async fn(tag, pct) for status updates.
    cancel_event: threading.Event — aborts with WebDownloadCancelled.
    """
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        raise RuntimeError(
            "yt-dlp မရှိသေးပါ — VPS မှာ update.sh run ပေးပါ:\n"
            "bash /opt/tg-video-bot/update.sh"
        )

    # facebook.com/share/v|/r/ links are shortlinks — resolve to the canonical
    # video URL first so yt-dlp's site extractors match.
    url = await _resolve_url(url)
    if "facebook.com/login" in url:
        # share link bounced to login: video is not public, or Facebook is
        # login-walling this IP — a clear message beats a cryptic failure.
        raise RuntimeError(
            "🔒 Facebook က login တောင်းနေပါတယ်.\n"
            "ဒီ video က public မဟုတ်တာ (friends-only/private) ဖြစ်နိုင်သလို, "
            "VPS IP ကို Facebook က login wall ထားတာလည်း ဖြစ်နိုင်ပါတယ်.\n"
            "browser မှာ Facebook login ဝင်ထားပြီး ထုတ်တဲ့ cookies.txt ကို "
            "VPS ပေါ် (/opt/tg-video-bot/cookies.txt) တင်ထားရင် ပြန်စမ်းကြည့်ပါ.\n\n"
            "🔒 Facebook is asking for login. The video may be friends-only, "
            "or Facebook may be login-walling the VPS IP. Make sure your "
            "cookies.txt (exported while logged into Facebook) is on the VPS.")

    # X/Twitter: no-login cascade (FxTwitter -> VxTwitter -> syndication)
    # BEFORE yt-dlp. It sees age-restricted tweets yt-dlp can't; yt-dlp
    # (with cookies) stays as the final fallback below.
    x_error = None
    if is_x_url(url):
        try:
            item = _pick_x_video(await extract_x_media(url))
            path, _t = await download_direct_file(
                item["url"], tmpdir, progress_cb=progress_cb,
                loop=loop, tag=tag, cancel_event=cancel_event)
            ok, reason = await asyncio.to_thread(verify_web_video, path)
            if not ok:
                raise XMediaError(
                    "network", f"X cascade download corrupt: {reason}")
            path = await asyncio.to_thread(normalize_web_video, path)
            title = (item.get("title") or "x_video").strip() or "x_video"
            _enforce_download_cap(path)
            return path, title
        except XMediaError as e:
            x_error = e
            print(f"⚠️ X cascade failed ({e.kind}) — yt-dlp fallback ဆက်မယ်")

    # TikTok: tikwm cascade BEFORE yt-dlp. TikTok's webpage often returns
    # "Unexpected response from webpage request" for datacenter IPs — tikwm
    # fetches from its own servers and returns watermark-free video.
    # yt-dlp (with cookies) stays as the fallback below.
    tiktok_error = None
    if is_tiktok_url(url):
        try:
            item = extract_tiktok_media(url)
            path, _t = await download_direct_file(
                item["url"], tmpdir, progress_cb=progress_cb,
                loop=loop, tag=tag, cancel_event=cancel_event)
            ok, reason = await asyncio.to_thread(verify_web_video, path)
            if not ok:
                raise TikTokMediaError(
                    "network", f"TikTok cascade download corrupt: {reason}")
            if not audio_only:
                path = await asyncio.to_thread(normalize_web_video, path)
            title = (item.get("title") or "tiktok_video").strip() or "tiktok_video"
            _enforce_download_cap(path)
            return path, title
        except TikTokMediaError as e:
            tiktok_error = e
            print(f"⚠️ TikTok cascade failed ({e.kind}) — yt-dlp fallback ဆက်မယ်")

    # VK: embed-page cascade BEFORE yt-dlp (v6.16.0). yt-dlp's VK extractor
    # is frequently broken (IncompleteRead on JSON metadata); the public
    # embed page (video_ext.php) carries direct mp4 URLs, no login needed.
    # VPS spike test 2026-10-02: IP not blocked, mp4_144..1080 available.
    vk_error = None
    if is_vk_url(url):
        try:
            item = await extract_vk_media(url)
            path, _t = await download_direct_file(
                item["url"], tmpdir, progress_cb=progress_cb,
                loop=loop, tag=tag, cancel_event=cancel_event)
            ok, reason = await asyncio.to_thread(verify_web_video, path)
            if not ok:
                raise VkMediaError(
                    "network", f"VK cascade download corrupt: {reason}")
            path = await asyncio.to_thread(normalize_web_video, path)
            title = (item.get("title") or "vk_video").strip() or "vk_video"
            _enforce_download_cap(path)
            return path, title
        except VkMediaError as e:
            vk_error = e
            print(f"⚠️ VK cascade failed ({e.kind}) — yt-dlp fallback ဆက်မယ်")

    # Bluesky: pre-validate BEFORE yt-dlp (v6.15.0). yt-dlp's native
    # extractor downloads fine; this only turns its cryptic failures into
    # clean bilingual errors, fast. BskyError propagates unwrapped so
    # callers can branch on e.kind (night queue skips permanent ones).
    # Bounded: the check itself is capped at 10s (never stalls the flow).
    if is_bsky_url(url):
        await asyncio.to_thread(check_bsky_video, url)

    # File hosts (MEGA / MediaFire / pCloud / Dropbox / WeTransfer / Send /
    # Mega4Upload) BEFORE yt-dlp — yt-dlp has no extractors for them, so they
    # download directly instead. (Google Drive needs no special case: yt-dlp
    # ships a GoogleDrive extractor.) v6.5.0, extended v6.8.0
    from filehost import detect_filehost, download_filehost
    if detect_filehost(url):
        # FileHostError propagates unwrapped so callers can branch on
        # e.kind (e.g. night queue skips permanent failures).
        return await download_filehost(
            url, tmpdir, progress_cb=progress_cb, loop=loop, tag=tag,
            cancel_event=cancel_event)

    if audio_only:
        fmts = ["ba/b", "b"]
    elif quality == "low":
        fmts = ["bv*[height<=720]+ba/b/b[height<=720]/b", "b[height<=720]/b", "b"]
    else:
        fmts = ["bv*+ba/b", "b"]

    outtmpl = os.path.join(tmpdir, "%(id)s.%(ext)s")

    def _run(fmt, player_clients, curl):
        opts = _base_opts(outtmpl, fmt, player_clients, curl)
        if progress_cb and loop:
            opts["progress_hooks"] = [
                _hook(progress_cb, loop, tag, cancel_event)]
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(curl, download=True)
            if not info:
                raise RuntimeError("video info မရပါ")
            # single video (noplaylist=True) — file is directly available
            path = ydl.prepare_filename(info)
            if not os.path.exists(path):
                # merged/ext changed — find the real file by id prefix
                vid = info.get("id", "")
                for f in os.listdir(tmpdir):
                    if f.startswith(vid):
                        path = os.path.join(tmpdir, f)
                        break
            title = (info.get("title") or "video").strip()
            return path, title

    # v6.11.0: embed fast-path — for non-YouTube pages, resolve video-host
    # iframes first and hand them to yt-dlp directly. Generic page analysis
    # on blog/streaming pages is slow and often hangs on datacenter IPs.
    is_yt = _is_youtube(url)
    # v6.11.1: deep embed resolution — direct media URLs first, then embed
    # pages, then the page URL itself (per ?tape= server variant).
    candidates: "list[str]" = []
    if is_yt:
        candidates = [url]
    else:
        # direct media from ANY server first (a JS-walled pasted tape is
        # skipped in favor of a sibling that exposes the file), then embed
        # pages, then the page URLs themselves as the last resort.
        variants = _tape_variants(url)
        all_media: "list[str]" = []
        all_embeds: "list[str]" = []
        for variant in variants:
            media, embeds = await _resolve_embeds(variant)
            if media:
                print(f"⚡ direct media: {len(media)} url(s) — "
                      f"{media[0][:70]}", flush=True)
            for u in media:
                if u not in all_media:
                    all_media.append(u)
            for u in embeds:
                if u not in all_embeds:
                    all_embeds.append(u)
        # v6.13.0: validate HLS candidates before the expensive yt-dlp run —
        # some HLS hosts serve placeholder images / 429s to datacenter IPs
        # instead of segments, which "downloads" into an unplayable 0:00 file.
        # Drop those playlists now so the bot fails fast with a clear error
        # instead of delivering garbage after a long download.
        if all_media:
            live: "list[str]" = []
            for m in all_media:
                if m.lower().split("?")[0].endswith(".m3u8"):
                    ok = await asyncio.to_thread(_hls_first_segment_ok, m)
                    print(f"{'✅' if ok else '⛔'} HLS segment probe "
                          f"{m[:70]}", flush=True)
                    if ok:
                        live.append(m)
                else:
                    live.append(m)
            dropped_n = len(all_media) - len(live)
            all_media = live
            if dropped_n and not all_media and not all_embeds:
                raise RuntimeError(
                    "❌ video source က download block လုပ်ထားပါတယ် "
                    "(server က video မပေးဘဲ အတုပဲပေးနေတယ်) — တခြား link/server "
                    "စမ်းကြည့်ပါ.\n\n❌ The video host is blocking downloads "
                    "from this server (it serves placeholder data instead of "
                    "video) — try another link or server.")
        candidates = all_media + all_embeds + variants
    if not candidates:
        candidates = [url]
    # yt-dlp stops at the first client that extracts without error even with
    # zero formats, so try clients as separate full attempts (cheap: no
    # download happens when formats are empty).
    # NOTE: client names must exist in yt-dlp's INNERTUBE_CLIENTS —
    # "tvhtml5" was renamed to "tv"; unknown names are silently skipped!
    # v6.11.0: player_client is YouTube-only — other sites get ONE attempt,
    # not 6x the wait on a slow/hanging page.
    client_variants = ([["android"], ["web"], ["ios"], ["tv"],
                       ["web_embedded"], ["mweb"]] if is_yt else [None])
    result = None
    last_err: Exception | None = None
    corrupt_n = 0
    botwalled = False  # v6.3.1: YouTube bot-wall -> skip client retries, go fallback
    for cdi, curl in enumerate(candidates):
        # v6.11.0: honor ❌ between candidates (a blocking yt-dlp call can't
        # be interrupted mid-flight, but we never start a new one)
        if cancel_event is not None and cancel_event.is_set():
            raise WebDownloadCancelled(WebDownloadCancelled.CANCEL_MSG)
        is_last_candidate = cdi == len(candidates) - 1
        try:
            for ci, clients in enumerate(client_variants):
                for i, fmt in enumerate(fmts):
                    try:
                        result = await asyncio.to_thread(_run, fmt, clients, curl)
                        # v5.4.5: verify the file — yt-dlp can exit 0 on a
                        # truncated/corrupt download (frozen frame / lost audio).
                        ok, reason = await asyncio.to_thread(
                            verify_web_video, result[0])
                        if not ok:
                            raise _CorruptDownload(reason)
                        if not audio_only:
                            new_path = await asyncio.to_thread(
                                normalize_web_video, result[0])
                            result = (new_path, result[1])
                        break
                    except _CorruptDownload as e:
                        last_err = e
                        corrupt_n += 1
                        try:
                            if result and os.path.exists(result[0]):
                                os.remove(result[0])
                        except OSError:
                            pass
                        result = None
                        if corrupt_n >= 3:
                            raise RuntimeError(
                                f"download ဆက်တိုက်ပျက်နေပါတယ် ({e}) — "
                                f"CDN/network flake ဖြစ်နိုင်ပါတယ်, ခဏနေပြန်စမ်းပါ\n"
                                f"Download keeps coming back corrupt ({e}) — "
                                f"possible CDN/network flake, try again later.")
                        print(f"⚠️ [{clients}] corrupt download ({e}) — "
                              f"retry {corrupt_n}/3")
                        continue
                    except Exception as e:
                        last_err = e
                        if _is_youtube(curl) and _is_botwall_error(e):
                            botwalled = True
                            print(f"⛔ [{clients}] YouTube bot-wall — fallback chain ဆက်မယ်", flush=True)
                            break
                        # v6.11.0: an embed the extractor can't handle is not
                        # fatal — try the next candidate (finally the page).
                        if _is_unsupported_url(e) and not is_last_candidate:
                            print(f"⚠️ embed unsupported ({str(e)[:60]}) — "
                                  f"next candidate ဆက်မယ်", flush=True)
                            raise _NextCandidate()
                        if not _retryable_yt_error(e):
                            raise
                        if i < len(fmts) - 1:
                            print(f"⚠️ [{clients}] '{fmt}' fail — fallback '{fmts[i+1]}'")
                            continue
                        if ci < len(client_variants) - 1:
                            print(f"⚠️ [{clients}] fail — client {client_variants[ci+1]} retry")
                        break
                if result or botwalled:
                    break
        except _NextCandidate:
            continue
        if result or botwalled:
            break
    if not result:
        # X: cascade taxonomy is authoritative for not_found/private/
        # rate_limited/age_restricted — report it directly instead of the
        # generic yt-dlp message.
        if x_error is not None and x_error.kind in (
                "not_found", "private", "rate_limited", "age_restricted"):
            raise RuntimeError(f"X_MEDIA:{x_error.kind}:{x_error}")
        # TikTok: same — tikwm's verdict beats yt-dlp's generic error.
        if tiktok_error is not None and tiktok_error.kind in (
                "not_found", "private", "rate_limited"):
            raise RuntimeError(f"TIKTOK_MEDIA:{tiktok_error.kind}:{tiktok_error}")
        # VK: same — the embed page verdict beats yt-dlp's generic error
        # (yt-dlp's VK extractor is frequently broken anyway).
        if vk_error is not None and vk_error.kind in (
                "not_found", "blocked", "no_media"):
            raise RuntimeError(f"VK_MEDIA:{vk_error.kind}:{vk_error.message}")
        # YouTube: yt-dlp is bot-walled on datacenter IPs ("Sign in to
        # confirm you're not a bot" / storyboard-only formats) — try the
        # Cobalt -> Piped -> Invidious fallback chain before giving up.
        if _is_youtube(url):
            try:
                media_url, title, src = await asyncio.to_thread(
                    youtube_fallback_url, url, audio_only, quality)
                print(f"✅ YouTube fallback via {src} — direct download", flush=True)
                path, _t = await download_direct_file(
                    media_url, tmpdir, progress_cb=progress_cb,
                    loop=loop, tag=tag, cancel_event=cancel_event)
                ok, reason = await asyncio.to_thread(verify_web_video, path)
                if not ok:
                    raise _YTFallbackError(
                        f"fallback file failed verify: {reason}")
                if not audio_only:
                    path = await asyncio.to_thread(normalize_web_video, path)
                _enforce_download_cap(path)
                return path, title
            except Exception as fe:
                print(f"⚠️ YouTube fallback chain failed: {fe}", flush=True)
        # every client failed — diagnose the real cause
        diag = await _diagnose_formats(url)
        raise RuntimeError(
            f"Requested format is not available || {diag} "
            f"|| last: {str(last_err)[:200] if last_err else '?'}")
    path, title = result
    if not path or not os.path.exists(path):
        raise RuntimeError("download ပြီးပေမယ့် file မတွေ့ပါ")
    _enforce_download_cap(path)
    return path, title
