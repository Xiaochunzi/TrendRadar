import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

from starlette.testclient import TestClient


class GatewayTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('gateway', Path(__file__).parents[1]/'reader/remote_gateway.py')
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.temp = tempfile.TemporaryDirectory()
        self.m.CONFIG = Path(self.temp.name)/'access.json'
        self.c = {'public_host':'reader.example.ts.net', 'salt':'ab'*16, 'session_key':'cd'*32}
        self.c['password_hash'] = hashlib.pbkdf2_hmac('sha256', b'test-password', bytes.fromhex(self.c['salt']),300000).hex()
        self.m.CONFIG.write_text(json.dumps(self.c))
        self.client = TestClient(self.m.app, base_url='https://reader.example.ts.net')

    def tearDown(self):
        self.temp.cleanup()

    def login(self):
        return self.client.post('/_access/login', data={'password':'test-password'},
                                headers={'Origin':'https://reader.example.ts.net'}, follow_redirects=False)

    def test_unauthenticated_and_unknown_host_blocked(self):
        self.assertEqual(self.client.get('/api/status').status_code,401)
        self.assertEqual(self.client.get('/',headers={'Host':'evil.com'}).status_code,403)
        self.assertEqual(self.client.get('/',follow_redirects=False).status_code,303)

    def test_login_and_session_protection(self):
        response=self.login()
        self.assertEqual(response.status_code,303)
        self.assertIn('Secure',response.headers['set-cookie'])
        self.assertIn('HttpOnly',response.headers['set-cookie'])
        self.assertTrue(self.client.cookies.get(self.m.COOKIE))
        self.assertEqual(self.client.post('/api/action', headers={'Origin':'https://evil.com'}).status_code,403)
        self.client.cookies.clear()
        self.client.cookies.set(self.m.COOKIE,self.m.signed_session(self.c,int(time.time())-10))
        self.assertEqual(self.client.get('/api/status').status_code,401)

    def test_authenticated_proxy_preserves_csrf_and_rewrites_origin(self):
        self.login()
        response=Mock(status_code=200,content=b'{"ok":true}',headers={'Content-Type':'application/json'})
        session=Mock();session.request.return_value=response
        session.__enter__=Mock(return_value=session);session.__exit__=Mock(return_value=False)
        with patch.object(self.m.requests,'Session',return_value=session):
            result=self.client.post('/api/action',json={'x':1},headers={
                'Origin':'https://reader.example.ts.net','X-Reader-Token':'csrf-token',
                'Authorization':'should-not-forward','X-Forwarded-Host':'evil.com'})
        self.assertEqual(result.status_code,200)
        args=session.request.call_args
        self.assertEqual(args.args[1],'http://127.0.0.1:8080/api/action')
        self.assertEqual(args.kwargs['headers']['Host'],'127.0.0.1:8080')
        self.assertEqual(args.kwargs['headers']['Origin'],'http://127.0.0.1:8080')
        self.assertEqual(args.kwargs['headers']['x-reader-token'],'csrf-token')
        self.assertNotIn('authorization',args.kwargs['headers'])
        self.assertFalse(session.trust_env)

    def test_bad_password_and_rate_limit(self):
        for _ in range(20):
            result=self.client.post('/_access/login',data={'password':'wrong'},headers={'Origin':'https://reader.example.ts.net'})
            self.assertIn('密码不正确',result.text)
        self.assertEqual(self.login().status_code,429)


if __name__=='__main__':
    unittest.main()
