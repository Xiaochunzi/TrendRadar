from dataclasses import replace

from conftest import FakeCapture, FakeSource
from fastapi.testclient import TestClient
from test_analysis import FixtureWorker, process_all, recording

from douyin_live_sense.analysis import AnalysisService
from douyin_live_sense.analysis_storage import AnalysisStorage
from douyin_live_sense.app import create_app
from douyin_live_sense.models import pipeline_config
from douyin_live_sense.monitor import Monitor


def test_download_count_preview_failures_and_restart(settings, monkeypatch):
    settings = replace(settings, segment_seconds=4)
    store, session, _, _ = recording(settings, [(1, 64_000)])
    storage = AnalysisStorage(store)
    run = storage.request(session["id"], pipeline_config(settings))
    process_all(storage, run, settings)
    monitor = Monitor(store, settings, FakeSource(), FakeCapture())
    service = AnalysisService(
        monitor, settings, FixtureWorker(settings.data_dir), lambda: {"ready": True, "reason": ""}
    )
    with TestClient(create_app(settings, monitor, service), base_url="http://127.0.0.1") as client:

        def count():
            return client.get("/api/library").json()["items"][0]["download_count"]

        url = f"/api/sessions/{session['id']}/transcript"
        assert count() == 0
        assert client.get(url).status_code == 200
        assert count() == 0
        assert client.post(url + "/download", json={"format": "invalid"}).status_code == 422
        assert count() == 0
        original_export = service.export

        def fail_export(run):
            raise OSError("disk error")

        monkeypatch.setattr(service, "export", fail_export)
        assert client.post(url + "/download", json={"format": "txt"}).status_code == 503
        assert count() == 0
        monkeypatch.setattr(service, "export", original_export)
        for expected, format in enumerate(("txt", "md"), start=1):
            response = client.post(url + "/download", json={"format": format})
            assert response.status_code == 200 and "普通话测试" in response.text
            assert "attachment" in response.headers["content-disposition"]
            assert count() == expected
        assert client.get(url).status_code == 200 and count() == 2
        assert client.post("/api/sessions/missing/transcript/download", json={}).status_code == 404
    store.close()
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.get("/api/library").json()["items"][0]["download_count"] == 2
