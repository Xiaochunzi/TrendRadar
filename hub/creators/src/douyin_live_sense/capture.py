"""Durable video -> faithful transcript -> flomo queue, shared by subscriptions and Skill."""

import asyncio
import json
import os
import re
import shutil
import time
import wave
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .audio import SegmentWriter
from .capture_clients import (
    EDITOR_CHUNK_LIMIT,
    FLOMO_MEMO_LIMIT,
    CaptureError,
    FaithfulEditor,
    FlomoClient,
    UncertainWrite,
)
from .source import normalize_room
from .storage import utc_now


def clean(value):
    return str(value or "").replace("#", "＃").replace("\n", " ").strip()[:240]


def archive_status(db, session_id):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_jobs'"
    ).fetchone():
        return None
    row = db.execute(
        "SELECT id,state FROM capture_jobs WHERE session_id=? LIMIT 1", (session_id,)
    ).fetchone()
    return dict(row) if row else None


def parse_link(text):
    match = re.search(r"https?://[^\s<>\]\)]+", text)
    if not match:
        if re.fullmatch(r"BV[0-9A-Za-z]{10}", text.strip()):
            text = "https://www.bilibili.com/video/" + text.strip()
        else:
            raise ValueError("请提供抖音视频、直播间、博主主页或B站视频链接。")
    else:
        text = match[0].rstrip("。，、；！!?）")
    u = urlsplit(text)
    if (
        u.scheme not in ("http", "https")
        or u.username
        or u.password
        or u.port not in (None, 80, 443)
    ):
        raise ValueError("链接格式不受支持。")
    host = (u.hostname or "").lower()
    if host in ("b23.tv", "v.douyin.com"):
        return {"kind": "short", "url": "https://" + host + u.path}
    if host in ("www.bilibili.com", "m.bilibili.com", "bilibili.com"):
        video = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?", u.path)
        if not video:
            raise ValueError("请提供具体B站视频链接，暂不支持UP主订阅或B站直播。")
        parts = parse_qs(u.query).get("p", ["1"])
        if len(parts) != 1 or not parts[0].isdigit() or not 1 <= int(parts[0]) <= 1000:
            raise ValueError("B站分P参数无效。")
        part = int(parts[0])
        return {
            "kind": "video",
            "platform": "bilibili",
            "video_id": video[1],
            "part": part,
            "url": f"https://www.bilibili.com/video/{video[1]}?p={part}",
        }
    if host in ("www.douyin.com", "douyin.com", "live.douyin.com"):
        if host == "live.douyin.com" or "live_web_rid" in parse_qs(u.query):
            rid = normalize_room(text)
            return {"kind": "live", "room_id": rid, "url": "https://live.douyin.com/" + rid}
        video = re.fullmatch(r"/video/([0-9]{10,25})/?", u.path)
        modal = parse_qs(u.query).get("modal_id", [])
        if not video and len(modal) == 1 and re.fullmatch(r"[0-9]{10,25}", modal[0]):
            video_id = modal[0]
        elif video:
            video_id = video[1]
        else:
            if re.fullmatch(r"/user/[A-Za-z0-9_-]+/?", u.path) and not u.path.endswith("/self"):
                return {"kind": "creator", "url": "https://www.douyin.com" + u.path}
            raise ValueError("抖音链接缺少可识别的视频或直播间 ID。")
        return {
            "kind": "video",
            "platform": "douyin",
            "video_id": video_id,
            "part": 1,
            "url": "https://www.douyin.com/video/" + video_id,
        }
    raise ValueError("仅接受抖音和哔哩哔哩官方链接。")


async def resolve_link(text):
    target = parse_link(text)
    async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
        for _ in range(6):
            if target["kind"] != "short":
                if target.get("platform") == "bilibili" and target["video_id"].startswith("av"):
                    response = await client.get(
                        "https://api.bilibili.com/x/web-interface/view",
                        params={"aid": target["video_id"][2:]},
                    )
                    response.raise_for_status()
                    bvid = response.json().get("data", {}).get("bvid", "")
                    if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid):
                        raise ValueError("无法识别AV对应视频，请改发BV链接。")
                    target = parse_link(f"https://www.bilibili.com/video/{bvid}?p={target['part']}")
                return target
            r = await client.get(target["url"], headers={"User-Agent": "Mozilla/5.0"})
            location = r.headers.get("location")
            if not location:
                raise ValueError("短链接没有返回视频地址，请提供浏览器中的完整链接。")
            target = parse_link(urljoin(target["url"], location))
    raise ValueError("短链接跳转过多。")


