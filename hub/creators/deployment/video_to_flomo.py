#!/usr/bin/env python3
"""Hermes Skill entry point; only talks to the local queue, never repeats flomo writes."""

import argparse
import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("DLS_CAPTURE_API_URL", "http://127.0.0.1:8789/api/capture/")


def call(path, body=None):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            detail = json.load(error).get("detail", "请求失败")
        except ValueError:
            detail = "请求失败"
        raise SystemExit(str(detail)) from error
    except urllib.error.URLError as error:
        raise SystemExit("转写服务未运行，请检查阅见后台组件及 DLS_CAPTURE_API_URL。") from error


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("submit")
    submit.add_argument("url")
    submit.add_argument("--wait", type=int, default=0, choices=range(0, 1801), metavar="SECONDS")
    status = sub.add_parser("status")
    status.add_argument("id")
    retry = sub.add_parser("retry")
    retry.add_argument("id")
    sub.add_parser("list")
    args = parser.parse_args()
    if args.command == "submit":
        result = call("jobs", {"url": args.url})
        until = time.monotonic() + args.wait
        while (
            result.get("id")
            and result.get("state") not in ("saved", "failed", "needs_review")
            and time.monotonic() < until
        ):
            time.sleep(5)
            result = call("jobs/" + result["id"])
    elif args.command == "status":
        result = call("jobs/" + args.id)
    elif args.command == "retry":
        result = call("jobs/" + args.id + "/retry", {})
    else:
        result = call("jobs")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
