import json

from test_retention import prepared

from douyin_live_sense.transcripts import export_run


def test_live_transcript_header_and_json_source(settings):
    store, storage, run, _ = prepared(settings)
    with store.db:
        store.db.execute(
            "UPDATE sessions SET anchor_name=?,title=?,started_at=?,ended_at=? WHERE id=?",
            (
                "测试主播",
                "本场直播标题",
                "2026-11-01T10:00:00+00:00",
                "2026-11-01T11:00:00+00:00",
                run["session_id"],
            ),
        )
    paths = export_run(storage, storage.run(run["id"]))
    text = paths["txt"].read_text()
    assert text.startswith("直播文字稿\n博主：测试主播\n标题：本场直播标题\n")
    assert "直播间：https://live.douyin.com/123" in text
    assert "录制开始（北京时间）：2026-11-01 18:00:00" in text
    assert "录制结束（北京时间）：2026-11-01 19:00:00" in text
    assert "普通话测试" in text
    assert paths["md"].read_text().startswith("# 直播文字稿\n\n- 博主：测试主播")
    rows = [json.loads(line) for line in paths["jsonl"].read_text().splitlines()]
    assert all(row["source"]["author"] == "测试主播" for row in rows)
    assert all(row["source"]["type"] == "live" for row in rows)
    store.close()


def test_video_header_uses_published_time_and_original_video_link(settings):
    store, storage, run, _ = prepared(settings)
    with store.db:
        store.db.execute(
            "UPDATE sessions SET room_id=?,source_live_id=?,anchor_name=?,title=? WHERE id=?",
            (
                "post:creator",
                "1234567890123456000",
                "终南剑客",
                "视频原标题\n第二行",
                run["session_id"],
            ),
        )
        store.db.execute(
            "CREATE TABLE creator_posts(session_id TEXT,aweme_id TEXT,published_at INTEGER)"
        )
        store.db.execute(
            "INSERT INTO creator_posts VALUES (?,?,?)",
            (run["session_id"], "1234567890123456000", 1793527200),
        )
    paths = export_run(storage, storage.run(run["id"]))
    text = paths["txt"].read_text()
    assert text.startswith("视频文字稿\n博主：终南剑客\n标题：视频原标题 第二行\n")
    assert "发布时间（北京时间）：2026-11-01 18:00:00" in text
    assert "视频链接：https://www.douyin.com/video/1234567890123456000" in text
    assert "导入时间（北京时间）：" in text
    assert "直播间：" not in text
    row = json.loads(paths["jsonl"].read_text().splitlines()[0])
    assert row["source"]["type"] == "video" and row["source"]["title"] == "视频原标题\n第二行"
    store.close()
