"""Adapter for Xiaochunzi/douyin_crawl. Credentials arrive on stdin, never argv."""

import contextlib
import io
import json
import os
import sys
from pathlib import Path


def visitor_headers(cookie):
    pairs = dict(part.strip().split("=", 1) for part in cookie.split(";") if "=" in part)
    uifid = pairs.get("UIFID") or pairs.get("UIFID_TEMP")
    # Gateway compatibility headers; real visitor identity still comes from Cookie.
    return {"uifid": uifid, "x-tt-argus": "1"} if uifid else {}


def fetch(payload):
    reference = Path(os.environ.get("DLS_CREATOR_CRAWL_PATH", "/opt/douyin-crawl-reference"))
    sys.path.insert(0, str(reference))
    from core.douyin_crawler import DouyinCrawler

    class Parameters(DouyinCrawler):
        def _request_json(self, url, params, headers):
            self.request = (url, params, headers)
            return {"aweme_list": [], "has_more": False}

    crawler = Parameters(cookie=payload.get("cookie", ""), cookie_file="/dev/null")
    crawler.get_user_videos(payload["sec_uid"], max_pages=1)
    url, template, headers = crawler.request
    headers.update(visitor_headers(payload.get("cookie", "")))
    since, cursor, seen, posts, nickname = payload.get("since", 0), 0, set(), [], ""
    for _ in range(10):
        params = dict(template, max_cursor=str(cursor))
        data = DouyinCrawler._request_json(crawler, url, params, headers)
        if (
            not isinstance(data, dict)
            or "aweme_list" not in data
            or data.get("status_code", 0) != 0
        ):
            raise RuntimeError("抖音未返回作品列表，可能需要更新登录 Cookie 或处理验证。")
        items = data["aweme_list"] or []
        for item in items:
            author = item.get("author") or {}
            nickname = author.get("nickname") or nickname
            published = int(item.get("create_time") or 0)
            if published < since or item.get("aweme_id") in seen:
                continue
            seen.add(item.get("aweme_id"))
            video = item.get("video") or {}
            urls = (video.get("play_addr") or {}).get("url_list") or []
            posts.append(
                {
                    "id": str(item["aweme_id"]),
                    "title": item.get("desc") or "未命名作品",
                    "published_at": published,
                    "nickname": author.get("nickname") or "",
                    "duration_ms": video.get("duration") or 0,
                    "media_url": urls[0] if urls else "",
                    "unsupported": bool(item.get("images")) or not bool(urls),
                }
            )
        if (
            not data.get("has_more")
            or not items
            or all(int(i.get("create_time") or 0) < since for i in items)
        ):
            return {"nickname": nickname, "posts": posts}
        next_cursor = int(data.get("max_cursor") or 0)
        if next_cursor == cursor:
            raise RuntimeError("作品分页游标未推进，请稍后重试。")
        cursor = next_cursor
    raise RuntimeError("本次作品超过 200 条扫描上限，请缩短扫描间隔。")


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = fetch(payload)
        print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    except Exception as error:
        # Upstream exceptions can contain signed endpoints or credentials.
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "作品列表获取失败：请检查抖音 Cookie、登录验证或稍后重试。",
                    "error_type": type(error).__name__,
                },
                ensure_ascii=False,
            )
        )
        sys.exit(1)
