import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from douyin_live_sense.analysis import AnalysisService
from douyin_live_sense.app import create_app
from douyin_live_sense.creators import CreatorService, profile_id
from douyin_live_sense.monitor import Monitor
from douyin_live_sense.storage import Storage

UID = "MS4wLjABAAAAtestcreator1234567890"


class FakeFetcher:
    def __init__(self, posts=None, fail=False):
        self.posts, self.fail, self.calls = posts or [], fail, []

    async def fetch(self, uid, since):
        self.calls.append((uid, since))
        if self.fail:
            raise RuntimeError("测试扫描失败")
        return {"nickname": "测试博主", "posts": self.posts}


def test_profile_normalization_and_reject_other_links():
    assert profile_id("https://www.douyin.com/user/" + UID + "?from=test") == UID
    assert profile_id(UID) == UID
    for link in [
        "https://evil.test/user/" + UID,
        "https://live.douyin.com/123",
        "https://www.douyin.com/video/123",
        "http://www.douyin.com/user/" + UID,
    ]:
        with pytest.raises(ValueError):
            profile_id(link)


async def test_only_new_posts_dedup_and_scan_failure(settings):
    store = Storage(settings.data_dir)
    fetcher = FakeFetcher()
    service = CreatorService(store, settings, SimpleNamespace(), fetcher=fetcher)
    uid = await service.add(UID, interval=900)
    subscribed = service.list()[0]["subscribed_at"]
    fetcher.posts = [
        {"id": "1234567890123456001", "title": "旧视频", "published_at": subscribed - 1},
        {"id": "1234567890123456002", "title": "新视频", "published_at": subscribed + 1},
        {
            "id": "1234567890123456003",
            "title": "图文",
            "published_at": subscribed + 2,
            "unsupported": True,
        },
    ]
    row = dict(store.db.execute("SELECT * FROM creators").fetchone())
    await service.scan(row)
    await service.scan(dict(store.db.execute("SELECT * FROM creators").fetchone()))
    posts = store.db.execute("SELECT * FROM creator_posts ORDER BY aweme_id").fetchall()
    assert [p["title"] for p in posts] == ["新视频", "图文"]
    assert posts[1]["state"] == "unsupported"
    assert service.list()[0]["scan_state"] == "ok"
    fetcher.fail = True
    await service.scan(dict(store.db.execute("SELECT * FROM creators").fetchone()))
    assert service.list()[0]["scan_state"] == "error"
    assert store.db.execute("SELECT COUNT(*) FROM creator_posts").fetchone()[0] == 2
    with pytest.raises(ValueError):
        await service.add(UID)
    service.update(uid, enabled=False)
    assert not service.list()[0]["enabled"]
    store.close()


async def test_import_queue_reuses_shared_analysis_once(settings):
    store = Storage(settings.data_dir)
    requested = []
    analysis = SimpleNamespace(request=lambda session_id: requested.append(session_id))
    fetcher = FakeFetcher()

    async def importer(post):
        return store.create_session("post:" + UID, post["aweme_id"], "测试博主", post["title"])[
            "id"
        ]

    service = CreatorService(store, settings, analysis, fetcher=fetcher, importer=importer)
    await service.add(UID, interval=900)
    fetcher.posts = [
        {"id": "1234567890123456004", "title": "新作品", "published_at": int(time.time()) + 1}
    ]
    await service.start()
    deadline = time.monotonic() + 2
    while not requested:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)
    service.update(UID, scan=True)
    await asyncio.sleep(0.05)
    assert len(requested) == 1
    assert store.db.execute("SELECT state FROM creator_posts").fetchone()[0] == "queued"
    await service.shutdown()
    store.close()