def chunks(text, limit=EDITOR_CHUNK_LIMIT):
    """Preserve every character and order; split at nearby paragraph/sentence boundaries."""
    while text:
        end = min(len(text), limit)
        if len(text) > end:
            points = [text.rfind(mark, end // 2, end) for mark in ("\n", "。", "！", "？", "；")]
            if max(points) >= 0:
                end = max(points) + 1
        yield text[:end]
        text = text[end:]


class CaptureService:
    def __init__(self, app, editor=None, flomo_factory=None):
        self.app = app
        self.store = app.state.store
        self.db = self.store.db
        self.analysis = app.state.analysis
        self.editor = editor or FaithfulEditor()
        self.flomo_factory = flomo_factory or FlomoClient
        self.task = None
        self.wake = asyncio.Event()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS capture_settings (
                id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL,
                since TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS capture_jobs (
                id TEXT PRIMARY KEY, source_key TEXT NOT NULL UNIQUE,
                platform TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'video',
                source_url TEXT NOT NULL,
                video_id TEXT NOT NULL DEFAULT '', part INTEGER NOT NULL DEFAULT 1,
                session_id TEXT REFERENCES sessions(id), title TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '', published_at TEXT, method TEXT,
                state TEXT NOT NULL DEFAULT 'pending', raw_text TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_error TEXT,
                attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS capture_parts (
                job_id TEXT NOT NULL REFERENCES capture_jobs(id), ordinal INTEGER NOT NULL,
                raw_text TEXT NOT NULL, content TEXT, state TEXT NOT NULL DEFAULT 'pending',
                marker TEXT NOT NULL UNIQUE, memo_id TEXT, memo_url TEXT,
                PRIMARY KEY(job_id,ordinal));
        """)
        with self.db:
            # Starts from activation, not a surprise bulk export of existing history.
            self.db.execute("INSERT OR IGNORE INTO capture_settings VALUES (1,0,?)", (utc_now(),))

    def settings(self):
        return dict(self.db.execute("SELECT * FROM capture_settings WHERE id=1").fetchone())

    def enable(self, enabled):
        with self.db:
            self.db.execute("UPDATE capture_settings SET enabled=? WHERE id=1", (int(enabled),))
        self.wake.set()
        return self.settings()

    async def start(self):
        with self.db:
            self.db.execute("UPDATE capture_jobs SET state='pending' WHERE state='processing'")
            self.db.execute("UPDATE capture_parts SET state='uncertain' WHERE state='sending'")
        self.task = asyncio.create_task(self.run(), name="capture-to-flomo")

    async def shutdown(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def get(self, job_id):
        row = self.db.execute("SELECT * FROM capture_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError("归档任务不存在。")
        item = dict(row)
        item.pop("raw_text", None)
        item["parts"] = [
            dict(r)
            for r in self.db.execute(
                "SELECT ordinal,state,memo_id,memo_url FROM capture_parts "
                "WHERE job_id=? ORDER BY ordinal",
                (job_id,),
            )
        ]
        return item

    def list(self, limit=30, offset=0):
        rows = self.db.execute(
            "SELECT id FROM capture_jobs ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
        return {
            "items": [self.get(r[0]) for r in rows],
            "total": self.db.execute("SELECT COUNT(*) FROM capture_jobs").fetchone()[0],
            "settings": self.settings(),
        }

    def register(self, source_key, platform, url, video_id="", session=None, part=1, kind="video"):
        existing = self.db.execute(
            "SELECT id FROM capture_jobs WHERE source_key=?", (source_key,)
        ).fetchone()
        if existing:
            return {**self.get(existing[0]), "already_exists": True}
        job_id = uuid4().hex
        with self.db:
            self.db.execute(
                """INSERT INTO capture_jobs
                (id,source_key,platform,source_url,video_id,part,kind,session_id,title,author,
                 state,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    source_key,
                    platform,
                    url,
                    video_id,
                    part,
                    kind,
                    session["id"] if session else None,
                    session["title"] if session else "",
                    session["anchor_name"] if session else "",
                    "waiting_asr" if session else "pending",
                    utc_now(),
                    utc_now(),
                ),
            )
        self.wake.set()
        return self.get(job_id)

    def register_session(self, session_id):
        existing = self.db.execute(
            "SELECT id FROM capture_jobs WHERE session_id=?", (session_id,)
        ).fetchone()
        if existing:
            return {**self.get(existing[0]), "already_exists": True}
        session = self.store.session(session_id)
        if not session:
            raise KeyError("场次不存在。")
        room = session["room_id"]
        if room.startswith("post:"):
            return self.register(
                "douyin:" + session["source_live_id"],
                "douyin",
                "https://www.douyin.com/video/" + session["source_live_id"],
                session["source_live_id"],
                session=session,
            )
        if room == "local":
            raise ValueError("此入口仅支持直播和订阅视频。")
        return self.register(
            "live:" + session_id,
            "douyin",
            "https://live.douyin.com/" + room,
            session=session,
            kind="live",
        )

    async def submit(self, text):
        target = await resolve_link(text)
        if target["kind"] == "live":
            rid = target["room_id"]
            if self.db.execute("SELECT 1 FROM subscriptions WHERE room_id=?", (rid,)).fetchone():
                await self.app.state.subscriptions.update(rid, enabled=True, realtime=True)
            else:
                await self.app.state.subscriptions.add(rid, "", True, True)
            return {
                "kind": "live",
                "room_id": rid,
                "state": "subscribed",
                "message": (
                    "已开启直播监听，场次结束并转写完成后自动存入 flomo。"
                    if self.settings()["enabled"]
                    else "已开启直播监听；自动保存 flomo 当前已暂停。"
                ),
            }
        if target["kind"] == "creator":
            sec_uid = target["url"].rstrip("/").split("/")[-1]
            existing = self.db.execute(
                "SELECT 1 FROM creators WHERE sec_uid=? AND archived=0", (sec_uid,)
            ).fetchone()
            if existing:
                self.app.state.creators.update(sec_uid, enabled=True)
                creator = sec_uid
            else:
                creator = await self.app.state.creators.add(target["url"])
            return {
                "kind": "creator",
                "state": "subscribed",
                "creator": creator,
                "message": "已订阅博主，仅处理此后发布的新视频。",
            }
        platform, vid = target["platform"], target["video_id"]
        # Reuse subscribed video transcripts and their archive id, not a second download/ASR.
        if platform == "douyin":
            existing = self.db.execute(
                "SELECT session_id FROM creator_posts WHERE aweme_id=?", (vid,)
            ).fetchone()
            if existing and existing[0]:
                return self.register_session(existing[0])
        key = f"{platform}:{vid}" + (f":p{target['part']}" if platform == "bilibili" else "")
        return self.register(key, platform, target["url"], vid, part=target["part"])

    def discover(self):
        config = self.settings()
        if not config["enabled"]:
            return
        sessions = self.db.execute(
            """SELECT s.id FROM sessions s
            WHERE s.ended_at>=? AND s.room_id!='local'
            AND NOT EXISTS (SELECT 1 FROM capture_jobs c WHERE c.session_id=s.id)
            AND EXISTS (SELECT 1 FROM analysis_runs r WHERE r.session_id=s.id AND r.scope='session'
                AND r.state='complete' AND r.export_error IS NULL
                AND EXISTS (SELECT 1 FROM utterances u WHERE u.run_id=r.id AND u.text!=''))
            ORDER BY s.ended_at LIMIT 30""",
            (config["since"],),
        ).fetchall()
        for session in sessions:
            self.register_session(session[0])

    def update(self, job_id, **fields):
        fields["updated_at"] = utc_now()
        with self.db:
            self.db.execute(
                "UPDATE capture_jobs SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
                [*fields.values(), job_id],
            )

    async def run(self):
        while True:
            try:
                self.discover()
                ids = self.db.execute(
                    """SELECT id FROM capture_jobs WHERE state IN
                    ('pending','waiting_asr','retry') AND next_try<=?
                    ORDER BY created_at LIMIT 12""",
                    (time.time(),),
                ).fetchall()
                for job in ids:
                    await self.process(job[0])
            except asyncio.CancelledError:
                raise
            except Exception as error:
                import logging

                logging.getLogger(__name__).error("Capture queue error: %s", type(error).__name__)
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), 15)
            except TimeoutError:
                pass

    async def process(self, job_id):
        job = dict(self.db.execute("SELECT * FROM capture_jobs WHERE id=?", (job_id,)).fetchone())
        try:
            self.update(job_id, state="processing", last_error=None)
            if job["raw_text"] is None:
                if job["session_id"]:
                    session = self.store.session(job["session_id"])
                    run = self.analysis.storage.latest(job["session_id"])
                    if run is None:
                        self.analysis.request(job["session_id"])
                    if (
                        not session["ended_at"]
                        or not run
                        or run["state"] not in ("complete", "needs_attention", "needs_setup")
                    ):
                        self.update(job_id, state="waiting_asr", next_try=time.time() + 20)
                        return
                    if run["state"] != "complete" or run["export_error"]:
                        raise CaptureError("转写未成功完成，请先在原场次处理转写问题。")
                    raw = "\n".join(
                        row[0]
                        for row in self.db.execute(
                            "SELECT text FROM utterances WHERE run_id=? ORDER BY ordinal",
                            (run["id"],),
                        )
                        if row[0]
                    )
                    if not raw.strip():
                        raise CaptureError("此内容没有可保存的语音文字。")
                    post = self.db.execute(
                        "SELECT published_at FROM creator_posts WHERE session_id=?",
                        (job["session_id"],),
                    ).fetchone()
                    self.update(
                        job_id,
                        raw_text=raw,
                        title=session["title"],
                        author=session["anchor_name"],
                        published_at=str(post[0]) if post else session["started_at"],
                        method="asr",
                    )
                else:
                    await self.fetch(job)
                    refreshed = self.get(job_id)
                    if refreshed["state"] == "waiting_asr":
                        return
            job = dict(
                self.db.execute("SELECT * FROM capture_jobs WHERE id=?", (job_id,)).fetchone()
            )
            if not (job["raw_text"] or "").strip():
                raise CaptureError("此内容没有可保存的语音文字。")
            await self.publish(job)
            self.update(job_id, state="saved", last_error=None)
        except asyncio.CancelledError:
            raise
        except UncertainWrite as error:
            self.update(job_id, state="needs_review", last_error=str(error))
        except Exception as error:
            attempts = job["attempts"] + 1
            message = (
                str(error)
                if isinstance(error, CaptureError)
                else "处理失败，请检查网络、平台登录或服务配置后重试。"
            )
            self.update(
                job_id,
                state="failed" if attempts >= 3 else "retry",
                attempts=attempts,
                next_try=time.time() + 60 * (2**attempts),
                last_error=message,
            )

    async def fetch(self, job):
        folder = self.store.data_dir / "capture-media" / job["id"]
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        root = (await asyncio.to_thread(Path(__file__).resolve)).parents[2]
        python = Path(os.environ.get("DLS_MEDIA_PYTHON", str(root / ".media-venv/bin/python")))
        script = root / "deployment/media_fetcher.py"
        if shutil.disk_usage(folder).free < 1_500_000_000:
            raise CaptureError("磁盘余量不足1.5GB，已暂停下载。")
        cookie_path = self.store.data_dir / "creator-cookie.txt"
        payload = {
            "url": job["source_url"],
            "platform": job["platform"],
            "video_id": job["video_id"],
            "folder": str(folder),
            "cookie": cookie_path.read_text().strip()
            if (await asyncio.to_thread(cookie_path.exists))
            else "",
            "bilibili_cookie_file": str(self.store.data_dir / "bilibili-cookies.txt"),
        }
        process = await asyncio.create_subprocess_exec(
            str(python),
            str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), 1800)
            result = json.loads(out)
            if not result.get("ok"):
                raise CaptureError("视频获取失败：请检查抖音/B站登录状态、内容权限或链接。")
            self.update(
                job["id"],
                title=result["title"],
                author=result["author"],
                published_at=str(result["published_at"] or ""),
                method=result["method"],
            )
            if result.get("text"):
                self.update(job["id"], raw_text=result["text"])
                return
            path = await asyncio.to_thread(Path(result["audio_path"]).resolve)
            resolved_folder = await asyncio.to_thread(folder.resolve)
            if not path.is_relative_to(resolved_folder) or not await asyncio.to_thread(
                path.is_file
            ):
                raise CaptureError("下载组件没有返回本任务的音频文件。")
            wav = folder / "decoded.wav"
            await self.decode(path, wav)
            with wave.open(str(wav)) as audio:  # noqa: ASYNC240
                duration = audio.getnframes() / audio.getframerate()
                if duration > 21600:
                    raise CaptureError("单视频最长支持6小时。")
                session = self.store.create_session(
                    "post:" + job["platform"], job["video_id"], result["author"], result["title"]
                )
                writer = SegmentWriter(self.store, self.app.state.monitor.settings, session["id"])
                try:
                    while pcm := audio.readframes(480000):
                        writer.feed(pcm, utc_now())
                finally:
                    writer.close()
                self.store.finish_session(session["id"], "video_imported")
            self.analysis.request(session["id"])
            self.update(
                job["id"], session_id=session["id"], state="waiting_asr", next_try=time.time() + 20
            )
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            shutil.rmtree(folder)

    async def decode(self, path, wav):
        process = await asyncio.create_subprocess_exec(
            self.app.state.monitor.settings.ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(path),
            "-t",
            "21601",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(wav),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(process.wait(), 900)
            if process.returncode:
                raise CaptureError("音频解码失败，原视频可能没有可用音轨。")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def publish(self, job):
        job_id = job["id"]
        existing = self.db.execute(
            "SELECT COUNT(*) FROM capture_parts WHERE job_id=?", (job_id,)
        ).fetchone()[0]
        if not existing:
            with self.db:
                for i, raw in enumerate(chunks(job["raw_text"]), 1):
                    self.db.execute(
                        "INSERT INTO capture_parts(job_id,ordinal,raw_text,marker) "
                        "VALUES (?,?,?,?)",
                        (job_id, i, raw, f"DLS-{job_id}-{i}"),
                    )
        async with self.flomo_factory() as flomo:
            tags = None
            parts = self.db.execute(
                "SELECT * FROM capture_parts WHERE job_id=? ORDER BY ordinal", (job_id,)
            ).fetchall()
            for index, original in enumerate(parts):
                part = dict(original)
                if part["state"] == "saved":
                    continue
                if part["state"] in ("sending", "uncertain", "verifying"):
                    if part["memo_id"]:
                        receipt = await flomo.verify(
                            part["memo_id"], part["marker"], part["content"]
                        )
                    else:
                        found = await flomo.lookup(part["marker"])
                        if len(found) != 1:
                            raise UncertainWrite(
                                "上次写入未确认，尚未检索到唯一笔记；请先在 flomo 核对归档编号。"
                            )
                        receipt = await flomo.verify(
                            found[0]["id"], part["marker"], part["content"]
                        )
                    self.save_part(
                        job_id,
                        part["ordinal"],
                        state="saved",
                        memo_id=receipt["id"],
                        memo_url=receipt["url"],
                    )
                    continue
                if not part["content"]:
                    if tags is None:
                        tags = await flomo.tags()
                    edited = await self.editor.edit(
                        part["raw_text"],
                        {
                            "author": job["author"],
                            "title": job["title"],
                            "part": part["ordinal"],
                            "total_parts": len(parts),
                            "source_url": job["source_url"],
                            "text_method": job["method"],
                            "previous_context": parts[index - 1]["raw_text"][-300:]
                            if index
                            else "",
                            "next_context": parts[index + 1]["raw_text"][:300]
                            if index + 1 < len(parts)
                            else "",
                        },
                        tags,
                    )
                    content = self.render(job, part, edited, len(parts))
                    self.save_part(job_id, part["ordinal"], content=content)
                    part["content"] = content
                if len(part["content"]) > FLOMO_MEMO_LIMIT:
                    raise CaptureError("完整笔记超过 flomo 单条30000字上限，原稿与整理稿已保留。")
                # Check marker before each new create, including retry after editing failure.
                found = await flomo.lookup(part["marker"])
                if len(found) > 1:
                    raise UncertainWrite("同一归档编号检索到多条笔记，请先核对。")
                if found:
                    memo_id = found[0]["id"]
                else:
                    self.save_part(job_id, part["ordinal"], state="sending")
                    try:
                        memo_id = await flomo.create(part["content"])
                    except BaseException:
                        self.save_part(job_id, part["ordinal"], state="uncertain")
                        raise
                self.save_part(job_id, part["ordinal"], state="verifying", memo_id=str(memo_id))
                receipt = await flomo.verify(memo_id, part["marker"], part["content"])
                self.save_part(
                    job_id,
                    part["ordinal"],
                    state="saved",
                    memo_id=receipt["id"],
                    memo_url=receipt["url"],
                )
                await asyncio.sleep(1)  # Avoid bursts against the personal notebook API.

    def save_part(self, job_id, ordinal, **fields):
        with self.db:
            self.db.execute(
                "UPDATE capture_parts SET "
                + ",".join(k + "=?" for k in fields)
                + " WHERE job_id=? AND ordinal=?",
                [*fields.values(), job_id, ordinal],
            )

    @staticmethod
    def render(job, part, edited, total):
        title, author = clean(job["title"]), clean(job["author"])
        date = job.get("published_at") or "未记录"
        try:
            if str(date).replace(".", "", 1).isdigit():
                date = datetime.fromtimestamp(float(date), ZoneInfo("Asia/Shanghai")).strftime(
                    "%Y-%m-%d %H:%M"
                )
        except (ValueError, OverflowError):
            date = "未记录"
        selected = edited["tags"] or [
            "Inbox/抖音待整理" if job["platform"] == "douyin" else "Inbox/视频待整理"
        ]
        source = "抖音" if job["platform"] == "douyin" else "哔哩哔哩"
        label = f"（{part['ordinal']}/{total}）" if total > 1 else ""
        return (
            f"归档编号：{part['marker']}\n\n**{title}{label}**\n\n"
            f"博主：{author}\n时间（北京时间）：{clean(date)}\n"
            f"来源：{job['source_url']}\n"
            f"文字来源：{'平台字幕' if job['method'] == 'subtitle' else '语音转写'}，"
            "仅忠实整理，未核实发言者主张。\n\n"
            + edited["text"]
            + "\n\n"
            + " ".join("#" + t for t in [*selected, "Resources/" + source])
        )


router = APIRouter(prefix="/api/capture")


class LinkRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4096)


