import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .analysis_storage import AnalysisStorage


def beijing(timestamp: str) -> str:
    return (
        datetime.fromisoformat(timestamp)
        .astimezone(ZoneInfo("Asia/Shanghai"))
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def speaker_label(utterance: dict, numbers: dict[str, int]) -> str:
    if os.environ.get("DLS_ASR_ONLY") == "1":
        return "讲话"
    names = [f"人物 {numbers[identity]}" for identity in utterance["speaker_ids"]]
    if "speaker_uncertain" in utterance["flags"]:
        names.append("人物待确认")
    label = "、".join(names) or "人物待确认"
    return "重叠讲话：" + label if "overlap" in utterance["flags"] else label


def chronological(row: dict) -> tuple[str, str, str]:
    return row["start_at"], row["end_at"], row["id"]


def transcript_source(storage, run):
    session = storage.store.session(run["session_id"]) or {}
    room = session.get("room_id") or ""
    is_video = room.startswith("post:")
    kind = "视频文字稿" if is_video else ("录音文字稿" if room == "local" else "直播文字稿")
    author = session.get("anchor_name") or "未记录博主名称"
    title = session.get("title") or "未命名内容"
    captured = None
    if storage.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_jobs'"
    ).fetchone():
        captured = storage.db.execute(
            "SELECT source_url,published_at FROM capture_jobs WHERE session_id=? LIMIT 1",
            (run["session_id"],),
        ).fetchone()
    source = {
        "type": "video" if is_video else ("local" if room == "local" else "live"),
        "author": author,
        "title": title,
        "session_id": run["session_id"],
    }
    fields = [("博主", author), ("标题", title)]
    if is_video:
        video_id = session.get("source_live_id") or ""
        published = None
        if storage.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='creator_posts'"
        ).fetchone():
            post = storage.db.execute(
                "SELECT aweme_id,published_at FROM creator_posts "
                "WHERE session_id=? OR aweme_id=? LIMIT 1",
                (run["session_id"], video_id),
            ).fetchone()
            if post:
                video_id, published = post["aweme_id"], post["published_at"]
        source["url"] = "https://www.douyin.com/video/" + video_id if video_id else ""
        if captured:
            source["url"] = captured["source_url"]
            try:
                published = float(captured["published_at"])
            except (TypeError, ValueError):
                pass
        source["published_at"] = published
        fields += [
            (
                "发布时间（北京时间）",
                datetime.fromtimestamp(published, ZoneInfo("Asia/Shanghai")).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                if published is not None
                else "未记录",
            ),
            ("视频链接", source["url"] or "未记录"),
        ]
        if session.get("started_at"):
            fields.append(("导入时间（北京时间）", beijing(session["started_at"])))
    elif room != "local":
        source["url"] = "https://live.douyin.com/" + room if room else ""
        fields.append(("直播间", source["url"] or "未记录"))
    source["recording_started_at"] = session.get("started_at")
    source["recording_ended_at"] = session.get("ended_at")
    if not is_video and session.get("started_at"):
        fields.append(("录制开始（北京时间）", beijing(session["started_at"])))
        fields.append(
            (
                "录制结束（北京时间）",
                beijing(session["ended_at"]) if session.get("ended_at") else "尚未结束或未确认",
            )
        )
    fields = [(key, " ".join(str(value).splitlines())) for key, value in fields]
    return kind, fields, source


def markdown_value(value):
    import re

    return re.sub(r"([\\`*_{}\[\]<>#|])", r"\\\1", value)


def export_run(storage: AnalysisStorage, run: dict) -> dict[str, Path]:
    root = storage.store.data_dir / "analysis" / run["session_id"] / run["id"]
    root.mkdir(parents=True, exist_ok=True)
    numbers = {profile["id"]: profile["number"] for profile in storage.profiles(run["id"])}
    document_title, metadata_fields, source = transcript_source(storage, run)
    entries, rows, cursor = [], [], 0
    while page := storage.utterances(run["id"], cursor, 500):
        for row in page:
            row["speaker_label"] = speaker_label(row, numbers)
            row["model_config"] = json.loads(run["config_json"])
            row["source"] = source
            rows.append(row)
            text = row["text"] or "[检测到讲话，但未识别出文字]"
            entries.append(
                (
                    chronological(row),
                    f"{beijing(row['start_at'])}–{beijing(row['end_at'])} | "
                    f"{row['speaker_label']} | {text}",
                )
            )
        cursor = page[-1]["ordinal"]
    for event in storage.store.events(run["session_id"]) if run["scope"] == "session" else []:
        if event["kind"] == "gap":
            end = beijing(event["ended_at"]) if event["ended_at"] else "等待恢复"
            entries.append(
                (
                    (
                        event["started_at"],
                        event["ended_at"] or event["started_at"],
                        str(event["id"]),
                    ),
                    f"{beijing(event['started_at'])}–{end} | 采集缺口 | {event['detail']}",
                )
            )
    entries.sort(key=lambda entry: entry[0])
    text = "\n".join(value for _, value in entries)
    note = "时间为音频接收时间（北京时间）；人物编号仅在本场次、此分析版本内有效。"
    if run["scope"] == "segment":
        note = (
            f"单片复核 v{run['revision']}；时间为音频接收时间（北京时间）；"
            "人物编号仅在此切片、此复核版本内有效，不更新整场记录。"
        )
    txt_header = (
        document_title + "\n" + "\n".join(f"{key}：{value}" for key, value in metadata_fields)
    )
    md_header = (
        "# "
        + document_title
        + "\n\n"
        + "\n".join(f"- {key}：{markdown_value(value)}" for key, value in metadata_fields)
    )
    documents = {
        "txt": txt_header + "\n\n" + note + "\n\n" + text + "\n",
        "md": f"{md_header}\n\n{note}\n\n" + "\n\n".join(value for _, value in entries) + "\n",
        "jsonl": "\n".join(
            json.dumps(row, ensure_ascii=False) for row in sorted(rows, key=chronological)
        )
        + ("\n" if rows else ""),
    }
    paths = {}
    for extension, content in documents.items():
        final = root / f"transcript.{extension}"
        partial = final.with_suffix(final.suffix + ".tmp")
        with partial.open("w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, final)
        paths[extension] = final
    with storage.db:
        storage.db.execute("UPDATE analysis_runs SET export_error=NULL WHERE id=?", (run["id"],))
    return paths
