"""Optional media adapters. Importing this module performs no network or file I/O.

Only the user's isolated browser profile is used; regular browser cookies are
never read. Douyin's private web interface is experimental and may change.
Downloaded media is temporary. Profiles and model caches remain in the user's
chosen workspace, and source files are never modified. All public errors omit
cookies, signed media URLs and raw server responses.
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator
import urllib.parse
import urllib.request


MAX_BYTES = 512 * 1024 * 1024
MAX_DURATION = 7200
DOWNLOAD_TIMEOUT = 600
LOGIN_TIMEOUT = 300
FAVORITES_PAGE = "https://www.douyin.com/user/self?showTab=favorite_collection"
MODEL_NAMES = frozenset({
    "tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium",
    "medium.en", "large-v2", "large-v3", "large-v3-turbo", "turbo",
    "distil-small.en", "distil-medium.en", "distil-large-v2", "distil-large-v3",
})


class MediaError(RuntimeError):
    """Safe, user-facing adapter error; never contains upstream error text."""


# Internal compatibility alias; the actual exception class name is MediaError.
SourceError = MediaError


@contextlib.contextmanager
def _environment(values: dict[str, str]) -> Iterator[None]:
    previous = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, old in previous.items():
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old


@contextlib.contextmanager
def _profile_lock(profile: Path) -> Iterator[None]:
    """OS-managed lock: a crashed process does not leave a stale active lock."""
    profile.parent.mkdir(parents=True, exist_ok=True)
    with (profile.parent / "browser.lock").open("a+b") as handle:
        locked = False
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            raise SourceError("专用浏览器正在使用中，请关闭另一项登录或同步任务后重试。") from None
        try:
            yield
        finally:
            if locked:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _browser(workspace: Path, headless: bool) -> Iterator[tuple[Any, Any]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SourceError("缺少 Playwright，请先运行随包的依赖安装程序。") from None
    profile = Path(workspace).resolve() / "private" / "browser-profile"
    skill_root = next((p for p in (Path(__file__).resolve().parent.parent, Path(sys.prefix).resolve().parent)
                       if (p / "SKILL.md").is_file()), Path(__file__).resolve().parent)
    browser_cache = skill_root / ".runtime" / "browsers"
    with _profile_lock(profile), _environment({"PLAYWRIGHT_BROWSERS_PATH": str(browser_cache)}):
        try:
            with sync_playwright() as engine:
                context = None
                for channel in ("msedge", "chrome", None):
                    try:
                        options: dict[str, Any] = {
                            "user_data_dir": str(profile), "headless": headless,
                            "locale": "zh-CN", "viewport": {"width": 1280, "height": 800},
                            "accept_downloads": False, "timeout": 30_000,
                        }
                        if channel:
                            options["channel"] = channel
                        context = engine.chromium.launch_persistent_context(**options)
                        break
                    except Exception:
                        continue
                if context is None:
                    raise SourceError("无法启动专用浏览器。请安装 Edge、Chrome 或随包安装程序提供的 Chromium；也请确认没有其它进程占用配置目录。")
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.goto(FAVORITES_PAGE, wait_until="domcontentloaded", timeout=45_000)
                    if urllib.parse.urlsplit(page.url).hostname != "www.douyin.com":
                        raise SourceError("抖音页面跳转到非预期站点，已停止读取收藏。")
                    yield context, page
                finally:
                    context.close()
        except SourceError:
            raise
        except Exception:
            raise SourceError("浏览器操作失败或被关闭。请重试登录；如有平台验证，请在可见浏览器中自行完成，不会自动绕过验证。") from None


def _authenticated(context: Any) -> bool:
    session_names = {"sessionid", "sessionid_ss", "sid_guard"}
    return any(cookie.get("name") in session_names and cookie.get("value")
               for cookie in context.cookies("https://www.douyin.com"))


# Executed only in the first-party Douyin tab. No cookie value crosses to JS or
# stdout; fetch uses the browser's own session. This is not a public/stable API.
_FETCH_FAVORITES = r"""async ({cursor, count, timeout_ms}) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout_ms);
    try {
        const query = new URLSearchParams({device_platform: 'webapp', aid: '6383',
            channel: 'channel_pc_web', cookie_enabled: String(navigator.cookieEnabled),
            browser_language: navigator.language, browser_platform: navigator.platform,
            browser_name: 'Chrome'});
        const response = await fetch('/aweme/v1/web/aweme/listcollection/?' + query, {
            method: 'POST', credentials: 'include', signal: controller.signal,
            headers: {'Content-Type': 'application/x-www-form-urlencoded'},
            body: new URLSearchParams({cursor: String(cursor), count: String(count)})
        });
        if (!response.ok) return {ok: false};
        const data = await response.json();
        if (data.status_code !== 0 || !Array.isArray(data.aweme_list) ||
            ![0, 1, true, false].includes(data.has_more)) return {ok: false};
        return {ok: true, cursor: data.cursor, has_more: !!data.has_more,
            items: data.aweme_list.map(entry => ({id: String(entry.aweme_id || ''),
                title: entry.desc || '', author: entry.author?.nickname || '',
                media_url: entry.video?.play_addr?.url_list?.[0] || '',
                image_only: Array.isArray(entry.images) && entry.images.length > 0}))};
    } catch (_) { return {ok: false}; }
    finally { clearTimeout(timer); }
}"""


def _favorites_page(page: Any, cursor: int, count: int, timeout_ms: int = 20_000) -> dict[str, Any]:
    if urllib.parse.urlsplit(page.url).hostname != "www.douyin.com":
        raise SourceError("收藏页面已跳转到非预期站点，已停止读取。请重新打开抖音专用登录窗口。")
    result = page.evaluate(_FETCH_FAVORITES, {"cursor": cursor, "count": count,
                                             "timeout_ms": min(20_000, max(1, timeout_ms))})
    if (not isinstance(result, dict) or result.get("ok") is not True
            or not isinstance(result.get("items"), list)
            or not isinstance(result.get("has_more"), bool)):
        raise SourceError("抖音收藏接口未返回有效数据。登录可能失效、平台可能要求验证，或接口已变化；请重新登录/使用可见模式。也可改为导入视频文件或文本。")
    try:
        if isinstance(result.get("cursor"), bool):
            raise ValueError
        returned_cursor = int(result.get("cursor"))
        if returned_cursor < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise SourceError("收藏接口未返回有效分页游标，未宣称同步完成。") from None
    result["cursor"] = returned_cursor
    return result


def login(workspace: Path) -> dict[str, Any]:
    """Open an isolated, visible browser; wait up to five minutes for user login.

    A session cookie alone is insufficient: the favorites endpoint must also
    return an authenticated success response. Nothing is scheduled by login.
    """
    with _browser(workspace, headless=False) as (context, page):
        deadline = time.monotonic() + LOGIN_TIMEOUT
        while time.monotonic() < deadline:
            if _authenticated(context):
                try:
                    _favorites_page(page, 0, 1, timeout_ms=max(1, int((deadline - time.monotonic()) * 1000)))
                    return {"status": "authenticated", "platform": "douyin", "experimental": True}
                except SourceError:
                    pass
            remaining = deadline - time.monotonic()
            if remaining > 0:
                page.wait_for_timeout(min(2000, remaining * 1000))
    raise SourceError("五分钟内未完成登录和收藏接口验证。请重试；若已登录仍失败，可能是平台接口或验证限制。")


def collect_favorites(workspace: Path, limit: int = 200, headless: bool = True) -> dict[str, Any]:
    """Read the user's own Douyin favorites, newest first, without changing them.

    Limit is a scan ceiling, not a promise to fetch every historical favorite.
    has_more=True explicitly signals remaining pages. Pure image posts are
    skipped and counted. media_url values are ephemeral and must not be logged
    or persisted in notes/state; use immediately for transcription.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise SourceError("收藏扫描上限必须为 1–1000 的整数。")
    with _browser(workspace, headless=headless) as (context, page):
        if not _authenticated(context):
            raise SourceError("尚未登录抖音专用浏览器，请先运行 login。")
        collected: dict[str, dict[str, str]] = {}
        cursor = 0
        seen_cursors: set[int] = set()
        scanned = 0
        skipped = 0
        has_more = False
        for _ in range(math.ceil(limit / 20) + 5):
            result = _favorites_page(page, cursor, min(20, limit - scanned))
            rows = result["items"]
            has_more = bool(result.get("has_more"))
            if not rows:
                if has_more:
                    raise SourceError("收藏分页返回空内容但仍标记有下一页，已停止；不能把此结果当作全部同步成功。")
                break
            for row in rows:
                if scanned >= limit:
                    has_more = True
                    break
                scanned += 1
                if not isinstance(row, dict):
                    raise SourceError("收藏条目格式变化，已停止读取；未将异常结果视为空收藏。")
                video_id = str(row.get("id", ""))
                if not re.fullmatch(r"[0-9]{6,30}", video_id):
                    raise SourceError("收藏条目缺少有效视频 ID，已停止读取；请检查平台接口是否变化。")
                if row.get("image_only"):
                    skipped += 1
                    continue
                title = str(row.get("title") or "").strip().splitlines()
                item = {
                    "source": f"https://www.douyin.com/video/{video_id}",
                    "title": (title[0] if title else f"抖音视频 {video_id}")[:500],
                    "author": str(row.get("author") or "")[:150],
                    "description": str(row.get("title") or ""),
                }
                media_url = str(row.get("media_url") or "")
                if media_url:
                    try:
                        _validate_remote_url(media_url)
                        item["media_url"] = media_url
                    except SourceError:
                        pass
                collected[video_id] = item
            if scanned >= limit or not has_more:
                break
            try:
                next_cursor = int(result.get("cursor"))
            except (TypeError, ValueError):
                raise SourceError("收藏分页游标无效，未宣称同步完成。") from None
            if next_cursor < 0 or next_cursor == cursor or next_cursor in seen_cursors:
                raise SourceError("收藏分页停止前进，未宣称同步完成。")
            seen_cursors.add(cursor)
            cursor = next_cursor
            page.wait_for_timeout(500)
        return {"items": list(collected.values()), "has_more": has_more,
                "scanned": scanned, "skipped_non_video": skipped, "experimental": True}


