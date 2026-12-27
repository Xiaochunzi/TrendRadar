"""Delete only committed, exported audio no longer needed by ASR context."""

import json
import logging

from .storage import utc_now

logger = logging.getLogger(__name__)


def purge_transcribed_audio(service):
    db, store = service.storage.db, service.storage.store
    deleted, freed = 0, 0
    sessions = db.execute(
        "SELECT DISTINCT session_id FROM analysis_runs WHERE scope='session'"
    ).fetchall()
    for session in sessions:
        run = service.storage.latest(session["session_id"])
        if not run or run["export_error"] or not run["processed_sequence"]:
            continue
        # Retain the most recent processed core as the next core's left context.
        last = db.execute(
            "SELECT epoch_id FROM segments WHERE session_id=? AND sequence=?",
            (run["session_id"], run["processed_sequence"]),
        ).fetchone()
        open_context = service._is_live(run) and last and not store.epoch_closed(last["epoch_id"])
        unfinished = (
            open_context
            or run["processed_sequence"] < run["target_sequence"]
            or run["pending_json"]
        )
        cutoff = run["processed_sequence"] - (1 if unfinished else 0)
        protected = set()
        others = db.execute(
            "SELECT * FROM analysis_runs WHERE session_id=?", (run["session_id"],)
        ).fetchall()
        for other in others:
            if other["pending_json"]:
                protected.update(
                    s["segment_id"] for s in json.loads(other["pending_json"])["sources"]
                )
            if other["id"] != run["id"] and other["state"] != "complete":
                protected.update(
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM segments WHERE session_id=? "
                        "AND sequence>=? AND sequence<=?",
                        (
                            run["session_id"],
                            max(1, other["processed_sequence"]),
                            other["target_sequence"] + 1,
                        ),
                    )
                )
        for job in db.execute(
            "SELECT j.payload_json FROM analysis_jobs j JOIN analysis_runs r ON r.id=j.run_id "
            "WHERE r.session_id=? AND j.state!='complete'",
            (run["session_id"],),
        ):
            payload = json.loads(job[0])
            protected.update(s["id"] for s in payload.get("segments", []))
            if payload.get("pending"):
                protected.update(s["segment_id"] for s in payload["pending"]["sources"])
        rows = db.execute(
            """SELECT s.* FROM segments s
            JOIN analysis_jobs j ON j.run_id=? AND j.sequence=s.sequence
                AND j.kind='window' AND j.state='complete'
            LEFT JOIN audio_purges p ON p.segment_id=s.id
            WHERE s.session_id=? AND s.state='ready' AND s.sequence<=? AND p.segment_id IS NULL""",
            (run["id"], run["session_id"], cutoff),
        ).fetchall()
        for row in rows:
            if row["id"] in protected:
                continue
            path = store.segment_path(dict(row)).resolve()
            # Only exact registered WAV paths under the recording directory are eligible.
            if (
                not path.is_relative_to((store.data_dir / "audio").resolve())
                or path.suffix != ".wav"
            ):
                raise ValueError("拒绝清理录音目录之外的路径。")
            try:
                size = path.stat().st_size if path.exists() else 0
                path.unlink(missing_ok=True)
                with db:
                    db.execute(
                        "INSERT OR IGNORE INTO audio_purges VALUES (?,?,?)",
                        (row["id"], utc_now(), size),
                    )
                deleted += 1
                freed += size
            except OSError:
                logger.exception("录音清理失败，将稍后重试：%s", row["id"])
    if deleted:
        logger.info("已清理 %s 个已转写录音片段，释放 %s 字节", deleted, freed)
    return deleted, freed
