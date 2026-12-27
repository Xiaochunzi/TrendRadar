"""Periodic creator scans and video ingestion into the shared ASR queue."""

import asyncio
import json
import os
import re
import shutil
import time
import wave
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .audio import SegmentWriter
from .security import redact
from .storage import utc_now


def profile_id(value):
    value = value.strip()
    if re.fullmatch(r"MS4wLjAB[A-Za-z0-9_-]{10,180}", value):
        return value
    urls = re.findall(r'https?://[^\s<>\[\]"\u3000]+', value)
    if not urls:
        raise ValueError("请粘贴博主主页链接或主页分享文字。")
    url = urlsplit(urls[0].rstrip("。，)"))
    if url.scheme != "https" or url.hostname not in {"www.douyin.com", "douyin.com"}:
        raise ValueError("请使用 www.douyin.com/user/ 开头的博主主页链接。")
    match = re.fullmatch(r"/user/(MS4wLjAB[A-Za-z0-9_-]{10,180})/?", url.path)
    if not match:
        raise ValueError("这不是博主主页链接，直播间与单个视频链接不能用于订阅博主。")
    return match[1]


async def resolve_profile(value):
    try:
        return profile_id(value)
    except ValueError:
        urls = re.findall(r'https?://[^\s<>\[\]"\u3000]+', value)
        if not urls or urlsplit(urls[0]).hostname not in {"v.douyin.com", "www.iesdouyin.com"}:
            raise
        url = urls[0].rstrip("。，)")
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            for _ in range(5):
                parsed = urlsplit(url)
                if parsed.scheme != "https" or parsed.hostname not in {
                    "v.douyin.com",
                    "www.iesdouyin.com",
                    "www.douyin.com",
                    "douyin.com",
                }:
                    raise ValueError("分享链接跳转到了不支持的网站。") from None
                try:
                    return profile_id(url)
                except ValueError:
                    response = await client.get(url)
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError(
                            "分享短链未解析出博主主页，请复制浏览器中的完整主页链接。"
                        ) from None
                    from urllib.parse import urljoin

                    url = urljoin(url, location)
        raise ValueError("分享链接跳转次数过多。") from None


class CreatorFetcher:
    def __init__(self, cookie, data_dir):
        self.cookie = cookie
        self.cookie_path = data_dir / "creator-cookie.txt"
        self.script = Path(__file__).resolve().parents[2] / "deployment" / "creator_fetcher.py"
        self.python = os.environ.get(
            "DLS_CREATOR_FETCHER_PYTHON", ("/opt/douyin-post-fetcher/bin/python")
        )

    async def fetch(self, sec_uid, since):
        python = os.environ.get("DLS_CREATOR_FETCHER_PYTHON", "/opt/douyin-post-fetcher/bin/python")
        cookie = self.cookie_path.read_text().strip() if self.cookie_path.exists() else self.cookie
        script = self.script
        if not await asyncio.to_thread(lambda: Path(python).is_file() and script.is_file()):
            raise RuntimeError("博主扫描组件尚未安装，请按部署说明配置。")
        process = await asyncio.create_subprocess_exec(
            python,
            str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, _ = await asyncio.wait_for(
                process.communicate(
                    json.dumps({"cookie": cookie, "sec_uid": sec_uid, "since": since}).encode()
                ),
                150,
            )
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise
        try:
            result = json.loads(out)
        except ValueError:
            raise RuntimeError("作品扫描组件未返回有效结果。") from None
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "作品列表获取失败。"))
        return result


