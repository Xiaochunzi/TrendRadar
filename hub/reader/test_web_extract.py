"""Real HTML extraction plus simulated HTTP boundary/error regression tests."""
import json
import os
import socket
import unittest
from unittest.mock import Mock, patch

import requests
from hub.reader import web_extract as web


HTML = ('<html><head><title>Research report</title><meta name="author" content="Example Author"></head>'
        '<body><nav>Unrelated navigation</nav><article><h1>Research report</h1><p>'
        + 'The researchers measured changes and documented their findings in detail. ' * 25
        + '</p><h2>Methods and limitations</h2><p>'
        + 'The small sample requires further investigation before general conclusions. ' * 25
        + '</p><script>dangerousScript()</script></article><footer>Unrelated footer</footer></body></html>').encode()


class WebExtractionTests(unittest.TestCase):
    def response(self, status=200, content=HTML, headers=None):
        r = Mock(status_code=status, is_redirect=status in (301, 302, 303, 307, 308))
        r.headers = headers if headers is not None else {'Content-Type': 'text/html; charset=utf-8'}
        r.iter_content.return_value = iter([content])
        r.__enter__ = Mock(return_value=r)
        r.__exit__ = Mock(return_value=False)
        return r

    def download(self, responses=None, error=None):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.get.side_effect = error or responses or [self.response()]
        return session

    def test_structure_metadata_and_plain_text(self):
        d = web.extract_html(HTML, 'https://example.com/story')
        self.assertIn('## Methods and limitations', d['markdown'])
        self.assertNotIn('##', d['text'])
        for field in ('text', 'markdown'):
            self.assertNotIn('dangerousScript', d[field])
            self.assertNotIn('Unrelated navigation', d[field])
        self.assertEqual(d['metadata']['title'], 'Research report')
        self.assertEqual(d['metadata']['extractor'], 'trafilatura')
        json.dumps(d)

    def test_short_or_empty_body_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '足够正文'):
            web.extract_html(b'<html><p>Only a headline</p></html>', 'https://example.com/')

    def test_success_checks_url_and_keeps_tls_and_limits(self):
        session = self.download()
        with patch.object(web.requests, 'Session', return_value=session), patch.dict(os.environ, {'READER_PROXY': '', 'SSL_CERT_FILE': ''}):
            validate = Mock()
            d = web.read_article('https://example.com/story', validate=validate)
        validate.assert_called_once_with('https://example.com/story')
        self.assertEqual(d['metadata']['final_url'], 'https://example.com/story')
        self.assertFalse(session.trust_env)
        self.assertTrue(session.get.call_args.kwargs['verify'])
        self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
        self.assertEqual(session.get.call_args.kwargs['timeout'], (12, 35))
        session.__exit__.assert_called_once()

    def test_http_errors_are_distinct(self):
        for status, message in [(401, 'HTTP 401'), (403, 'HTTP 403'), (429, 'HTTP 429'), (404, 'HTTP 404'), (410, 'HTTP 410'), (503, 'HTTP 503')]:
            with self.subTest(status=status), patch.object(web.requests, 'Session', return_value=self.download([self.response(status)])):
                with self.assertRaisesRegex(ValueError, message):
                    web.read_article('https://example.com/', validate=Mock())

    def test_transport_errors_are_distinct_and_hide_sensitive_details(self):
        for error, message in [(requests.exceptions.ConnectTimeout, '连接原网站超时'),
                               (requests.exceptions.ReadTimeout, '正文超时'),
                               (requests.exceptions.SSLError, '证书校验失败'),
                               (requests.exceptions.ProxyError, '代理连接失败'),
                               (requests.exceptions.ConnectionError, '连接失败')]:
            with self.subTest(error=error), patch.object(web.requests, 'Session', return_value=self.download(error=error('private-token-value'))):
                with self.assertRaises(ValueError) as caught:
                    web.read_article('https://example.com/', validate=Mock())
                self.assertIn(message, str(caught.exception))
                self.assertNotIn('private-token-value', str(caught.exception))

    def test_redirect_destination_is_checked_before_request(self):
        session = self.download([self.response(302, headers={'Location': 'http://127.0.0.1/private'})])
        def validate(url):
            if '127.0.0.1' in url:
                raise ValueError('无法读取非公开网络地址')
        with patch.object(web.requests, 'Session', return_value=session), self.assertRaisesRegex(ValueError, '非公开'):
            web.read_article('https://example.com/', validate=validate)
        self.assertEqual(session.get.call_count, 1)

    def test_relative_redirect_and_limit(self):
        session = self.download([self.response(302, headers={'Location': '/new'}), self.response()])
        with patch.object(web.requests, 'Session', return_value=session):
            d = web.read_article('https://example.com/old', validate=Mock())
        self.assertEqual(d['metadata']['final_url'], 'https://example.com/new')
        session = self.download([self.response(302, headers={'Location': '/loop'}) for _ in range(6)])
        with patch.object(web.requests, 'Session', return_value=session), self.assertRaisesRegex(ValueError, '重定向过多'):
            web.read_article('https://example.com/', validate=Mock())

    def test_non_html_and_oversized_pages_are_rejected(self):
        for response, message in [(self.response(headers={'Content-Type': 'application/pdf'}), '不是'),
                                  (self.response(content=b'x' * 4_000_001), '过大')]:
            with patch.object(web.requests, 'Session', return_value=self.download([response])), self.assertRaisesRegex(ValueError, message):
                web.read_article('https://example.com/', validate=Mock())

    def test_private_network_and_unsafe_urls_are_rejected(self):
        for address in ('127.0.0.1', '192.168.31.37', '169.254.169.254', '::1'):
            with patch.object(web.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', (address, 443))]), self.assertRaisesRegex(ValueError, '非公开'):
                web.public_url('https://example.com/')
        for url in ('file:///etc/passwd', 'https://user:password@example.com/', 'http://example.com:8080/'):
            with self.assertRaises(ValueError):
                web.public_url(url)

    def test_dns_failure_has_clear_error(self):
        with patch.object(web.socket, 'getaddrinfo', side_effect=socket.gaierror()), self.assertRaisesRegex(ValueError, '域名解析失败'):
            web.public_url('https://example.com/')


if __name__ == '__main__':
    unittest.main()
