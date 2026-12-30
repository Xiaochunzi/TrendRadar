import importlib.util
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch,MagicMock
import xml.etree.ElementTree as ET
import zipfile
import smtplib

spec=importlib.util.spec_from_file_location('kindle_test',Path(__file__).with_name('kindle.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class KindleTests(unittest.TestCase):
    def test_summary_markdown_is_formatted_but_source_html_is_escaped(self):
        path=self.root/'format.epub'
        m.epub(path,self.a,'## 核心结论\n**事实** <script>bad</script>',self.body)
        with zipfile.ZipFile(path) as z:text=z.read('OEBPS/book.xhtml').decode()
        ET.fromstring(text)
        self.assertIn('<h3>核心结论</h3>',text);self.assertIn('<strong>事实</strong>',text)
        self.assertNotIn('<script>',text);self.assertIn('&lt;script&gt;',text)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.env=patch.dict(m.os.environ,{'KINDLE_TO':'example@kindle.com','EMAIL_FROM':'example@qq.com',
            'EMAIL_PASSWORD':'test-only','EMAIL_SMTP_SERVER':'smtp.qq.com','EMAIL_SMTP_PORT':'465'})
        self.env.start();self.sent=[];self.calls=0
        self.a={'id':1,'title':'Original <title>','title_zh':'中文标题','url':'https://example.com/article','source':'Example'}
        self.body='Original English paragraph <script>alert(1)</script> & evidence.\n'*30
        def summary(*args):self.calls+=1;return '这是一段 AI 整理总结，仅基于提取到的正文。'*8
        def send(key,msg,c):self.sent.append(msg)
        self.k=m.Kindle(self.root,lambda i:self.a,lambda a:self.body,summary,sender=send)

    def tearDown(self):self.k.close();self.env.stop();self.tmp.cleanup()
    def finish(self,key):
        end=time.time()+5
        while key in self.k.pending and time.time()<end:time.sleep(.01)
        self.assertNotIn(key,self.k.pending);return self.k.job(key)

    def test_epub_order_original_and_xml(self):
        j=self.finish(self.k.enqueue(1));self.assertEqual(j['state'],'accepted')
        with zipfile.ZipFile(self.root/j['filename']) as z:
            self.assertEqual(z.namelist()[0],'mimetype');self.assertEqual(z.getinfo('mimetype').compress_type,0)
            for n in z.namelist():
                if n.endswith(('.xml','.opf','.xhtml')):ET.fromstring(z.read(n))
            doc=z.read('OEBPS/book.xhtml').decode()
            self.assertLess(doc.index('AI 整理总结'),doc.index('原文正文'))
            text=''.join(ET.fromstring(doc).itertext());self.assertIn(self.body.splitlines()[0],text)
            self.assertNotIn('<script>',doc);self.assertEqual(text.count('Original English paragraph'),30)
        self.assertEqual(len(list(self.sent[0].iter_attachments())),1)

    def test_repeat_reuses_job_without_sending(self):
        key=self.k.enqueue(1);self.finish(key)
        self.assertEqual(self.k.enqueue(1),key);self.assertEqual(len(self.sent),1);self.assertEqual(self.calls,1)

    def test_missing_config_no_job(self):
        with patch.dict(m.os.environ,{'EMAIL_PASSWORD':''}):
            with self.assertRaises(ValueError):self.k.enqueue(1)
        with self.k.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0],0)

    def test_short_body_never_sends(self):
        self.k.fetch_body=lambda a:'RSS teaser'
        self.assertEqual(self.finish(self.k.enqueue(1))['state'],'error');self.assertFalse(self.sent)

    def test_failed_prepare_retry(self):
        self.k.fetch_body=lambda a:(_ for _ in ()).throw(ValueError('网站限制正文读取'))
        key=self.k.enqueue(1);self.assertEqual(self.finish(key)['state'],'error')
        self.k.fetch_body=lambda a:self.body;self.assertEqual(self.k.enqueue(1),key)
        self.assertEqual(self.finish(key)['state'],'accepted')

    def test_disconnect_after_data_is_uncertain_no_repeat(self):
        def send(key,msg,c):self.k.update(key,state='sending');raise smtplib.SMTPServerDisconnected('private detail')
        self.k.sender=send;key=self.k.enqueue(1);j=self.finish(key)
        self.assertEqual(j['state'],'uncertain');self.assertNotIn('private detail',j['error'])
        self.assertEqual(self.k.enqueue(1),key);self.assertFalse(self.k.pending)

    def test_restart_sending_never_auto_retries(self):
        key=self.k.enqueue(1);self.finish(key);self.k.update(key,state='sending');self.k.close()
        self.k=m.Kindle(self.root,lambda i:self.a,lambda a:self.body,lambda *a:'summary',sender=lambda *a:self.fail('unexpected send'))
        self.assertEqual(self.k.job(key)['state'],'uncertain');self.k.enqueue(1);self.assertFalse(self.k.pending)

    def test_smtp_tls_and_crlf(self):
        self.k.sender=self.k.send;smtp=MagicMock();smtp.mail.return_value=(250,b'ok');smtp.rcpt.return_value=(250,b'ok');smtp.data.return_value=(250,b'ok')
        with patch.object(m.smtplib,'SMTP_SSL',return_value=smtp) as factory:
            j=self.finish(self.k.enqueue(1));self.assertEqual(j['state'],'accepted')
            self.assertIsInstance(factory.call_args.kwargs['context'],m.ssl.SSLContext)
            data=smtp.data.call_args.args[0];self.assertNotIn(b'\n',data.replace(b'\r\n',b''))

    def test_smtp_explicit_rejection_can_retry(self):
        self.k.sender=self.k.send;smtp=MagicMock();smtp.mail.return_value=(250,b'ok');smtp.rcpt.return_value=(250,b'ok');smtp.data.side_effect=m.smtplib.SMTPDataError(554,b'private detail')
        with patch.object(m.smtplib,'SMTP_SSL',return_value=smtp):
            j=self.finish(self.k.enqueue(1));self.assertEqual(j['state'],'error');self.assertNotIn('private detail',j['error'])

    def test_starttls_587(self):
        self.k.sender=self.k.send;smtp=MagicMock();smtp.mail.return_value=(250,b'ok');smtp.rcpt.return_value=(250,b'ok');smtp.data.return_value=(250,b'ok')
        with patch.dict(m.os.environ,{'EMAIL_SMTP_PORT':'587'}),patch.object(m.smtplib,'SMTP',return_value=smtp):
            self.assertEqual(self.finish(self.k.enqueue(1))['state'],'accepted');smtp.starttls.assert_called_once()


if __name__=='__main__':unittest.main()
