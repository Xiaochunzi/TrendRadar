"""Isolated downloader: normalized JSON only, no credentials or signed URLs in output."""

import contextlib
import io
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


def download(payload):
    import yt_dlp

    folder = Path(payload["folder"])
    folder.mkdir(parents=True, exist_ok=True)
    url, platform = payload["url"], payload["platform"]
    if platform == "douyin":
        return douyin(payload, folder)
    cookie_file = payload.get("bilibili_cookie_file")
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 25,
        "retries": 2,
        "extractor_retries": 1,
        "format": "bestaudio/best",
        "outtmpl": str(folder / "audio.%(ext)s"),
        "max_filesize": 512 * 1024 * 1024,
        "http_headers": {"Referer": "https://www.bilibili.com/"},
    }
    if cookie_file and Path(cookie_file).is_file():
        options["cookiefile"] = cookie_file
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("entries") is not None:
            # Never silently process an entire series/collection.
            entries = list(info["entries"])
            if len(entries) != 1:
                raise ValueError("链接包含多个分P，请提供具体分P链接。")
            info = entries[0]
        if info.get("is_live"):
            raise ValueError("暂不支持B站直播，仅支持已发布视频。")
        duration = float(info.get("duration") or 0)
        if duration > 21600:
            raise ValueError("单视频最长支持6小时。")
        meta = {
            "title": info.get("title") or "未命名视频",
            "author": info.get("uploader") or info.get("channel") or "未记录作者",
            "published_at": info.get("timestamp"),
            "duration": duration,
        }
        text = subtitles(info.get("subtitles") or {})
        if not text:
            text = subtitles(info.get("automatic_captions") or {})
        if text:
            return {**meta, "text": text, "method": "subtitle"}
        options["skip_download"] = False
        with yt_dlp.YoutubeDL(options) as downloader:
            downloader.process_info(info)
        files = [p for p in folder.glob("audio.*") if p.is_file() and p.suffix != ".part"]
        if len(files) != 1 or files[0].stat().st_size > options["max_filesize"]:
            raise ValueError("没有取得可转写的音频文件，或文件超过512MB。")
        return {**meta, "audio_path": str(files[0]), "method": "asr"}


def subtitles(captions):
    import requests

    order = sorted(captions, key=lambda x: (not x.startswith(("zh", "ai-zh")), x))
    for language in order:
        if language.lower() in ("danmaku", "danmu", "comments"):
            continue
        for item in captions[language]:
            if item.get("ext") == "xml":
                continue
            url = item.get("url", "")
            if url.startswith("//"):
                url = "https:" + url
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            if parsed.scheme != "https" or not any(
                host == d or host.endswith("." + d)
                for d in ("bilibili.com", "hdslb.com", "bilivideo.com", "biliapi.net")
            ):
                continue
            try:
                r = requests.get(
                    url,
                    timeout=25,
                    allow_redirects=False,
                    headers={"Referer": "https://www.bilibili.com/"},
                )
                r.raise_for_status()
                if r.is_redirect:
                    continue
                if len(r.content) > 8_000_000:
                    continue
                if "body" in r.text[:200] or item.get("ext") in ("json", "bili_json"):
                    data = r.json()
                    lines = [v.get("content", "") for v in data.get("body", [])]
                else:
                    lines = []
                    for line in r.text.splitlines():
                        if not line.strip() or "-->" in line or line.strip().isdigit():
                            continue
                        if line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
                            continue
                        lines.append(re.sub(r"<[^>]+>", "", line))
                # Caption overlap may repeat the previous cue, never globally deduplicate speech.
                clean = []
                for line in lines:
                    if line.strip() and (not clean or clean[-1] != line.strip()):
                        clean.append(line.strip())
                if clean:
                    return "\n".join(clean)
            except (requests.RequestException, ValueError):
                continue
    return ""


def douyin(payload, folder):
    import requests

    reference = Path(
        os.environ.get("DLS_CREATOR_CRAWL_PATH", str(Path.home() / "douyin-live-sense-support"))
    )
    sys.path.insert(0, str(reference))
    from core.douyin_crawler import DouyinCrawler
    from creator_fetcher import visitor_headers

    class Client(DouyinCrawler):
        def _request_json(self, url, params, headers):
            headers = {**headers, **visitor_headers(payload.get("cookie", ""))}
            return super()._request_json(url, params, headers)

    crawler = Client(cookie=payload.get("cookie", ""), cookie_file="/dev/null")
    data = crawler.get_aweme_detail(payload["video_id"])
    item = data.get("aweme_detail") or {}
    video = item.get("video") or {}
    if item.get("images"):
        raise ValueError("此链接为图文作品，不能提取语音。")
    urls = (video.get("play_addr") or {}).get("url_list") or []
    if not urls:
        raise ValueError("视频不存在、登录状态失效或未返回音轨。")
    host = urlsplit(urls[0]).hostname or ""
    if not any(
        host == d or host.endswith("." + d)
        for d in (
            "douyinvod.com",
            "snssdk.com",
            "iesdouyin.com",
            "douyincdn.com",
            "douyin.com",
            "bytecdn.cn",
            "toutiaovod.com",
            "ibytedtos.com",
        )
    ):
        raise ValueError("媒体地址不是受支持的抖音媒体域名。")
    duration = float(video.get("duration") or 0) / 1000
    if duration > 21600:
        raise ValueError("单视频最长支持6小时。")
    path = folder / "audio.mp4"
    session = requests.Session()
    session.trust_env = False
    with session.get(
        urls[0],
        stream=True,
        timeout=(20, 60),
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.douyin.com/",
        },
    ) as response:
        response.raise_for_status()
        size = 0
        with path.open("wb") as out:
            for chunk in response.iter_content(256 * 1024):
                size += len(chunk)
                if size > 512 * 1024 * 1024:
                    raise ValueError("音频源文件超过512MB。")
                out.write(chunk)
    return {
        "title": item.get("desc") or "未命名视频",
        "author": (item.get("author") or {}).get("nickname") or "未记录作者",
        "published_at": item.get("create_time"),
        "duration": duration,
        "audio_path": str(path),
        "method": "asr",
    }


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = download(payload)
        print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    except Exception as error:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error_type": type(error).__name__,
                    "error": "视频获取失败：请检查链接、平台登录状态或稍后重试。",
                },
                ensure_ascii=False,
            )
        )
        sys.exit(1)
