"""Authenticated Funnel front door; the existing reader stays on loopback."""
import asyncio
import base64
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import secrets
import time

import requests
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

HERE = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get('HUB_ACCESS_FILE', HERE.parents[1] / 'local/hub/remote-access/access.json'))
UPSTREAM = 'http://127.0.0.1:'+os.environ.get('READER_PORT','8080')
COOKIE = '__Host-yuejian'
FAILURES = {}


def config():
    return json.loads(CONFIG.read_text())


def signed_session(c, expiry):
    value = str(expiry)
    return value + '.' + hmac.new(bytes.fromhex(c['session_key']), value.encode(), hashlib.sha256).hexdigest()


def authenticated(request, c):
    cookie = request.cookies.get(COOKIE, '')
    try:
        expiry = int(cookie.split('.')[0])
        return time.time() < expiry <= time.time() + 31 * 86400 and hmac.compare_digest(cookie, signed_session(c, expiry))
    except (ValueError, TypeError):
        return False


def login_page(error=''):
    return HTMLResponse('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>登录阅见</title>
<style>body{background:#f5f3ed;color:#202d29;font:17px system-ui;margin:0;display:grid;min-height:100dvh;place-items:center}
main{box-sizing:border-box;background:white;padding:32px;border-radius:20px;width:min(90vw,380px)}h1{margin:0 0 10px}p{color:#65716b}
input,button{box-sizing:border-box;width:100%;font:inherit;padding:13px;border-radius:10px;border:1px solid #ccc;margin-top:12px}
button{background:#23594a;color:white;border:0}small{color:#ad342b}</style>
<main><h1>阅见</h1><p>登录你的信息收集空间</p><form method="post" action="/_access/login">
<input type="password" name="password" placeholder="访问密码" autocomplete="current-password" required maxlength="200">
<button>登录</button></form><small>''' + html.escape(error) + '</small></main></html>')


async def handle(request: Request):
    c = config()
    host = request.headers.get('host', '').lower()
    if host != c.get('public_host'):
        return JSONResponse({'error': '无效访问地址'}, 403)
    # Trust no forwarded origin or identity headers from a visitor.
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD') and origin != 'https://' + host:
        return JSONResponse({'error': '请从本站页面操作'}, 403)
    try:
        length = int(request.headers.get('content-length', '0'))
    except ValueError:
        return Response(status_code=400)
    if length > 50000:
        return Response(status_code=413)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 50000:
            return Response(status_code=413)
    if request.url.path == '/_access/login':
        if request.method == 'POST':
            # Global bound avoids trusting a spoofable visitor IP through the relay.
            stamp = int(time.time() // 600)
            FAILURES.clear() if stamp not in FAILURES else None
            if FAILURES.get(stamp, 0) >= 20:
                return HTMLResponse('尝试次数过多，请稍后再试。', 429)
            from urllib.parse import parse_qs
            password = parse_qs(bytes(body).decode('utf-8', errors='replace')).get('password', [''])[0]
            digest = (await asyncio.to_thread(hashlib.pbkdf2_hmac, 'sha256', password.encode(),
                                             bytes.fromhex(c['salt']), 300000)).hex()
            if not hmac.compare_digest(digest, c['password_hash']):
                FAILURES[stamp] = FAILURES.get(stamp, 0) + 1
                return login_page('密码不正确')
            response = RedirectResponse('/', 303)
            response.set_cookie(COOKIE, signed_session(c, int(time.time()) + 30 * 86400),
                                max_age=30 * 86400, httponly=True, secure=True, samesite='strict', path='/')
            return response
        return login_page()
    if not authenticated(request, c):
        if request.url.path.startswith('/api/'):
            return JSONResponse({'error': '请先登录'}, 401)
        return RedirectResponse('/_access/login', 303)
    headers = {k: v for k, v in request.headers.items() if k.lower() in
               ('content-type', 'x-reader-token', 'accept')}
    headers['Host'] = UPSTREAM.removeprefix('http://')
    if origin:
        headers['Origin'] = UPSTREAM
    path = request.url.path
    # Prevent network-path / absolute-URL proxying.
    if not path.startswith('/') or path.startswith('//') or '\\' in path:
        return Response(status_code=400)
    target = UPSTREAM + path
    if request.url.query:
        target += '?' + request.url.query
    def forward():
        with requests.Session() as session:
            session.trust_env = False
            return session.request(request.method, target, headers=headers, data=bytes(body),
                                   timeout=(3, 120), allow_redirects=False)
    try:
        result = await asyncio.to_thread(forward)
    except requests.RequestException:
        return JSONResponse({'error': '阅读服务暂时不可用，请稍后重试'}, 502)
    safe_headers = {k: v for k, v in result.headers.items() if k.lower() in
                    ('content-type', 'content-security-policy', 'x-content-type-options',
                     'x-frame-options', 'referrer-policy')}
    return Response(result.content, result.status_code, safe_headers)


async def secure(request, call_next):
    response = await call_next(request)
    response.headers.update({'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY',
                             'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'same-origin',
                             'Strict-Transport-Security': 'max-age=31536000'})
    return response


app = Starlette(routes=[Route('/{path:path}', handle, methods=['GET', 'HEAD', 'POST'])])
from starlette.middleware.base import BaseHTTPMiddleware
app.add_middleware(BaseHTTPMiddleware, dispatch=secure)

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=int(os.environ.get('HUB_REMOTE_PORT','8090')), access_log=False, proxy_headers=False)
