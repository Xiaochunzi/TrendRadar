import json
from dataclasses import replace
from types import SimpleNamespace

from test_analysis import process_all, recording

from douyin_live_sense.analysis_storage import AnalysisStorage
from douyin_live_sense.models import pipeline_config
from douyin_live_sense.retention import purge_transcribed_audio
from douyin_live_sense.transcripts import export_run


def prepared(settings):
    settings = replace(settings, segment_seconds=2)
    store, session, _, _ = recording(settings, [(1, 96_000)])
    storage = AnalysisStorage(store)
    run = storage.request(session["id"], pipeline_config(settings))
    process_all(storage, run, settings)
    service = SimpleNamespace(storage=storage, _is_live=lambda run: False)
    return store, storage, run, service


def test_no_delete_before_export_then_text_survives(settings):
    store, storage, run, service = prepared(settings)
    paths = [store.segment_path(s) for s in store.segments(run["session_id"])]
    assert purge_transcribed_audio(service) == (0, 0)
    documents = export_run(storage, storage.run(run["id"]))
    text = documents["txt"].read_text()
    assert purge_transcribed_audio(service)[0] == 3
    assert all(not p.exists() for p in paths)
    assert storage.utterances(run["id"])
    assert export_run(storage, storage.run(run["id"]))["txt"].read_text() == text
    assert purge_transcribed_audio(service) == (0, 0)
    store.close()


def test_live_keeps_last_context_and_pending_sources(settings):
    store, storage, run, service = prepared(settings)
    export_run(storage, storage.run(run["id"]))
    service._is_live = lambda run: True
    with store.db:
        store.db.execute("UPDATE epochs SET closed_at=NULL")
    segments = store.segments(run["session_id"])
    pending = {"sources": [{"segment_id": segments[0]["id"]}]}
    with store.db:
        store.db.execute(
            "UPDATE analysis_runs SET pending_json=? WHERE id=?", (json.dumps(pending), run["id"])
        )
    assert purge_transcribed_audio(service)[0] == 1
    assert store.segment_path(segments[0]).exists()
    assert not store.segment_path(segments[1]).exists()
    assert store.segment_path(segments[2]).exists()
    store.close()


def test_pending_job_and_unprocessed_audio_are_kept(settings):
    store, storage, run, service = prepared(settings)
    export_run(storage, storage.run(run["id"]))
    with store.db:
        store.db.execute(
            "UPDATE analysis_jobs SET state='failed' WHERE run_id=? AND sequence=2", (run["id"],)
        )
    assert purge_transcribed_audio(service) == (0, 0)
    assert len(list((store.data_dir / "audio").rglob("*.wav"))) == 3
    store.close()


def test_closed_epoch_clears_last_audio_while_guard_waits_for_next_live(settings):
    store, storage, run, service = prepared(settings)
    export_run(storage, storage.run(run["id"]))
    service._is_live = lambda run: True
    assert purge_transcribed_audio(service)[0] == 3
    store.close()