def _validate_remote_url(value: str) -> str:
    """Reject local URL schemes, credentials and obvious local-address targets."""
    try:
        parsed = urllib.parse.urlsplit(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
            raise ValueError
        if host == "localhost" or host.endswith((".localhost", ".local")) or "." not in host:
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
            # Browsers/OS resolvers sometimes interpret abbreviated or octal
            # numeric hostnames as local IPv4 addresses (for example 127.1).
            if all(char in "0123456789." for char in host):
                raise ValueError
        if address is not None and not address.is_global:
            raise ValueError
        if any(char in value for char in ("\r", "\n", "\0")):
            raise ValueError
    except (ValueError, TypeError):
        raise SourceError("请提供不含账号密码的公开 HTTP(S) 视频地址，或提供本地媒体文件；不支持本机/内网 URL。") from None
    return value


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _validate_remote_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _direct_download(media_url: str, target: Path) -> None:
    _validate_remote_url(media_url)
    request = urllib.request.Request(media_url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://www.douyin.com/",
    })
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT
    try:
        opener = urllib.request.build_opener(_SafeRedirect())
        with opener.open(request, timeout=20) as response, target.open("wb") as output:
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" in content_type or "application/json" in content_type:
                raise SourceError("媒体地址返回了网页或错误数据，不能作为视频转写。")
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_BYTES:
                raise SourceError("单个媒体超过 512 MiB，请截取片段后再导入。")
            written = 0
            while True:
                if time.monotonic() > deadline:
                    raise SourceError("媒体下载超过十分钟，已停止并清理临时文件。")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_BYTES:
                    raise SourceError("单个媒体超过 512 MiB，请截取片段后再导入。")
                output.write(chunk)
            if not written:
                raise SourceError("媒体下载为空，不能生成转写。")
    except SourceError:
        raise
    except Exception:
        raise SourceError("媒体下载失败，地址可能过期或平台拒绝访问。请重新扫描收藏，或导入自己已有的媒体文件。") from None


