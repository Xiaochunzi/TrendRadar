import asyncio
import base64
import binascii
import json
import secrets
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .analysis import AnalysisService
from .analysis_audio import read_sources, wav_bytes
from .config import Settings
from .capture import CaptureService, archive_status, router as capture_router
from .creators import CreatorService
from .monitor import Monitor, MonitorConflict
from .source import NeedsAttention
from .storage import InstanceLock, Storage, utc_now
from .subscriptions import SubscriptionManager
from .transcripts import chronological, speaker_label


class StartRequest(BaseModel):
    room: str = Field(min_length=1, max_length=2048)
    realtime_analysis: bool = False


class RealtimeRequest(BaseModel):
    enabled: bool


class AnalysisRequest(BaseModel):
    retry: bool = False


class SegmentAnalysisRequest(BaseModel):
    reanalyse: bool = False
    retry: bool = False


class CreatorRequest(BaseModel):
    profile: str = Field(min_length=1, max_length=4096)
    name: str = Field(default="", max_length=120)
    interval_seconds: int = Field(default=3600, ge=900, le=86400)


class CreatorUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=900, le=86400)


class TranscriptCopyRequest(BaseModel):
    event_id: UUID


class TranscriptDownloadRequest(BaseModel):
    format: str = Field(default="txt", pattern="^(txt|md|jsonl)$")


class SubscriptionRequest(BaseModel):
    room: str = Field(min_length=1, max_length=2048)
    name: str = Field(default="", max_length=120)
    enabled: bool = True
    realtime_analysis: bool = True


class SubscriptionUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    realtime_analysis: bool | None = None


