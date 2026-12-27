import time

from conftest import FakeCapture, FakeSource
from fastapi.testclient import TestClient

from douyin_live_sense.app import create_app
from douyin_live_sense.monitor import Monitor


def wait_recording(client):
    deadline = time.monotonic() + 3
    while True:
        rows = client.get("/api/subscriptions").json()
        if rows and all(r["monitor"]["state"] == "recording" for r in rows):
            return rows
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_multiple_subscriptions_history_and_restart(settings, monkeypatch):
    monkeypatch.setattr(
        "douyin_live_sense.subscriptions.Monitor",
        lambda store, settings: Monitor(store, settings, FakeSource(), FakeCapture()),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        for room in ("123", "456"):
            assert (
                client.post(
                    "/api/subscriptions",
                    json={"room": room, "name": room, "realtime_analysis": False},
                ).status_code
                == 201
            )
        wait_recording(client)
        assert client.post("/api/subscriptions", json={"room": "123"}).status_code == 400
        assert (
            client.post("/api/subscriptions", json={"room": "https://evil.test/123"}).status_code
            == 400
        )
        assert len(client.get("/api/library?state=live").json()["items"]) == 2
        assert client.get("/api/library?room_id=123").json()["total"] == 1
        assert client.patch("/api/subscriptions/123", json={"name": "健身直播"}).status_code == 200
        session = client.get("/api/library?room_id=123").json()["items"][0]
        assert not session["transcript_available"]
        assert client.patch("/api/subscriptions/123", json={"enabled": False}).status_code == 200
        assert client.get("/api/library?state=history").json()["total"] == 1
        assert client.get("/api/library?state=live").json()["total"] == 1
        assert client.delete("/api/subscriptions/123").status_code == 200
        assert client.get("/api/library?room_id=123").json()["total"] == 1
        assert client.patch("/api/subscriptions/missing", json={"enabled": True}).status_code == 404
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        rows = wait_recording(client)
        assert [row["room_id"] for row in rows] == ["456"]
        assert client.get("/api/library?room_id=123").json()["total"] == 1
        assert client.get("/api/library?limit=1000").status_code == 422
        assert client.get("/api/library?state=invalid").status_code == 422


def test_paused_subscription_does_not_restart(settings, monkeypatch):
    monkeypatch.setattr(
        "douyin_live_sense.subscriptions.Monitor",
        lambda store, settings: Monitor(store, settings, FakeSource(), FakeCapture()),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        client.post("/api/subscriptions", json={"room": "789", "enabled": False})
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert not client.get("/api/subscriptions").json()[0]["enabled"]
        assert client.get("/api/library").json()["total"] == 0
