from types import SimpleNamespace

import pytest

from douyin_live_sense.capture import CaptureService, chunks, parse_link
from douyin_live_sense.capture_clients import UncertainWrite, normalized_memo
from douyin_live_sense.storage import Storage


def test_flomo_bare_url_autolink_equivalence_preserves_destination_checks():
    url = 'https://doi.org/10.3389/fnut.2026.1969222'
    assert normalized_memo('论文：'+url) == normalized_memo('论文：['+url+']('+url+')')
    assert normalized_memo(url) != normalized_memo('['+url+'](https://example.org/changed)')
    assert normalized_memo('4.49 kg '+url) != normalized_memo('4.94 kg ['+url+']('+url+')')


@pytest.mark.parametrize(
    "value,platform,video,part",
    [
        ("https://www.bilibili.com/video/BV1GJ411x7h7?p=2", "bilibili", "BV1GJ411x7h7", 2),
        ("BV1GJ411x7h7", "bilibili", "BV1GJ411x7h7", 1),
        (
            "分享 https://www.douyin.com/video/1234567890123456789 看一看",
            "douyin",
            "1234567890123456789",
            1,
        ),
        (
            "https://www.douyin.com/user/abc?modal_id=1234567890123456789",
            "douyin",
            "1234567890123456789",
            1,
        ),
    ],
)
def test_link_identity(value, platform, video, part):
    result = parse_link(value)
    assert (result["platform"], result["video_id"], result["part"]) == (platform, video, part)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.bilibili.com.evil.test/video/BV1GJ411x7h7",
        "http://127.0.0.1/admin",
        "file:///etc/passwd",
        "https://www.bilibili.com:9000/video/BV1GJ411x7h7",
        "https://www.bilibili.com@evil.test/video/BV1GJ411x7h7",
        "https://www.bilibili.com/video/BV1GJ411x7h7?p=0",
        "https://www.bilibili.com/video/BV1GJ411x7h7?p=1&p=2",
        "https://space.bilibili.com/123",
    ],
)
def test_only_supported_source_links(url):
    with pytest.raises(ValueError):
        parse_link(url)


def test_live_and_profile_are_distinct():
    assert parse_link("https://www.douyin.com/user/self?live_web_rid=53740219083")["kind"] == "live"
    assert parse_link("https://www.douyin.com/user/MS4w123")["kind"] == "creator"


def test_chunking_preserves_every_character_and_order():
    text = ("原文。例子：15克，不能改动。\n第二个条件。" * 400) + "结尾"
    parts = list(chunks(text))
    assert "".join(parts) == text
    assert max(map(len, parts)) <= 6000
    assert max(map(len, parts)) > 4500


def test_flomo_readback_format_normalization_preserves_content():
    original = "**标题**\n作者：某人\n来源：https://www.douyin.com/video/123\n正文15克。"
    readback = "**标题**\n作者：某人<br>\n来源：<https://www.douyin.com/video/123><br>\n正文15克。"
    assert normalized_memo(original) == normalized_memo(readback)
    assert normalized_memo(original) != normalized_memo(readback.replace("15克", "50克"))


async def test_blank_transcript_never_reports_saved(settings):
    s, notebook, _ = service(settings)
    job_id = ready_job(s, "  ")
    await s.process(job_id)
    assert s.get(job_id)["state"] == "retry"
    assert notebook.creates == 0


class Editor:
    def __init__(self):
        self.calls = 0
        self.metadata = []

    async def edit(self, raw, meta, tags):
        self.calls += 1
        self.metadata.append(meta)
        return {"text": raw, "tags": ["Area/健身健康/营养"]}


class Notebook:
    def __init__(self):
        self.saved = {}
        self.creates = 0
        self.fail_after_create = False
        self.fail_readback = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def tags(self):
        return ["Area/健身健康/营养"]

    async def lookup(self, marker):
        return [{"id": key, "content": text} for key, text in self.saved.items() if marker in text]

    async def create(self, content):
        self.creates += 1
        key = str(self.creates)
        self.saved[key] = content
        if self.fail_after_create:
            raise UncertainWrite("网络中断")
        return key

    async def verify(self, memo_id, marker, content=None):
        if self.fail_readback:
            raise UncertainWrite("读回未确认")
        assert marker in self.saved[memo_id]
        if content is not None:
            assert content == self.saved[memo_id]
        return {"id": memo_id, "url": "https://v.flomoapp.com/mine/?memo_id=" + memo_id}


def service(settings):
    store = Storage(settings.data_dir)
    store.db.executescript(
        "CREATE TABLE IF NOT EXISTS creator_posts(session_id TEXT,published_at INTEGER)"
    )
    notebook, editor = Notebook(), Editor()
    app = SimpleNamespace(
        state=SimpleNamespace(
            store=store, analysis=SimpleNamespace(), monitor=SimpleNamespace(settings=settings)
        )
    )
    service = CaptureService(app, editor=editor, flomo_factory=lambda: notebook)
    return service, notebook, editor