def create_app(
    settings: Settings | None = None,
    monitor: Monitor | None = None,
    analysis: AnalysisService | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = monitor.store if monitor else None
        instance_lock = None
        try:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            instance_lock = InstanceLock(store.data_dir if store else settings.data_dir)
            store = store or Storage(settings.data_dir)
            app.state.monitor = monitor or Monitor(store, settings)
            app.state.store = store
            await app.state.monitor.restore()
            app.state.analysis = analysis or AnalysisService(app.state.monitor, settings)
            app.state.subscriptions = SubscriptionManager(store, settings, app.state.monitor)
            await app.state.subscriptions.restore()
            app.state.subscriptions.analysis = app.state.analysis
            app.state.analysis.subscriptions = app.state.subscriptions
            await app.state.analysis.start()
            app.state.creators = CreatorService(store, settings, app.state.analysis)
            await app.state.creators.start()
            app.state.capture = CaptureService(app)
            await app.state.capture.start()
            try:
                yield
            finally:
                await app.state.capture.shutdown()
                await app.state.creators.shutdown()
                await app.state.subscriptions.shutdown()
                await app.state.monitor.shutdown()
                await app.state.analysis.shutdown()
        finally:
            if instance_lock:
                instance_lock.close()
            if not monitor and store:
                store.close()

    app = FastAPI(title="抖音直播监听守卫", lifespan=lifespan)
    app.include_router(capture_router)
    allowed_hosts = ["127.0.0.1", "localhost"]
    allowed_hosts.extend(x.strip() for x in os.environ.get("DLS_ALLOWED_HOSTS", "").split(",") if x.strip())
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    access_path = os.environ.get("DLS_ACCESS_FILE")
    access = json.loads(Path(access_path).read_text()) if access_path else None

    @app.middleware("http")
    async def local_only(request, call_next):
        # Bind to loopback and reject cross-origin mutations from unrelated websites.
        # Local browser requests have a matching Origin or no Origin.
        if access is not None:
            from fastapi.responses import JSONResponse

            valid = False
            try:
                scheme, encoded = request.headers.get("authorization", "").split(" ", 1)
                supplied = base64.b64decode(encoded, validate=True).decode("utf-8")
                expected = access["username"] + ":" + access["password"]
                valid = scheme.lower() == "basic" and secrets.compare_digest(
                    supplied.encode(), expected.encode()
                )
            except (ValueError, UnicodeError, binascii.Error):
                pass
            if not valid:
                return JSONResponse(
                    {"detail": "请登录管理页面。"}, status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="Douyin Live Sense", charset="UTF-8"'},
                )
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
            if origin not in {
                f"{request.url.scheme}://{request.headers.get('host', '')}",
                os.environ.get("DLS_PUBLIC_ORIGIN", ""),
            }:
                from fastapi.responses import JSONResponse

                return JSONResponse({"detail": "不允许来自其他网站的操作。"}, status_code=403)
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    @app.get("/api/creator-settings")
    async def creator_settings():
        path = settings.data_dir / "creator-cookie.txt"
        return {
            "cookie_configured": bool(path.exists() and path.read_text().strip())
            or bool(settings.cookie)
        }

    @app.put("/api/creator-settings")
    async def set_creator_cookie(body: dict):
        cookie = body.get("cookie", "")
        if (
            not isinstance(cookie, str)
            or len(cookie) > 32768
            or "\n" in cookie
            or "\r" in cookie
            or "=" not in cookie
        ):
            raise HTTPException(400, "请粘贴完整的抖音请求 Cookie，不要包含换行。")
        if cookie.lower().startswith("cookie:"):
            cookie = cookie.split(":", 1)[1].strip()
        path = settings.data_dir / "creator-cookie.txt"
        temporary = path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as output:
            output.write(cookie.strip())
        temporary.replace(path)
        with app.state.store.db:
            app.state.store.db.execute(
                "UPDATE creators SET next_scan_at=0 WHERE enabled=1 AND archived=0"
            )
        app.state.creators.wake.set()
        return {"saved": True}

    @app.get("/api/creators")
    async def list_creators():
        return app.state.creators.list()

    @app.post("/api/creators", status_code=201)
    async def add_creator(body: CreatorRequest):
        try:
            uid = await app.state.creators.add(body.profile, body.name, body.interval_seconds)
            return next(c for c in app.state.creators.list() if c["sec_uid"] == uid)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.patch("/api/creators/{sec_uid}")
    async def update_creator(sec_uid: str, body: CreatorUpdate):
        try:
            app.state.creators.update(sec_uid, body.name, body.enabled, body.interval_seconds)
            return {"updated": True}
        except KeyError as error:
            raise HTTPException(404, "订阅不存在。") from error

    @app.delete("/api/creators/{sec_uid}")
    async def remove_creator(sec_uid: str):
        try:
            app.state.creators.update(sec_uid, enabled=False)
            with app.state.store.db:
                app.state.store.db.execute(
                    "UPDATE creators SET archived=1 WHERE sec_uid=?", (sec_uid,)
                )
            return {"removed": True, "history_preserved": True}
        except KeyError as error:
            raise HTTPException(404, "订阅不存在。") from error

    @app.post("/api/creators/{sec_uid}/scan", status_code=202)
    async def scan_creator(sec_uid: str):
        try:
            app.state.creators.update(sec_uid, scan=True)
            return {"queued": True}
        except KeyError as error:
            raise HTTPException(404, "订阅不存在。") from error

    @app.get("/api/creator-posts")
    async def creator_posts(
        hide_copied: bool = False,
        sec_uid: str | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
    ):
        return app.state.creators.posts(sec_uid, offset, limit, hide_copied)

    @app.post("/api/creator-posts/{aweme_id}/retry", status_code=202)
    async def retry_creator_post(aweme_id: str):
        service = app.state.creators
        row = service.db.execute(
            "SELECT * FROM creator_posts WHERE aweme_id=?", (aweme_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "作品不存在。")
        if row["session_id"]:
            app.state.analysis.request(row["session_id"], retry=True)
        elif row["state"] == "failed":
            with service.db:
                service.db.execute(
                    "UPDATE creator_posts SET state='pending',last_error=NULL WHERE aweme_id=?",
                    (aweme_id,),
                )
            service.wake.set()
        else:
            raise HTTPException(409, "作品正在处理或不支持语音转写。")
        return {"queued": True}

    @app.get("/api/subscriptions")
    async def subscriptions():
        return app.state.subscriptions.list()

    @app.post("/api/subscriptions", status_code=201)
    async def add_subscription(body: SubscriptionRequest):
        try:
            room = await app.state.subscriptions.add(
                body.room, body.name, body.enabled, body.realtime_analysis
            )
            return next(x for x in app.state.subscriptions.list() if x["room_id"] == room)
        except (ValueError, NeedsAttention) as error:
            raise HTTPException(400, str(error)) from error

    @app.patch("/api/subscriptions/{room_id}")
    async def update_subscription(room_id: str, body: SubscriptionUpdate):
        try:
            await app.state.subscriptions.update(
                room_id, body.name, body.enabled, body.realtime_analysis
            )
            return next(x for x in app.state.subscriptions.list() if x["room_id"] == room_id)
        except KeyError as error:
            raise HTTPException(404, "订阅不存在。") from error
        except (ValueError, NeedsAttention) as error:
            raise HTTPException(400, str(error)) from error

    @app.delete("/api/subscriptions/{room_id}")
    async def delete_subscription(room_id: str):
        try:
            await app.state.subscriptions.remove(room_id)
            return {"removed": True, "history_preserved": True}
        except KeyError as error:
            raise HTTPException(404, "订阅不存在。") from error

    @app.get("/api/library")
    async def library(
        hide_copied: bool = False,
        room_id: str | None = None,
        limit: int = Query(30, ge=1, le=100),
        offset: int = Query(0, ge=0),
        state: str = Query("all", pattern="^(all|live|history)$"),
    ):
        store = app.state.store
        active = {
            m.session["id"]: m
            for m in app.state.subscriptions.monitors.values()
            if m.enabled and m.session
        }
        conditions, params = (["room_id=?"], [room_id]) if room_id else ([], [])
        conditions.append("room_id NOT LIKE 'post:%'")
        if hide_copied:
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM transcript_copy_events ce "
                "WHERE ce.session_id=sessions.id)"
            )
        if state != "all":
            placeholders = ",".join("?" for _ in active) or "NULL"
            if state == "live":
                conditions.append(f"id IN ({placeholders})")
            elif active:
                conditions.append(f"id NOT IN ({placeholders})")
            params.extend(active)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        total = store.db.execute(f"SELECT COUNT(*) FROM sessions {where}", params).fetchone()[0]
        rows = store.db.execute(
            f"SELECT * FROM sessions {where} ORDER BY started_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["flomo"] = archive_status(store.db, item["id"])
            item["segment_count"], item["duration_seconds"] = store.totals(item["id"])
            downloaded = store.db.execute(
                "SELECT download_count FROM transcript_downloads WHERE session_id=?", (item["id"],)
            ).fetchone()
            item["download_count"] = downloaded[0] if downloaded else 0
            item["copy_count"] = store.db.execute(
                "SELECT COUNT(*) FROM transcript_copy_events WHERE session_id=?", (item["id"],)
            ).fetchone()[0]
            item["audio_remaining"] = store.db.execute(
                "SELECT COUNT(*) FROM segments s LEFT JOIN audio_purges p ON p.segment_id=s.id "
                "WHERE s.session_id=? AND s.state='ready' AND p.segment_id IS NULL",
                (item["id"],),
            ).fetchone()[0]
            monitor = active.get(item["id"])
            item["recording"] = bool(monitor and monitor.state == "recording")
            item["recording_state"] = (
                monitor.state if monitor else ("finished" if item["ended_at"] else "interrupted")
            )
            item["analysis"] = app.state.analysis.storage.status(item["id"])
            run = app.state.analysis.storage.latest(item["id"])
            item["transcript_available"] = bool(
                run
                and store.db.execute(
                    "SELECT 1 FROM utterances WHERE run_id=? LIMIT 1", (run["id"],)
                ).fetchone()
            )
            result.append(item)
        return {"items": result, "total": total, "offset": offset, "limit": limit}

    @app.get("/api/monitor")
    async def get_monitor():
        return app.state.monitor.status()

    @app.post("/api/monitor/start")
    async def start_monitor(body: StartRequest):
        try:
            result = await app.state.monitor.start(body.room, body.realtime_analysis)
            app.state.analysis.sync_live()
            return result
        except MonitorConflict as error:
            raise HTTPException(409, str(error)) from error
        except (ValueError, NeedsAttention) as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/monitor/stop")
    async def stop_monitor():
        previous = app.state.monitor.status()
        result = await app.state.monitor.stop()
        if previous["realtime_analysis"] and previous["session_id"]:
            app.state.analysis.request(previous["session_id"])
        app.state.analysis.sync_live()
        return result

    @app.websocket("/api/local/audio")
    async def local_audio(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host", "")
        if origin and origin != f"http://{host}":
            await websocket.close(code=1008)
            return
        source = websocket.query_params.get("source", "microphone")
        realtime = websocket.query_params.get("realtime", "false") == "true"
        await websocket.accept()
        try:
            status = await app.state.monitor.start_local(source, realtime)
        except (MonitorConflict, ValueError) as error:
            await websocket.send_json({"error": str(error)})
            await websocket.close()
            return
        await websocket.send_json({"session_id": status["session_id"], "source": status["source"]})
        app.state.analysis.sync_live()
        error_message = None
        try:
            while True:
                try:
                    message = await asyncio.wait_for(
                        websocket.receive(), app.state.monitor.settings.idle_seconds
                    )
                except TimeoutError:
                    error_message = "长时间未收到音频，已结束本机录音。"
                    break
                if message["type"] == "websocket.disconnect":
                    break
                data = message.get("bytes")
                if data:
                    try:
                        app.state.monitor.feed_local(data)
                    except NeedsAttention as error:
                        error_message = str(error)
                        break
        except WebSocketDisconnect:
            pass
        finally:
            previous = app.state.monitor.status()
            await app.state.monitor.stop_local("stopped")
            app.state.analysis.sync_live()
            if previous["realtime_analysis"] and previous["session_id"]:
                app.state.analysis.request(previous["session_id"])
            if error_message:
                try:
                    await websocket.send_json({"error": error_message})
                    await websocket.close()
                except (RuntimeError, WebSocketDisconnect):
                    pass

    @app.get("/api/analysis/status")
    async def get_analysis_status():
        return app.state.analysis.status()

    @app.get("/api/analysis/queue")
    async def get_queue(
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return app.state.analysis.queue(limit, offset)

    @app.put("/api/analysis/realtime")
    async def set_realtime(body: RealtimeRequest):
        try:
            return await app.state.analysis.set_realtime(body.enabled)
        except MonitorConflict as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/analysis/requests")
    async def get_analysis_requests(
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        service = app.state.analysis
        return service.storage.requests(service.current_job, limit, offset)

    @app.get("/api/analysis/requests/{run_id}/segments")
    async def get_request_segments(
        run_id: str,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        service = app.state.analysis
        try:
            return service.storage.request_segments(run_id, service.current_job, limit, offset)
        except KeyError as error:
            raise HTTPException(404, "分析请求不存在。") from error

    @app.post("/api/sessions/{session_id}/analysis")
    async def start_analysis(session_id: str, body: AnalysisRequest | None = None):
        try:
            return app.state.analysis.request(session_id, body.retry if body else False)
        except KeyError as error:
            raise HTTPException(404, "场次不存在。") from error

    @app.get("/api/sessions/{session_id}/analysis")
    async def get_analysis(session_id: str):
        if not app.state.store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        return app.state.analysis.storage.status(session_id)

    @app.get("/api/sessions/{session_id}/utterances")
    async def get_utterances(
        session_id: str,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ):
        if not app.state.store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        storage = app.state.analysis.storage
        run = storage.latest(session_id)
        rows = storage.utterances(run["id"], after, limit) if run else []
        numbers = {p["id"]: p["number"] for p in storage.profiles(run["id"])} if run else {}
        return utterance_page(run, rows, numbers, after)

    def utterance_page(run, rows, numbers, after):
        cursor = max((row["ordinal"] for row in rows), default=after)
        for row in rows:
            row["speaker_label"] = speaker_label(row, numbers)
            row["cross_segment"] = len({source["segment_id"] for source in row["sources"]}) > 1
        return {
            "run_id": run["id"] if run else None,
            "items": sorted(rows, key=chronological),
            "next_cursor": cursor,
        }

    def require_segment(segment_id: str):
        segment = app.state.store.segment(segment_id)
        if not segment:
            raise HTTPException(404, "切片不存在。")
        if segment["state"] != "ready":
            raise HTTPException(409, "切片尚未保存完成。")
        return segment

    @app.post("/api/segments/{segment_id}/analysis")
    async def start_segment_analysis(segment_id: str, body: SegmentAnalysisRequest | None = None):
        segment = require_segment(segment_id)
        if app.state.store.db.execute(
            "SELECT 1 FROM segments s JOIN audio_purges p ON p.segment_id=s.id "
            "WHERE s.session_id=? AND s.epoch_id=? AND s.sequence BETWEEN ? AND ? LIMIT 1",
            (
                segment["session_id"],
                segment["epoch_id"],
                segment["sequence"] - 1,
                segment["sequence"] + 1,
            ),
        ).fetchone():
            raise HTTPException(410, "原录音或相邻片段已清理，不能重新转写；已保存文字仍可下载。")
        body = body or SegmentAnalysisRequest()
        return app.state.analysis.request_segment(segment_id, body.reanalyse, body.retry)

    @app.get("/api/segments/{segment_id}/analysis")
    async def get_segment_analysis(segment_id: str):
        require_segment(segment_id)
        return app.state.analysis.storage.segment_status(segment_id)

    @app.get("/api/segments/{segment_id}/utterances")
    async def get_segment_utterances(
        segment_id: str,
        scope: Annotated[str, Query(pattern="^(session|segment)$")] = "session",
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ):
        require_segment(segment_id)
        storage = app.state.analysis.storage
        run, rows = storage.segment_utterances(segment_id, scope, after, limit)
        numbers = {p["id"]: p["number"] for p in storage.profiles(run["id"])} if run else {}
        return utterance_page(run, rows, numbers, after)

    @app.get("/api/segments/{segment_id}/transcript")
    async def get_segment_transcript(
        segment_id: str,
        format: Annotated[str, Query(pattern="^(txt|md|jsonl)$")] = "txt",
    ):
        require_segment(segment_id)
        run = app.state.analysis.storage.latest_segment(segment_id, completed=True)
        if not run:
            raise HTTPException(404, "此切片尚无完成的单片复核结果。")
        return transcript_response(run, format, f"{segment_id}-review-v{run['revision']}")

    @app.get("/api/utterances/{utterance_id}/audio")
    async def get_utterance_audio(utterance_id: str):
        row = app.state.analysis.storage.utterance(utterance_id)
        if not row:
            raise HTTPException(404, "发言不存在。")
        try:
            pcm = read_sources(app.state.store.data_dir, row["sources"])
        except FileNotFoundError as error:
            raise HTTPException(404, "原始音频文件已不存在。") from error
        return Response(wav_bytes(pcm), media_type="audio/wav")

    @app.get("/api/sessions/{session_id}/transcript")
    async def get_transcript(
        session_id: str,
        format: Annotated[str, Query(pattern="^(txt|md|jsonl)$")] = "txt",
    ):
        run = app.state.analysis.storage.latest(session_id)
        if not run:
            raise HTTPException(404, "此场次尚未请求分析。")
        return transcript_response(run, format, session_id)

    @app.post("/api/sessions/{session_id}/transcript/copy")
    async def record_transcript_copy(session_id: str, body: TranscriptCopyRequest):
        store = app.state.store
        if not store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        run = app.state.analysis.storage.latest(session_id)
        if (
            not run
            or not store.db.execute(
                "SELECT 1 FROM utterances WHERE run_id=? LIMIT 1", (run["id"],)
            ).fetchone()
        ):
            raise HTTPException(409, "尚无可复制的文字稿。")
        event_id = str(body.event_id)
        existing = store.db.execute(
            "SELECT session_id FROM transcript_copy_events WHERE id=?", (event_id,)
        ).fetchone()
        if existing and existing["session_id"] != session_id:
            raise HTTPException(409, "复制记录编号已用于其他场次。")
        with store.db:
            store.db.execute(
                "INSERT OR IGNORE INTO transcript_copy_events VALUES (?,?,?)",
                (event_id, session_id, utc_now()),
            )
        count = store.db.execute(
            "SELECT COUNT(*) FROM transcript_copy_events WHERE session_id=?", (session_id,)
        ).fetchone()[0]
        return {"copy_count": count}

    @app.post("/api/sessions/{session_id}/transcript/download")
    async def download_transcript(session_id: str, body: TranscriptDownloadRequest):
        if not app.state.store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        run = app.state.analysis.storage.latest(session_id)
        if (
            not run
            or not app.state.store.db.execute(
                "SELECT 1 FROM utterances WHERE run_id=? LIMIT 1", (run["id"],)
            ).fetchone()
        ):
            raise HTTPException(409, "尚无可下载的文字稿。")
        response = transcript_response(run, body.format, session_id)
        with app.state.store.db:
            app.state.store.db.execute(
                "INSERT INTO transcript_downloads(session_id,download_count) VALUES (?,1) "
                "ON CONFLICT(session_id) DO UPDATE SET download_count=download_count+1",
                (session_id,),
            )
        response.headers["Cache-Control"] = "no-store"
        return response

    def transcript_response(run: dict, format: str, filename: str):
        try:
            paths = app.state.analysis.export(run)
        except OSError as error:
            raise HTTPException(
                503, "文档暂时无法保存，请检查磁盘；分析记录仍在数据库中。"
            ) from error
        return FileResponse(
            paths[format], media_type="text/plain; charset=utf-8", filename=f"{filename}.{format}"
        )

    @app.get("/api/sessions")
    async def get_sessions(
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return app.state.store.sessions(limit, offset)

    @app.get("/api/sessions/{session_id}/segments")
    async def get_segments(
        session_id: str,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        around: Annotated[int | None, Query(ge=1)] = None,
    ):
        if not app.state.store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        if around is not None:
            count = app.state.store.db.execute(
                "SELECT COUNT(*) FROM segments WHERE session_id=? AND state='ready' AND sequence<?",
                (session_id, around),
            ).fetchone()[0]
            offset = count // limit * limit
        segments = app.state.analysis.storage.segment_summaries(
            app.state.store.segments(session_id, limit, offset)
        )
        for segment in segments:
            segment["page_offset"] = offset
            segment["audio_deleted"] = bool(
                app.state.store.db.execute(
                    "SELECT 1 FROM audio_purges WHERE segment_id=?", (segment["id"],)
                ).fetchone()
            )
        return segments

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str):
        session = app.state.store.session(session_id)
        if not session:
            raise HTTPException(404, "场次不存在。")
        session["segment_count"], session["duration_seconds"] = app.state.store.totals(session_id)
        return session

    @app.get("/api/sessions/{session_id}/events")
    async def get_events(session_id: str):
        if not app.state.store.session(session_id):
            raise HTTPException(404, "场次不存在。")
        return app.state.store.events(session_id)

    @app.get("/api/segments/{segment_id}/audio")
    async def get_audio(segment_id: str, download: bool = False):
        segment = app.state.store.segment(segment_id)
        if not segment or segment["state"] != "ready":
            raise HTTPException(404, "音频不存在或尚未保存完成。")
        path = app.state.store.segment_path(segment)
        if app.state.store.db.execute(
            "SELECT 1 FROM audio_purges WHERE segment_id=?", (segment_id,)
        ).fetchone():
            raise HTTPException(410, "录音已在转写成功后自动清理，文字稿仍可下载。")
        if not path.is_file():
            raise HTTPException(404, "音频文件已不存在。")
        return FileResponse(
            path,
            media_type="audio/wav",
            filename=path.name if download else None,
        )

    static = Path(__file__).parent / "static"

    @app.get("/")
    async def dashboard():
        return FileResponse(static / "dashboard.html")

    app.mount("/", StaticFiles(directory=static, html=True), name="web")
    return app