def test_creator_api_cookie_privacy_archive_and_video_separation(settings, monkeypatch):
    monkeypatch.setattr(
        "douyin_live_sense.creators.CreatorFetcher.fetch", FakeFetcher(fail=True).fetch
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.get("/creators.html").status_code == 200
        assert client.get("/api/creator-settings").json() == {"cookie_configured": False}
        assert client.put("/api/creator-settings", json={"cookie": "invalid"}).status_code == 400
        assert (
            client.put(
                "/api/creator-settings", json={"cookie": "sessionid=test-secret\r\nInjected=x"}
            ).status_code
            == 400
        )
        result = client.put("/api/creator-settings", json={"cookie": "sessionid=test-secret"})
        assert result.status_code == 200 and "test-secret" not in result.text
        assert client.get("/api/creator-settings").json() == {"cookie_configured": True}
        assert (settings.data_dir / "creator-cookie.txt").stat().st_mode & 0o777 == 0o600
        assert (
            client.post("/api/creators", json={"profile": UID, "interval_seconds": 1}).status_code
            == 422
        )
        added = client.post("/api/creators", json={"profile": UID, "name": "测试博主"})
        assert added.status_code == 201
        assert client.patch("/api/creators/" + UID, json={"enabled": False}).status_code == 200
        assert client.get("/api/creator-posts").json()["total"] == 0
        assert client.post("/api/creators/missing/scan").status_code == 404
        assert client.delete("/api/creators/" + UID).status_code == 200
        assert client.get("/api/creators").json() == []
        assert client.post("/api/creators", json={"profile": UID}).status_code == 201
        assert client.get("/api/library").json()["total"] == 0
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert len(client.get("/api/creators").json()) == 1
        assert client.get("/api/creator-settings").json()["cookie_configured"]


async def test_video_ingestion_shared_transcript_and_audio_cleanup(settings, monkeypatch):
    import wave
    from array import array
    from dataclasses import replace
    from pathlib import Path

    from test_analysis import FixtureWorker, process_all

    from douyin_live_sense.retention import purge_transcribed_audio
    from douyin_live_sense.transcripts import export_run

    settings = replace(settings, segment_seconds=4)
    store = Storage(settings.data_dir)
    monitor = Monitor(store, settings)
    analysis = AnalysisService(monitor, settings, FixtureWorker(settings.data_dir))
    post_id = "1234567890123456010"
    fetcher = FakeFetcher(
        [
            {
                "id": post_id,
                "title": "视频口播测试",
                "published_at": int(time.time()) + 1,
                "duration_ms": 4000,
                "media_url": "https://v3-web.douyinvod.com/test.mp4",
            }
        ]
    )
    service = CreatorService(store, settings, analysis, fetcher=fetcher)
    await service.add(UID)
    await service.scan(dict(store.db.execute("SELECT * FROM creators").fetchone()))

    class Process:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def decode(*args, **kwargs):
        path = Path(args[-1])
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(array("h", [1]).tobytes() * 64000)
        return Process()

    monkeypatch.setattr("douyin_live_sense.creators.asyncio.create_subprocess_exec", decode)
    post = dict(store.db.execute("SELECT * FROM creator_posts").fetchone())
    session_id = await service.import_video(post)
    assert store.session(session_id)["room_id"].startswith("post:")
    assert store.totals(session_id)[1] == 4
    assert not list((settings.data_dir / "video-imports").glob("*.wav"))
    run = analysis.request(session_id)
    process_all(analysis.storage, analysis.storage.run(run["id"]), settings)
    documents = export_run(analysis.storage, analysis.storage.run(run["id"]))
    assert "普通话测试" in documents["txt"].read_text()
    assert purge_transcribed_audio(analysis)[0] == 1
    assert not list((settings.data_dir / "audio").rglob("*.wav"))
    assert "普通话测试" in documents["txt"].read_text()
    store.close()


def test_creator_gateway_headers_use_cookie_visitor_identity():
    import runpy
    from pathlib import Path

    helper = runpy.run_path(str(Path(__file__).parents[1] / "deployment" / "creator_fetcher.py"))
    headers = helper["visitor_headers"]("UIFID_TEMP=temporary; UIFID=visitor; sessionid=secret")
    assert headers == {"uifid": "visitor", "x-tt-argus": "1"}
    assert "secret" not in str(headers)
    assert helper["visitor_headers"]("UIFID_TEMP=temporary") == {
        "uifid": "temporary",
        "x-tt-argus": "1",
    }
    assert helper["visitor_headers"]("sessionid=secret") == {}