class CreatorService:
    def __init__(self, store, settings, analysis, fetcher=None, importer=None):
        self.store, self.settings, self.analysis = store, settings, analysis
        self.db = store.db
        self.fetcher = fetcher or CreatorFetcher(settings.cookie, settings.data_dir)
        self.importer = importer or self.import_video
        self.task = None
        self.wake = asyncio.Event()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS creators (
                sec_uid TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,

                subscribed_at INTEGER NOT NULL, interval_seconds INTEGER NOT NULL DEFAULT 3600,
                last_scan_at INTEGER, last_success_at INTEGER, next_scan_at INTEGER NOT NULL,
                scan_state TEXT NOT NULL DEFAULT 'pending', last_error TEXT,
                archived INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS creator_posts (
                aweme_id TEXT PRIMARY KEY, sec_uid TEXT NOT NULL REFERENCES creators(sec_uid),
                title TEXT NOT NULL, published_at INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', session_id TEXT REFERENCES sessions(id),
                last_error TEXT, created_at INTEGER NOT NULL);
        """)

    async def start(self):
        with self.db:
            self.db.execute("UPDATE creators SET scan_state='pending' WHERE scan_state='scanning'")
            self.db.execute(
                "UPDATE creator_posts SET state='failed',"
                "last_error='导入被中断，请重试。' WHERE "
                "state='importing'"
            )
        self.task = asyncio.create_task(self.run(), name="creator-update-scanner")

    async def shutdown(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    async def add(self, value, name="", interval=3600):
        sec_uid = await resolve_profile(value)
        existing = self.db.execute("SELECT * FROM creators WHERE sec_uid=?", (sec_uid,)).fetchone()
        if existing and not existing["archived"]:
            raise ValueError("已经订阅这位博主。")
        now = int(time.time())
        with self.db:
            if existing:
                self.db.execute(
                    (
                        "UPDATE creators SET "
                        "enabled=1,archived=0,name=?,subscribed_at=?,interval_seconds=?,next_scan_at=?,last_success_at=NULL"
                        " WHERE sec_uid=?"
                    ),
                    (name.strip() or existing["name"], now, interval, now, sec_uid),
                )
            else:
                self.db.execute(
                    (
                        "INSERT INTO "
                        "creators(sec_uid,name,subscribed_at,interval_seconds,next_scan_at) "
                        "VALUES (?,?,?,?,?)"
                    ),
                    (sec_uid, name.strip(), now, interval, now),
                )
        self.wake.set()
        return sec_uid

    def list(self):
        rows = self.db.execute(
            "SELECT * FROM creators WHERE archived=0 ORDER BY subscribed_at DESC"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["url"] = "https://www.douyin.com/user/" + item["sec_uid"]
            item["post_count"] = self.db.execute(
                "SELECT COUNT(*) FROM creator_posts WHERE sec_uid=?", (item["sec_uid"],)
            ).fetchone()[0]
            result.append(item)
        return result

    def update(self, sec_uid, name=None, enabled=None, interval=None, scan=False):
        if not self.db.execute(
            "SELECT 1 FROM creators WHERE sec_uid=? AND archived=0", (sec_uid,)
        ).fetchone():
            raise KeyError(sec_uid)
        with self.db:
            for column, value in [
                ("name", name),
                ("enabled", int(enabled) if enabled is not None else None),
                ("interval_seconds", interval),
            ]:
                if value is not None:
                    self.db.execute(
                        f"UPDATE creators SET {column}=? WHERE sec_uid=?", (value, sec_uid)
                    )
            if scan or enabled is True or interval is not None:
                self.db.execute("UPDATE creators SET next_scan_at=0 WHERE sec_uid=?", (sec_uid,))
        self.wake.set()

    async def scan(self, row):
        started = int(time.time())
        with self.db:
            self.db.execute(
                "UPDATE creators SET scan_state='scanning',last_scan_at=? WHERE sec_uid=?",
                (started, row["sec_uid"]),
            )
        try:
            since = max(row["subscribed_at"], (row["last_success_at"] or 0) - 86400)
            data = await self.fetcher.fetch(row["sec_uid"], since)
            with self.db:
                for post in data["posts"]:
                    if not re.fullmatch(r"[0-9]{10,25}", post["id"]):
                        raise ValueError("抖音返回了无效的作品编号。")
                    if int(post["published_at"]) < row["subscribed_at"]:
                        continue
                    self.db.execute(
                        (
                            "INSERT OR IGNORE INTO "
                            "creator_posts(aweme_id,sec_uid,title,published_at,state,last_error,created_at)"
                            " VALUES (?,?,?,?,?,?,?)"
                        ),
                        (
                            post["id"],
                            row["sec_uid"],
                            post["title"],
                            post["published_at"],
                            "unsupported" if post.get("unsupported") else "pending",
                            "图文或无可用音轨，不进行语音转写。"
                            if post.get("unsupported")
                            else None,
                            started,
                        ),
                    )
                self.db.execute(
                    (
                        "UPDATE creators SET "
                        "scan_state='ok',last_error=NULL,last_success_at=?,next_scan_at=?,name=CASE"
                        " WHEN name='' THEN ? ELSE name END WHERE sec_uid=?"
                    ),
                    (
                        started,
                        started + row["interval_seconds"],
                        data.get("nickname", ""),
                        row["sec_uid"],
                    ),
                )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            with self.db:
                self.db.execute(
                    (
                        "UPDATE creators SET scan_state='error',last_error=?,next_scan_at=? WHERE"
                        " sec_uid=?"
                    ),
                    (
                        redact(str(error), self.settings.cookie),
                        started + row["interval_seconds"],
                        row["sec_uid"],
                    ),
                )

    async def run(self):
        while True:
            self.wake.clear()
            row = self.db.execute(
                (
                    "SELECT * FROM creators WHERE enabled=1 AND archived=0 AND "
                    "next_scan_at<=? ORDER BY next_scan_at LIMIT 1"
                ),
                (int(time.time()),),
            ).fetchone()
            if row:
                await self.scan(dict(row))
            post = self.db.execute(
                "SELECT p.* FROM creator_posts p JOIN creators c ON c.sec_uid=p.sec_uid "
                "WHERE p.state='pending' AND c.enabled=1 ORDER BY p.published_at LIMIT 1"
            ).fetchone()
            if post:
                post = dict(post)
                with self.db:
                    self.db.execute(
                        (
                            "UPDATE creator_posts SET state='importing',last_error=NULL WHERE "
                            "aweme_id=?"
                        ),
                        (post["aweme_id"],),
                    )
                try:
                    session_id = await self.importer(post)
                    with self.db:
                        self.db.execute(
                            (
                                "UPDATE creator_posts SET state='queued',"
                                "session_id=?,last_error=NULL "
                                "WHERE aweme_id=?"
                            ),
                            (session_id, post["aweme_id"]),
                        )
                    self.analysis.request(session_id)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    with self.db:
                        self.db.execute(
                            "UPDATE creator_posts SET state='failed',last_error=? WHERE aweme_id=?",
                            (redact(str(error), self.settings.cookie), post["aweme_id"]),
                        )
            if row or post:
                continue
            try:
                await asyncio.wait_for(self.wake.wait(), 30)
            except TimeoutError:
                pass

    async def import_video(self, post):
        data = await self.fetcher.fetch(post["sec_uid"], post["published_at"])
        video = next((v for v in data["posts"] if v["id"] == post["aweme_id"]), None)
        if not video or video.get("unsupported"):
            raise ValueError("作品已不可访问，或不包含可转写的视频音轨。")
        media = urlsplit(video["media_url"])
        domains = (
            "douyinvod.com",
            "snssdk.com",
            "iesdouyin.com",
            "douyincdn.com",
            "douyin.com",
            "bytecdn.cn",
            "toutiaovod.com",
            "ibytedtos.com",
        )
        if (
            media.scheme != "https"
            or not media.hostname
            or not any(media.hostname == d or media.hostname.endswith("." + d) for d in domains)
        ):
            raise ValueError("视频媒体地址不在支持的抖音域名范围内。")
        if video.get("duration_ms", 0) > 1_800_000:
            raise ValueError("目前单个视频限 30 分钟，避免占满服务器。")
        if shutil.disk_usage(self.store.data_dir).free < self.settings.min_free_bytes + 100_000_000:
            raise ValueError("磁盘余量不足，稍后释放空间后重试。")
        folder = self.store.data_dir / "video-imports"
        folder.mkdir(exist_ok=True)
        path = folder / (post["aweme_id"] + ".wav")
        process = await asyncio.create_subprocess_exec(
            self.settings.ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-rw_timeout",
            "30000000",
            "-protocol_whitelist",
            "https,http,tls,tcp,crypto",
            "-user_agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0 Safari/537.36",
            "-referer",
            "https://www.douyin.com/",
            "-i",
            video["media_url"],
            "-t",
            "1801",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            try:
                await asyncio.wait_for(process.communicate(), 240)
            except BaseException:
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
            if process.returncode != 0:
                raise RuntimeError("视频音频下载失败，可能链接已失效，请重试。")
            with wave.open(str(path)) as audio:
                if audio.getnframes() / audio.getframerate() >= 1800:
                    raise ValueError("视频音频超过 30 分钟限制。")
                creator = self.db.execute(
                    "SELECT name FROM creators WHERE sec_uid=?", (post["sec_uid"],)
                ).fetchone()
                session = self.store.create_session(
                    "post:" + post["sec_uid"],
                    post["aweme_id"],
                    video.get("nickname") or creator["name"],
                    post["title"],
                )
                writer = SegmentWriter(self.store, self.settings, session["id"])
                try:
                    while pcm := audio.readframes(480000):
                        writer.feed(pcm, utc_now())
                finally:
                    writer.close()
                self.store.finish_session(session["id"], "video_imported")
            return session["id"]
        finally:
            path.unlink(missing_ok=True)

    def posts(self, sec_uid=None, offset=0, limit=20, hide_copied=False):
        where, params = ("WHERE p.sec_uid=?", [sec_uid]) if sec_uid else ("", [])
        if hide_copied:
            where += (" AND " if where else "WHERE ") + (
                "NOT EXISTS (SELECT 1 FROM transcript_copy_events ce "
                "WHERE ce.session_id=p.session_id)"
            )
        total = self.db.execute(f"SELECT COUNT(*) FROM creator_posts p {where}", params).fetchone()[
            0
        ]
        rows = self.db.execute(
            "SELECT p.*,c.name FROM creator_posts p JOIN creators c ON c.sec_uid=p.sec_uid "
            f"{where} ORDER BY p.published_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["url"] = "https://www.douyin.com/video/" + item["aweme_id"]
            from .capture import archive_status

            item["flomo"] = archive_status(self.db, item["session_id"])
            item["analysis"] = (
                self.analysis.storage.status(item["session_id"]) if item["session_id"] else None
            )
            run = self.analysis.storage.latest(item["session_id"]) if item["session_id"] else None
            item["transcript_available"] = bool(
                run
                and self.db.execute(
                    "SELECT 1 FROM utterances WHERE run_id=? LIMIT 1", (run["id"],)
                ).fetchone()
            )
            count = self.db.execute(
                "SELECT download_count FROM transcript_downloads WHERE session_id=?",
                (item["session_id"],),
            ).fetchone()
            item["download_count"] = count[0] if count else 0
            item["copy_count"] = self.db.execute(
                "SELECT COUNT(*) FROM transcript_copy_events WHERE session_id=?",
                (item["session_id"],),
            ).fetchone()[0]
            result.append(item)
        return {"items": result, "total": total, "limit": limit, "offset": offset}
