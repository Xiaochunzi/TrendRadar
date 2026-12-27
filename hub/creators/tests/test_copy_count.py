from uuid import uuid4

from fastapi.testclient import TestClient
from test_retention import prepared

from douyin_live_sense.analysis import AnalysisService
from douyin_live_sense.app import create_app
from douyin_live_sense.monitor import Monitor


def test_copy_count_is_separate_idempotent_and_persistent(settings):
    store, storage, run, _ = prepared(settings)
    session_id = run["session_id"]
    monitor = Monitor(store, settings)
    service = AnalysisService(
        monitor, settings, readiness=lambda: {"ready": False, "reason": "test"}
    )
    app = create_app(settings, monitor, service)
    with TestClient(app, base_url="http://127.0.0.1") as client:

        def item():
            return client.get("/api/library").json()["items"][0]

        url = f"/api/sessions/{session_id}/transcript"
        assert item()["copy_count"] == 0 and item()["download_count"] == 0
        assert client.get(url).status_code == 200
        assert item()["copy_count"] == 0
        event = {"event_id": str(uuid4())}
        assert client.post(url + "/copy", json=event).json()["copy_count"] == 1
        assert client.post(url + "/copy", json=event).json()["copy_count"] == 1
        assert client.post(url + "/copy", json={"event_id": str(uuid4())}).json()["copy_count"] == 2
        assert item()["copy_count"] == 2 and item()["download_count"] == 0
        hidden = client.get("/api/library?hide_copied=true&limit=1").json()
        assert hidden["total"] == 0 and hidden["items"] == []
        assert client.get("/api/library?hide_copied=false").json()["total"] == 1
        assert client.post(url + "/copy", json={"event_id": "invalid"}).status_code == 422
        assert client.post("/api/sessions/missing/transcript/copy", json=event).status_code == 404
        empty = store.create_session("456", "empty", "其他主播", "无文字")
        visible = client.get("/api/library?hide_copied=true&limit=1").json()
        assert visible["total"] == 1
        assert [row["id"] for row in visible["items"]] == [empty["id"]]
        assert (
            client.post(
                f"/api/sessions/{empty['id']}/transcript/copy", json={"event_id": str(uuid4())}
            ).status_code
            == 409
        )
        with store.db:
            store.db.execute(
                "INSERT INTO creators(sec_uid,name,enabled,subscribed_at,next_scan_at) "
                "VALUES ('test','博主',0,1,1)"
            )
            store.db.execute(
                "INSERT INTO creator_posts("
                "aweme_id,sec_uid,title,published_at,state,session_id,created_at) "
                "VALUES ('1234567890123456789','test','视频标题',1,'queued',?,1)",
                (session_id,),
            )
        assert client.get("/api/creator-posts").json()["items"][0]["copy_count"] == 2
        hidden = client.get("/api/creator-posts?hide_copied=true").json()
        assert hidden["total"] == 0 and hidden["items"] == []
        assert client.get("/api/creator-posts?hide_copied=true&sec_uid=test").json()["total"] == 0
        assert (
            client.post(
                url + "/copy",
                json={"event_id": str(uuid4())},
                headers={"Origin": "https://evil.test"},
            ).status_code
            == 403
        )
        assert client.get("/api/creator-posts").json()["items"][0]["copy_count"] == 2
        hidden = client.get("/api/creator-posts?hide_copied=true").json()
        assert hidden["total"] == 0 and hidden["items"] == []
        assert client.get("/api/creator-posts?hide_copied=true&sec_uid=test").json()["total"] == 0
    store.close()
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        records = client.get("/api/library").json()["items"]
        assert next(row for row in records if row["id"] == session_id)["copy_count"] == 2
        assert client.get("/api/creator-posts").json()["items"][0]["copy_count"] == 2
        hidden = client.get("/api/creator-posts?hide_copied=true").json()
        assert hidden["total"] == 0 and hidden["items"] == []
        assert client.get("/api/creator-posts?hide_copied=true&sec_uid=test").json()["total"] == 0
