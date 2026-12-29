"""Bounded webpage download and structured Trafilatura extraction.

Also usable without the reader: python -m hub.reader.web_extract URL
No AI call, database write, or external archive is performed by this module.
"""
import ipaddress
import json
import os
import socket
from urllib.parse import urljoin, urlsplit

import requests


def public_url(url):
    p = urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise ValueError('文章地址不受支持')
    if p.port not in (None, 80, 443):
        raise ValueError('文章端口不受支持')
    try:
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ValueError('原网站域名解析失败，请稍后重试') from None
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('无法读取非公开网络地址')
    return url


def extract_html(raw, url):
    import trafilatura
    options = dict(url=url, include_comments=False, include_tables=True, favor_precision=True)
    # Plain text remains the compatibility contract for EPUB and existing caches.
    text = trafilatura.extract(raw, **options)
    if not text or len(text.strip()) < 600:
        raise ValueError('未提取到足够正文；可能是动态页面、登录或付费限制。不会用标题或 RSS 摘要代替正文。')
    lower = text.lower()
    if len(text) < 1600 and any(s in lower for s in (
            'enable javascript', 'verify you are human', 'subscribe to continue', 'access denied')):
        raise ValueError('网页返回了验证或订阅提示，请访问原文阅读')
    if len(text) > 100_000:
        raise ValueError('文章超出当前全文处理上限（10 万字符），请访问原文阅读')
    # 2.0 supports Markdown when formatting is explicitly enabled, as does 2.4.
    markdown = trafilatura.extract(raw, output_format='markdown', include_formatting=True, **options) or text
    if len(markdown) > 150_000:
        markdown = text
    metadata = trafilatura.extract_metadata(raw, default_url=url)
    fields = ('title', 'author', 'date', 'sitename', 'language')
    details = {k: getattr(metadata, k, None) for k in fields} if metadata else {}
    details.update(final_url=url, extractor='trafilatura', extractor_version=trafilatura.__version__, format_version=1)
    return {'text': text, 'markdown': markdown, 'metadata': details}


def read_article(url, validate=public_url):
    proxy = os.environ.get('READER_PROXY', '')
    proxies = {'http': proxy, 'https': proxy} if proxy else {}
    try:
        with requests.Session() as session:
            session.trust_env = False
            for _ in range(6):
                validate(url)
                with session.get(url, timeout=(12, 35), allow_redirects=False, stream=True,
                                 proxies=proxies, verify=os.environ.get('SSL_CERT_FILE') or True,
                                 headers={'User-Agent': 'Mozilla/5.0 (compatible; PersonalNewsReader/1.0)'}) as response:
                    if response.is_redirect:
                        location = response.headers.get('Location')
                        if not location:
                            raise ValueError('原文重定向缺少目标地址')
                        url = urljoin(url, location)
                        continue
                    status = response.status_code
                    if status in (401, 403):
                        raise ValueError(f'原网站拒绝自动读取（HTTP {status}），请访问原文；不代表已确定是登录或付费限制。')
                    if status == 429:
                        raise ValueError('原网站请求过于频繁（HTTP 429），请稍后重试')
                    if status in (404, 410):
                        raise ValueError(f'原文链接不存在或已移除（HTTP {status}）')
                    if status >= 400:
                        raise ValueError(f'原网站返回错误（HTTP {status}），请稍后重试')
                    if not any(t in response.headers.get('Content-Type', '').lower()
                               for t in ('text/html', 'application/xhtml')):
                        raise ValueError('此链接不是可提取正文的网页')
                    parts, size = [], 0
                    for chunk in response.iter_content(65536):
                        size += len(chunk)
                        if size > 4_000_000:
                            raise ValueError('网页过大，请访问原文阅读')
                        parts.append(chunk)
                    return extract_html(b''.join(parts), url)
            raise ValueError('原文重定向过多')
    except requests.exceptions.SSLError:
        raise ValueError('原网站 HTTPS 证书校验失败；请检查证书或网络配置') from None
    except requests.exceptions.ProxyError:
        raise ValueError('正文读取代理连接失败，请检查本机 READER_PROXY 配置') from None
    except requests.exceptions.ConnectTimeout:
        raise ValueError('连接原网站超时，请稍后重试或检查网络') from None
    except requests.exceptions.Timeout:
        raise ValueError('等待原网站正文超时，请稍后重试') from None
    except requests.RequestException:
        raise ValueError('原网站连接失败或传输中断，请稍后重试') from None


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        sys.exit('用法: python -m hub.reader.web_extract <网址>')
    try:
        print(json.dumps(read_article(sys.argv[1]), ensure_ascii=False, indent=2))
    except ValueError as error:
        sys.exit(str(error))