def _download_url(source: str, directory: Path) -> tuple[Path, dict[str, str]]:
    _validate_remote_url(source)
    try:
        import importlib.util
        if importlib.util.find_spec("yt_dlp") is None:
            raise SourceError("缺少 yt-dlp，请先运行随包的依赖安装程序。")
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--download-worker"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=DOWNLOAD_TIMEOUT,
                                 input=json.dumps({"source": source, "directory": str(directory)}),
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if process.returncode:
            raise SourceError("该链接无法直接下载，可能需要登录、平台限制或解析器更新。不会读取日常浏览器 Cookie；请改用抖音收藏登录流程，或导入媒体文件/字幕。")
        metadata = json.loads(process.stdout)
        if not isinstance(metadata, dict):
            raise SourceError("请提供单个视频链接，不支持把播放列表当作一个视频。")
        media_files = [path for path in directory.glob("media.*")
                       if path.is_file() and path.suffix not in {".part", ".ytdl", ".json"}]
        if len(media_files) != 1 or not 0 < media_files[0].stat().st_size <= MAX_BYTES:
            raise SourceError("未下载到一个完整且不超过 512 MiB 的媒体文件。")
        canonical = metadata.get("source") or source
        _validate_remote_url(canonical)
        return media_files[0], {"title": str(metadata.get("title") or "")[:500],
                                "author": str(metadata.get("author") or "")[:150],
                                "source": canonical}
    except SourceError:
        raise
    except subprocess.TimeoutExpired:
        raise SourceError("媒体下载超过十分钟，已终止下载进程并清理临时文件。") from None
    except Exception:
        raise SourceError("媒体解析/下载失败；请确认依赖已安装，或改为导入本地媒体文件。") from None