def ready_job(service, raw="每次训练补充15克蛋白质，这是举例，不能总结成通用处方。" * 3):
    job = service.register(
        "bilibili:BV1GJ411x7h7:p1",
        "bilibili",
        "https://www.bilibili.com/video/BV1GJ411x7h7?p=1",
        "BV1GJ411x7h7",
    )
    service.update(
        job["id"], raw_text=raw, title="示例标题#不可作为标签", author="示例作者", method="subtitle"
    )
    return job["id"]


async def test_dedup_sequential_save_and_resubmit(settings):
    s, notebook, editor = service(settings)
    job_id = ready_job(s, "原文。" * 5000)
    await s.process(job_id)
    first = s.get(job_id)
    assert first["state"] == "saved"
    assert notebook.creates == len(first["parts"]) > 1
    assert all(p["state"] == "saved" for p in first["parts"])
    calls = editor.calls
    again = await s.submit("https://www.bilibili.com/video/BV1GJ411x7h7?share=test")
    assert again["id"] == job_id and again["already_exists"]
    await s.process(job_id)
    assert notebook.creates == calls == editor.calls
    assert all("#Resources/哔哩哔哩" in text for text in notebook.saved.values())
    assert not s.db.execute("SELECT * FROM transcript_copy_events").fetchone()
    assert not s.db.execute("SELECT * FROM transcript_downloads").fetchone()


async def test_ambiguous_create_reconciles_without_duplicate(settings):
    s, notebook, editor = service(settings)
    job_id = ready_job(s)
    notebook.fail_after_create = True
    await s.process(job_id)
    assert s.get(job_id)["state"] == "needs_review"
    assert notebook.creates == 1
    notebook.fail_after_create = False
    await s.process(job_id)
    assert s.get(job_id)["state"] == "saved"
    assert notebook.creates == editor.calls == 1


async def test_ambiguous_missing_marker_never_resends(settings):
    s, notebook, editor = service(settings)
    job_id = ready_job(s)
    notebook.fail_after_create = True
    await s.process(job_id)
    notebook.saved.clear()
    await s.process(job_id)
    assert s.get(job_id)["state"] == "needs_review"
    assert notebook.creates == 1


async def test_readback_failure_is_not_success_and_only_verifies(settings):
    s, notebook, _ = service(settings)
    job_id = ready_job(s)
    notebook.fail_readback = True
    await s.process(job_id)
    assert s.get(job_id)["state"] == "needs_review"
    assert s.get(job_id)["parts"][0]["state"] == "verifying"
    notebook.fail_readback = False
    await s.process(job_id)
    assert s.get(job_id)["state"] == "saved"
    assert notebook.creates == 1


async def test_model_failure_preserves_raw_and_does_not_write(settings):
    s, notebook, editor = service(settings)
    job_id = ready_job(s)

    async def fail(*args):
        raise RuntimeError("test failure")

    editor.edit = fail
    await s.process(job_id)
    assert s.get(job_id)["state"] == "retry"
    assert notebook.creates == 0
    assert s.db.execute("SELECT raw_text FROM capture_jobs WHERE id=?", (job_id,)).fetchone()[0]


def test_no_historical_bulk_export_and_discover_completion(settings):
    from test_retention import prepared

    store, analysis_storage, run, _ = prepared(settings)
    from douyin_live_sense.transcripts import export_run

    export_run(analysis_storage, analysis_storage.run(run["id"]))
    store.db.executescript(
        "CREATE TABLE IF NOT EXISTS creator_posts(session_id TEXT,published_at INTEGER)"
    )
    app = SimpleNamespace(
        state=SimpleNamespace(store=store, analysis=SimpleNamespace(storage=analysis_storage))
    )
    s = CaptureService(app)
    store.finish_session(run["session_id"], "offline")
    s.db.execute("UPDATE sessions SET ended_at='2000-01-01' WHERE id=?", (run["session_id"],))
    s.db.commit()
    s.enable(True)
    s.discover()
    assert s.list()["total"] == 0
    s.db.execute("UPDATE sessions SET ended_at='2999-01-01' WHERE id=?", (run["session_id"],))
    s.db.commit()
    s.discover()
    assert s.list()["total"] == 1
    s.discover()
    assert s.list()["total"] == 1


async def test_existing_subscribed_video_reused(settings):
    s, notebook, _ = service(settings)
    session = s.store.create_session("post:test", "1234567890123456789", "博主", "原题")
    s.db.execute("ALTER TABLE creator_posts ADD COLUMN aweme_id TEXT")
    s.db.execute("INSERT INTO creator_posts VALUES (?,1,?)", (session["id"], "1234567890123456789"))
    s.db.commit()
    job = await s.submit("https://www.douyin.com/video/1234567890123456789")
    assert job["session_id"] == session["id"]
    again = s.register_session(session["id"])
    assert again["id"] == job["id"]
    assert notebook.creates == 0
