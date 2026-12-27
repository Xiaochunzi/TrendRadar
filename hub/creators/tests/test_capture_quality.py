import json

import pytest
from test_capture import ready_job, service

from douyin_live_sense.capture_clients import (
    EDITOR_CHUNK_LIMIT,
    FLOMO_MEMO_LIMIT,
    CaptureError,
    FaithfulEditor,
    FlomoClient,
    validate_edit,
)


def response(text, tags=None):
    return json.dumps({"text": text, "tags": tags or []}, ensure_ascii=False)


async def test_six_thousand_character_note_saves_and_includes_metadata(settings):
    s, notebook, editor = service(settings)
    raw = "这是原文，保留条件和例子。" * 400
    assert 4500 < len(raw) <= EDITOR_CHUNK_LIMIT
    job_id = ready_job(s, raw)
    await s.process(job_id)
    assert s.get(job_id)["state"] == "saved"
    assert notebook.creates == 1
    text = next(iter(notebook.saved.values()))
    assert raw in text
    assert 4500 < len(text) <= FLOMO_MEMO_LIMIT
    assert "博主：示例作者" in text and "#Resources/哔哩哔哩" in text
    assert editor.metadata[0]["previous_context"] == ""
    assert editor.metadata[0]["next_context"] == ""


async def test_adjacent_context_only_not_duplicated_and_resume(settings):
    s, notebook, editor = service(settings)
    raw = ("第一段原文，不能省略。" * 550) + ("第二段说法，需要保留。" * 500)
    job_id = ready_job(s, raw)
    await s.process(job_id)
    assert s.get(job_id)["state"] == "saved"
    rows = s.db.execute(
        "SELECT raw_text FROM capture_parts WHERE job_id=? ORDER BY ordinal", (job_id,)
    ).fetchall()
    assert "".join(r[0] for r in rows) == raw
    assert len(editor.metadata) == len(rows) > 1
    assert editor.metadata[0]["next_context"] == rows[1][0][:300]
    assert editor.metadata[1]["previous_context"] == rows[0][0][-300:]
    assert editor.metadata[-1]["next_context"] == ""
    await s.process(job_id)
    assert notebook.creates == editor.calls == len(rows)


async def test_flomo_limit_includes_headers_and_tags(settings):
    s, notebook, editor = service(settings)
    job_id = ready_job(s, "保留原文。")

    async def oversize(*_):
        return {"text": "字" * FLOMO_MEMO_LIMIT, "tags": []}

    editor.edit = oversize
    await s.process(job_id)
    assert s.get(job_id)["state"] == "retry"
    assert "30000" in s.get(job_id)["last_error"]
    assert notebook.creates == 0
    row = s.db.execute("SELECT content FROM capture_parts WHERE job_id=?", (job_id,)).fetchone()
    assert len(row[0]) > FLOMO_MEMO_LIMIT  # Keep the generated draft for inspection.


async def test_client_rejects_over_limit_before_any_network():
    client = FlomoClient()
    with pytest.raises(CaptureError, match="30000"):
        await client.create("字" * (FLOMO_MEMO_LIMIT + 1))
    with pytest.raises(CaptureError):
        await client.create(" ")


async def test_client_accepts_exact_limit():
    client = FlomoClient()

    async def call(name, args):
        assert name == "memo_create" and len(args["content"]) == FLOMO_MEMO_LIMIT
        return {"id": "one", "word_count": FLOMO_MEMO_LIMIT}

    client.call = call
    assert await client.create("字" * FLOMO_MEMO_LIMIT) == "one"


@pytest.mark.parametrize(
    "bad",
    [
        response("总结：应该谨慎。"),
        response("如果摄入50克，应当检查。" * 8),
        response("如果摄入15克，应当检查，有30个人参加。" * 6),
        "非JSON",
        "[]",
        json.dumps({"text": None}),
        json.dumps({"text": "如果摄入15克，应当检查。" * 8, "tags": "Area/健康"}),
    ],
)
def test_bad_outputs_rejected(bad):
    raw = "如果摄入15克，应当检查。" * 8
    with pytest.raises(CaptureError):
        validate_edit(raw, bad, ["Area/健康"])


def test_evidence_supported_term_correction_and_whitelisted_tags():
    raw = "全民自驾的践行者，推动者，普及者。比亚迪的自驾保有量突破四百四十一万辆。"
    edited = "全民智驾的践行者、推动者、普及者。比亚迪的智驾保有量突破四百四十一万辆。"
    result = validate_edit(raw, response(edited, ["Area/科技", "假的标签"]), ["Area/科技"])
    assert result == {"text": edited, "tags": ["Area/科技"]}


def test_short_transcript_cannot_be_expanded_into_article():
    with pytest.raises(CaptureError, match="扩写"):
        validate_edit("调整站姿了", response("调整站姿了。这意味着训练体系发生重大改变。" * 8), [])


@pytest.mark.parametrize("qualifier", ["不能", "不一定", "可能", "如果", "除非", "仅限"])
def test_meaningful_qualifiers_must_not_disappear(qualifier):
    raw = f"这段原文讨论研究结果和适用条件，{qualifier}对全部人群成立，需要继续观察。"
    with pytest.raises(CaptureError, match="否定、条件"):
        validate_edit(raw, response(raw.replace(qualifier, "")), [])


def test_local_omission_not_masked_by_global_length():
    begin = "开头讨论市场增长和技术演进，并说明相关背景。" * 35
    middle = "中间具体分析营养和运动关系，需要保留饮食条件及病例。" * 35
    end = "结尾讲的是考古发现，出土文物和历史证据，仍存在不确定性。" * 35
    with pytest.raises(CaptureError, match="局部"):
        validate_edit(begin + middle + end, response(begin + begin + end), [])


async def test_validation_failure_gets_one_corrective_retry(monkeypatch):
    editor = FaithfulEditor()
    raw = "如果摄入15克，应当检查，不能直接推荐所有人这样做。" * 8
    messages = []

    async def complete(value):
        messages.append(list(value))
        return response("建议适量补充。") if len(messages) == 1 else response(raw)

    monkeypatch.setattr(editor, "complete", complete)
    result = await editor.edit(raw, {"title": "示例"}, [])
    assert result["text"] == raw
    assert len(messages) == 2
    assert "校验未通过" in messages[1][-1]["content"]


async def test_two_failed_checks_never_silently_pass(monkeypatch):
    editor = FaithfulEditor()
    calls = 0

    async def complete(_):
        nonlocal calls
        calls += 1
        return response("不完整摘要。")

    monkeypatch.setattr(editor, "complete", complete)
    with pytest.raises(CaptureError):
        await editor.edit("原文很长，包含条件和具体论据。" * 100, {}, [])
    assert calls == 2


async def test_restart_verifies_existing_receipt_without_resending(settings):
    s, notebook, _ = service(settings)
    job_id = ready_job(s, "原文。" * 1700)
    notebook.fail_readback = True
    await s.process(job_id)
    assert s.get(job_id)["state"] == "needs_review"
    notebook.fail_readback = False
    # Simulate a new service object opening the same durable records.
    restarted = type(s)(s.app, editor=s.editor, flomo_factory=lambda: notebook)
    await restarted.process(job_id)
    assert restarted.get(job_id)["state"] == "saved"
    assert notebook.creates == 1