def _yt_download_worker(source: str, directory: Path) -> dict[str, str]:
    """Download in a killable subprocess, including a streaming byte-limit hook.

    The embedding API ignores external yt-dlp config files and does not read
    browser cookies. No raw downloader messages/metadata are returned to stdout.
    """
    from yt_dlp import YoutubeDL

    class SilentLogger:
        def debug(self, message: Any) -> None:
            pass
        def warning(self, message: Any) -> None:
            pass
        def error(self, message: Any) -> None:
            pass

    started = time.monotonic()

    def check_progress(progress: dict[str, Any]) -> None:
        if int(progress.get("downloaded_bytes") or 0) > MAX_BYTES:
            raise SourceError("download_size_limit")
        if time.monotonic() - started > DOWNLOAD_TIMEOUT:
            raise SourceError("download_time_limit")

    options = {
        "format": "bestaudio/best", "outtmpl": str(directory / "media.%(ext)s"),
        "quiet": True, "no_warnings": True, "noprogress": True, "logger": SilentLogger(),
        "cachedir": False, "noplaylist": True, "extract_flat": "in_playlist",
        "socket_timeout": 20, "retries": 1, "fragment_retries": 1, "extractor_retries": 1,
        "max_filesize": MAX_BYTES, "progress_hooks": [check_progress],
        "concurrent_fragment_downloads": 1, "buffersize": 64 * 1024, "noresizebuffer": True,
        "writeinfojson": False, "writethumbnail": False, "writesubtitles": False,
        "fixup": "never", "hls_prefer_native": True,
    }
    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(_validate_remote_url(source), download=False)
        if not isinstance(info, dict) or info.get("_type", "video") != "video":
            raise SourceError("single_video_required")
        duration = info.get("duration")
        if duration is not None and float(duration) > MAX_DURATION:
            raise SourceError("duration_limit")
        if info.get("is_live"):
            raise SourceError("live_stream_not_supported")
        # Reuse extracted metadata instead of performing a second extraction.
        downloader.process_ie_result(info, download=True)
        # Never return info['url']: it is commonly a signed, short-lived CDN URL.
        canonical = str(info.get("webpage_url") or source)
        try:
            _validate_remote_url(canonical)
        except SourceError:
            canonical = source
        return {"title": str(info.get("title") or "")[:500],
                "author": str(info.get("uploader") or info.get("channel") or "")[:150],
                "source": canonical}