class ToggleRequest(BaseModel):
    enabled: bool


@router.get("/jobs")
async def jobs(
    request: Request, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)
):
    return request.app.state.capture.list(limit, offset)


@router.post("/jobs", status_code=202)
async def submit(request: Request, body: LinkRequest):
    try:
        return await request.app.state.capture.submit(body.url)
    except (ValueError, KeyError) as error:
        raise HTTPException(400, str(error)) from error
    except httpx.HTTPError as error:
        raise HTTPException(400, "链接解析失败，请检查网络或提供完整视频链接。") from error


@router.get("/jobs/{job_id}")
async def job(request: Request, job_id: str):
    try:
        return request.app.state.capture.get(job_id)
    except KeyError as error:
        raise HTTPException(404, "归档任务不存在。") from error


@router.get("/jobs/{job_id}/text")
async def raw_text(request: Request, job_id: str):
    from fastapi.responses import PlainTextResponse

    row = request.app.state.store.db.execute(
        "SELECT raw_text,author,title,source_url FROM capture_jobs WHERE id=?", (job_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "归档任务不存在。")
    header = f"博主：{row['author']}\n标题：{row['title']}\n来源：{row['source_url']}\n\n"
    return PlainTextResponse(header + (row["raw_text"] or "文字尚未就绪。"))


@router.post("/jobs/{job_id}/retry", status_code=202)
async def retry(request: Request, job_id: str):
    service = request.app.state.capture
    try:
        item = service.get(job_id)
    except KeyError as error:
        raise HTTPException(404, "归档任务不存在。") from error
    if item["state"] not in ("failed", "needs_review", "retry"):
        raise HTTPException(409, "任务正在处理或已保存，无需重试。")
    service.update(job_id, state="pending", attempts=0, next_try=0)
    service.wake.set()
    return service.get(job_id)


@router.post("/sessions/{session_id}", status_code=202)
async def archive_session(request: Request, session_id: str):
    try:
        return request.app.state.capture.register_session(session_id)
    except (KeyError, ValueError) as error:
        raise HTTPException(400, str(error)) from error


@router.patch("/settings")
async def configure(request: Request, body: ToggleRequest):
    return request.app.state.capture.enable(body.enabled)