def _transcribe_file(media: Path, workspace: Path, model: str, language: str | None) -> dict[str, Any]:
    try:
        import av
        from faster_whisper import WhisperModel
    except ImportError:
        raise SourceError("缺少 faster-whisper/PyAV，请先运行随包的依赖安装程序。") from None
    if not 0 < media.stat().st_size <= MAX_BYTES:
        raise SourceError("媒体文件为空或超过 512 MiB，请截取片段后再导入。")
    model_dir = Path(workspace).resolve() / "private" / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    try:
        with av.open(str(media)) as container:
            if not container.streams.audio:
                raise SourceError("媒体文件没有音轨；请提供字幕/文字。此版本不会把标题当成转写，也不包含画面 OCR。")
            if container.duration is not None and container.duration / av.time_base > MAX_DURATION:
                raise SourceError("媒体超过两小时，请先截取较短片段。")
        environment = {"HF_HOME": str(model_dir / "huggingface"),
                       "HF_HUB_CACHE": str(model_dir / "huggingface" / "hub"),
                       "XDG_CACHE_HOME": str(model_dir / "cache"),
                       "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"}
        with _environment(environment):
            engine = WhisperModel(model, device="cpu", compute_type="int8",
                                  cpu_threads=min(4, os.cpu_count() or 2),
                                  download_root=str(model_dir))
            stream, _ = engine.transcribe(str(media), language=language, vad_filter=True,
                                          beam_size=5, condition_on_previous_text=False)
            segments = []
            for segment in stream:
                text = segment.text.strip()
                if not text:
                    continue
                start, end = float(segment.start), float(segment.end)
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start:
                    raise SourceError("转写返回无效时间戳，未生成笔记。")
                if end > MAX_DURATION or len(segments) >= 50_000:
                    raise SourceError("媒体时长或转写片段数量超过上限，请截取片段。")
                segments.append({"start": round(start, 3), "end": round(end, 3), "text": text})
            if not segments:
                raise SourceError("没有识别出可用语音。请检查音轨或改为导入字幕；不会用视频描述替代转写。")
            return {"transcript": "\n".join(part["text"] for part in segments),
                    "segments": segments, "transcription_method": "faster-whisper"}
    except SourceError:
        raise
    except Exception:
        raise SourceError("本地转写失败。请检查文件格式、模型下载网络、可用内存及依赖；模型仅缓存于知识库的 private/models。") from None


def transcribe_source(source: str, workspace: Path, model: str = "small",
                      language: str | None = "zh", media_url: str | None = None) -> dict[str, Any]:
    """Transcribe an authorized URL/local file; no AI summary is fabricated here.

    The first ASR call downloads a model to workspace/private/models. Temporary
    media lives in workspace/private/temp and is removed on success or error.
    A supplied media_url is used immediately and never returned. Source metadata
    for favorites (title/author) should be merged by the caller from collection.
    The caller should not use this function in test runs without mocked media
    dependencies: it genuinely downloads/transcribes media when invoked.
    """
    if model not in MODEL_NAMES:
        raise SourceError("不支持该模型名称；请使用 tiny、base、small、medium、large-v3 或 large-v3-turbo 等随包列明的模型。")
    if language in {"auto", "", None}:
        language = None
    elif not re.fullmatch(r"[a-z]{2,3}", language):
        raise SourceError("语言请使用 zh、en 等语言代码或 auto。")
    source = str(source).strip()
    if not source:
        raise SourceError("缺少视频地址或本地媒体路径。")
    local_path = Path(source).expanduser()
    try:
        is_local = local_path.is_file()
    except OSError:
        is_local = False
    if is_local:
        if media_url:
            raise SourceError("本地媒体不应同时指定远程媒体地址。")
        result = _transcribe_file(local_path.resolve(), workspace, model, language)
        return {"source": str(local_path.resolve()), "title": local_path.stem,
                "author": "", **result}
    _validate_remote_url(source)
    temporary_root = Path(workspace).resolve() / "private" / "temp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="media-", dir=temporary_root) as temporary:
        directory = Path(temporary)
        if media_url:
            media = directory / "media.bin"
            _direct_download(media_url, media)
            metadata = {"title": "", "author": ""}
        else:
            media, metadata = _download_url(source, directory)
        result = _transcribe_file(media, workspace, model, language)
        return {"source": source, **metadata, **result}


if __name__ == "__main__":
    # Private subprocess interface; public commands live in video_skill.py.
    if sys.argv[1:] != ["--download-worker"]:
        sys.exit(2)
    try:
        payload = json.load(sys.stdin)
        with open(os.devnull, "w", encoding="utf-8") as sink:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                output = _yt_download_worker(str(payload["source"]), Path(payload["directory"]))
        print(json.dumps(output, ensure_ascii=True))
    except Exception:
        # No exception detail: downloader errors may contain signed media URLs.
        sys.exit(1)
